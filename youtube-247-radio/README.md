# youtube-247-radio

Turn a folder of music into one 24/7 YouTube Live stream from your own PC, with crossfades and a now-playing overlay, for free.

## The problem

The obvious way to run a 24/7 music stream is to start ffmpeg once per track, or to concatenate files. Both break the connection at every track change, so YouTube sees the stream drop, viewers get kicked, and the broadcast can end. Overlays that change per track usually mean restarting ffmpeg too.

## Why this approach

- **One ffmpeg, kept alive.** Python decodes each track to raw PCM in memory, does an equal-power crossfade (default 3 s) and writes the audio into a single long-running ffmpeg's stdin at real-time pace. A track change is just more bytes on the same pipe.
- **The audio is the clock.** In the image layout, a faint waveform made from the audio is overlaid on the picture, so ffmpeg draws each frame when its audio arrives and nothing runs ahead of the sound.
- **Overlays from files ffmpeg re-reads.** The background, cover, lower third (with progress bar) and the drawtext text files are rewritten in place. ffmpeg picks up the new files without a restart. Each layer is written slightly early so all of them change at the middle of the crossfade.
- **A watchdog.** If ffmpeg exits or reports no progress for 60 s, the session ends, the script checks whether the network is fine, DNS is failing, or the connection is down, waits for it, backs off, and reconnects with the same key. After repeated quick failures it alternates with YouTube's backup ingest.
- **Resume.** The current track and position are saved every 15 s, so a restart continues mid-track.
- **Optional API repair.** With the YouTube Data API on, it creates or reuses a reusable liveStream and a liveBroadcast (auto start on, auto stop off), binds them, and every 2 hours checks that the broadcast still exists, recreating it if YouTube ended it.

## Requirements (all free)

- Python 3.11+ (for TOML configs; 3.8+ works with a `.json` config)
- ffmpeg and ffprobe on PATH (or set `ffmpeg` / `ffprobe` in the config). A build with `libx264`, `drawtext` (freetype) and `showwaves`. NVENC is used automatically if it works.
- `pip install -r requirements.txt` (numpy, Pillow; psutil and the Google libraries are optional)
- A YouTube channel with live streaming enabled (the first time can take about 24 hours)
- An upload link comfortably above the video cap (default cap 3 Mbps at 1080p)

## Setup

1. Put your music in `./music` (subfolders are fine; each folder counts as an album). Optional: a `cover.jpg` in each folder.
2. Copy `station.example.toml` to `station.toml` and edit it. Add a `background.jpg` or point `background_image` at one.
3. Get a stream key: YouTube Studio, Create, Go live, Stream. Use a reusable key.
4. Set the key in an environment variable, never in a file in this repo:
   - Windows (PowerShell, current session): `$env:YOUTUBE_STREAM_KEY = "xxxx-xxxx-xxxx-xxxx"`
   - Windows (persist for your user): `setx YOUTUBE_STREAM_KEY "xxxx-xxxx-xxxx-xxxx"`
   - Linux/macOS: `export YOUTUBE_STREAM_KEY=xxxx-xxxx-xxxx-xxxx`
5. Test without going live: `python radio247.py -c station.toml --dry-run` writes a 2 minute `.flv` to `radio-work/dryrun/` with tracks capped at 45 s so you see the crossfades and overlay changes.

### Optional: YouTube Data API repair

1. In Google Cloud Console, create a project, enable "YouTube Data API v3", and create an OAuth client of type "Desktop app". Download its JSON somewhere outside this repo.
2. Set two environment variables: `YOUTUBE_CLIENT_SECRETS` (path of that JSON) and `YOUTUBE_TOKEN_FILE` (where the token should be saved, outside this repo).
3. Set `youtube_api.enabled = true` in the config.
4. `python radio247.py -c station.toml auth` (opens a browser once), then `python radio247.py -c station.toml setup`.

If `YOUTUBE_STREAM_KEY` is set, setup uses the liveStream with that key; otherwise it creates a new reusable one and reads the key from the API at startup. The key is never written to disk by the script; only the stream and broadcast IDs are saved in `work_dir/youtube_ids.json`.

## Usage

