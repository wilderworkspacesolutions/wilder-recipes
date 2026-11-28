# comfyui-headless-client

Drive a local [ComfyUI](https://github.com/comfyanonymous/ComfyUI) from a script with no browser and no manual
start. A small context manager starts ComfyUI if it is not running, renders API-format workflows, cleans up after
itself and gives the GPU back when you are done.

## What it solves

Batch jobs (nightly renders, pipelines that also run an LLM or vision model) need ComfyUI only for a few minutes,
and ComfyUI keeps models in VRAM while it runs. This client:

- starts ComfyUI headless (`--disable-auto-launch`) only if nothing answers at the URL, and waits for `/system_stats`
- submits a workflow to `/prompt`, polls `/history/<id>`, raises with ComfyUI's error messages if the job fails
- downloads the result via `/view` and deletes ComfyUI's own copy so its `output/` folder does not grow forever
- on exit calls `/free` (unload models, free memory) and stops ComfyUI, but only if this client started it
- stops the whole process tree: `taskkill /T /F` on Windows, a process-group `SIGTERM` (then `SIGKILL`) elsewhere

## Why this approach

The ComfyUI HTTP API is enough for most automation; no websocket client, SDK or custom nodes are needed. The client
is standard library only, so it can live inside any project without touching ComfyUI's own environment.

## Requirements (all free)

- Python 3.8+ (standard library only; Pillow optional for `render_pil()`)
- A working ComfyUI install with the models your workflow uses
- For the example workflow: an SDXL checkpoint and a 4x upscale model (for example RealESRGAN x4plus) in ComfyUI's
  `models/checkpoints` and `models/upscale_models` folders. Its tiled VAE nodes use the `temporal_size` inputs of
  recent ComfyUI versions; on an older ComfyUI, delete those two inputs or update ComfyUI.

## Setup

Point the client at your ComfyUI folder with `comfy_dir=...`, `--comfy-dir`, or the `COMFYUI_DIR` environment
variable. The Python that runs ComfyUI is found in this order: `COMFYUI_PYTHON`, a `venv` or `.venv` inside the
folder, the Windows portable build's `python_embeded`, then the current interpreter.

## Usage

```python
from comfy_client import ComfyUI

with ComfyUI(comfy_dir="/path/to/ComfyUI", log_path="comfyui.log") as comfy:
    png = comfy.render(workflow)          # bytes of the first output image
    img = comfy.render_pil(workflow)      # or a PIL image
```

Example script with the included SDXL two-pass hires workflow (base render, 4x model upscale, resize to 2x,
light 0.30-denoise SDXL pass at full size to add real detail instead of just sharpening):

```
python example.py "a red apple on a rustic wooden table, soft window light" apple.png \
    --comfy-dir /path/to/ComfyUI --checkpoint sd_xl_base_1.0.safetensors --upscaler RealESRGAN_x4plus.pth
```

To use your own workflow, export it from ComfyUI with "Save (API Format)" and load the JSON into a dict.

## Options

`ComfyUI(comfy_dir=None, url=None, python=None, log_path=None, start_timeout=180, extra_args=())`

| Argument | Default | Meaning |
|---|---|---|
| `comfy_dir` | env `COMFYUI_DIR` | ComfyUI folder; needed to start it and to delete output copies |
| `url` | env `COMFYUI_URL` or `http://127.0.0.1:8188` | server address; host and port are passed to `main.py` |
| `python` | auto | interpreter for `main.py` |
| `log_path` | discarded | ComfyUI's stdout and stderr when started here |
| `start_timeout` | 180 | seconds to wait for startup |
| `extra_args` | none | extra ComfyUI flags, e.g. `["--lowvram"]` |

Methods: `render(workflow, timeout=900, delete=True)`, `render_pil(...)`, `submit()`, `wait()`, `fetch()`, `free()`,
`stop()`, `is_up()`.

## Limitations

- `render()` returns only the first output image; use `wait()` and `fetch()` for multi-image workflows.
- Polling `/history` is simple but not instant (1.5 s interval). Use ComfyUI's websocket for live progress.
- If ComfyUI was already running, the client leaves it running (it still calls `/free`).
- Output copies are deleted only when `comfy_dir` is known and the image type is `output`.

Licence: MIT (see repo root)
