"""Config-driven trailer cutter: shots, title cards, flash cuts, end card and music, in 16:9 and 9:16.

    python make_trailer.py trailer.json              # every output in the config
    python make_trailer.py trailer.toml --only vertical

Relative paths in the config are resolved from the config file's folder. See README.md for the format.
"""
import argparse
import json
import pathlib
import shutil
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

DEFAULT_GRADE = "eq=contrast=1.10:brightness=0.01:saturation=1.18,colorbalance=bs=0.06:bm=0.03:rh=0.04,vignette=PI/5"
DEFAULT_COLORS = {"accent": [159, 232, 255], "text": [236, 240, 246], "muted": [150, 160, 175]}


# ----- config -----

def load_config(path):
    path = pathlib.Path(path).resolve()
    if path.suffix.lower() == ".toml":
        try:
            import tomllib
        except ImportError:  # Python < 3.11
            import tomli as tomllib
        cfg = tomllib.loads(path.read_text(encoding="utf-8"))
    else:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    cfg["_root"] = path.parent
    return cfg


def rel(cfg, p):
    p = pathlib.Path(p)
    return p if p.is_absolute() else cfg["_root"] / p


def color(cfg, c):
    """A color name from cfg.colors, or an [r, g, b] list."""
    if isinstance(c, str):
        c = {**DEFAULT_COLORS, **cfg.get("colors", {})}[c]
    return tuple(int(v) for v in c[:3])


def font_path(cfg, key):
    fonts = cfg.get("fonts", {})
    p = fonts.get(key) or fonts.get("hit") or fonts.get("lore")
    return str(rel(cfg, p)) if p else None


def load_font(path, size):
    if path:
        return ImageFont.truetype(path, int(size))
    return ImageFont.load_default(size=int(size))  # Pillow >= 10.1


def source(cfg, name, vertical):
    """Returns (path, needs_center_crop). A source is a path, or {"wide": path, "vertical": path}."""
    s = cfg["sources"][name] if name in cfg.get("sources", {}) else name
    if isinstance(s, dict):
        if vertical and s.get("vertical"):
            return rel(cfg, s["vertical"]), False
        return rel(cfg, s["wide"]), vertical
    return rel(cfg, s), vertical


def clip_tuple(c):
    if isinstance(c, dict):
        return c["src"], float(c.get("in", 0.0)), float(c["dur"])
    return c[0], float(c[1]), float(c[2])


def title_tuple(t):
    if isinstance(t, dict):
        return float(t["start"]), float(t["end"]), list(t["lines"]), t.get("style", "hit")
    return float(t[0]), float(t[1]), list(t[2]), t[3] if len(t) > 3 else "hit"


def flash_tuple(f):
    if isinstance(f, dict):
        return float(f["at"]), float(f.get("peak", 0.35))
    return float(f[0]), float(f[1])


# ----- base cut -----

def build_base(cfg, segs, W, H, vertical, fps, out):
    """Each shot to its own exact-length file, then joined with the concat demuxer.
    One big concat filter over many inputs can silently drop seconds; this does not."""
    tmp = out.parent / ("segs-" + out.stem)
    tmp.mkdir(parents=True, exist_ok=True)
    grade = cfg.get("grade", DEFAULT_GRADE)
    listing = []
    for i, c in enumerate(segs):
        name, t0, dur = clip_tuple(c)
        path, crop = source(cfg, name, vertical)
        if not path.exists():
            sys.exit("clip not found: %s" % path)
        if crop:  # wide source in a vertical frame: fill the height, keep the center
            fit = "scale=-2:%d,crop=%d:%d" % (H, W, H)
        else:
            fit = "scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d" % (W, H, W, H)
        chain = [fit, "fps=%d" % fps, "setpts=PTS-STARTPTS", "tpad=stop_mode=clone:stop_duration=3",
                 "trim=end_frame=%d" % int(round(dur * fps)), "setpts=PTS-STARTPTS"]
        if grade:
            chain.append(grade)
        chain.append("format=yuv420p")
        seg = tmp / ("%02d.mp4" % i)
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", "%.3f" % t0, "-t", "%.3f" % (dur + 0.3),
                        "-i", str(path), "-vf", ",".join(chain), "-an", "-c:v", "libx264", "-crf", "12",
                        "-preset", "veryfast", "-r", str(fps), str(seg)], check=True)
        listing.append("file '%s'" % seg.name)  # relative to list.txt, so odd characters in parent folders are safe
    lst = tmp / "list.txt"
    lst.write_text("\n".join(listing) + "\n", encoding="utf-8")
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-c", "copy", str(out)], check=True)
    shutil.rmtree(tmp, ignore_errors=True)


# ----- overlay layers (RGBA float arrays) -----

