"""Quality gate for AI-generated images: local vision-model review plus cheap numpy image metrics.

    python quality_gate.py <folder> [--min-score 7] [--move-rejects rejected/] [--json report.json]

Two layers:
  1. Vision review (optional, needs Ollama running a vision model): the model lists visible defects and gives a
     1-10 quality score against a stock-photo style quality bar. For photos it then lists the main objects and is
     asked about each one by name, which catches warped objects that a generic "anything deformed?" question misses.
  2. Pixel metrics (numpy only): Laplacian variance (sharpness), Haar wavelet noise sigma, contrast, clipped
     highlights/shadows, minimum megapixels, and a DCT perceptual hash to reject near-duplicates within the folder.

Exit code is 0 when every image passed, 1 when at least one was rejected.
"""
import argparse
import base64
import io
import json
import os
import pathlib
import re
import shutil
import sys
import urllib.request

import numpy as np
from PIL import Image

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
VISION_MODEL = os.environ.get("VISION_MODEL", "qwen3-vl:8b-instruct")
EXTS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp"}


# ---------------------------------------------------------------- vision review (local VL model via Ollama)

def ask_vision(im, prompt, max_tokens=1500, model=None, url=None):
    """Send one image + prompt to Ollama /api/generate in JSON mode and return the parsed object."""
    buf = io.BytesIO()
    t = im.convert("RGB")
    t.thumbnail((1024, 1024), Image.LANCZOS)
    t.save(buf, "JPEG", quality=90)
    body = {"model": model or VISION_MODEL, "prompt": prompt, "images": [base64.b64encode(buf.getvalue()).decode()],
            "stream": False, "think": False, "format": "json", "keep_alive": "10m",
            "options": {"temperature": 0.2, "num_ctx": 8192, "num_predict": max_tokens}}
    for attempt in range(2):
        req = urllib.request.Request((url or OLLAMA_URL) + "/api/generate", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=600) as r:
            text = json.loads(r.read())["response"]
        try:
            return json.loads(re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip())
        except json.JSONDecodeError:
            if attempt:
                raise
            # Models sometimes loop on a list ("berries, berries, berries, ...") until the token limit cuts the
            # JSON off. One retry with a repeat penalty and a little more temperature usually fixes it.
            body["options"].update(temperature=0.6, repeat_penalty=1.3)


def unload_ollama(model=None, url=None):
    """Ask Ollama to drop the model from VRAM now (keep_alive 0), e.g. before an image generator loads."""
    try:
        body = json.dumps({"model": model or VISION_MODEL, "keep_alive": 0}).encode()
        urllib.request.urlopen(urllib.request.Request((url or OLLAMA_URL) + "/api/generate", data=body,
                                                      headers={"Content-Type": "application/json"}),
                               timeout=60).read()
    except Exception:
        pass


# Things with no real-world shape to get wrong; skipped by the per-object check.
SHAPELESS = re.compile(r"\b(snow|frost|ice|water|fog|mist|smoke|steam|light|lights|bokeh|sky|clouds?|sand|dust|"
                       r"shadows?|reflections?|background|wall|floor|ground|surface|texture|pattern|gradient)\b", re.I)


def object_check(im, **kw):
    """Strict per-object check. Asking about each named object against its real-world form catches warped objects
    that a generic defect question misses. Use on photos only: abstract art has no real-world shape and would be
    flagged falsely. Returns a list of problems."""
    r = ask_vision(im, "List the main distinct real-world physical objects with a definite shape in this image (at "
                       "most 5, the most prominent first; group repeated small items such as berries or leaves into "
                       "one entry; skip background surfaces such as walls, floors and sky, and skip shapeless "
                       "substances such as snow, water, fog, light, smoke, sand). Return JSON {\"objects\": [\"\"]}",
                   300, **kw)
    problems = []
    names = [str(o).strip() for o in r.get("objects", []) if str(o).strip() and not SHAPELESS.search(str(o))]
    for name in names[:5]:
        a = ask_vision(im, ("Look closely at the %s in this image. Is it a physically correct, real-world %s with its "
                            "normal parts, proportions and structure, or is it deformed (twisted, tangled, melted, "
                            "fused, missing or extra parts, impossible structure)? Return JSON "
                            "{\"correct\": true, \"description\": \"\"}") % (name, name), 300, **kw)
        if a.get("correct") is False:
            problems.append("%s: %s" % (name, str(a.get("description", ""))[:120]))
    return problems


