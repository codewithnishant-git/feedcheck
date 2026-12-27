---
name: feedcheck
description: Preview a YouTube thumbnail and title the way viewers see them, next to real recent videos from channels the user names, in the desktop home feed, phone feed, search results, up next and tiny sizes, light and dark, with automatic checks (50 MB limit, JPG or PNG, 16:9, size, title length). Use when the user wants to test, preview, compare or sanity-check a thumbnail or video title before uploading, or asks how a thumbnail will look on YouTube.
---

# feedcheck

Shows a thumbnail and title inside a YouTube-style feed so the user can judge it at real sizes, before uploading. One script does the work; you run it and explain the result in plain words.

## Steps

1. Get the inputs. Ask only for what is missing:
   - the thumbnail file (JPG, PNG, GIF, WEBP or SVG)
   - the video title
   - optional: their channel name, the video length (for the time badge), and 1 to 4 channels they compete with (`@handle`, channel URL or `UC...` ID)
2. Run the script that sits next to this file, in `scripts/feedcheck.py` inside this skill's folder (Claude Code shows that folder as the skill's base directory). Use an absolute path:

   ```bash
   python3 "<skill folder>/scripts/feedcheck.py" "<thumbnail>" \
     --title "<title>" --channel "<channel name>" --duration "<mm:ss>" \
     --vs @channel1 @channel2 --out "<folder of the thumbnail>/feedcheck.html" --open
   ```

   Leave out `--duration`, `--channel` or `--vs` when you do not have them. With no `--vs` the page uses clearly marked sample videos. Add `--dark` if they mostly watch in dark mode.
3. Read the check lines the script prints (`OK`, `WARN`, `FAIL`). Exit code 1 means at least one `FAIL`, which must be fixed before uploading (for example a file over 50 MB or narrower than 640px).
4. Tell the user, in two or three short lines: what failed or needs a look, the fix for each, and where the preview file is. Suggest they look at the phone feed and press Squint: if the main words are unreadable when blurred, the thumbnail needs bigger or fewer words.

## Rules

- Never upload the image anywhere. The script embeds it in a local HTML file.
- The network is used only for `--vs`, to read those channels' public RSS feeds. If a channel fails, the script says so and fills in sample videos; pass the `UC...` channel ID to fix it.
- Title cut points and sizes are close to YouTube's layout, not exact. Say so if the user asks for exact numbers.
- If the user wants to compare two thumbnails, run the script twice with different `--out` files.