def spaced(draw, cx, y, text, fnt, fill, sp):
    """Centered text with letter spacing."""
    ws = [draw.textlength(c, font=fnt) for c in text]
    total = sum(ws) + sp * (len(text) - 1)
    x = cx - total / 2
    for c, w in zip(text, ws):
        draw.text((x, y), c, font=fnt, fill=fill)
        x += w + sp
    return total


def to_layer(img):
    return np.asarray(img).astype(np.float32) / 255.0


def title_layer(cfg, W, H, lines, style, vertical):
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    st = {"lore": {"size": 58, "vsize": 74, "spacing": 0.28},
          "hit": {"size": 104, "vsize": 132, "spacing": 0.12}}[style]
    st.update(cfg.get("styles", {}).get(style, {}))
    size = st["vsize"] if vertical else st["size"]
    fp = font_path(cfg, style)
    f = load_font(fp, size)
    sp = size * st["spacing"]

    def widest(fnt, s_):
        return max(sum(d.textlength(c, font=fnt) for c in ln) + s_ * (len(ln) - 1) for ln in lines)
    while widest(f, sp) > W * 0.90 and size > 20:  # shrink until every line fits the frame
        size = int(size * 0.94)
        f = load_font(fp, size)
        sp *= 0.94
    lh = size * 1.18
    if style == "lore" and not vertical:
        y0 = H * 0.80 - lh * len(lines)  # lower third, above the letterbox bar
    else:
        y0 = (H - lh * len(lines)) / 2 + (H * 0.18 if vertical else 0)
    accent, text = color(cfg, "accent"), color(cfg, "text")
    for i, ln in enumerate(lines):
        # lore: lines with a number pop in the accent color; hit: the second line does
        hot = (style == "lore" and any(ch.isdigit() for ch in ln)) or (style == "hit" and i == 1)
        halo = Image.new("RGBA", (W, H), (0, 0, 0, 0))  # soft dark halo for legibility
        spaced(ImageDraw.Draw(halo), W / 2, y0 + i * lh, ln, f, (0, 0, 0, 170), sp)
        img.alpha_composite(halo.filter(ImageFilter.GaussianBlur(10)))
        spaced(d, W / 2, y0 + i * lh, ln, f, (accent if hot else text) + (255,), sp)
    return to_layer(img)