def vision_review(im, intent=None, min_score=7, objects=True, **kw):
    """Ask the vision model for defects, a 1-10 score and photo/illustration. Returns (ok, reasons, info)."""
    prompt = (
        "You are a strict reviewer applying a stock-photo style quality bar.%s\n"
        "1. List every visible defect a reviewer would reject it for: warped, melted, fused or misshapen objects; "
        "objects that make no physical sense; garbled letters, text, numbers or signs; logos or brand marks; people, "
        "faces or body parts; watermarks or signatures; heavy noise, blur or smearing; repeated or cloned items; "
        "cut-off main subject. Do not invent problems; an empty list is fine.\n"
        "2. quality: 1-10, how likely a picky reviewer accepts it and a designer would license it (7 = acceptable).\n"
        "3. kind: \"photo\" if it looks like a real camera photograph, else \"illustration\".\n"
        'Return JSON: {"defects": [], "quality": 0, "kind": ""}'
    ) % ((" The image was meant to show: %s" % intent) if intent else "")
    r = ask_vision(im, prompt, **kw)
    defects = [str(x) for x in r.get("defects", []) if str(x).strip()]
    try:
        q = int(r.get("quality", 0))
    except (TypeError, ValueError):
        q = 0
    kind = r.get("kind") if r.get("kind") in ("photo", "illustration") else None
    info = {"defects": defects, "quality": q, "kind": kind, "model": kw.get("model") or VISION_MODEL}
    why = []
    if defects:
        why.append("vision: " + "; ".join(defects)[:200])
    if q < min_score:
        why.append("vision quality %d" % q)
    if objects and not why and kind == "photo":
        problems = object_check(im, **kw)
        info["object_problems"] = problems
        if problems:
            why.append("deformed: " + "; ".join(problems)[:200])
    return not why, why, info


# ---------------------------------------------------------------- pixel metrics (numpy only)

def _gray(im, long_side=1024):
    g = im.convert("L")
    g.thumbnail((long_side, long_side), Image.LANCZOS)
    return np.asarray(g, dtype=np.float32)


def phash(im):
    """64-bit DCT perceptual hash (32x32 grayscale, top-left 8x8 DCT block minus DC, median threshold)."""
    a = np.asarray(im.convert("L").resize((32, 32), Image.LANCZOS), dtype=np.float64)
    n = 32
    k = np.arange(n)
    dct = np.cos(np.pi * (2 * k[None, :] + 1) * k[:, None] / (2 * n))
    d = (dct @ a @ dct.T)[:8, :8].flatten()[1:]
    bits = d > np.median(d)
    return int("".join("1" if b else "0" for b in bits), 2)


def hamming(a, b):
    return bin(a ^ b).count("1")


