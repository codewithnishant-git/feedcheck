#!/usr/bin/env python3
"""feedcheck: see your YouTube thumbnail the way the feed shows it.

Builds one self-contained HTML page that puts your thumbnail and title next to
other videos in five YouTube placements (home, phone, search, up next, tiny),
in light and dark, and runs a few automatic checks.

Standard library only. Your image never leaves your machine. The network is
used only when you pass --vs, to read the public RSS feed of those channels.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import html
import json
import os
import re
import struct
import sys
import urllib.error
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET

VERSION = "0.1.0"

MAX_BYTES = 50 * 1024 * 1024  # YouTube Help (answer 72431), checked 17 Dec 2026: 50 MB for video thumbnails
RECOMMENDED = (3840, 2160)  # same page: recommended size for video thumbnails
MAX_TITLE = 100  # YouTube's title limit
FEED_CUT = 60  # rough point where home-feed titles start to get cut

NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
    "media": "http://search.yahoo.com/mrss/",
}

CHANNEL_ID_RE = re.compile(r"^UC[\w-]{22}$")
VIDEO_ID_RE = re.compile(r"^[\w-]{11}$")


# --------------------------------------------------------------------------
# Image facts
# --------------------------------------------------------------------------

def image_info(data: bytes) -> dict:
    """Return {"type", "width", "height"} for PNG, JPEG, GIF, WEBP or SVG.

    Width and height are None when they cannot be read.
    """
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        w, h = struct.unpack(">II", data[16:24])
        return {"type": "png", "width": w, "height": h}
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
        w, h = struct.unpack("<HH", data[6:10])
        return {"type": "gif", "width": w, "height": h}
    if data[:2] == b"\xff\xd8":
        w, h = _jpeg_size(data)
        return {"type": "jpeg", "width": w, "height": h}
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        w, h = _webp_size(data)
        return {"type": "webp", "width": w, "height": h}
    head = data[:4096].decode("utf-8", "ignore")
    if "<svg" in head:
        w, h = _svg_size(data.decode("utf-8", "ignore"))
        return {"type": "svg", "width": w, "height": h}
    return {"type": "unknown", "width": None, "height": None}


def _jpeg_size(data: bytes):
    i = 2
    n = len(data)
    while i + 9 < n:
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        seg_len = struct.unpack(">H", data[i + 2:i + 4])[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return w, h
        i += 2 + seg_len
    return None, None


def _webp_size(data: bytes):
    chunk = data[12:16]
    try:
        if chunk == b"VP8X":
            w = 1 + int.from_bytes(data[24:27], "little")
            h = 1 + int.from_bytes(data[27:30], "little")
            return w, h
        if chunk == b"VP8 ":
            w, h = struct.unpack("<HH", data[26:30])
            return w & 0x3FFF, h & 0x3FFF
        if chunk == b"VP8L":
            b = data[21:25]
            w = 1 + (((b[1] & 0x3F) << 8) | b[0])
            h = 1 + (((b[3] & 0x0F) << 10) | (b[2] << 2) | ((b[1] & 0xC0) >> 6))
            return w, h
    except (struct.error, IndexError):
        pass
    return None, None


def _svg_size(text: str):
    tag = re.search(r"<svg\b[^>]*>", text, re.S)
    if not tag:
        return None, None
    attrs = tag.group(0)

    def num(name):
        m = re.search(r'\b%s\s*=\s*["\']\s*([\d.]+)\s*(px)?\s*["\']' % name, attrs)
        return float(m.group(1)) if m else None

    w, h = num("width"), num("height")
    if w and h:
        return int(w), int(h)
    vb = re.search(r'viewBox\s*=\s*["\']\s*[-\d.]+[\s,]+[-\d.]+[\s,]+([\d.]+)[\s,]+([\d.]+)', attrs)
    if vb:
        return int(float(vb.group(1))), int(float(vb.group(2)))
    return None, None


# --------------------------------------------------------------------------
# Checks
# --------------------------------------------------------------------------

def check_thumbnail(info: dict, nbytes: int) -> list:
    """Return a list of (level, message). Levels: FAIL, WARN, OK."""
    out = []
    kind, w, h = info["type"], info["width"], info["height"]

    if kind in ("png", "jpeg"):
        out.append(("OK", f"Format {kind.upper()} is one YouTube accepts."))
    elif kind == "svg":
        out.append(("WARN", "SVG is fine for this preview, but export a JPG or PNG to upload."))
    elif kind in ("gif", "webp"):
        out.append(("WARN", f"{kind.upper()} may not upload. YouTube's help names JPG and PNG."))
    else:
        out.append(("FAIL", "Could not read this image. Use a JPG or PNG."))

    if kind != "svg":
        mb = nbytes / (1024 * 1024)
        if nbytes > MAX_BYTES:
            out.append(("FAIL", f"File is {mb:.1f} MB. YouTube's limit is 50 MB. Export as JPG at 85-90% quality."))
        else:
            out.append(("OK", f"File size {mb:.2f} MB is under the 50 MB limit."))

    if w and h:
        ratio = w / h
        if abs(ratio - 16 / 9) > 0.02:
            out.append(("WARN", f"Size {w}x{h} is not 16:9. YouTube will add bars or crop. Use 16:9, for example 1920x1080."))
        elif w < 640:
            out.append(("FAIL", f"Width {w}px is under YouTube's 640px minimum. Use at least 1280x720."))
        elif w < 1280:
            out.append(("WARN", f"Size {w}x{h} works, but will look soft. Use at least 1280x720 (YouTube recommends 3840x2160)."))
        elif w < RECOMMENDED[0]:
            out.append(("OK", f"Size {w}x{h} is 16:9 and sharp enough. YouTube recommends up to 3840x2160 for the crispest result."))
        else:
            out.append(("OK", f"Size {w}x{h} is 16:9 at YouTube's recommended size."))
    elif kind != "unknown":
        out.append(("WARN", "Could not read the image size. Make sure it is 16:9 and at least 1280x720."))
    return out


def check_title(title: str) -> list:
    out = []
    t = title.strip()
    n = len(t)
    if not t:
        return [("FAIL", "Title is empty.")]
    if n > MAX_TITLE:
        out.append(("FAIL", f"Title is {n} characters. YouTube allows {MAX_TITLE}."))
    elif n > FEED_CUT:
        cut = t[:FEED_CUT].rsplit(" ", 1)[0]
        out.append(("WARN", f"Title is {n} characters. In the feed it likely gets cut after about \"{cut}\". "
                            "Put the important words first (the cut point is approximate, the preview shows it)."))
    else:
        word = "character" if n == 1 else "characters"
        out.append(("OK", f"Title is {n} {word}, short enough to show in full in most placements."))
    letters = [c for c in t if c.isalpha()]
    if len(letters) >= 10 and sum(c.isupper() for c in letters) / len(letters) > 0.6:
        out.append(("WARN", "Title is mostly capital letters. That is harder to read and can look like spam."))
    return out


# --------------------------------------------------------------------------
# Channels and feeds
# --------------------------------------------------------------------------

def parse_channel_arg(arg: str):
    """Turn @handle, a channel ID or a channel URL into ("id", UC...) or ("handle", @name)."""
    a = arg.strip()
    if CHANNEL_ID_RE.match(a):
        return ("id", a)
    m = re.search(r"/channel/(UC[\w-]{22})", a)
    if m:
        return ("id", m.group(1))
    m = re.search(r"youtube\.com/(@[\w.\-]+)", a)
    if m:
        return ("handle", m.group(1))
    if a.startswith("@") and re.match(r"^@[\w.\-]+$", a):
        return ("handle", a)
    if re.match(r"^[\w.\-]+$", a):
        return ("handle", "@" + a)
    raise ValueError(f"Not a channel: {arg!r}. Use @handle, a channel URL or a UC... channel ID.")


def channel_id_from_html(page: str):
    for pat in (
        r'<link rel="canonical" href="https://www\.youtube\.com/channel/(UC[\w-]{22})"',
        r'"externalId":"(UC[\w-]{22})"',
        r'<meta itemprop="identifier" content="(UC[\w-]{22})"',
        r'"channelId":"(UC[\w-]{22})"',
    ):
        m = re.search(pat, page)
        if m:
            return m.group(1)
    return None


def fetch(url: str, timeout: float = 15.0) -> str:
    req = urllib.request.Request(url, headers={
        "User-Agent": f"feedcheck/{VERSION} (+open source thumbnail previewer)",
        "Accept-Language": "en-US,en;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def resolve_channel_id(arg: str) -> str:
    kind, value = parse_channel_arg(arg)
    if kind == "id":
        return value
    page = fetch(f"https://www.youtube.com/{value}")
    cid = channel_id_from_html(page)
    if not cid:
        raise ValueError(f"Could not find the channel ID for {value}. Pass the UC... ID instead "
                         "(on the channel page: About, Share channel, Copy channel ID).")
    return cid


def parse_rss(xml_text: str) -> list:
    """Parse a YouTube channel RSS feed into a list of video dicts, newest first."""
    root = ET.fromstring(xml_text)
    channel = root.findtext("atom:author/atom:name", default="", namespaces=NS) or \
        root.findtext("atom:title", default="", namespaces=NS)
    videos = []
    for e in root.findall("atom:entry", NS):
        vid = e.findtext("yt:videoId", default="", namespaces=NS)
        if not VIDEO_ID_RE.match(vid or ""):
            continue
        link = e.find("atom:link[@rel='alternate']", NS)
        href = link.get("href", "") if link is not None else ""
        stats = e.find("media:group/media:community/media:statistics", NS)
        views = None
        if stats is not None and (stats.get("views") or "").isdigit():
            views = int(stats.get("views"))
        videos.append({
            "id": vid,
            "title": e.findtext("atom:title", default="", namespaces=NS),
            "channel": e.findtext("atom:author/atom:name", default=channel, namespaces=NS) or channel,
            "published": e.findtext("atom:published", default="", namespaces=NS),
            "views": views,
            "is_short": "/shorts/" in href,
        })
    return videos


def interleave(lists: list, limit: int) -> list:
    """Round-robin across channels so one channel does not fill the feed."""
    out = []
    i = 0
    while len(out) < limit and any(i < len(l) for l in lists):
        for l in lists:
            if i < len(l) and len(out) < limit:
                out.append(l[i])
        i += 1
    return out


def real_neighbours(channel_args: list, limit: int, log=print) -> list:
    per_channel = []
    for arg in channel_args:
        try:
            cid = resolve_channel_id(arg)
            vids = [v for v in parse_rss(fetch(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"))
                    if not v["is_short"]]
            if not vids:
                log(f"  ! {arg}: no long-form videos in its feed, skipped")
                continue
            for v in vids:
                v["thumb"] = f"https://i.ytimg.com/vi/{v['id']}/mqdefault.jpg"
            per_channel.append(vids)
            log(f"  + {arg}: {len(vids)} recent videos from {vids[0]['channel']}")
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, ET.ParseError) as exc:
            log(f"  ! {arg}: {exc}")
    return interleave(per_channel, limit)


# --------------------------------------------------------------------------
# Sample content (for --demo, and when no channels are given)
# --------------------------------------------------------------------------

SAMPLE_WORDS = [
    ("I TRIED IT", "#ff4d4d", "#1b1b1b"), ("TOP 5", "#2f80ed", "#ffffff"), ("DAY 1", "#27ae60", "#ffffff"),
    ("WHY?", "#f2c94c", "#1b1b1b"), ("BIG NEWS", "#9b51e0", "#ffffff"), ("VS", "#eb5757", "#ffffff"),
    ("HOW TO", "#00b8a9", "#ffffff"), ("TESTED", "#f2994a", "#1b1b1b"), ("NEW", "#56ccf2", "#1b1b1b"),
    ("RANKED", "#6fcf97", "#1b1b1b"), ("FIXED", "#bb6bd9", "#ffffff"),
]

SAMPLE_TITLES = [
    "Sample video: I tried the thing everyone is talking about",
    "Sample video: the 5 tools I actually use every day",
    "Sample video: day 1 of building something new",
    "Sample video: why this keeps happening",
    "Sample video: the update nobody expected this week",
    "Sample video: one versus the other, honest comparison",
    "Sample video: how to set it up in ten minutes",
    "Sample video: I tested it for a month, here is what happened",
    "Sample video: what is new and what it means",
    "Sample video: every option ranked from worst to best",
    "Sample video: the mistake I made and how I fixed it",
]


def _svg_uri(svg: str) -> str:
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")


def sample_thumb(word: str, bg: str, fg: str) -> str:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180" viewBox="0 0 320 180">'
        f'<rect width="320" height="180" fill="{bg}"/>'
        f'<circle cx="262" cy="112" r="58" fill="{fg}" opacity="0.18"/>'
        f'<text x="22" y="108" font-family="Arial Black,Arial,sans-serif" font-weight="900" '
        f'font-size="46" fill="{fg}">{html.escape(word)}</text></svg>'
    )
    return _svg_uri(svg)


def sample_neighbours(limit: int) -> list:
    out = []
    for i in range(limit):
        word, bg, fg = SAMPLE_WORDS[i % len(SAMPLE_WORDS)]
        out.append({
            "id": f"sample{i:05d}",
            "title": SAMPLE_TITLES[i % len(SAMPLE_TITLES)],
            "channel": f"Sample Channel {chr(65 + i % 26)}",
            "published": "",
            "views": [184000, 1200000, 46000, 730000, 9100, 312000, 2400000, 58000, 15000, 98000, 640000][i % 11],
            "thumb": sample_thumb(word, bg, fg),
            "sample": True,
        })
    return out


DEMO_THUMB_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" viewBox="0 0 1280 720">'
    '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
    '<stop offset="0" stop-color="#101820"/><stop offset="1" stop-color="#26323d"/></linearGradient></defs>'
    '<rect width="1280" height="720" fill="url(#g)"/>'
    '<circle cx="1010" cy="380" r="250" fill="#ffd60a"/>'
    '<text x="1010" y="440" text-anchor="middle" font-family="Arial Black,Arial,sans-serif" '
    'font-weight="900" font-size="190" fill="#101820">AI</text>'
    '<text x="70" y="300" font-family="Arial Black,Arial,sans-serif" font-weight="900" '
    'font-size="130" fill="#ffffff">BUILT IN</text>'
    '<text x="70" y="450" font-family="Arial Black,Arial,sans-serif" font-weight="900" '
    'font-size="130" fill="#ffd60a">1 HOUR</text>'
    '<rect x="70" y="500" width="430" height="18" fill="#ff3b30"/></svg>'
)


# --------------------------------------------------------------------------
# Formatting helpers
# --------------------------------------------------------------------------

def fmt_views(n) -> str:
    if n is None:
        return ""
    if n < 1000:
        return f"{n} views"
    for size, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1000, "K")):
        if n >= size:
            v = n / size
            s = f"{v:.1f}" if v < 10 else f"{int(v)}"
            return f"{s.rstrip('0').rstrip('.') if '.' in s else s}{suffix} views"
    return f"{n} views"


def fmt_age(published: str, now: dt.datetime) -> str:
    if not published:
        return ""
    try:
        t = dt.datetime.fromisoformat(published.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    secs = max(0, (now - t).total_seconds())
    for unit, size in (("year", 31536000), ("month", 2592000), ("week", 604800),
                       ("day", 86400), ("hour", 3600), ("minute", 60)):
        if secs >= size:
            k = int(secs // size)
            return f"{k} {unit}{'s' if k != 1 else ''} ago"
    return "just now"


def data_uri(data: bytes, kind: str) -> str:
    mime = {"png": "image/png", "jpeg": "image/jpeg", "gif": "image/gif",
            "webp": "image/webp", "svg": "image/svg+xml"}.get(kind, "application/octet-stream")
    return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")


# --------------------------------------------------------------------------
# HTML
# --------------------------------------------------------------------------

PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>feedcheck: __TITLE__</title>
<style>
:root{--bg:#fff;--fg:#0f0f0f;--sub:#606060;--chip:#f2f2f2;--line:#e5e5e5;--panel:#fafafa}
body.dark{--bg:#0f0f0f;--fg:#f1f1f1;--sub:#aaa;--chip:#272727;--line:#303030;--panel:#181818}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font-family:Roboto,"Helvetica Neue",Arial,sans-serif;transition:background .2s}
.bar{position:sticky;top:0;z-index:5;display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding:10px 20px;background:var(--bg);border-bottom:1px solid var(--line)}
.bar b{margin-right:8px;font-size:15px}
.bar button{border:0;border-radius:18px;padding:7px 14px;background:var(--chip);color:var(--fg);font:500 14px Roboto,Arial,sans-serif;cursor:pointer}
.bar button.on{background:var(--fg);color:var(--bg)}
main{padding:8px 20px 40px;max-width:1320px}
h2{font-size:13px;letter-spacing:.08em;text-transform:uppercase;color:var(--sub);margin:28px 0 12px;font-weight:600}
.checks{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:12px 16px;margin-top:14px;font-size:14px;line-height:1.5}
.checks div{display:flex;gap:10px}
.lv{font-weight:700;min-width:44px}.lv.FAIL{color:#e5383b}.lv.WARN{color:#d98e04}.lv.OK{color:#2b9348}
.note{font-size:12px;color:var(--sub);margin-top:6px}
.thumb{position:relative;overflow:hidden;background:#888;aspect-ratio:16/9}
.thumb img{width:100%;height:100%;object-fit:cover;display:block}
.dur{position:absolute;right:6px;bottom:6px;background:rgba(0,0,0,.8);color:#fff;font-size:12px;font-weight:500;padding:1px 4px;border-radius:4px}
.av{flex:none;width:36px;height:36px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-weight:700;color:#fff;font-size:15px}
.t{font-weight:500;color:var(--fg);display:-webkit-box;-webkit-box-orient:vertical;overflow:hidden}
.m{color:var(--sub)}
.home{display:grid;grid-template-columns:repeat(3,1fr);gap:40px 16px;max-width:1284px}
.home .thumb{border-radius:12px}
.home .row{display:flex;gap:12px;margin-top:12px}
.home .t{font-size:16px;line-height:22px;-webkit-line-clamp:2}
.home .m{font-size:14px;line-height:20px}
.phone{width:390px;border:1px solid var(--line);border-radius:28px;padding:16px 0;max-height:760px;overflow:hidden}
.phone .card{margin-bottom:22px}
.phone .row{display:flex;gap:12px;padding:10px 12px 0}
.phone .t{font-size:14px;line-height:20px;-webkit-line-clamp:2}
.phone .m{font-size:12px;line-height:16px;margin-top:2px}
.search .card{display:flex;gap:16px;margin-bottom:16px;max-width:1100px}
.search .thumb{width:360px;flex:none;border-radius:12px}
.search .t{font-size:18px;line-height:26px;-webkit-line-clamp:2}
.search .m{font-size:12px;line-height:18px}
.search .ch{display:flex;align-items:center;gap:8px;margin:12px 0;font-size:12px;color:var(--sub)}
.search .ch .av{width:24px;height:24px;font-size:11px}
.next{width:402px}
.next .card{display:flex;gap:8px;margin-bottom:8px}
.next .thumb{width:168px;flex:none;border-radius:8px}
.next .t{font-size:14px;line-height:20px;-webkit-line-clamp:2}
.next .m{font-size:12px;line-height:18px}
.tiny{display:flex;gap:24px;align-items:flex-end;flex-wrap:wrap}
.tiny figure{margin:0;font-size:12px;color:var(--sub)}
.tiny figcaption{margin-top:6px}
.tiny .thumb{border-radius:4px}
body.squint .thumb img{filter:blur(2px)}
body.gray .thumb img{filter:grayscale(1)}
body.squint.gray .thumb img{filter:blur(2px) grayscale(1)}
.mine.flash{outline:3px solid #ff3b30;outline-offset:4px;border-radius:12px}
footer{font-size:12px;color:var(--sub);margin-top:36px}
</style></head>
<body>
<div class="bar"><b>feedcheck</b>
<button id="dark">Dark</button><button id="squint">Squint</button><button id="gray">Grayscale</button>
<button id="shuffle">Shuffle position</button><button id="find">Find mine</button></div>
<main>
<div class="checks">__CHECKS__<div class="note">__NOTE__</div></div>
<h2>Home feed (desktop)</h2><div class="home" data-layout="home"></div>
<h2>Home feed (phone)</h2><div class="phone" data-layout="phone"></div>
<h2>Search results</h2><div class="search" data-layout="search"></div>
<h2>Up next (sidebar)</h2><div class="next" data-layout="next"></div>
<h2>Tiny sizes</h2><div class="tiny" id="tiny"></div>
<footer>Made with feedcheck __VERSION__. Your image stays on your machine: it is embedded in this file and was never uploaded.</footer>
</main>
<script>
const MINE = __MINE__;
const OTHERS = __OTHERS__;
let pos = __POS__;
const COLORS = ["#c2185b","#7b1fa2","#303f9f","#0288d1","#00796b","#689f38","#f57c00","#5d4037","#455a64","#d32f2f"];
function esc(s){return String(s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));}
function av(v,i){const c=v.mine?"#ff3b30":COLORS[i%COLORS.length];return `<div class="av" style="background:${c}">${esc((v.channel||"?").trim().charAt(0).toUpperCase())}</div>`;}
function meta(v){return [v.views,v.age].filter(Boolean).join(" \\u2022 ");}
function thumb(v){return `<div class="thumb"><img alt="" src="${v.thumb}">${v.dur?`<span class="dur">${esc(v.dur)}</span>`:""}</div>`;}
const card = {
 home:(v,i)=>`<div class="card${v.mine?" mine":""}">${thumb(v)}<div class="row">${av(v,i)}<div><div class="t">${esc(v.title)}</div><div class="m">${esc(v.channel)}</div><div class="m">${esc(meta(v))}</div></div></div></div>`,
 phone:(v,i)=>`<div class="card${v.mine?" mine":""}">${thumb(v)}<div class="row">${av(v,i)}<div><div class="t">${esc(v.title)}</div><div class="m">${esc([v.channel,v.views,v.age].filter(Boolean).join(" \\u2022 "))}</div></div></div></div>`,
 search:(v,i)=>`<div class="card${v.mine?" mine":""}">${thumb(v)}<div><div class="t">${esc(v.title)}</div><div class="m">${esc(meta(v))}</div><div class="ch">${av(v,i)}${esc(v.channel)}</div></div></div>`,
 next:(v,i)=>`<div class="card${v.mine?" mine":""}">${thumb(v)}<div><div class="t">${esc(v.title)}</div><div class="m">${esc(v.channel)}</div><div class="m">${esc(meta(v))}</div></div></div>`,
};
const LIMIT = {home:9, phone:4, search:4, next:7};
function render(){
 document.querySelectorAll("[data-layout]").forEach(el=>{
  const k=el.dataset.layout, n=LIMIT[k]; const list=OTHERS.slice(0,n-1); const p=Math.min(pos,list.length);
  list.splice(k==="home"?p:Math.min(p,n-1),0,MINE);
  el.innerHTML=list.map((v,i)=>card[k](v,i)).join("");
 });
 document.getElementById("tiny").innerHTML=[[246,"Watch page end screen"],[168,"Up next"],[120,"Mobile notification"],[86,"Desktop notification"]]
  .map(([w,c])=>`<figure><div class="thumb" style="width:${w}px"><img alt="" src="${MINE.thumb}"></div><figcaption>${w}px: ${c}</figcaption></figure>`).join("");
}
function toggle(id,cls){const b=document.getElementById(id);b.onclick=()=>{document.body.classList.toggle(cls);b.classList.toggle("on");};}
toggle("dark","dark");toggle("squint","squint");toggle("gray","gray");
document.getElementById("shuffle").onclick=()=>{pos=Math.floor(Math.random()*6);render();};
document.getElementById("find").onclick=()=>{document.querySelectorAll(".mine").forEach(e=>{e.classList.add("flash");setTimeout(()=>e.classList.remove("flash"),1500);});};
if(__START_DARK__){document.getElementById("dark").click();}
render();
</script></body></html>
"""


