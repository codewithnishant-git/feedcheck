"""Tests for feedcheck. Standard library only, no network.

Run from the repo root:  python3 -m unittest discover -s tests -v
"""

import datetime as dt
import importlib.util
import io
import json
import os
import re
import struct
import tempfile
import unittest
import urllib.request
import zlib
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "feedcheck" / "scripts" / "feedcheck.py"
spec = importlib.util.spec_from_file_location("feedcheck", SCRIPT)
fc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fc)

NOW = dt.datetime(2026, 12, 17, 12, 0, tzinfo=dt.timezone.utc)


def make_png(w, h, pad=0):
    """A valid PNG of w x h pixels, optionally padded to a bigger file size."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + b"\x00\x00\x00" * w for _ in range(h))
    out = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) \
        + chunk(b"IDAT", zlib.compress(raw))
    if pad:
        out += chunk(b"tEXt", b"pad\x00" + b"x" * pad)
    return out + chunk(b"IEND", b"")


def make_jpeg_header(w, h):
    # SOI, APP0 (short), SOF0 with height/width, EOI. Enough for the size reader.
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof0 = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, h, w, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + app0 + sof0 + b"\xff\xd9"


RSS = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/" xmlns="http://www.w3.org/2005/Atom">
 <title>Test Channel</title>
 <author><name>Test Channel</name></author>
 <entry>
  <yt:videoId>AAAAAAAAAAA</yt:videoId>
  <title>Long video one</title>
  <link rel="alternate" href="https://www.youtube.com/watch?v=AAAAAAAAAAA"/>
  <author><name>Test Channel</name></author>
  <published>2026-12-15T12:00:00+00:00</published>
  <media:group><media:community><media:statistics views="1234567"/></media:community></media:group>
 </entry>
 <entry>
  <yt:videoId>BBBBBBBBBBB</yt:videoId>
  <title>A short</title>
  <link rel="alternate" href="https://www.youtube.com/shorts/BBBBBBBBBBB"/>
  <published>2026-12-16T12:00:00+00:00</published>
 </entry>
 <entry>
  <yt:videoId>bad id</yt:videoId>
  <title>Broken entry</title>
 </entry>
 <entry>
  <yt:videoId>CCCCCCCCCCC</yt:videoId>
  <title>Title with &lt;script&gt;alert(1)&lt;/script&gt;</title>
  <link rel="alternate" href="https://www.youtube.com/watch?v=CCCCCCCCCCC"/>
  <published>2026-11-17T12:00:00+00:00</published>
  <media:group><media:community><media:statistics views="950"/></media:community></media:group>
 </entry>
</feed>"""


class NoNetwork(unittest.TestCase):
    """Every test fails loudly if anything tries to use the network."""

    def setUp(self):
        patcher = mock.patch.object(urllib.request, "urlopen", side_effect=AssertionError("network used"))
        patcher.start()
        self.addCleanup(patcher.stop)


class TestImageInfo(NoNetwork):
    def test_png(self):
        self.assertEqual(fc.image_info(make_png(32, 18)), {"type": "png", "width": 32, "height": 18})

    def test_jpeg(self):
        self.assertEqual(fc.image_info(make_jpeg_header(1280, 720)), {"type": "jpeg", "width": 1280, "height": 720})

    def test_gif(self):
        data = b"GIF89a" + struct.pack("<HH", 640, 360) + b"\x00" * 10
        self.assertEqual(fc.image_info(data), {"type": "gif", "width": 640, "height": 360})

    def test_webp_vp8x(self):
        data = b"RIFF" + b"\x00" * 4 + b"WEBP" + b"VP8X" + b"\x00" * 8 \
            + (1279).to_bytes(3, "little") + (719).to_bytes(3, "little")
        self.assertEqual(fc.image_info(data), {"type": "webp", "width": 1280, "height": 720})

    def test_svg_viewbox(self):
        svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080"></svg>'
        self.assertEqual(fc.image_info(svg), {"type": "svg", "width": 1920, "height": 1080})

    def test_svg_width_height(self):
        self.assertEqual(fc.image_info(fc.DEMO_THUMB_SVG.encode()), {"type": "svg", "width": 1280, "height": 720})

    def test_unknown(self):
        self.assertEqual(fc.image_info(b"hello world")["type"], "unknown")


