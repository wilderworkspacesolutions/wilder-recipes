# ai-image-quality-gate

Screen a folder of AI-generated images before you publish or submit them. Two cheap layers catch most of what a
human reviewer would reject:

1. **Pixel metrics (numpy only, no GPU):** sharpness, noise, contrast, clipping, resolution and near-duplicates.
2. **Local vision model review (optional, via Ollama):** a defect list and a 1-10 score against a stock-photo style
   quality bar, then a per-object check that asks about each named object to catch warped AI objects.

Plus `embed_metadata.py`, a small tool that writes the final JPEG with an sRGB ICC profile, XMP title, description
and keywords, and the IPTC `DigitalSourceType` of `trainedAlgorithmicMedia` (the standard "AI-generated" flag).

## Why this approach

- **Asking about each object by name works better than asking "is anything deformed?".** Generic defect questions
  tend to miss things like warped eyeglasses or melted cutlery. The gate first asks the model to list up to 5
  prominent objects, then asks "is this a physically correct, real-world X?" for each. Shapeless things (sky, water,
  fog, bokeh, textures) are skipped, and the check runs on photos only, because abstract art has no real-world
  shape and would be flagged falsely.
- **JSON loop retry.** Small vision models sometimes repeat a list item until the token limit cuts the JSON off.
  The client retries once with `repeat_penalty=1.3` and a slightly higher temperature.
- **Cheap checks first.** The numpy metrics run in milliseconds, and the vision model only sees images that passed
  them.
- **No OpenCV or SciPy.** The Laplacian, Haar wavelet and DCT are a few lines of numpy each.

| Metric | How | Rejects when (default) |
|---|---|---|
| sharpness | variance of a 4-neighbour Laplacian on a 1024 px gray copy | `< 25` (blurry) |
| noise | median absolute diagonal Haar coefficient / 0.6745, as sigma in 0-255 units | `> 6` (noisy) |
| contrast | gray standard deviation | `< 6` (blank) |
| clipped | share of pixels at 0-2 or 253-255 | `> 0.25` |
| megapixels | width x height | below `--min-mp` (off by default) |
| near-duplicate | 64-bit DCT pHash, Hamming distance to images already accepted in this run | `<= 10` bits |

## Requirements (all free)

- Python 3.8+
- `numpy`, `Pillow` 11 or newer (`pip install -r requirements.txt`)
- Optional: [Ollama](https://ollama.com) with a vision model, for example `ollama pull qwen3-vl:8b-instruct`
  (any Ollama vision model that follows JSON instructions should work; pick a size that fits your GPU)

## Setup

```
pip install -r requirements.txt
ollama pull qwen3-vl:8b-instruct     # optional
```

## Usage

```
python quality_gate.py renders/
python quality_gate.py renders/ --min-score 7 --move-rejects renders/rejected --json report.json
python quality_gate.py renders/ --no-vision                  # metrics only
python quality_gate.py renders/ --intent "autumn leaves on a wooden table" --unload
```

Each image prints `OK` or `FAIL (reasons)`. Exit code is 0 if all passed, 1 if any were rejected, 2 if the folder
had no images. If Ollama cannot be reached, images that passed the metrics are rejected with a `vision error`
reason, so nothing slips through unreviewed; use `--no-vision` to skip that layer on purpose.

Embed metadata into a finished image:

```
python embed_metadata.py in.png out.jpg --title "Red apple on a rustic wooden table" --keywords "apple,fruit,food,red"
python embed_metadata.py in.png out.jpg --title "..." --keywords-file keywords.txt --max-mb 45
```

Both scripts can also be imported (`from quality_gate import checks, vision_review` and
`from embed_metadata import save_jpeg`).

## Options (quality_gate.py)

| Option | Default | Meaning |
|---|---|---|
| `--min-score` | 7 | minimum vision quality score |
| `--move-rejects DIR` | off | move failed images into DIR |
| `--json FILE` | off | write a full report (metrics, defects, reasons) |
| `--no-vision` | off | skip Ollama entirely |
| `--no-object-check` | off | skip the per-object questions (faster) |
| `--intent TEXT` | none | tell the reviewer what the image should show |
| `--model` | `qwen3-vl:8b-instruct` | Ollama model, or env `VISION_MODEL` |
| `--ollama-url` | `http://localhost:11434` | or env `OLLAMA_URL` |
| `--unload` | off | free the model's VRAM at the end (`keep_alive: 0`) |
| `--min-mp`, `--min-sharpness`, `--max-noise`, `--min-contrast`, `--max-clipped`, `--dupe-bits` | see table above | metric thresholds |

## Limitations

- The thresholds were tuned on SDXL output at roughly 4 to 6 MP. Tune them for your images; very soft styles
  (watercolour, fog, minimal gradients) can read as "blurry" or "blank".
- The vision model is a filter, not a guarantee. It misses some defects and occasionally invents one. Spot-check.
- Each image costs one vision call plus up to 6 more for the object check; expect several seconds per image on a
  consumer GPU.
- The duplicate check only compares images within one run, in filename order.
- `embed_metadata.py` writes XMP only (no legacy IPTC-IIM block). Most modern tools read XMP. Check your target
  agency's rules for titles, keyword counts and whether you must also tick an "AI-generated" box on upload.

Licence: MIT (see repo root)