def metrics(im):
    """Compute sharpness, noise, contrast, clipping, pHash and megapixels."""
    g = _gray(im)
    lap = (-4 * g[1:-1, 1:-1] + g[:-2, 1:-1] + g[2:, 1:-1] + g[1:-1, :-2] + g[1:-1, 2:])
    sharp = float(lap.var())
    # Noise: median absolute diagonal Haar coefficient (robust to edges), as a sigma in 0-255 units.
    h, w = (g.shape[0] // 2) * 2, (g.shape[1] // 2) * 2
    q = g[:h, :w]
    hh = (q[0::2, 0::2] - q[0::2, 1::2] - q[1::2, 0::2] + q[1::2, 1::2]) / 2
    noise = float(np.median(np.abs(hh)) / 0.6745)
    std = float(g.std())
    clip = float(((g <= 2) | (g >= 253)).mean())
    return {"sharpness": round(sharp, 1), "noise": round(noise, 2), "contrast": round(std, 1),
            "clipped": round(clip, 3), "phash": "%016x" % phash(im),
            "megapixels": round(im.width * im.height / 1e6, 2)}


def checks(im, known_hashes, min_mp=0.0, min_sharpness=25.0, max_noise=6.0, min_contrast=6.0, max_clipped=0.25,
           dupe_bits=10):
    """Automatic artifact screen. Returns (ok, reasons, metrics)."""
    m = metrics(im)
    ph = int(m["phash"], 16)
    near = min((hamming(ph, k) for k in known_hashes), default=64)
    m["nearest_dupe"] = near
    why = []
    if m["megapixels"] < min_mp:
        why.append("under %g MP" % min_mp)
    if m["sharpness"] < min_sharpness:
        why.append("blurry")
    if m["noise"] > max_noise:
        why.append("noisy")
    if m["contrast"] < min_contrast:
        why.append("blank")
    if m["clipped"] > max_clipped:
        why.append("clipped")
    if near <= dupe_bits:
        why.append("near-duplicate")
    return not why, why, m


# ---------------------------------------------------------------- CLI

def main(argv=None):
    ap = argparse.ArgumentParser(description="Screen a folder of AI-generated images for defects.")
    ap.add_argument("folder")
    ap.add_argument("--min-score", type=int, default=7, help="minimum vision quality score 1-10 (default 7)")
    ap.add_argument("--move-rejects", metavar="DIR", help="move rejected images into this folder")
    ap.add_argument("--json", metavar="FILE", help="write a JSON report here")
    ap.add_argument("--no-vision", action="store_true", help="pixel metrics only, do not call Ollama")
    ap.add_argument("--no-object-check", action="store_true", help="skip the per-object deformation questions")
    ap.add_argument("--intent", help="what the images were meant to show (added to the review prompt)")
    ap.add_argument("--model", default=VISION_MODEL, help="Ollama vision model (default %(default)s, env VISION_MODEL)")
    ap.add_argument("--ollama-url", default=OLLAMA_URL, help="default %(default)s, env OLLAMA_URL")
    ap.add_argument("--unload", action="store_true", help="unload the vision model from VRAM when done")
    ap.add_argument("--min-mp", type=float, default=0.0, help="minimum megapixels (default 0 = off)")
    ap.add_argument("--min-sharpness", type=float, default=25.0, help="Laplacian variance floor (default 25)")
    ap.add_argument("--max-noise", type=float, default=6.0, help="noise sigma ceiling, 0-255 units (default 6)")
    ap.add_argument("--min-contrast", type=float, default=6.0, help="gray std-dev floor (default 6)")
    ap.add_argument("--max-clipped", type=float, default=0.25, help="max share of pixels at 0-2 or 253-255")
    ap.add_argument("--dupe-bits", type=int, default=10, help="pHash Hamming distance counted as duplicate")
    a = ap.parse_args(argv)

    folder = pathlib.Path(a.folder)
    files = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in EXTS)
    if not files:
        print("no images in %s" % folder, file=sys.stderr)
        return 2
    known, results, rejected = [], [], 0
    for p in files:
        with Image.open(p) as src:
            im = src.convert("RGB")
        ok, why, m = checks(im, known, a.min_mp, a.min_sharpness, a.max_noise, a.min_contrast, a.max_clipped,
                            a.dupe_bits)
        row = {"file": p.name, "metrics": m}
        if ok and not a.no_vision:
            # Vision runs only on images that passed the cheap checks, to save GPU time.
            try:
                ok, vwhy, info = vision_review(im, a.intent, a.min_score, not a.no_object_check,
                                               model=a.model, url=a.ollama_url)
                why += vwhy
                row["vision"] = info
            except Exception as e:  # Ollama down or the model returned unparseable JSON twice
                ok = False
                why.append("vision error: %s" % e)
        if ok:
            known.append(int(m["phash"], 16))
        row.update(ok=ok, reasons=why)
        results.append(row)
        print("%-4s %s%s" % ("OK" if ok else "FAIL", p.name, "" if ok else "  (" + "; ".join(why) + ")"))
        if not ok:
            rejected += 1
            if a.move_rejects:
                dest = pathlib.Path(a.move_rejects)
                dest.mkdir(parents=True, exist_ok=True)
                shutil.move(str(p), str(dest / p.name))
    if a.unload and not a.no_vision:
        unload_ollama(a.model, a.ollama_url)
    if a.json:
        pathlib.Path(a.json).write_text(json.dumps({"passed": len(files) - rejected, "rejected": rejected,
                                                    "images": results}, indent=2), encoding="utf-8")
    print("%d passed, %d rejected" % (len(files) - rejected, rejected))
    return 1 if rejected else 0


if __name__ == "__main__":
    sys.exit(main())
