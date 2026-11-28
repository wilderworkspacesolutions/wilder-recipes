"""radio247: a folder of music as one 24/7 YouTube Live stream (or any RTMP/RTMPS ingest), from one PC.

  python radio247.py -c station.toml               run the station (what a scheduled task or service runs)
  python radio247.py -c station.toml --dry-run     stream 2 minutes to a local .flv file instead, with short
                                                   tracks so you can see the track changes
  python radio247.py -c station.toml next 20       show the next 20 picks without changing anything

  Optional YouTube Data API repair (youtube_api.enabled = true in the config):
  python radio247.py -c station.toml auth          sign in once and write the OAuth token
  python radio247.py -c station.toml setup         create (or repair) a reusable liveStream + liveBroadcast, bound
  python radio247.py -c station.toml status        show the YouTube side (IDs, lifecycle, privacy), never the key

How it stays up: one ffmpeg process pushes to the ingest for as long as it can. Python decodes every track to raw
PCM in memory, crossfades them, and writes them into ffmpeg's stdin at real time, so a track change is just more
bytes on the same pipe. The picture is re-read from files ffmpeg polls (background jpg, cover png, lower third
png, drawtext textfile with reload), so the overlay changes without restarting anything. If ffmpeg exits or the
upload stalls, the watchdog waits for the network, backs off and reconnects with the same stream key, trying
YouTube's backup ingest after repeated quick failures.
"""
import argparse
import collections
import concurrent.futures
import datetime as dt
import io
import json
import os
import pathlib
import random
import re
import shutil
import socket
import subprocess
import sys
import threading
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

SR = 44100
CH = 2
FRAME_BYTES = 2 * CH  # s16le stereo
LEAD = 0.25           # how far ahead of real time the feeder may write
ANNOUNCE = 6.0        # seconds before a crossfade that the next track is handed to the overlay
# How long after it is written each picture file shows up in the video (ffmpeg's short read-ahead queue on the
# image inputs; the text files are read at render time). Measured on one machine; see the README.
LAGS = {"bg": 0.9, "art": 1.7, "card": 0.5, "text": 0.0}
# 1080p layout: lower third panel on the left, the big cover on the right. Everything scales from this.
PANEL_RIGHT = 1040    # right edge of the lower third panel
TEXT_X = 100          # left edge of the panel text and progress bar
ART_SIZE = 680        # the big cover, square
ART_PAD = 70          # room around it for the glow and shadow
ART_X, ART_Y = 1140, 112  # top left of the cover itself (it floats a few px up and down)
# Looping video layout (background_video set), 1080p
LOOP_X = 64
LOOP_LOGO_H = 46
LOOP_TITLE_PX = 40
LOOP_ALBUM_PX = 26
LOOP_TEXT_W = 1000
LOOP_SHADE = (1280, 340)

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
ABOVE_NORMAL = getattr(subprocess, "ABOVE_NORMAL_PRIORITY_CLASS", 0)
COVER_NAMES = ("cover.jpg", "cover.png", "folder.jpg", "folder.png", "front.jpg", "front.png")
FONT_CANDIDATES = {
    "bold": ["C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
             "/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/Library/Fonts/Arial Bold.ttf"],
    "regular": ["C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/TTF/DejaVuSans.ttf",
                "/System/Library/Fonts/Supplemental/Arial.ttf", "/Library/Fonts/Arial.ttf"],
}

DEFAULTS = {
    "name": "My Radio",
    "music_dir": "./music",
    "playlist": "",
    "extensions": [".mp3", ".flac", ".wav", ".ogg", ".m4a", ".opus", ".aac"],
    "shuffle": True,
    "avoid_same_album": True,
    "min_track_seconds": 20,
    "rescan_hours": 24,
    "crossfade_seconds": 3.0,
    "normalize": True,
    "target_db": -16.0,
    "max_gain_db": 6.0,
    "work_dir": "./radio-work",
    "ffmpeg": "ffmpeg",
    "ffprobe": "ffprobe",
    "resolution": 1080,
    "video_kbps": 0,
    "audio_kbps": 160,
    "encoder": "auto",
    "background_image": "",
    "background_video": "",
    "per_track_cover": True,
    "show_cover_art": True,
    "logo_image": "",
    "font_bold": "",
    "font_regular": "",
    "label_text": "NOW PLAYING",
    "line1_template": "{title}",
    "line2_template": "from   {album}",
    "footer_text": "",
    "ingest_url": "rtmps://a.rtmps.youtube.com/live2",
    "stream_key_env": "YOUTUBE_STREAM_KEY",
    "backup_ingest": True,
    "pause_file": "",
    "stall_seconds": 60,
    "youtube_api": {
        "enabled": False,
        "token_env": "YOUTUBE_TOKEN_FILE",
        "client_secrets_env": "YOUTUBE_CLIENT_SECRETS",
        "title": "My Radio (24/7)",
        "description": "",
        "privacy": "unlisted",
        "category_id": "10",
        "tags": [],
        "made_for_kids": False,
        "contains_synthetic_media": False,
        "check_hours": 2,
    },
}
PATH_KEYS = ("music_dir", "playlist", "work_dir", "background_image", "background_video", "logo_image",
             "font_bold", "font_regular", "pause_file")


class Config:
    def __init__(self, path):
        path = pathlib.Path(path).resolve()
        if path.suffix.lower() == ".json":
            raw = json.loads(path.read_text(encoding="utf-8"))
        else:
            try:
                import tomllib
            except ImportError:
                raise SystemExit("TOML configs need Python 3.11+; use a .json config on older Python")
            raw = tomllib.loads(path.read_text(encoding="utf-8"))
        d = json.loads(json.dumps(DEFAULTS))
        api = raw.pop("youtube_api", {}) or {}
        unknown = [k for k in raw if k not in d] + ["youtube_api." + k for k in api if k not in d["youtube_api"]]
        if unknown:
            raise SystemExit("unknown config keys: %s" % ", ".join(unknown))
        d.update(raw)
        d["youtube_api"].update(api)
        base = path.parent
        for k in PATH_KEYS:  # relative paths are relative to the config file
            if d[k]:
                p = pathlib.Path(os.path.expandvars(os.path.expanduser(str(d[k]))))
                d[k] = p if p.is_absolute() else (base / p).resolve()
            else:
                d[k] = None
        d["extensions"] = {e.lower() if e.startswith(".") else "." + e.lower() for e in d["extensions"]}
        self.__dict__.update(d)
        self.api = d["youtube_api"]
        self.work_dir.mkdir(parents=True, exist_ok=True)


CFG = None  # set in main()


def compact_stats(line):
    """ffmpeg's stats line, trimmed to what explains a drop: speed (below 1x = the PC can't keep up), fps,
    bitrate, dup/drop counts, plus whole-PC CPU at that moment if psutil is installed."""
    keep = {}
    for k in ("fps", "bitrate", "speed", "dup", "drop", "time"):
        m = re.search(r"%s=\s*(\S+)" % k, line or "")
        if m:
            keep[k] = m.group(1)
    try:
        import psutil
        keep["pc_cpu"] = "%.0f%%" % psutil.cpu_percent(None)
    except Exception:
        pass
    return " ".join("%s=%s" % kv for kv in keep.items()) or "(no stats yet)"


def net_status(host):
    """Why can't we reach the ingest? 'ok', 'dns' (name lookups fail but the internet answers) or 'down'."""
    try:
        socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
        return "ok"
    except OSError:
        pass
    for ip in ("8.8.8.8", "1.1.1.1"):
        try:
            socket.create_connection((ip, 53), timeout=3).close()
            return "dns"
        except OSError:
            continue
    return "down"


