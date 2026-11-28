# wilder-recipes

Small, standalone scripts that solve one problem each: streaming, local AI images, video, browser automation, game backends and Windows chores. They came out of real automation and game projects, then had every project detail taken out, so each folder works on its own with your own files and settings.

Everything here is free to run: no paid services and no paid libraries. Each folder has its own README with setup, options and known limits.

The open-source tools these recipes build on are listed in [awesome-wilder-toolkit](https://github.com/wilderworkspacesolutions/awesome-wilder-toolkit).

## Streaming and video

| Recipe | What it does | Runs on |
| --- | --- | --- |
| [youtube-247-radio](youtube-247-radio/) | A folder of music becomes one 24/7 YouTube Live stream with crossfades and a now-playing overlay. One ffmpeg process stays up between tracks, with a stall watchdog and backup ingest. | Python, ffmpeg |
| [youtube-resumable-upload](youtube-resumable-upload/) | Unattended YouTube uploads: resumable chunks, retries with backoff, clear quota and re-auth errors, tag budget trim, optional channel check. | Python |
| [trailer-kit](trailer-kit/) | Cut a 16:9 trailer and a 9:16 short from one config file: shots, title cards, flash cuts on the beat, end card. Includes `DIRECTOR.md`, a brief an AI agent can follow to plan the cut. | Python, ffmpeg |

## Local AI and images

| Recipe | What it does | Runs on |
| --- | --- | --- |
| [ai-image-quality-gate](ai-image-quality-gate/) | Screens AI images before you publish: a local vision model lists defects and warped objects, plus pixel checks for blur, noise, clipping and near duplicates. Also embeds XMP keywords, sRGB and the AI-generated flag. | Python, Ollama |
| [comfyui-headless-client](comfyui-headless-client/) | Drives ComfyUI from a script: starts it if needed, runs an API workflow, collects the image, frees VRAM, shuts it down. Includes a two-pass SDXL hires workflow. | Python, ComfyUI |
| [lipsync-score](lipsync-score/) | One number for how well a talking-head video's mouth follows the speech, plus the best audio offset. | Python, MediaPipe |

## Games and apps

| Recipe | What it does | Runs on |
| --- | --- | --- |
| [cloudflare-leaderboard](cloudflare-leaderboard/) | Top-10 score boards for browser games on a free Cloudflare Worker and D1, with basic abuse guards. | Cloudflare Workers |
| [steam-p2p-lobby](steam-p2p-lobby/) | Friends-only Steam lobbies with reliable and unreliable P2P packets on steamworks.js, testable with a fake Steam client. | Node, Electron |
| [typing-counter](typing-counter/) | Counts letters and words typed system wide without ever storing which keys were pressed. | Node, Electron |
| [cdp-lite](cdp-lite/) | Launch Chrome or an Electron app, run code in it, take screenshots and collect errors, with zero npm dependencies. | Node 22+ |
| [secrets-precommit](secrets-precommit/) | A git pre-commit check that blocks Steam login files, `.env` files, keys, tokens and binaries. | Node |

## Windows

| Recipe | What it does | Runs on |
| --- | --- | --- |
| [windows-run-forever-task](windows-run-forever-task/) | Keep one long-running script alive: start at sign-in, restart on crash, no time limit, never two copies. | PowerShell |

## Licence

MIT, see [LICENSE](LICENSE). The tools these scripts call (ffmpeg, Ollama, ComfyUI, steamworks.js and the rest) keep their own licences.

Issues for bugs are welcome. These are recipes rather than maintained packages, so read the code before you run it on anything important.
