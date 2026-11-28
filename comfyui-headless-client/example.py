"""Render one image with the SDXL two-pass hires workflow.

    python example.py "a red apple on a rustic wooden table, soft window light" out.png \
        --comfy-dir /path/to/ComfyUI --checkpoint sd_xl_base_1.0.safetensors --upscaler RealESRGAN_x4plus.pth

Starts ComfyUI if it is not already running, renders, saves the PNG, frees VRAM and stops ComfyUI again
(only if this script started it).
"""
import argparse
import json
import pathlib
import random

from comfy_client import ComfyUI

HERE = pathlib.Path(__file__).resolve().parent


def build(prompt, negative, checkpoint, upscaler, width, height, scale, seed, steps, hires_steps, denoise):
    w = json.loads((HERE / "workflows" / "sdxl_hires_2pass.json").read_text(encoding="utf-8"))
    w["1"]["inputs"]["ckpt_name"] = checkpoint
    w["2"]["inputs"]["text"] = prompt
    w["3"]["inputs"]["text"] = negative
    w["4"]["inputs"].update(width=width, height=height)
    w["5"]["inputs"].update(seed=seed, steps=steps)
    # 4x model upscale, then resize down to `scale` x, then a light SDXL pass at full size to add real detail
    w["7"]["inputs"]["model_name"] = upscaler
    w["9"]["inputs"].update(width=int(width * scale) // 8 * 8, height=int(height * scale) // 8 * 8)
    w["11"]["inputs"].update(seed=seed + 1, steps=hires_steps, denoise=denoise)
    return w


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("prompt")
    ap.add_argument("out")
    ap.add_argument("--negative", default="text, watermark, logo, blurry, lowres, deformed, distorted, jpeg artifacts")
    ap.add_argument("--comfy-dir", help="ComfyUI folder (or env COMFYUI_DIR); only needed if it is not running")
    ap.add_argument("--url", help="default http://127.0.0.1:8188 (or env COMFYUI_URL)")
    ap.add_argument("--checkpoint", default="sd_xl_base_1.0.safetensors")
    ap.add_argument("--upscaler", default="RealESRGAN_x4plus.pth")
    ap.add_argument("--width", type=int, default=1216)
    ap.add_argument("--height", type=int, default=832)
    ap.add_argument("--scale", type=float, default=2.0)
    ap.add_argument("--seed", type=int)
    ap.add_argument("--steps", type=int, default=30)
    ap.add_argument("--hires-steps", type=int, default=20)
    ap.add_argument("--denoise", type=float, default=0.30)
    ap.add_argument("--log", help="write ComfyUI output to this file if started here")
    a = ap.parse_args()
    seed = a.seed if a.seed is not None else random.randrange(2 ** 31)
    wf = build(a.prompt, a.negative, a.checkpoint, a.upscaler, a.width, a.height, a.scale, seed, a.steps,
               a.hires_steps, a.denoise)
    with ComfyUI(comfy_dir=a.comfy_dir, url=a.url, log_path=a.log) as comfy:
        data = comfy.render(wf)
    pathlib.Path(a.out).write_bytes(data)
    print("wrote %s (seed %d)" % (a.out, seed))


if __name__ == "__main__":
    main()