def build_html(mine: dict, others: list, checks: list, note: str, pos: int = 1, dark: bool = False) -> str:
    def js(obj) -> str:
        # Safe to drop into a <script> block: no "</" sequences survive.
        return json.dumps(obj).replace("</", "<\\/")

    rows = "".join(
        f'<div><span class="lv {lv}">{lv}</span><span>{html.escape(msg)}</span></div>' for lv, msg in checks
    )
    return (PAGE
            .replace("__TITLE__", html.escape(mine["title"]))
            .replace("__CHECKS__", rows)
            .replace("__NOTE__", html.escape(note))
            .replace("__VERSION__", VERSION)
            .replace("__MINE__", js(mine))
            .replace("__OTHERS__", js(others))
            .replace("__POS__", str(int(pos)))
            .replace("__START_DARK__", "true" if dark else "false"))


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def main(argv=None, now=None, log=print) -> int:
    p = argparse.ArgumentParser(
        prog="feedcheck",
        description="See your YouTube thumbnail and title the way the feed shows them.")
    p.add_argument("image", nargs="?", help="your thumbnail (JPG, PNG, GIF, WEBP or SVG)")
    p.add_argument("--title", help="your video title")
    p.add_argument("--channel", default="Your Channel", help="your channel name (default: Your Channel)")
    p.add_argument("--vs", nargs="+", metavar="CHANNEL", default=[],
                   help="channels to compare against: @handle, channel URL or UC... ID (uses their public RSS feed)")
    p.add_argument("--duration", default="", help='time badge on your thumbnail, for example "12:34"')
    p.add_argument("--views", type=int, default=None, help="view count to show on your card (default: none)")
    p.add_argument("--count", type=int, default=11, help="how many other videos to load (default 11)")
    p.add_argument("--dark", action="store_true", help="open in dark mode")
    p.add_argument("--demo", action="store_true", help="use a built-in sample thumbnail and title (no files needed)")
    p.add_argument("--out", default="feedcheck.html", help="output file (default: feedcheck.html)")
    p.add_argument("--open", action="store_true", help="open the result in your browser")
    p.add_argument("--version", action="version", version=f"feedcheck {VERSION}")
    a = p.parse_args(argv)

    if a.demo and not a.image:
        data = DEMO_THUMB_SVG.encode("utf-8")
        title = a.title or "I built a working AI app in 1 hour (no coding background)"
        source = "built-in sample thumbnail"
    else:
        if not a.image:
            p.error("give a thumbnail file, or use --demo")
        if not a.title:
            p.error("--title is required (or use --demo)")
        try:
            with open(a.image, "rb") as f:
                data = f.read()
        except OSError as exc:
            log(f"feedcheck: cannot read {a.image}: {exc.strerror}")
            return 2
        title = a.title
        source = os.path.basename(a.image)

    info = image_info(data)
    if info["type"] == "unknown":
        log(f"feedcheck: {source} is not an image I can read. Use a JPG or PNG.")
        return 2

    checks = check_thumbnail(info, len(data)) + check_title(title)

    count = max(3, min(a.count, 20))
    if a.vs:
        log("Loading recent videos:")
        others = real_neighbours(a.vs, count, log=log)
        missing = count - len(others)
        if missing > 0:
            if not others:
                log("  No channel loaded, using sample videos instead.")
            others += sample_neighbours(missing)
        note = ("Other videos are the latest uploads from the channels you named (public RSS feed). "
                "Title cut points and sizes match YouTube's layout closely but not exactly.")
    else:
        others = sample_neighbours(count)
        note = ("Other videos are clearly marked samples. Add --vs @channel to compare against real videos. "
                "Title cut points and sizes match YouTube's layout closely but not exactly.")

    now = now or dt.datetime.now(dt.timezone.utc)
    for v in others:
        v["views"] = fmt_views(v.get("views"))
        v["age"] = fmt_age(v.get("published", ""), now)
        v.pop("published", None)
        v.pop("is_short", None)

    mine = {
        "mine": True,
        "title": title,
        "channel": a.channel,
        "views": fmt_views(a.views) if a.views is not None else "",
        "age": "",
        "dur": a.duration,
        "thumb": data_uri(data, info["type"]),
    }

    page = build_html(mine, others, checks, note, pos=1, dark=a.dark)
    out = os.path.abspath(a.out)
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(page)

    width = max(len(lv) for lv, _ in checks)
    log("")
    for lv, msg in checks:
        log(f"  {lv.ljust(width)}  {msg}")
    log("")
    log(f"Preview: {out}")
    if a.open:
        webbrowser.open("file://" + out)
    return 1 if any(lv == "FAIL" for lv, _ in checks) else 0


if __name__ == "__main__":
    sys.exit(main())