class TestChecks(NoNetwork):
    def levels(self, checks):
        return [lv for lv, _ in checks]

    def test_good_png(self):
        checks = fc.check_thumbnail({"type": "png", "width": 1280, "height": 720}, 300_000)
        self.assertEqual(self.levels(checks), ["OK", "OK", "OK"])

    def test_limit_matches_youtube_help(self):
        # YouTube Help answer 72431, checked 17 Dec 2026: 50 MB, recommended 3840x2160.
        self.assertEqual(fc.MAX_BYTES, 50 * 1024 * 1024)
        self.assertEqual(fc.RECOMMENDED, (3840, 2160))

    def test_over_50mb_fails(self):
        checks = fc.check_thumbnail({"type": "jpeg", "width": 1280, "height": 720}, 50 * 1024 * 1024 + 1)
        self.assertIn("FAIL", self.levels(checks))
        self.assertTrue(any("50 MB" in m for _, m in checks))

    def test_10mb_is_fine(self):
        checks = fc.check_thumbnail({"type": "jpeg", "width": 3840, "height": 2160}, 10 * 1024 * 1024)
        self.assertEqual(self.levels(checks), ["OK", "OK", "OK"])

    def test_gif_warns(self):
        checks = fc.check_thumbnail({"type": "gif", "width": 1280, "height": 720}, 1000)
        self.assertEqual(checks[0][0], "WARN")

    def test_not_16_9_warns(self):
        checks = fc.check_thumbnail({"type": "png", "width": 1080, "height": 1080}, 1000)
        self.assertTrue(any(lv == "WARN" and "16:9" in m for lv, m in checks))

    def test_too_small_fails(self):
        checks = fc.check_thumbnail({"type": "png", "width": 320, "height": 180}, 1000)
        self.assertTrue(any(lv == "FAIL" and "640" in m for lv, m in checks))

    def test_smaller_than_recommended_warns(self):
        checks = fc.check_thumbnail({"type": "png", "width": 960, "height": 540}, 1000)
        self.assertTrue(any(lv == "WARN" and "1280x720" in m for lv, m in checks))

    def test_title_ok(self):
        self.assertEqual(self.levels(fc.check_title("A short clear title")), ["OK"])

    def test_title_empty(self):
        self.assertEqual(self.levels(fc.check_title("   ")), ["FAIL"])

    def test_title_too_long(self):
        self.assertIn("FAIL", self.levels(fc.check_title("x" * 101)))

    def test_title_cut_warning_names_cut_point(self):
        title = "This title is long enough that the home feed will cut it before the end of it"
        checks = fc.check_title(title)
        self.assertEqual(checks[0][0], "WARN")
        self.assertIn("This title is long enough that the home feed will cut it", checks[0][1])

    def test_all_caps_warns(self):
        self.assertTrue(any("capital" in m for _, m in fc.check_title("THIS IS ALL SHOUTING TEXT")))


class TestChannels(NoNetwork):
    def test_parse_channel_arg(self):
        cid = "UC" + "a" * 22
        self.assertEqual(fc.parse_channel_arg(cid), ("id", cid))
        self.assertEqual(fc.parse_channel_arg(f"https://www.youtube.com/channel/{cid}"), ("id", cid))
        self.assertEqual(fc.parse_channel_arg("https://www.youtube.com/@some.channel/videos"), ("handle", "@some.channel"))
        self.assertEqual(fc.parse_channel_arg("@abc"), ("handle", "@abc"))
        self.assertEqual(fc.parse_channel_arg("abc"), ("handle", "@abc"))
        with self.assertRaises(ValueError):
            fc.parse_channel_arg("not a channel!")

    def test_channel_id_from_html(self):
        cid = "UC" + "b" * 22
        page = f'<html><link rel="canonical" href="https://www.youtube.com/channel/{cid}"></html>'
        self.assertEqual(fc.channel_id_from_html(page), cid)
        self.assertEqual(fc.channel_id_from_html('..."externalId":"%s"...' % cid), cid)
        self.assertIsNone(fc.channel_id_from_html("<html></html>"))

    def test_parse_rss(self):
        vids = fc.parse_rss(RSS)
        self.assertEqual([v["id"] for v in vids], ["AAAAAAAAAAA", "BBBBBBBBBBB", "CCCCCCCCCCC"])
        self.assertEqual(vids[0]["views"], 1234567)
        self.assertEqual(vids[0]["channel"], "Test Channel")
        self.assertFalse(vids[0]["is_short"])
        self.assertTrue(vids[1]["is_short"])
        self.assertEqual(vids[1]["channel"], "Test Channel")

    def test_interleave(self):
        self.assertEqual(fc.interleave([[1, 2, 3], ["a"], ["x", "y"]], 5), [1, "a", "x", 2, "y"])
        self.assertEqual(fc.interleave([[], []], 3), [])

    def test_real_neighbours_skips_shorts_and_survives_errors(self):
        good = "UC" + "c" * 22

        def fake_fetch(url, timeout=15.0):
            if good in url:
                return RSS
            raise OSError("offline")

        lines = []
        with mock.patch.object(fc, "fetch", side_effect=fake_fetch):
            vids = fc.real_neighbours([good, "UC" + "d" * 22], 10, log=lines.append)
        self.assertEqual([v["id"] for v in vids], ["AAAAAAAAAAA", "CCCCCCCCCCC"])
        self.assertTrue(vids[0]["thumb"].startswith("https://i.ytimg.com/vi/AAAAAAAAAAA/"))
        self.assertTrue(any("offline" in l for l in lines))


