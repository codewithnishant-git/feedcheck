# feedcheck

**See your YouTube thumbnail the way the feed shows it, before you upload.**

Your thumbnail looks great at full size on your screen. Your viewers see it at phone size, between other videos fighting for the same click. feedcheck puts your thumbnail and title next to the real latest videos of channels you pick, in five YouTube placements, light and dark, and checks the things that silently break an upload.

![feedcheck preview: your thumbnail in a YouTube-style home feed with automatic checks on top](docs/preview.png)

- **Real neighbours.** `--vs @channel` pulls that channel's latest videos from YouTube's public RSS feed. No API key, no login.
- **Five placements.** Desktop home, phone feed, search results, up next sidebar, and tiny notification sizes.
- **One-click tests.** Dark mode, Squint (blur), Grayscale, Shuffle position, Find mine.
- **Automatic checks.** 50 MB limit, JPG or PNG, 16:9, 640px minimum, sharp enough size, title over 100 characters, where the title likely gets cut, all-caps titles.
- **Private.** Your image is embedded in one local HTML file. Nothing is uploaded.
- **Nothing to install.** One Python file, standard library only. Works as a Claude Code skill or on its own.

## Try it in 1 minute (no Claude needed)

You need Python 3.9 or newer (`python3 --version`) and git.

```bash
git clone https://github.com/codewithnishant-git/feedcheck.git
cd feedcheck
python3 skills/feedcheck/scripts/feedcheck.py --demo --open
```

Your browser opens a feed with a sample thumbnail in it. (The one WARN line about SVG is expected: the built-in sample is an SVG.) Now use your own:

```bash
python3 skills/feedcheck/scripts/feedcheck.py my-thumbnail.png \
  --title "My video title" --duration 12:34 --vs @mkbhd @fireship --open
```

Every run prints its checks and writes `feedcheck.html` (change it with `--out`).

```
Loading recent videos:
  + @mkbhd: 11 recent videos from Marques Brownlee
  + @fireship: 15 recent videos from Fireship

  OK    Format PNG is one YouTube accepts.
  OK    File size 0.22 MB is under the 50 MB limit.
  OK    Size 1280x720 is 16:9 and sharp enough. YouTube recommends up to 3840x2160 for the
        crispest result.
  WARN  Title is 75 characters. In the feed it likely gets cut after about "I tested
        every AI coding tool for 30 days and only one was". Put the important words
        first (the cut point is approximate, the preview shows it).

Preview: /path/to/feedcheck.html
```

## Use it inside Claude Code

Install it as a plugin (two commands inside Claude Code):

```
/plugin marketplace add codewithnishant-git/feedcheck
/plugin install feedcheck@feedcheck
```

Or copy the skill folder by hand:

```bash
mkdir -p ~/.claude/skills
cp -r skills/feedcheck ~/.claude/skills/
```

Then just ask, in your own words:

> Check how thumbnail.png looks on YouTube next to MKBHD and Fireship. Title: "I tested every AI phone".

Claude runs the script, opens the preview, and tells you what to fix in plain words.

## Options

| Option | What it does |
|---|---|
| `IMAGE` | Your thumbnail: JPG, PNG, GIF, WEBP or SVG |
| `--title "..."` | Your video title (required unless `--demo`) |
| `--channel "..."` | Your channel name on the card (default "Your Channel") |
| `--vs A B ...` | Channels to compare against: `@handle`, channel URL or `UC...` channel ID |
| `--duration 12:34` | Adds the time badge, so you see what it covers |
| `--views 12000` | View count to show on your card |
| `--count 11` | How many other videos to load (3 to 20) |
| `--dark` | Start in dark mode |
| `--demo` | Use the built-in sample thumbnail and title |
| `--out file.html` | Where to write the preview (default `feedcheck.html`) |
| `--open` | Open the preview in your browser |

Exit codes: `0` all good, `1` at least one FAIL (fix before uploading), `2` could not read the input.

## Good to know

- Without `--vs`, the other videos are coloured sample cards, clearly labelled as samples.
- If a channel cannot be loaded (some regions show a consent page), feedcheck says so and fills in samples. Pass the channel ID (`UC...`) to skip the lookup: on the channel page, open About, then Share channel, then Copy channel ID.
- Shorts are skipped, because they sit in a different shelf.
- The limits come from YouTube Help ([Add video thumbnails](https://support.google.com/youtube/answer/72431), checked 17 Dec 2026: JPG or PNG, 16:9, at least 640px wide, 3840x2160 recommended, 50 MB). YouTube changes these, so check the page if a FAIL looks wrong.
- Sizes, fonts and title cut points follow YouTube's layout closely, but YouTube changes it often and tests variants, so treat cut points as a guide, not a promise.
- The only network calls are to `youtube.com` (channel page and RSS feed) and `i.ytimg.com` (other videos' thumbnails, loaded by your browser), and only when you use `--vs`.

## Example

[`examples/`](examples/) has a sample 1280x720 thumbnail and the preview page feedcheck made from it:

```bash
python3 skills/feedcheck/scripts/feedcheck.py examples/sample-thumbnail.png \
  --title "I built a working AI app in 1 hour (no coding background)" \
  --channel "Example Channel" --duration 14:32 --open
```

## Run the tests

```bash
python3 -m unittest discover -s tests -v
```

The tests use no network and no extra packages.

Want this set up for your business? [codewithnishant.dev](https://codewithnishant.dev)

## License

MIT. See [LICENSE](LICENSE). Not affiliated with YouTube or Google.
