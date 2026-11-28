# trailer-kit

Cut a game or product trailer from a config file: shots, title cards, white flash cuts on the beat, a graded look, an end card and music, rendered as **16:9** and **9:16** from the same footage.

## What it solves

- Editing a 60 s trailer and a 30 s vertical Short by hand, twice, every time a shot changes.
- Exact shot lengths: every shot is cut to its own frame-exact file and joined with the concat demuxer (a single large concat filter can silently drop seconds).
- Vertical versions without re-recording: wide sources are center-cropped to 9:16, or you give a separate vertical file per source.
- Readable titles: letter-spaced text with a soft dark halo, auto-shrunk to fit the frame.

## Why

A trailer is mostly timing. Keeping the timing in a config file means an agent or a person can plan the cut on paper (see [DIRECTOR.md](DIRECTOR.md)), render, look, nudge numbers and render again.

## Requirements (all free)

- Python 3.9 or newer
- ffmpeg on PATH (with libx264 and aac)
- numpy, Pillow 10.1+ (and `tomli` on Python < 3.11 for TOML configs)
- Any TTF/OTF fonts you are licensed to use (for example from Google Fonts). Without fonts, Pillow's built-in font is used.

## Setup

```
python -m venv .venv
.venv/bin/pip install -r requirements.txt      # Windows: .venv\Scripts\pip
```

## Usage

```
python make_trailer.py example.trailer.json
python make_trailer.py my.trailer.toml --only vertical
python make_trailer.py my.trailer.json --keep-base
```

Outputs go to `out_dir` (default `out/` next to the config). Relative paths in the config are resolved from the config file's folder.

## Config

See `example.trailer.json` (placeholder clip names; swap in your own). TOML uses the same keys.

| Key | Meaning |
| --- | --- |
| `fps` | frame rate (default 30) |
| `out_dir` | output folder |
| `fonts` | `lore`, `hit` and any other named font, as TTF paths |
| `colors` | `accent`, `text`, `muted` (or more) as `[r, g, b]` |
| `grade` | ffmpeg filter chain applied to every shot; `""` for none |
| `music` | `path`, `start` (seconds into the track), `loudness` (LUFS, default -14) |
| `sources` | name to path, or `{ "wide": path, "vertical": path }` |
| `end_card` | `logo` (PNG with alpha), `wordmark`, `mark_at`, `dim`, `lines[]` |
| `outputs.<key>` | one render each, see below |

Each output:

| Key | Meaning |
| --- | --- |
| `size` | `[1920, 1080]` or `[1080, 1920]`; taller than wide means vertical |
| `file` | output file name |
| `clips` | `[source, in_point, duration]` or `{ "src", "in", "dur" }`; total length is the sum of durations |
| `titles` | `{ "start", "end", "lines": [...], "style": "lore" or "hit" }` |
| `flashes` | `[time, peak]`: white flash decaying over 0.3 s; peak 0.35 is a tick, 1.0 a full white-out |
| `end` | when the end card starts (shot dims, then mark and lines fade in) |
| `music_start` | overrides `music.start` for this output |
| `letterbox` | e.g. `2.39` for black bars on 16:9 |

**Title styles.** `lore` is smaller, wider spaced, placed in the lower third on 16:9; lines containing a digit use the accent color. `hit` is large and centered; its second line uses the accent color. Tune sizes with `styles: { "hit": { "size": 104, "vsize": 132, "spacing": 0.12 } }`.

**End card lines** take `text`, `font`, `size`, `color`, `y` (fraction of height), `y_vertical`, `spacing`, `at` (seconds after `end`).

Music fades in over 0.4 s and out over the last 1.6 s, then is loudness-normalized. Video fades to black over the last 0.6 s. Shots shorter than their requested duration hold their last frame.

## Limitations

- Renders frame by frame in Python, so a 60 s 1080p render takes a few minutes. Encoding uses `-preset slow -crf 17` (change with `preset` and `crf`).
- No clip audio; music only.
- No transitions other than hard cuts and flashes.
- Vertical crop is always centered; reframe the source if the action is off-center.
- Titles are plain text; no per-title fonts or animation beyond fade in and out.

Licence: MIT (see repo root)