def backup_url(primary):
    """YouTube's backup ingest for the same stream key (rtmps://b.rtmps.youtube.com/live2?backup=1/<key>).
    Returns None for ingests that are not YouTube's a. host."""
    base = primary.rstrip("/")
    if not re.match(r"^rtmps?://a\.rtmps?\.youtube\.com/", base):
        return None
    return base.replace("://a.", "://b.") + ("" if "backup=1" in base else "?backup=1")


# ---------- small helpers ----------

_KEYS = set()
_LOG_LOCK = threading.Lock()


def redact(s):
    for k in _KEYS:
        if k:
            s = s.replace(k, "<stream key>")
    return re.sub(r"(live2/|backup=1/)[A-Za-z0-9_-]{6,}", r"\1<stream key>", s)


def log(msg):
    line = "%s %s" % (dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), redact(str(msg)))
    with _LOG_LOCK:
        if CFG is not None:
            p = CFG.work_dir / "radio247.log"
            try:
                if p.exists() and p.stat().st_size > 5 * 1024 * 1024:
                    old = CFG.work_dir / "radio247.log.1"
                    if old.exists():
                        old.unlink()
                    p.rename(old)
                with open(p, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass
        if sys.stdout is not None:  # None under pythonw
            try:
                print(line, flush=True)
            except Exception:
                pass


def screen(s):
    """On-screen text: one line, no control characters."""
    s = re.sub(r"[\x00-\x1f\x7f]", " ", str(s))
    return re.sub(r"\s+", " ", s).strip()


def fill(template, track):
    """Fill a text template like "{title}" or "{artist}: {album}". Unknown fields become empty."""
    vals = collections.defaultdict(str, {k: screen(track.get(k, "")) for k in ("title", "artist", "album", "filename")})
    try:
        return screen(template.format_map(vals))
    except (ValueError, IndexError, KeyError, AttributeError):
        return screen(template)


def write_atomic(path, data):
    """Update a file ffmpeg keeps re-reading. It is overwritten in place in one write, never renamed over: on
    Windows a rename locks the name for an instant, ffmpeg's image reader then fails to open it, that input ends
    and the picture freezes. In place, a reader can at worst catch one torn frame, which the decoder drops. The
    file never goes empty: new bytes first, then trim. Retries cover the moment drawtext has a text file open."""
    path = pathlib.Path(path)
    if isinstance(data, str):
        raw = data.encode("utf-8")
    elif isinstance(data, Image.Image):
        b = io.BytesIO()
        data.save(b, "PNG", compress_level=1) if path.suffix == ".png" else data.save(b, "JPEG", quality=90)
        raw = b.getvalue()
    else:
        raw = bytes(data)
    for _ in range(200):
        try:
            if not path.exists():
                path.write_bytes(raw)
                return
            with open(path, "r+b") as f:
                f.write(raw)
                f.truncate()
            return
        except OSError:
            time.sleep(0.01)
    log("could not update %s (file stayed locked)" % path.name)


def find_font(kind):
    p = CFG.font_bold if kind == "bold" else CFG.font_regular
    if p:
        if not p.exists():
            raise SystemExit("font not found: %s" % p)
        return p
    for c in FONT_CANDIDATES[kind]:
        if os.path.exists(c):
            return pathlib.Path(c)
    raise SystemExit("no %s font found; set font_%s in the config to a .ttf file" % (kind, kind))


# ---------- tracks ----------

def scan_tracks():
    """Every audio file in the playlist (.m3u/.m3u8, in order) or under music_dir (sorted)."""
    if CFG.playlist:
        out = []
        for line in CFG.playlist.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            p = pathlib.Path(line)
            p = p if p.is_absolute() else (CFG.playlist.parent / p)
            if p.is_file():
                out.append(p)
    else:
        if not CFG.music_dir or not CFG.music_dir.is_dir():
            raise SystemExit("music_dir not found: %s" % CFG.music_dir)
        out = sorted(p for p in CFG.music_dir.rglob("*") if p.is_file() and p.suffix.lower() in CFG.extensions)
    return [{"path": str(p), "album_key": str(p.parent)} for p in out]


def describe(track):
    """Fill in title, artist, album and cover once (ffprobe tags, falling back to the file and folder names)."""
    if track.get("described"):
        return track
    p = pathlib.Path(track["path"])
    tags = {}
    try:
        r = subprocess.run([CFG.ffprobe, "-v", "error", "-show_entries", "format_tags=title,artist,album",
                            "-of", "json", str(p)], capture_output=True, timeout=60, creationflags=NO_WINDOW)
        tags = {k.lower(): v for k, v in json.loads(r.stdout or b"{}").get("format", {}).get("tags", {}).items()}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    track["title"] = tags.get("title") or p.stem
    track["artist"] = tags.get("artist", "")
    track["album"] = tags.get("album") or p.parent.name
    track["filename"] = p.name
    cover = None
    if CFG.per_track_cover:
        cover = next((p.parent / n for n in COVER_NAMES if (p.parent / n).is_file()), None)
    track["cover"] = str(cover or CFG.background_image or "")
    track["described"] = True
    return track


# ---------- playlist ----------

class Playlist:
    """Shuffle with no repeats until every track has played, and (optionally) never the same album folder twice
    in a row. With shuffle off, plays in order and wraps. Remembers where it was, so a restart resumes."""

    def __init__(self, persist=True, seed=None):
        self.persist = persist
        self.state_file = CFG.work_dir / "state.json"
        self.data = {}
        if persist:
            try:
                self.data = json.loads(self.state_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.data = {}
        self.rng = random.Random(seed)
        self.tracks = []
        self._scan_thread = None
        self.lock = threading.Lock()
        self._load_tracks(scan_tracks())

    def _load_tracks(self, tracks):
        seen, out = set(), []
        for t in tracks:
            if t["path"] in seen:
                continue
            seen.add(t["path"])
            out.append(t)
        if not out:
            raise SystemExit("no audio files found (music_dir or playlist)")
        with self.lock:
            self.tracks = out
        self.data["last_scan"] = time.time()
        self._save()
        log("library: %d tracks in %d folders" % (len(out), len({t["album_key"] for t in out})))

    def _save(self):
        if not self.persist:
            return
        tmp = self.state_file.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(self.data), encoding="utf-8")
            os.replace(tmp, self.state_file)
        except OSError as e:
            log("could not save state: %s" % e)

    def maybe_rescan(self):
        """New files in the music folder join the rotation. Runs in the background."""
        if time.time() - self.data.get("last_scan", 0) < CFG.rescan_hours * 3600:
            return
        if self._scan_thread and self._scan_thread.is_alive():
            return

        def scan():
            try:
                self._load_tracks(scan_tracks())
            except (Exception, SystemExit) as e:
                log("rescan failed (keeping the old list): %s" % e)
                self.data["last_scan"] = time.time() - CFG.rescan_hours * 3600 + 3600  # try again in an hour

        self._scan_thread = threading.Thread(target=scan, daemon=True)
        self._scan_thread.start()

    def peek(self, played, last_album, last_path=None):
        with self.lock:
            tracks = list(self.tracks)
        if not CFG.shuffle:
            idx = next((i for i, t in enumerate(tracks) if t["path"] == last_path), -1)
            return tracks[(idx + 1) % len(tracks)], idx + 1 >= len(tracks)
        pool = [t for t in tracks if t["path"] not in played]
        fresh_cycle = not pool
        if fresh_cycle:
            pool = tracks
        cand = pool
        if CFG.avoid_same_album:
            cand = [t for t in pool if t["album_key"] != last_album] or pool
        return self.rng.choice(cand), fresh_cycle

    def next(self):
        self.maybe_rescan()
        played = set(self.data.get("played", []))
        pick, fresh = self.peek(played, self.data.get("last_album"), self.data.get("last_path"))
        if fresh:
            log("every track has played; starting a new cycle")
            played = set()
        played.add(pick["path"])
        self.data["played"] = sorted(played) if CFG.shuffle else []
        self.data["last_album"] = pick["album_key"]
        self.data["last_path"] = pick["path"]
        self._save()
        return pick

    def remember(self, track, pos):
        """Where we are, so a restart resumes mid-track instead of skipping."""
        self.data["current"] = {"path": track["path"], "pos": round(pos, 1)} if track else None
        self._save()

    def resume_track(self):
        cur = self.data.get("current") or {}
        with self.lock:
            for t in self.tracks:
                if t["path"] == cur.get("path"):
                    return t, float(cur.get("pos", 0))
        return None, 0.0


# ---------- audio ----------

def decode(track, cap=None):
    """The whole track as float32 stereo at 44.1 kHz. With normalize on, the gain moves its average level toward
    target_db (at most max_gain_db either way) and is then lowered if needed so peaks stay under 90% of full
    scale. This is a plain gain, not a limiter."""
    cmd = [CFG.ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-i", track["path"], "-vn"]
    if cap:
        cmd += ["-t", str(cap)]
    cmd += ["-ac", str(CH), "-ar", str(SR), "-f", "s16le", "pipe:1"]
    r = subprocess.run(cmd, capture_output=True, timeout=600, creationflags=NO_WINDOW)
    if r.returncode or len(r.stdout) < SR * FRAME_BYTES:
        raise RuntimeError("decode failed for %s: %s" % (track["path"], r.stderr.decode(errors="replace")[-300:]))
    pcm = np.frombuffer(r.stdout, dtype="<i2").reshape(-1, CH).astype(np.float32)
    if not cap and len(pcm) / SR < CFG.min_track_seconds:
        raise RuntimeError("shorter than min_track_seconds")
    if CFG.normalize:
        rms = float(np.sqrt(np.mean(np.square(pcm), dtype=np.float64)))
        mean_db = 20 * np.log10(max(rms, 1.0) / 32768.0)
        gain_db = max(-CFG.max_gain_db, min(CFG.max_gain_db, CFG.target_db - mean_db))
        g = 10 ** (gain_db / 20)
        peak = float(np.abs(pcm).max()) or 1.0
        g = min(g, 0.9 * 32767 / peak)
        pcm *= np.float32(g)
    return pcm


class Feeder:
    """Owns the audio timeline. Survives ffmpeg restarts: a new session continues from the same sample."""

    def __init__(self, playlist, visuals, cap=None):
        self.pl, self.vis, self.cap = playlist, visuals, cap
        self.xfade = float(CFG.crossfade_seconds)
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        self.cur = self.cur_pcm = None
        self.pos = 0            # sample index into cur_pcm
        self.next_future = None
        self.announced = None   # the track whose successor has been handed to the overlay
        self.stop = threading.Event()
        self.changes = 0

    def _load(self, track):
        for _ in range(5):
            try:
                describe(track)
                return track, decode(track, self.cap)
            except Exception as e:
                log("skipping %s: %s" % (track["path"], e))
                track = self.pl.next()
        raise RuntimeError("five tracks in a row failed to decode")

    def _prefetch(self):
        if self.next_future is None:
            self.next_future = self.pool.submit(self._load, self.pl.next())

    def start(self):
        """Pick the first track (or the one a restart interrupted) and give where we enter it a soft fade in."""
        if self.cur is None:
            t, pos = (None, 0.0) if self.cap else self.pl.resume_track()
            if t is None:
                t, pos = self.pl.next(), 0.0
            self.cur, self.cur_pcm = self._load(t)
            self.cur_pcm = self.cur_pcm.copy()
            self.pos = int(pos * SR) if pos < len(self.cur_pcm) / SR - self.xfade - 10 else 0
            if self.pos:
                log("resuming %s at %d:%02d" % (self.cur["title"], pos // 60, pos % 60))
        fade = min(SR, len(self.cur_pcm) - self.pos - int(self.xfade * SR) - 1)
        if fade > 0:
            if not self.cur_pcm.flags.writeable:
                self.cur_pcm = self.cur_pcm.copy()
            self.cur_pcm[self.pos:self.pos + fade] *= np.linspace(0.0, 1.0, fade, dtype=np.float32)[:, None]

    def run(self, pipe, t0):
        """Write PCM into ffmpeg's stdin, paced to the wall clock. Returns when the pipe breaks or stop is set.
        Session.run calls start() first."""
        written = 0          # samples written this session
        xf = int(self.xfade * SR)
        chunk = SR // 10
        self.vis.now_playing(self.cur, self.pos / SR, len(self.cur_pcm) / SR, t0)
        self.announced = None
        last_save = 0
        while not self.stop.is_set():
            end = len(self.cur_pcm) - xf
            if self.announced is not self.cur and (end - self.pos) / SR <= ANNOUNCE:
                self._announce(t0, written, end)
            if self.pos >= end:
                # crossfade into the next track (equal power), then carry on inside it
                if self.announced is not self.cur:
                    self._announce(t0, written, end)
                nt, nxt = self.next_future.result()  # kept until the crossfade is out, in case ffmpeg drops
                tail = self.cur_pcm[end:end + xf]
                n = min(len(tail), len(nxt))
                ramp = np.linspace(0.0, 1.0, n, dtype=np.float32)[:, None]
                mix = tail[:n] * np.cos(ramp * np.pi / 2) + nxt[:n] * np.sin(ramp * np.pi / 2)
                for i in range(0, n, chunk):  # small blocks: ffmpeg draws frames as audio arrives
                    if not self._write(pipe, mix[i:i + chunk], t0, written):
                        return
                    written += len(mix[i:i + chunk])
                self.next_future = None
                self.cur, self.cur_pcm, self.pos = nt, nxt, n
                self.changes += 1
                continue
            self._prefetch()
            block = self.cur_pcm[self.pos:min(self.pos + chunk, end)]
            if not self._write(pipe, block, t0, written):
                return
            written += len(block)
            self.pos += len(block)
            if time.time() - last_save > 15:
                last_save = time.time()
                if not self.cap:
                    self.pl.remember(self.cur, self.pos / SR)

    def _announce(self, t0, written, end):
        """ffmpeg draws each frame as soon as its audio arrives (the video clock is the audio), so the moment the
        crossfade's middle is drawn is when those samples go into the pipe: written on schedule, LEAD early."""
        self._prefetch()
        nt, nxt = self.next_future.result()
        xf = int(self.xfade * SR)
        n = min(xf, len(nxt))
        base = max(time.monotonic(), t0 + written / SR - LEAD)
        start = base + (end - self.pos) / SR
        self.vis.now_playing(nt, 0.0, len(nxt) / SR, t0, at=start + (n // 2) / SR, started=start)
        self.announced = self.cur

    def _write(self, pipe, block, t0, written):
        due = t0 + written / SR - LEAD
        wait = due - time.monotonic()
        if wait > 0:
            if self.stop.wait(wait):
                return False
        try:
            pipe.write(np.clip(block, -32768, 32767).astype("<i2").tobytes())
            return True
        except (BrokenPipeError, OSError, ValueError):
            return False


# ---------- visuals ----------

class Visuals:
    """Files ffmpeg keeps re-reading: bg.jpg (soft blurred cover or background image), art.png (the big sharp
    cover with shadow and glow), card.png (lower third panel + progress bar + footer), title.txt and album.txt
    (drawtext textfile, reload). Positions scale from a 1080p layout.

    Each picture file shows up in the video a little after it is written, so each layer switches LAGS[layer]
    early and all of them land on the middle of the crossfade."""

    lags = LAGS

    def __init__(self, work, height=1080):
        self.work = pathlib.Path(work)
        self.work.mkdir(parents=True, exist_ok=True)
        self.H = height
        self.W = height * 16 // 9
        self.s = height / 1080
        self.lock = threading.Lock()
        self.wlock = threading.Lock()  # one writer at a time for the overlay files
        self.pending = None
        self.shown = {k: None for k in self.lags}   # which track each layer shows
        self.drawn = {}                             # which cover file bg/art last rendered
        self.card_state = (None, 0.0, 1.0)          # track on the card, monotonic time it started, its length
        self._stop = threading.Event()
        for kind, dst in (("bold", "bold.ttf"), ("regular", "reg.ttf")):
            # copied next to the filtergraph so its font path is relative: no drive-letter colons to escape
            shutil.copy(find_font(kind), self.work / dst)
        self.f_title = ImageFont.truetype(str(self.work / "bold.ttf"), self.px(54))
        self.f_small = ImageFont.truetype(str(self.work / "reg.ttf"), self.px(24))
        self.f_link = ImageFont.truetype(str(self.work / "reg.ttf"), self.px(30))
        self.logo()

    def px(self, v):
        return max(1, int(round(v * self.s)))

    def _logo(self, h, alpha):
        if CFG.logo_image and CFG.logo_image.exists():
            im = Image.open(CFG.logo_image).convert("RGBA")
            im = im.resize((max(1, int(im.width * h / im.height)), h), Image.LANCZOS)
            im.putalpha(im.getchannel("A").point(lambda v: int(v * alpha)))
        else:
            im = Image.new("RGBA", (2, 2), (0, 0, 0, 0))
        im.save(self.work / "logo.png")

    def logo(self):
        self._logo(self.px(84), 0.92)

    def _source(self, cover):
        if cover and os.path.exists(cover):
            return Image.open(cover).convert("RGB")
        return Image.new("RGB", (1280, 720), (24, 24, 36))

    def background(self, cover):
        """Soft, bright enough to read the cover's colours, with a gentle vignette. 10% larger than the frame,
        because ffmpeg drifts a crop window over it."""
        bw, bh = int(self.W * 1.1) // 2 * 2, int(self.H * 1.1) // 2 * 2
        img = self._source(cover)
        scale = max(bw / img.width, bh / img.height)
        img = img.resize((int(img.width * scale) + 1, int(img.height * scale) + 1), Image.LANCZOS)
        left, top = (img.width - bw) // 2, (img.height - bh) // 2
        img = img.crop((left, top, left + bw, top + bh)).filter(ImageFilter.GaussianBlur(self.px(22)))
        img = Image.blend(img, Image.new("RGB", img.size, (10, 10, 16)), 0.22)
        vig = Image.new("L", (64, 36), 0)
        d = ImageDraw.Draw(vig)
        for i in range(18):
            d.rectangle([i, i, 63 - i, 35 - i], fill=int(255 * (1 - (18 - i) / 18 * 0.38)))
        vig = vig.resize(img.size, Image.BILINEAR).filter(ImageFilter.GaussianBlur(self.px(80)))
        img = Image.composite(img, Image.new("RGB", img.size, (6, 6, 10)), vig)
        write_atomic(self.work / "bg.jpg", img)

    def art(self, cover):
        """The big cover: rounded corners, a soft glow in its own colours and a drop shadow, on a transparent
        canvas ART_PAD px larger on every side. Fully transparent when show_cover_art is off."""
        size, pad, r = self.px(ART_SIZE), self.px(ART_PAD), self.px(26)
        canvas = Image.new("RGBA", (size + 2 * pad, size + 2 * pad), (0, 0, 0, 0))
        if not CFG.show_cover_art or not (cover and os.path.exists(cover)):
            write_atomic(self.work / "art.png", canvas)
            return
        src = Image.open(cover).convert("RGB")
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1], r, fill=255)
        g = self.px(24)
        glow = src.resize((size + 2 * g, size + 2 * g), Image.BILINEAR).convert("RGBA")
        gm = Image.new("L", glow.size, 0)
        ImageDraw.Draw(gm).rounded_rectangle([0, 0, glow.width - 1, glow.height - 1], r + g, fill=110)
        glow.putalpha(gm)
        layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        layer.alpha_composite(glow, (pad - g, pad - g))
        canvas.alpha_composite(layer.filter(ImageFilter.GaussianBlur(self.px(30))))
        sh = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle([pad, pad + self.px(18), pad + size, pad + size + self.px(18)], r,
                                             fill=(0, 0, 0, 150))
        canvas.alpha_composite(sh.filter(ImageFilter.GaussianBlur(self.px(22))))
        art = src.resize((size, size), Image.LANCZOS).convert("RGBA")
        art.putalpha(mask)
        canvas.alpha_composite(art, (pad, pad))
        write_atomic(self.work / "art.png", canvas)

    def card(self, progress):
        W = self.W
        img = Image.new("RGBA", (W, self.px(280)), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        x0, y0, x1, y1 = self.px(60), self.px(40), self.px(PANEL_RIGHT), self.px(240)
        d.rounded_rectangle([x0, y0, x1, y1], self.px(22), fill=(6, 6, 12, 140))
        if CFG.label_text:
            label = "   ".join(" ".join(w) for w in CFG.label_text.split())  # letter spaced
            d.text((self.px(TEXT_X), self.px(54)), label, font=self.f_small, fill=(200, 200, 215, 255))
        bx0, by, bx1 = self.px(TEXT_X), self.px(206), self.px(PANEL_RIGHT - 36)
        d.rounded_rectangle([bx0, by, bx1, by + self.px(6)], self.px(3), fill=(255, 255, 255, 60))
        end = bx0 + int((bx1 - bx0) * max(0.0, min(1.0, progress)))
        if end > bx0 + self.px(6):
            d.rounded_rectangle([bx0, by, end, by + self.px(6)], self.px(3), fill=(255, 255, 255, 210))
        if CFG.footer_text:
            tw = d.textlength(CFG.footer_text, font=self.f_link)
            d.text((W - self.px(60) - tw, self.px(196)), CFG.footer_text, font=self.f_link, fill=(235, 235, 242, 240))
        write_atomic(self.work / "card.png", img)

    def _trim(self, text, max_w):
        """drawtext can't shrink to fit, so trim here with the same font."""
        d = ImageDraw.Draw(Image.new("L", (1, 1)))
        if d.textlength(text, font=self.f_title) > max_w:
            while text and d.textlength(text + "...", font=self.f_title) > max_w:
                text = text[:-1]
            text = text.rstrip() + "..."
        return text or " "

    def texts(self, track):
        write_atomic(self.work / "title.txt", self._trim(fill(CFG.line1_template, track), self.px(PANEL_RIGHT - 36 - TEXT_X)))
        write_atomic(self.work / "album.txt", fill(CFG.line2_template, track) or " ")

    def _apply(self, layer, track):
        if layer in ("bg", "art"):
            if self.drawn.get(layer) != track["cover"]:  # same picture as before: nothing to redraw
                (self.background if layer == "bg" else self.art)(track["cover"])
                self.drawn[layer] = track["cover"]
        elif layer == "text":
            self.texts(track)
            log("now playing: %s" % " | ".join(x for x in (fill(CFG.line1_template, track),
                                                           fill(CFG.line2_template, track)) if x))
        self.shown[layer] = track

    def prepare(self, track):
        """Everything for a track, written before ffmpeg starts (it needs the files to exist)."""
        with self.wlock:
            for layer in ("bg", "art", "text"):
                if self.shown[layer] is not track:
                    self._apply(layer, track)
            self.card(0.0)

    def now_playing(self, track, pos, dur, t0, at=None, started=None):
        """Queue an overlay change for the moment the listener hears it."""
        at = at or time.monotonic()
        with self.lock:
            self.pending = (at, track, (started if started is not None else at - pos), dur)

    def loop(self):
        last_card = 0.0
        while not self._stop.wait(0.1):
            try:
                now = time.monotonic()
                with self.lock:
                    p = self.pending
                with self.wlock:
                    if p:
                        at, track, started, dur = p
                        for layer, lag in self.lags.items():
                            if now >= at - lag and self.shown[layer] is not track:
                                if layer == "card":
                                    self.card_state = (track, started, dur)
                                    self.shown["card"] = track
                                    last_card = 0.0
                                else:
                                    self._apply(layer, track)
                        if all(v is track for v in self.shown.values()):
                            with self.lock:
                                if self.pending is p:
                                    self.pending = None
                    track, started, dur = self.card_state
                    if "card" in self.lags and track is not None and now - last_card >= 1.0:
                        last_card = now
                        self.card((now + LAGS["card"] - started) / max(1.0, dur))
            except Exception as e:
                log("overlay update failed: %s" % e)

    def start(self):
        threading.Thread(target=self.loop, daemon=True).start()

    def ffmpeg_cmd(self, out, height, seconds=None):
        return image_ffmpeg_cmd(self, out, height, seconds)


class LoopVisuals(Visuals):
    """The overlay for a looping background video: only the text layer changes per track (title.txt and
    album.txt, drawtext reload); logo.png and shade.png are written once. The picture itself is the video."""

    lags = {"text": 0.0}

    def __init__(self, work, height=1080):
        super().__init__(work, height)
        self.f_title = ImageFont.truetype(str(self.work / "bold.ttf"), self.px(LOOP_TITLE_PX))
        self.shade()

    def logo(self):
        self._logo(self.px(LOOP_LOGO_H), 0.85)

    def shade(self):
        """A soft dark glow behind the text so it reads over a bright video, fading out to the top and right."""
        w, h = self.px(LOOP_SHADE[0]), self.px(LOOP_SHADE[1])
        small = Image.new("L", (128, 34), 0)
        d = ImageDraw.Draw(small)
        for i in range(34):
            d.ellipse([-100 + i * 2, 10 + i, 90 - i * 2, 70 - i // 2], fill=int(150 * (i + 1) / 34))
        a = small.resize((w, h), Image.BILINEAR).filter(ImageFilter.GaussianBlur(self.px(40)))
        img = Image.new("RGBA", (w, h), (8, 4, 2, 0))
        img.putalpha(a)
        img.save(self.work / "shade.png")

    def texts(self, track):
        write_atomic(self.work / "title.txt", self._trim(fill(CFG.line1_template, track), self.px(LOOP_TEXT_W)))
        write_atomic(self.work / "album.txt", fill(CFG.line2_template, track) or " ")

    def prepare(self, track):
        with self.wlock:
            if self.shown["text"] is not track:
                self._apply("text", track)

    def ffmpeg_cmd(self, out, height, seconds=None):
        return loop_ffmpeg_cmd(self, out, height, seconds)


# ---------- ffmpeg ----------

_NVENC = None


def nvenc_ok():
    """Probe once whether h264_nvenc actually encodes on this machine (a build can list it without a GPU)."""
    global _NVENC
    if _NVENC is None:
        try:
            r = subprocess.run([CFG.ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                                "-i", "color=c=black:s=640x360:r=30", "-frames:v", "10", "-c:v", "h264_nvenc",
                                "-f", "null", "-"], capture_output=True, timeout=60, creationflags=NO_WINDOW)
            _NVENC = r.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            _NVENC = False
        log("video encoder: %s" % ("h264_nvenc" if _NVENC else "libx264"))
    return _NVENC


def video_args(kbps):
    """H.264 capped quality, not padded CBR: a mostly still picture needs far less than its cap, and the cap
    keeps peaks under the upload link. 2 s GOP (keyframe every 60 frames at 30 fps), as YouTube asks."""
    use_nvenc = CFG.encoder == "nvenc" or (CFG.encoder == "auto" and nvenc_ok())
    if use_nvenc:
        return ["-c:v", "h264_nvenc", "-preset", "p4", "-tune", "hq", "-rc", "vbr", "-cq", "24", "-profile:v", "high",
                "-b:v", "0", "-maxrate", "%dk" % kbps, "-bufsize", "%dk" % (kbps * 2),
                "-g", "60", "-keyint_min", "60", "-no-scenecut", "1", "-forced-idr", "1", "-bf", "2"]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-maxrate", "%dk" % kbps,
            "-bufsize", "%dk" % (kbps * 2), "-g", "60", "-keyint_min", "60", "-sc_threshold", "0"]


def _tail_args(out, seconds, extra=()):
    cmd = ["-c:a", "aac", "-b:a", "%dk" % CFG.audio_kbps, "-ar", str(SR), "-ac", str(CH)] + list(extra)
    if seconds:
        cmd += ["-t", str(seconds)]
    return cmd + ["-flvflags", "no_duration_filesize", "-f", "flv", out]


def loop_ffmpeg_cmd(vis, out, height, seconds=None):
    """The video loops forever (-stream_loop -1) at its own speed (-re); the audio comes from Python in real
    time, so both run on the wall clock. -shortest ends the output when the audio pipe closes."""
    s = vis.px
    W, H = vis.W, vis.H
    sh = s(LOOP_SHADE[1])
    text = "expansion=none:reload=5:shadowcolor=black@0.55:shadowx=%d:shadowy=%d" % (s(2), s(2))
    graph = (
        "[1:v]scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,fps=30,format=yuv420p,setsar=1[vid];" % (W, H, W, H)
        + "[vid][2:v]overlay=0:%d:eof_action=repeat[f1];" % (H - sh)
        + "[f1][3:v]overlay=%d:%d:eof_action=repeat," % (s(LOOP_X), H - s(196))
        + "drawtext=fontfile=bold.ttf:textfile=title.txt:x=%d:y=%d:fontsize=%d:fontcolor=0xFFF6EA:%s," % (
            s(LOOP_X), H - s(134), s(LOOP_TITLE_PX), text)
        + "drawtext=fontfile=reg.ttf:textfile=album.txt:x=%d:y=%d:fontsize=%d:fontcolor=0xE8D6BE:%s," % (
            s(LOOP_X), H - s(80), s(LOOP_ALBUM_PX), text)
        + "format=yuv420p[v]"
    )
    kbps = CFG.video_kbps or (2500 if height >= 1080 else 1800)
    cmd = [CFG.ffmpeg, "-hide_banner", "-loglevel", "warning", "-stats", "-stats_period", "5",
           "-probesize", "32", "-analyzeduration", "0", "-f", "s16le", "-ar", str(SR), "-ac", str(CH), "-i", "pipe:0",
           "-stream_loop", "-1", "-re", "-i", str(CFG.background_video),
           "-f", "image2", "-loop", "1", "-framerate", "1", "-i", "shade.png",
           "-f", "image2", "-loop", "1", "-framerate", "1", "-i", "logo.png",
           "-filter_complex", graph, "-map", "[v]", "-map", "0:a",
           "-r", "30", "-fps_mode", "cfr", "-pix_fmt", "yuv420p"] + video_args(kbps)
    return cmd + _tail_args(out, seconds, ["-shortest"])


def image_ffmpeg_cmd(vis, out, height, seconds=None):
    s = vis.px
    W, H = vis.W, vis.H
    bw, bh = int(W * 1.1) // 2 * 2, int(H * 1.1) // 2 * 2
    ax, ay = (bw - W) // 2, (bh - H) // 2
    card_y = H - s(280)
    text_common = "expansion=none:reload=5:shadowcolor=black@0.45:shadowx=%d:shadowy=%d" % (s(2), s(2))
    graph = (
        "[1:v]format=yuv420p[base];"
        # gentle drift over the blurred background: two slow sine waves, never the same frame twice in a row
        "[2:v]format=yuv420p,fps=30,crop=%d:%d:x='%d+%d*sin(t*2*PI/173)':y='%d+%d*sin(t*2*PI/241)',setsar=1[bg];" % (W, H, ax, ax - 2, ay, ay - 2)
        + "[base][bg]overlay=0:0:eof_action=repeat[b0];"
        # the big cover floats 10 px up and down over about a minute
        + "[b0][5:v]overlay=x=%d:y='%d+%d*sin(2*PI*t/67)':eval=frame:eof_action=repeat[b1];" % (
            s(ART_X - ART_PAD), s(ART_Y - ART_PAD), s(10))
        + "[b1][3:v]overlay=0:%d:eof_action=repeat[b2];" % card_y
        + "[b2][4:v]overlay=%d:%d:eof_action=repeat[b3];" % (s(60), s(50))
        # A faint waveform above the card. It is also the clock: it is made from the audio, and overlay waits for
        # it, so every frame is drawn when its audio arrives and nothing in the picture runs ahead of the sound.
        + "[0:a]asplit=2[aout][aw];[aw]showwaves=s=%dx%d:mode=cline:rate=30:colors=0xFFFFFF@0.28:draw=full[wave];" % (
            s(PANEL_RIGHT - 60), s(48))
        + "[b3][wave]overlay=%d:%d:eof_action=endall," % (s(60), card_y - s(16))
        + "drawtext=fontfile=bold.ttf:textfile=title.txt:x=%d:y=%d:fontsize=%d:fontcolor=white:%s," % (
            s(TEXT_X), card_y + s(92), s(54), text_common)
        + "drawtext=fontfile=reg.ttf:textfile=album.txt:x=%d:y=%d:fontsize=%d:fontcolor=0xD4D4E0:%s," % (
            s(TEXT_X), card_y + s(158), s(32), text_common)
        + "format=yuv420p[v]"
    )
    kbps = CFG.video_kbps or (3000 if height >= 1080 else 2000)
    cmd = [CFG.ffmpeg, "-hide_banner", "-loglevel", "warning", "-stats", "-stats_period", "5",
           "-probesize", "32", "-analyzeduration", "0", "-f", "s16le", "-ar", str(SR), "-ac", str(CH), "-i", "pipe:0",
           # No input is paced by ffmpeg: Python writes the audio in real time and the waveform made from it
           # paces every frame. The picture files are read as fast as the filters accept them, so they stay
           # only a short queue behind the files.
           "-f", "lavfi", "-i", "color=c=0x08080e:s=%dx%d:r=30" % (W, H),
           "-f", "image2", "-loop", "1", "-framerate", "5", "-i", "bg.jpg",
           "-f", "image2", "-loop", "1", "-framerate", "30", "-i", "card.png",
           "-f", "image2", "-loop", "1", "-framerate", "1", "-i", "logo.png",
           "-f", "image2", "-loop", "1", "-framerate", "10", "-i", "art.png",
           "-filter_complex", graph, "-map", "[v]", "-map", "[aout]",
           "-r", "30", "-fps_mode", "cfr", "-pix_fmt", "yuv420p"] + video_args(kbps)
    return cmd + _tail_args(out, seconds)


class Session:
    """One ffmpeg run. Ends when ffmpeg exits, the upload stalls, or should_stop() says so."""

    def __init__(self, feeder, vis, out, height, seconds=None, minute_stats=True):
        self.feeder, self.vis = feeder, vis
        self.minute_stats = minute_stats
        self.cmd = vis.ffmpeg_cmd(out, height, seconds)
        self.tail = collections.deque(maxlen=25)
        self.last_progress = time.monotonic()
        self.last_stats = ""
        self.warnings = 0
        self.proc = None

    def _read_stderr(self):
        buf = b""
        while True:
            data = self.proc.stderr.read1(4096) if hasattr(self.proc.stderr, "read1") else self.proc.stderr.read(4096)
            if not data:
                break
            buf += data
            parts = re.split(rb"[\r\n]+", buf)
            buf = parts.pop()
            for raw in parts:
                line = redact(raw.decode("utf-8", "replace").strip())
                if not line:
                    continue
                if "frame=" in line or line.startswith("size="):
                    self.last_progress = time.monotonic()
                    self.last_stats = line
                    continue
                self.tail.append(line)
                if self.warnings < 20:
                    self.warnings += 1
                    log("ffmpeg: %s" % line)

    def run(self, should_stop=lambda: False):
        self.feeder.start()
        self.vis.prepare(self.feeder.cur)
        self.feeder.stop.clear()
        self.proc = subprocess.Popen(self.cmd, cwd=str(self.vis.work), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.PIPE, creationflags=NO_WINDOW | ABOVE_NORMAL)
        threading.Thread(target=self._read_stderr, daemon=True).start()
        t0 = time.monotonic() + 0.5
        feed = threading.Thread(target=self.feeder.run, args=(self.proc.stdin, t0), daemon=True)
        feed.start()
        started = time.monotonic()
        reason, last_health = "", time.monotonic()
        while True:
            if self.proc.poll() is not None:
                reason = "ffmpeg exited with code %s" % self.proc.returncode
                break
            if not feed.is_alive():
                reason = "audio feeder stopped"
                break
            if time.monotonic() - self.last_progress > CFG.stall_seconds:
                reason = "no progress from ffmpeg for %d s (upload stalled)" % CFG.stall_seconds
                break
            if should_stop():
                reason = "stopped"
                break
            if self.minute_stats and time.monotonic() - last_health >= 60:
                last_health = time.monotonic()
                log("stats: up %dm %s" % ((time.monotonic() - started) // 60, compact_stats(self.last_stats)))
            time.sleep(1)
        self.feeder.stop.set()
        try:
            self.proc.stdin.close()  # lets ffmpeg flush and close the file or connection cleanly
        except OSError:
            pass
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        feed.join(timeout=5)
        uptime = time.monotonic() - started
        if reason != "stopped" and not reason.endswith("code 0") and self.warnings >= 20:
            for line in list(self.tail)[-8:]:
                log("ffmpeg said: %s" % line)
        return reason, uptime


# ---------- optional YouTube Data API repair ----------

SCOPES = ["https://www.googleapis.com/auth/youtube"]


class LiveNotEnabled(Exception):
    pass


def _env_path(var, what):
    p = os.environ.get(var, "")
    if not p:
        raise SystemExit("set the %s environment variable to the path of your %s" % (var, what))
    return pathlib.Path(p)


def auth():
    """One time: sign in with a Desktop OAuth client and write the token to the path in token_env."""
    from google_auth_oauthlib.flow import InstalledAppFlow
    secrets = _env_path(CFG.api["client_secrets_env"], "OAuth client secrets JSON")
    token = _env_path(CFG.api["token_env"], "token file (it will be created)")
    creds = InstalledAppFlow.from_client_secrets_file(str(secrets), SCOPES).run_local_server(port=0)
    token.parent.mkdir(parents=True, exist_ok=True)
    token.write_text(creds.to_json(), encoding="utf-8")
    print("token written to the path in %s" % CFG.api["token_env"])


def youtube():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    token = _env_path(CFG.api["token_env"], "OAuth token file (run: radio247.py auth)")
    if not token.exists():
        raise SystemExit("no OAuth token yet; run: python radio247.py -c <config> auth")
    creds = Credentials.from_authorized_user_file(str(token), SCOPES)
    if not creds.valid:
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            token.write_text(creds.to_json(), encoding="utf-8")
        else:
            raise SystemExit("the OAuth token is not valid; run: python radio247.py -c <config> auth")
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def _api(call):
    from googleapiclient.errors import HttpError
    try:
        return call.execute()
    except HttpError as e:
        text = str(e)
        if "liveStreamingNotEnabled" in text or "live streaming is not enabled" in text.lower():
            raise LiveNotEnabled(text[:300])
        raise


def ids_file():
    return CFG.work_dir / "youtube_ids.json"


def load_ids():
    """Stream and broadcast IDs only. The stream key is never written to disk by this script."""
    try:
        return json.loads(ids_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_ids(d):
    tmp = ids_file().with_suffix(".tmp")
    tmp.write_text(json.dumps({k: v for k, v in d.items() if k != "stream_key"}, indent=1), encoding="utf-8")
    os.replace(tmp, ids_file())


def _new_broadcast(yt, privacy):
    start = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return _api(yt.liveBroadcasts().insert(part="snippet,status,contentDetails", body={
        "snippet": {"title": CFG.api["title"], "description": CFG.api["description"][:4900], "scheduledStartTime": start},
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": bool(CFG.api["made_for_kids"])},
        # autoStart: goes live when video arrives. autoStop off: YouTube keeps the broadcast open across short drops.
        "contentDetails": {"enableAutoStart": True, "enableAutoStop": False, "enableDvr": True,
                           "enableEmbed": True, "recordFromStart": True, "latencyPreference": "normal",
                           "monitorStream": {"enableMonitorStream": False}},
    }))


def _video_details(yt, vid, privacy=None):
    """Category, tags, made for kids and the altered or synthetic content flag. Live broadcasts only take these
    through videos.update, and only once the video exists, so this may need a retry once live."""
    v = _api(yt.videos().list(part="snippet,status", id=vid)).get("items", [])
    if not v:
        return "video %s not found yet" % vid
    stt = v[0]["status"]
    body = {"id": vid,
            "snippet": {"title": CFG.api["title"], "description": CFG.api["description"][:4900],
                        "categoryId": str(CFG.api["category_id"]), "tags": list(CFG.api["tags"])},
            "status": {"privacyStatus": privacy or stt.get("privacyStatus", "unlisted"),
                       "embeddable": True, "publicStatsViewable": stt.get("publicStatsViewable", True),
                       "license": stt.get("license", "youtube"),
                       "selfDeclaredMadeForKids": bool(CFG.api["made_for_kids"]),
                       "containsSyntheticMedia": bool(CFG.api["contains_synthetic_media"])}}
    _api(yt.videos().update(part="snippet,status", body=body))
    return "video details set, privacy %s" % body["status"]["privacyStatus"]


def _find_stream(yt, key):
    """The channel's liveStream whose key is `key`, if any."""
    token = None
    while True:
        kw = {"pageToken": token} if token else {}
        r = _api(yt.liveStreams().list(part="id,snippet,cdn,status", mine=True, maxResults=50, **kw))
        for s in r.get("items", []):
            if s.get("cdn", {}).get("ingestionInfo", {}).get("streamName") == key:
                return s
        token = r.get("nextPageToken")
        if not token:
            return None


def setup(privacy=None, quiet=False):
    """Create or repair: a reusable liveStream, a liveBroadcast, and the binding. Returns (ids, stream key).
    If the stream key env var is set, the liveStream with that key is used; otherwise one is created."""
    say = log if quiet else print
    yt = youtube()
    d = load_ids()
    want_privacy = privacy or CFG.api["privacy"]
    env_key = os.environ.get(CFG.stream_key_env, "")
    try:
        stream = None
        if d.get("stream_id"):
            items = _api(yt.liveStreams().list(part="id,snippet,cdn,status", id=d["stream_id"])).get("items", [])
            stream = items[0] if items else None
            if stream and env_key and stream["cdn"]["ingestionInfo"]["streamName"] != env_key:
                stream = None  # the env key changed: look for its stream instead
        if stream is None and env_key:
            stream = _find_stream(yt, env_key)
        if stream is None:
            stream = _api(yt.liveStreams().insert(part="snippet,cdn,contentDetails", body={
                "snippet": {"title": "%s (reusable key)" % CFG.name},
                "cdn": {"ingestionType": "rtmp", "resolution": "variable", "frameRate": "variable"},
                "contentDetails": {"isReusable": True}}))
            say("created liveStream %s" % stream["id"])
        else:
            say("liveStream %s exists" % stream["id"])
        ing = stream["cdn"]["ingestionInfo"]
        key = ing["streamName"]
        _KEYS.add(key)
        d.update({"stream_id": stream["id"], "rtmps": ing.get("rtmpsIngestionAddress", CFG.ingest_url)})
        save_ids(d)
        bc = None
        if d.get("broadcast_id"):
            items = _api(yt.liveBroadcasts().list(part="id,status,contentDetails", id=d["broadcast_id"])).get("items", [])
            if items and items[0]["status"]["lifeCycleStatus"] not in ("complete", "revoked"):
                bc = items[0]
        if bc is None:
            bc = _new_broadcast(yt, want_privacy)
            say("created liveBroadcast %s (%s)" % (bc["id"], want_privacy))
        else:
            say("liveBroadcast %s exists (%s)" % (bc["id"], bc["status"]["lifeCycleStatus"]))
        if bc.get("contentDetails", {}).get("boundStreamId") != stream["id"]:
            _api(yt.liveBroadcasts().bind(id=bc["id"], part="id,contentDetails", streamId=stream["id"]))
            say("bound broadcast to stream")
        d.update({"broadcast_id": bc["id"], "watch_url": "https://www.youtube.com/watch?v=%s" % bc["id"]})
        save_ids(d)
        try:
            say(_video_details(yt, bc["id"]))
        except Exception as e:
            say("could not set video details yet (%s); retried once live" % str(e)[:200])
            d["details_pending"] = True
            save_ids(d)
        say("watch URL: %s" % d["watch_url"])
        return d, key
    except LiveNotEnabled as e:
        say("LIVE STREAMING IS NOT ENABLED on this channel. Enable it in YouTube Studio; the first time can take "
            "about 24 hours. API said: %s" % e)
        raise


def status():
    d = load_ids()
    print("IDs file: %s" % ("present" if d else "missing (run: radio247.py setup)"))
    if not d:
        return
    yt = youtube()
    s = _api(yt.liveStreams().list(part="id,status", id=d["stream_id"])).get("items", [])
    b = _api(yt.liveBroadcasts().list(part="id,status,contentDetails", id=d.get("broadcast_id", ""))).get("items", [])
    print("liveStream %s: %s" % (d["stream_id"], s[0]["status"] if s else "not found"))
    if b:
        print("liveBroadcast %s: %s, privacy %s, bound %s" % (b[0]["id"], b[0]["status"]["lifeCycleStatus"],
              b[0]["status"]["privacyStatus"], b[0]["contentDetails"].get("boundStreamId") == d["stream_id"]))
    else:
        print("liveBroadcast: not found")
    print("watch URL: %s" % d.get("watch_url"))


def keep_broadcast():
    """While live (every check_hours): make sure a broadcast is still bound to the stream, recreate it if YouTube
    ended it, set the configured privacy once it is actually live, and finish the video details."""
    try:
        yt = youtube()
        d = load_ids()
        b = _api(yt.liveBroadcasts().list(part="id,status,contentDetails", id=d.get("broadcast_id", ""))).get("items", [])
        if not b or b[0]["status"]["lifeCycleStatus"] in ("complete", "revoked"):
            log("broadcast ended on YouTube; creating a new one on the same stream key")
            setup(quiet=True)
            return
        want = CFG.api["privacy"]
        life, priv = b[0]["status"]["lifeCycleStatus"], b[0]["status"]["privacyStatus"]
        if life == "live" and (priv != want or d.get("details_pending")):
            log(_video_details(yt, b[0]["id"], privacy=want))
            d.pop("details_pending", None)
            save_ids(d)
        log("broadcast %s is %s (%s): %s" % (b[0]["id"], life, priv, d.get("watch_url")))
    except LiveNotEnabled:
        log("YouTube says live streaming is not enabled on the channel; enable it in YouTube Studio")
    except SystemExit as e:
        log(str(e))
    except Exception as e:
        log("broadcast check failed (will retry): %s" % redact(str(e))[:300])


# ---------- modes ----------

def single_instance():
    """Hold an OS lock on a file in work_dir for the life of the process. The OS drops it if the process dies,
    so a stale lock file never blocks a restart."""
    f = open(CFG.work_dir / "radio247.lock", "a+")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log("another radio247.py is already running with this work_dir; exiting")
        sys.exit(0)
    return f


def paused():
    return bool(CFG.pause_file and CFG.pause_file.exists())


def make_visuals(work, height):
    if CFG.background_video:
        if not CFG.background_video.exists():
            raise SystemExit("background_video not found: %s" % CFG.background_video)
        return LoopVisuals(work, height)
    return Visuals(work, height)


def get_target():
    """(ingest base URL, stream key) or (None, None) if not ready yet."""
    env_key = os.environ.get(CFG.stream_key_env, "")
    if not CFG.api["enabled"]:
        if not env_key:
            raise SystemExit("set the %s environment variable to your stream key" % CFG.stream_key_env)
        _KEYS.add(env_key)
        return CFG.ingest_url.rstrip("/"), env_key
    try:
        d = load_ids()
        if d.get("stream_id") and d.get("broadcast_id"):
            # already set up: just read the key back from the liveStream (1 quota unit); keep_broadcast repairs
            items = _api(youtube().liveStreams().list(part="id,cdn", id=d["stream_id"])).get("items", [])
            key = items[0]["cdn"]["ingestionInfo"]["streamName"] if items else ""
            if key and (not env_key or key == env_key):
                _KEYS.add(key)
                return (d.get("rtmps") or CFG.ingest_url).rstrip("/"), key
        d, key = setup(quiet=True)  # creates or repairs the stream and broadcast
        return (d.get("rtmps") or CFG.ingest_url).rstrip("/"), key
    except LiveNotEnabled:
        return None, None
    except SystemExit:
        raise
    except Exception as ex:
        log("setup failed (will retry): %s" % redact(str(ex))[:300])
        if env_key:  # the API is down but we still know the key: stream anyway
            _KEYS.add(env_key)
            return CFG.ingest_url.rstrip("/"), env_key
        return None, None


def serve():
    lockf = single_instance()  # noqa: F841 (held for the life of the process)
    height = 720 if int(CFG.resolution) <= 720 else 1080
    log("%s starting (%dp)" % (CFG.name, height))
    pl = Playlist(persist=True)
    vis = make_visuals(CFG.work_dir / "overlay", height)
    vis.start()
    feeder = Feeder(pl, vis)
    try:
        import psutil
        if os.name == "nt":
            psutil.Process().nice(psutil.ABOVE_NORMAL_PRIORITY_CLASS)  # the audio feeder is the stream's clock
    except Exception as e:
        log("could not raise priority: %s" % e)
    backoff, said, quick_fails = 5, "", 0
    while True:
        if paused():
            if said != "paused":
                log("pause file exists; waiting (checks every minute)")
                said = "paused"
            time.sleep(60)
            continue
        primary, key = get_target()
        if not key:
            if said != "nokey":
                log("no stream yet (live streaming not enabled on the channel?); retrying every 30 min")
                said = "nokey"
            time.sleep(1800)
            continue
        said = ""
        backup = backup_url(primary) if CFG.backup_ingest else None
        # two quick failures in a row while the network looks fine: try the backup ingest, every second try
        base = backup if backup and quick_fails >= 2 and quick_fails % 2 == 0 else primary
        out = base + "/" + key
        log("going live%s" % (" (backup ingest)" if base != primary else ""))

        timers = {"yt": time.monotonic() + 120, "pause": time.monotonic() + 30}  # first API check after 2 min

        def should_stop():
            now = time.monotonic()
            if CFG.api["enabled"] and now >= timers["yt"]:
                timers["yt"] = now + float(CFG.api["check_hours"]) * 3600
                threading.Thread(target=keep_broadcast, daemon=True).start()
            if now >= timers["pause"]:
                timers["pause"] = now + 30
                if paused():
                    log("pause file appeared; stopping the stream")
                    return True
            return False

        reason, up = Session(feeder, vis, out, height).run(should_stop)
        log("stream ended after %d s: %s" % (up, reason))
        if reason == "stopped":
            continue
        host = re.sub(r"^\w+://([^/?]+).*", r"\1", primary)
        if up > 60:
            # A long session that dropped: often the connection was reset and DNS keeps failing for a while
            # afterwards, so instant retries fail. Wait 15 s, then for the network.
            quick_fails, backoff = 0, 5
            log("network after the drop: %s; retrying in 15 s" % net_status(host))
            time.sleep(15)
        waited = 0
        while net_status(host) != "ok" and waited < 1800:
            if waited == 0:
                log("network not ready (%s); waiting for it" % net_status(host))
            time.sleep(5)
            waited += 5
        if waited:
            log("network back after %d s" % waited)
        elif up <= 60:
            # failed fast with the network fine: back off, and every second try use the backup ingest
            quick_fails += 1
            backoff = min(backoff * 2, 120)
            log("reconnecting in %d s" % backoff)
            time.sleep(backoff)


def dry_run(seconds=120, track_seconds=45, height=1080):
    out_dir = CFG.work_dir / "dryrun"
    out_dir.mkdir(exist_ok=True)
    out = out_dir / ("dryrun-%s.flv" % dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
    pl = Playlist(persist=False)
    vis = make_visuals(CFG.work_dir / "overlay-dryrun", height)
    vis.start()
    feeder = Feeder(pl, vis, cap=track_seconds)
    sess = Session(feeder, vis, str(out), height, seconds=seconds, minute_stats=True)
    log("dry run: %d s to %s, tracks capped at %d s" % (seconds, out, track_seconds))
    reason, up = sess.run()
    log("dry run finished after %d s (%s); %d track changes" % (up, reason, feeder.changes))
    print(out)
    return out


def show_next(n=20):
    pl = Playlist(persist=False)
    try:
        real = json.loads((CFG.work_dir / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        real = {}
    played, last, last_path = set(real.get("played", [])), real.get("last_album"), real.get("last_path")
    for i in range(n):
        t, fresh = pl.peek(played, last, last_path)
        if fresh:
            played = set()
        played.add(t["path"])
        last, last_path = t["album_key"], t["path"]
        describe(t)
        print("%2d. %s" % (i + 1, " | ".join(x for x in (fill(CFG.line1_template, t), fill(CFG.line2_template, t)) if x)))


def main(argv):
    ap = argparse.ArgumentParser(description="A folder of music as one 24/7 live stream")
    ap.add_argument("cmd", nargs="?", default="serve", choices=["serve", "next", "auth", "setup", "status"])
    ap.add_argument("n", nargs="?", type=int, default=20)
    ap.add_argument("-c", "--config", default="station.toml")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--seconds", type=int, default=120)
    ap.add_argument("--track-seconds", type=int, default=45)
    a = ap.parse_args(argv)
    global CFG
    CFG = Config(a.config)
    if a.dry_run:
        return dry_run(a.seconds, a.track_seconds, 720 if int(CFG.resolution) <= 720 else 1080)
    if a.cmd in ("auth", "setup", "status") and not CFG.api["enabled"]:
        raise SystemExit("set youtube_api.enabled = true in the config first")
    if a.cmd == "auth":
        return auth()
    if a.cmd == "setup":
        try:
            setup()
        except LiveNotEnabled:
            raise SystemExit(2)
        return
    if a.cmd == "status":
        return status()
    if a.cmd == "next":
        return show_next(a.n)
    try:
        serve()
    except Exception as e:
        log("crashed: %r" % e)
        raise


if __name__ == "__main__":
    main(sys.argv[1:])