class TestFormatting(NoNetwork):
    def test_views(self):
        self.assertEqual(fc.fmt_views(950), "950 views")
        self.assertEqual(fc.fmt_views(1234), "1.2K views")
        self.assertEqual(fc.fmt_views(1000), "1K views")
        self.assertEqual(fc.fmt_views(46000), "46K views")
        self.assertEqual(fc.fmt_views(1_234_567), "1.2M views")
        self.assertEqual(fc.fmt_views(2_000_000_000), "2B views")
        self.assertEqual(fc.fmt_views(None), "")

    def test_age(self):
        self.assertEqual(fc.fmt_age("2026-12-15T12:00:00+00:00", NOW), "2 days ago")
        self.assertEqual(fc.fmt_age("2026-12-17T11:00:00+00:00", NOW), "1 hour ago")
        self.assertEqual(fc.fmt_age("2025-12-01T00:00:00+00:00", NOW), "1 year ago")
        self.assertEqual(fc.fmt_age("", NOW), "")
        self.assertEqual(fc.fmt_age("garbage", NOW), "")


class TestCli(NoNetwork):
    def run_cli(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = fc.main(list(args), now=NOW)
        return code, buf.getvalue()

    def test_demo_needs_no_files(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "demo.html")
            code, text = self.run_cli("--demo", "--out", out)
            self.assertEqual(code, 0)
            page = Path(out).read_text(encoding="utf-8")
            self.assertIn("data:image/svg+xml;base64,", page)
            self.assertIn("Preview:", text)

    def test_png_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            img = os.path.join(d, "thumb.png")
            Path(img).write_bytes(make_png(1280, 720))
            out = os.path.join(d, "sub", "out.html")
            code, text = self.run_cli(img, "--title", "My <b>title</b>", "--duration", "12:34", "--out", out)
            self.assertEqual(code, 0, text)
            page = Path(out).read_text(encoding="utf-8")
            self.assertIn("data:image/png;base64,", page)
            self.assertNotIn("<b>title</b>", page)  # never injected raw
            mine = json.loads(re.search(r"const MINE = (.*?);\n", page).group(1))
            self.assertEqual(mine["title"], "My <b>title</b>")
            self.assertEqual(mine["dur"], "12:34")
            others = json.loads(re.search(r"const OTHERS = (.*?);\n", page).group(1))
            self.assertEqual(len(others), 11)
            self.assertTrue(all(o.get("sample") for o in others))

    def test_oversized_file_exits_1(self):
        with tempfile.TemporaryDirectory() as d:
            img = os.path.join(d, "big.png")
            Path(img).write_bytes(make_png(1280, 720, pad=4096))
            with mock.patch.object(fc, "MAX_BYTES", 2048):  # small stand-in limit keeps the test fast
                code, text = self.run_cli(img, "--title", "Fine title", "--out", os.path.join(d, "o.html"))
            self.assertEqual(code, 1)
            self.assertIn("FAIL", text)

    def test_not_an_image_exits_2(self):
        with tempfile.TemporaryDirectory() as d:
            bad = os.path.join(d, "notes.txt")
            Path(bad).write_text("hello")
            code, _ = self.run_cli(bad, "--title", "x", "--out", os.path.join(d, "o.html"))
            self.assertEqual(code, 2)

    def test_missing_file_exits_2(self):
        code, text = self.run_cli("/no/such/file.png", "--title", "x")
        self.assertEqual(code, 2)
        self.assertIn("cannot read", text)

    def test_vs_with_feed_uses_real_videos(self):
        good = "UC" + "e" * 22
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(fc, "fetch", side_effect=lambda url, timeout=15.0: RSS):
            out = os.path.join(d, "o.html")
            code, text = self.run_cli("--demo", "--vs", good, "--count", "3", "--out", out)
            self.assertEqual(code, 0, text)
            page = Path(out).read_text(encoding="utf-8")
            others = json.loads(re.search(r"const OTHERS = (.*?);\n", page).group(1))
            self.assertEqual(others[0]["title"], "Long video one")
            self.assertEqual(others[0]["views"], "1.2M views")
            self.assertEqual(others[0]["age"], "2 days ago")
            # A title with markup arrives as data, and the page cannot be broken out of.
            self.assertEqual(others[1]["title"], "Title with <script>alert(1)</script>")
            self.assertNotIn("<script>alert(1)</script>", page)
            self.assertEqual(len(others), 3)  # two real + one sample to fill the gap

    def test_vs_all_failing_falls_back_to_samples(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(fc, "fetch", side_effect=OSError("offline")):
            out = os.path.join(d, "o.html")
            code, text = self.run_cli("--demo", "--vs", "@nobody", "--out", out)
            self.assertEqual(code, 0)
            self.assertIn("using sample videos", text)


if __name__ == "__main__":
    unittest.main()
