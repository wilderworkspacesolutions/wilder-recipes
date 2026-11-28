# youtube-resumable-upload

One-file CLI that uploads a video to YouTube with the Data API v3, the way you want it to behave when it runs unattended.

## What it solves

- **Resumable, chunked insert** (8 MB chunks) with exponential backoff on 500/502/503/504 and network errors (up to 5 retries).
- **Typed quota error**: `quotaExceeded`, `uploadLimitExceeded` and `dailyLimitExceeded` raise `QuotaExceeded` instead of being retried pointlessly.
- **Token refresh failure tells you how to re-auth** (`python upload.py --auth`) and why it keeps expiring (consent screen left in Testing).
- **Reads back the privacy YouTube actually applied**. Unaudited API projects and some channel settings force uploads to private; the script reports it instead of letting you believe it went public. It also reports `rejected` / `failed` upload status.
- **Tag budget trim**: YouTube rejects tag lists over about 500 characters in total; tags are kept in order until a 480 character budget (each tag counts +2) is used.
- **Optional channel check**: `--expect-channel "My Channel"` stops before uploading if the signed-in channel title does not contain that text. Useful when one Google account manages several brand channels.

## Why

The quickstart sample uploads in one request, retries everything the same way and trusts the requested privacy. Those three habits cause most of the "it said it worked" surprises.

## Requirements (all free)

- Python 3.9 or newer
- A Google Cloud project with **YouTube Data API v3** enabled (free quota: 10,000 units a day; an upload has its own daily bucket, thumbnails cost 50 units, reads 1)
- An OAuth client of type **Desktop app**, downloaded as JSON

## Setup

```
python -m venv .venv
.venv/bin/pip install -r requirements.txt      # Windows: .venv\Scripts\pip
```

1. Google Cloud Console: APIs & Services, enable YouTube Data API v3.
2. OAuth consent screen: add the `youtube.upload` and `youtube.readonly` scopes. Set publishing status to **In production** (in Testing, refresh tokens expire after 7 days).
3. Credentials: create an OAuth client ID, type Desktop app, download the JSON.
4. Point the script at it with `--client-secret path/to/file.json` or `YT_CLIENT_SECRET`. Never commit that file or the token.
5. Sign in once: `python upload.py --auth`. A browser opens; pick the channel and click Allow. Google redirects to a temporary `localhost` port that the script listens on, and the token is saved to `--token` / `YT_TOKEN` (default `token.json`).

## Usage

```
python upload.py video.mp4 --title "Test upload" --description "Hello" --tags "demo,test" --privacy unlisted --thumbnail thumb.jpg
python upload.py video.mp4 --title "Weekly update" --expect-channel "My Channel" --privacy public
python upload.py --auth --expect-channel "My Channel"
```

Output is JSON: `{"id", "url", "privacy", "notes"}`. Exit status is non-zero on quota, auth and missing-file errors.

## Options

| Option | Default | Notes |
| --- | --- | --- |
| `video` | | file to upload |
| `--title` | file name | cut to 100 chars |
| `--description` / `--description-file` | empty | cut to 5000 chars; `<` `>` become `(` `)` |
| `--tags` | | comma separated, trimmed to the budget |
| `--privacy` | `private` | `private`, `unlisted`, `public` |
| `--thumbnail` | | JPEG or PNG under 2 MB; needs a phone-verified channel |
| `--category` | `22` | category ID |
| `--language` | `en` | default and audio language; `""` to omit |
| `--made-for-kids` | off | |
| `--synthetic` | off | declares altered or synthetic content |
| `--no-notify` | off | do not notify subscribers |
| `--expect-channel` | | stop unless the channel title contains this (case and spaces ignored) |
| `--client-secret` | `YT_CLIENT_SECRET` or `client_secret.json` | |
| `--token` | `YT_TOKEN` or `token.json` | |
| `--auth` | | sign in again and exit |

The functions (`trim_tags`, `build_body`, `upload`, `read_back`, `check_channel`) can also be imported.

## Limitations

- One video per run; no playlists, captions or scheduling (`publishAt`).
- A retry resumes the same upload session only within one run. If the process dies, the upload starts over.
- Projects that have not passed Google's API audit get uploads locked to private. The script tells you; it cannot fix it.
- Shorts are just vertical videos under 60 s (3 min for newer uploads); there is no special flag. Custom thumbnails on Shorts are often ignored.
- The channel check matches on title text, not channel ID.

Licence: MIT (see repo root)