```
python radio247.py -c station.toml                  # run the station
python radio247.py -c station.toml --dry-run        # local test file, 120 s (--seconds, --track-seconds)
python radio247.py -c station.toml next 20          # preview the next 20 picks
python radio247.py -c station.toml status           # API mode: show stream and broadcast state
```

To pause: create the `pause_file` (default `./PAUSE`). A live stream stops within 30 s and the station idles until you delete the file. To keep it running after crashes and reboots on Windows, see `../windows-run-forever-task/`.

Logs go to `work_dir/radio247.log` (rotated at 5 MB) and stdout. Stream keys are redacted from all log lines.

## Config reference

| Key | Default | Meaning |
|---|---|---|
| `name` | `My Radio` | Name used in logs and the API liveStream title |
| `music_dir` | `./music` | Folder scanned recursively for audio files |
| `playlist` | empty | `.m3u`/`.m3u8` file; replaces `music_dir` when set |
| `extensions` | common audio types | File types picked up from `music_dir` |
| `shuffle` | `true` | No repeats until every track has played; `false` plays in order |
| `avoid_same_album` | `true` | Never the same folder twice in a row (shuffle only) |
| `min_track_seconds` | `20` | Shorter files are skipped |
| `rescan_hours` | `24` | How often the library is rescanned in the background |
| `crossfade_seconds` | `3.0` | Equal-power crossfade length |
| `normalize`, `target_db`, `max_gain_db` | `true`, `-16`, `6` | Simple per-track gain toward an average level, peaks capped at 90% |
| `resolution` | `1080` | `1080` or `720` (16:9) |
| `video_kbps` | `0` | Video bitrate cap; 0 picks the default |
| `audio_kbps` | `160` | AAC bitrate |
| `encoder` | `auto` | `auto`, `nvenc` or `x264` |
| `background_image` | empty | Used for the blurred background and as the cover when a folder has none |
| `background_video` | empty | Seamless loop video; switches to the simpler text-only overlay |
| `per_track_cover` | `true` | Look for `cover.jpg`, `folder.jpg`, `front.jpg` (or `.png`) next to the track |
| `show_cover_art` | `true` | Show the large cover on the right |
| `logo_image` | empty | Optional PNG, top left |
| `font_bold`, `font_regular` | empty | `.ttf` paths; empty tries common system fonts |
| `label_text` | `NOW PLAYING` | Small letter-spaced label on the lower third |
| `line1_template`, `line2_template` | `{title}`, `from   {album}` | Fields: `{title}` `{artist}` `{album}` `{filename}` (from tags, else file and folder names) |
| `footer_text` | empty | Small text at the right edge of the lower third |
| `ingest_url` | YouTube primary RTMPS | Any RTMP/RTMPS ingest works; backup ingest only applies to YouTube |
| `stream_key_env` | `YOUTUBE_STREAM_KEY` | Name of the environment variable holding the key |
| `backup_ingest` | `true` | Alternate with YouTube's backup ingest after repeated quick failures |
| `stall_seconds` | `60` | No ffmpeg progress for this long ends the session and reconnects |
| `pause_file` | empty | While this file exists, the station idles |
| `work_dir` | `./radio-work` | State, log, lock and overlay files |
| `youtube_api.*` | off | `enabled`, `token_env`, `client_secrets_env`, `title`, `description`, `privacy`, `category_id`, `tags`, `made_for_kids`, `contains_synthetic_media`, `check_hours` |

## Limitations

- It streams from your PC, so it is only up while the PC, its power and its internet are up.
- Each whole track is decoded into memory (about 10 MB per minute of audio). Very long files use a lot of RAM.
- `normalize` is a plain gain based on average level, not a loudness standard or a limiter.
- The overlay timing offsets (`LAGS` in the script) were measured on one machine. If the picture changes a little before or after the crossfade on yours, adjust them.
- Running one instance per `work_dir` is enforced with an OS file lock. For two stations, use two configs with different `work_dir` values.
- The API repair needs an OAuth token with the YouTube scope. Each `videos.update` call costs API quota; the script only calls it at setup and when privacy or details still need setting.
- You need the rights to stream the music you use.
- Not verified end to end in this repo's form against a live YouTube broadcast; run a dry run and an unlisted test first.

Licence: MIT (see repo root)