def wordmark_layer(cfg, W, H, ec, vertical):
    """End card mark: an optional logo image to the left of a letter-spaced word."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    word = ec.get("wordmark", "")
    s = 1.35 if vertical else 1.0
    size = ec.get("wordmark_size", 120) * s
    fp = font_path(cfg, ec.get("wordmark_font", "lore"))
    f = load_font(fp, size)
    sp = 30 * s * size / (120 * s)
    logo = Image.open(rel(cfg, ec["logo"])).convert("RGBA") if ec.get("logo") else None
    lh = size * 0.9
    gap = 44 * s if (logo and word) else 0
    lw = logo.width * lh / logo.height if logo else 0

    def wtot():
        return (sum(d.textlength(c, font=f) for c in word) + sp * (len(word) - 1)) if word else 0
    total = lw + gap + wtot()
    if total > W * 0.92:
        k = W * 0.92 / total
        size *= k; sp *= k; lh *= k; gap *= k; lw *= k
        f = load_font(fp, size)
        total = lw + gap + wtot()
    x0 = (W - total) / 2
    cy = H * (0.40 if vertical else 0.38)
    if logo:
        lg = logo.resize((max(1, int(lw)), max(1, int(lh))), Image.LANCZOS)
        img.alpha_composite(lg, (int(x0), int(cy - lh / 2)))
    if word:
        bb = f.getbbox(word[0])
        spaced(d, x0 + lw + gap + wtot() / 2, cy - (bb[1] + bb[3]) / 2, word, f, color(cfg, "text") + (255,), sp)
    return to_layer(img)


def line_layer(cfg, W, H, row, vertical):
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    text = row["text"]
    k = 1.3 if vertical else 1.0
    sz = int(row.get("size", 40) * k)
    sp = row.get("spacing", 8) * k
    fp = font_path(cfg, row.get("font", "lore"))
    f = load_font(fp, sz)
    while sum(d.textlength(c, font=f) for c in text) + sp * (len(text) - 1) > W * 0.90 and sz > 14:
        sz = int(sz * 0.94)
        sp *= 0.94
        f = load_font(fp, sz)
    y = row.get("y_vertical", row.get("y", 0.6)) if vertical else row.get("y", 0.6)
    spaced(d, W / 2, H * y, text, f, color(cfg, row.get("color", "text")) + (255,), sp)
    return to_layer(img)


def ramp(t, a, b, fade=0.3):
    if t < a or t > b:
        return 0.0
    return float(min(1.0, (t - a) / fade, (b - t) / fade))


def over(f, lay, k=1.0):
    al = lay[..., 3:4] * k
    return f * (1 - al) + lay[..., :3] * al


# ----- render -----

def render(cfg, key, keep_base=False):
    o = cfg["outputs"][key]
    W, H = o.get("size", [1920, 1080])
    vertical = H > W
    fps = int(cfg.get("fps", 30))
    segs = o["clips"]
    total = sum(clip_tuple(c)[2] for c in segs)
    end_t = float(o.get("end", total))
    out_dir = rel(cfg, cfg.get("out_dir", "out"))
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / o.get("file", "trailer-%s.mp4" % key)
    base = out_dir / ("base-%s.mp4" % key)
    build_base(cfg, segs, W, H, vertical, fps, base)

    layers = [(a, b, title_layer(cfg, W, H, ln, st, vertical)) for a, b, ln, st in map(title_tuple, o.get("titles", []))]
    flashes = [flash_tuple(f) for f in o.get("flashes", [])]
    ec = cfg.get("end_card", {})
    end_layers = []  # (layer, appear_after_end)
    if ec.get("wordmark") or ec.get("logo"):
        end_layers.append((wordmark_layer(cfg, W, H, ec, vertical), float(ec.get("mark_at", 0.8))))
    for i, row in enumerate(ec.get("lines", [])):
        end_layers.append((line_layer(cfg, W, H, row, vertical), float(row.get("at", 2.0 + 0.8 * i))))
    dim = float(ec.get("dim", 0.62))
    ratio = o.get("letterbox")  # e.g. 2.39 for a scope look on 16:9
    bar = int((H - W / float(ratio)) / 2) if ratio and not vertical else 0

    music = cfg.get("music") or {}
    mpath = rel(cfg, music["path"]) if music.get("path") else None
    mstart = float(o.get("music_start", music.get("start", 0.0)))
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % (W, H),
           "-r", str(fps), "-i", "-"]
    if mpath:
        fade_out = min(1.6, total / 4)
        cmd += ["-ss", "%.3f" % mstart, "-t", "%.3f" % total, "-i", str(mpath), "-filter_complex",
                "[1:a]afade=t=in:d=0.4,afade=t=out:st=%.3f:d=%.3f,loudnorm=I=%s:TP=-1.0[a]"
                % (total - fade_out, fade_out, music.get("loudness", -14)),
                "-map", "0:v", "-map", "[a]", "-c:a", "aac", "-b:a", "192k"]
    cmd += ["-c:v", "libx264", "-preset", cfg.get("preset", "slow"), "-crf", str(cfg.get("crf", 17)),
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-t", "%.3f" % total, str(out)]

    dec = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-i", str(base), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                           stdout=subprocess.PIPE)
    enc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    n = int(round(total * fps))
    fsz = W * H * 3
    for i in range(n):
        raw = dec.stdout.read(fsz)
        if len(raw) < fsz:
            break
        t = i / fps
        f = np.frombuffer(raw, np.uint8).reshape(H, W, 3).astype(np.float32) / 255.0
        if t >= end_t:  # end card: darken the shot, then fade in mark and lines one by one
            k = min(1.0, (t - end_t) / 1.0)
            f *= 1 - dim * k
            for lay, a in end_layers:
                f = over(f, lay, min(1.0, max(0.0, (t - end_t - a) / 0.5)))
        for a, b, lay in layers:
            k = ramp(t, a, b)
            if k:
                f = over(f, lay, k)
        for a, peak in flashes:  # white flash that decays over 0.3 s
            if a <= t < a + 0.3:
                f = f + (1 - f) * peak * (1 - (t - a) / 0.3)
        if t > total - 0.6:  # fade to black
            f *= max(0.0, (total - t) / 0.6)
        if bar:
            f[:bar] = 0
            f[H - bar:] = 0
        enc.stdin.write((np.clip(f, 0, 1) * 255).astype(np.uint8).tobytes())
    enc.stdin.close()
    enc.wait()
    dec.wait()
    if not keep_base:
        base.unlink()
    print("wrote", out, "%.1f s" % total)
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description="Cut a trailer from a JSON or TOML config.")
    p.add_argument("config")
    p.add_argument("--only", action="append", help="output key to render (repeatable); default: all")
    p.add_argument("--keep-base", action="store_true", help="keep the joined base cut (before overlays) for inspection")
    a = p.parse_args(argv)
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg not found on PATH")
    cfg = load_config(a.config)
    for key in a.only or list(cfg["outputs"]):
        render(cfg, key, a.keep_base)


if __name__ == "__main__":
    main()
