"""Minimal headless ComfyUI client, standard library only (Pillow optional).

    from comfy_client import ComfyUI
    with ComfyUI(comfy_dir="/path/to/ComfyUI") as comfy:
        png_bytes = comfy.render(workflow_dict)

On enter: if ComfyUI is not answering at `url`, start it from `comfy_dir` (headless, no browser) and wait for
/system_stats. render() submits an API-format workflow to /prompt, polls /history, downloads the first output image
via /view and deletes ComfyUI's own copy from its output folder. On exit: POST /free to unload models and free VRAM,
then stop the ComfyUI process (and its children) only if this client started it.
"""
import io
import json
import os
import pathlib
import signal
import subprocess
import sys
import time
import urllib.parse
import urllib.request

DEFAULT_URL = "http://127.0.0.1:8188"


def find_python(comfy_dir):
    """Python for ComfyUI: env COMFYUI_PYTHON, else a venv inside comfy_dir, else the current interpreter."""
    if os.environ.get("COMFYUI_PYTHON"):
        return os.environ["COMFYUI_PYTHON"]
    d = pathlib.Path(comfy_dir)
    for rel in ("venv/Scripts/python.exe", ".venv/Scripts/python.exe", "venv/bin/python", ".venv/bin/python",
                "../python_embeded/python.exe"):  # last one: the Windows portable build's folder layout
        p = d / rel
        if p.exists():
            return str(p)
    return sys.executable


def kill_tree(proc):
    """Stop a process and its children. Windows: taskkill /T /F. Elsewhere: SIGTERM the process group, then SIGKILL."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        return
    try:
        pgid = os.getpgid(proc.pid)
        os.killpg(pgid, signal.SIGTERM)
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass


class ComfyUI:
    """Context manager around a local ComfyUI server.

    comfy_dir: ComfyUI install folder (needed to start it and to delete output copies). Falls back to env COMFYUI_DIR.
    url: server URL (env COMFYUI_URL, default http://127.0.0.1:8188).
    python: interpreter that runs ComfyUI's main.py (default: see find_python).
    log_path: where ComfyUI's stdout/stderr go when started here (default: discarded).
    start_timeout: seconds to wait for the server to come up.
    extra_args: more ComfyUI command line flags, e.g. ["--lowvram"].
    """

    def __init__(self, comfy_dir=None, url=None, python=None, log_path=None, start_timeout=180, extra_args=()):
        cd = comfy_dir or os.environ.get("COMFYUI_DIR")
        self.comfy_dir = pathlib.Path(cd) if cd else None
        self.url = (url or os.environ.get("COMFYUI_URL") or DEFAULT_URL).rstrip("/")
        self.python = python
        self.log_path = log_path
        self.start_timeout = start_timeout
        self.extra_args = list(extra_args)
        self.proc = None
        self._log = None

    # ------------------------------------------------------------ HTTP
    def _http(self, path, data=None, timeout=30):
        req = urllib.request.Request(self.url + path, data=json.dumps(data).encode() if data is not None else None,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()

    def is_up(self):
        try:
            self._http("/system_stats", timeout=5)
            return True
        except Exception:
            return False

    # ------------------------------------------------------------ lifecycle
    def __enter__(self):
        if self.is_up():
            return self
        if not self.comfy_dir:
            raise RuntimeError("ComfyUI is not running at %s and no comfy_dir / COMFYUI_DIR was given" % self.url)
        u = urllib.parse.urlparse(self.url)
        cmd = [self.python or find_python(self.comfy_dir), "main.py", "--listen", u.hostname or "127.0.0.1",
               "--port", str(u.port or 8188), "--disable-auto-launch"] + self.extra_args
        self._log = open(self.log_path, "a", encoding="utf-8") if self.log_path else subprocess.DEVNULL
        kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else \
            {"start_new_session": True}  # own process group so kill_tree() can stop children too
        self.proc = subprocess.Popen(cmd, cwd=str(self.comfy_dir), stdout=self._log, stderr=subprocess.STDOUT, **kw)
        t0 = time.time()
        while time.time() - t0 < self.start_timeout:
            if self.is_up():
                return self
            if self.proc.poll() is not None:
                self._close_log()
                raise RuntimeError("ComfyUI exited at startup (code %s)%s" % (
                    self.proc.returncode, "; see " + str(self.log_path) if self.log_path else ""))
            time.sleep(1)
        self.stop()
        raise RuntimeError("ComfyUI did not start within %d s" % self.start_timeout)

    def __exit__(self, *exc):
        self.free()
        self.stop()

    def free(self):
        """Unload models and free VRAM (POST /free)."""
        try:
            self._http("/free", {"unload_models": True, "free_memory": True})
        except Exception:
            pass

    def stop(self):
        """Stop ComfyUI if this client started it."""
        if self.proc:
            kill_tree(self.proc)
            self.proc = None
        self._close_log()

    def _close_log(self):
        if self._log not in (None, subprocess.DEVNULL):
            self._log.close()
        self._log = None

    # ------------------------------------------------------------ jobs
    def submit(self, workflow):
        """Queue an API-format workflow; returns the prompt_id."""
        return json.loads(self._http("/prompt", {"prompt": workflow}))["prompt_id"]

    def wait(self, prompt_id, timeout=900, poll=1.5):
        """Poll /history until the job has output images. Returns the list of image refs."""
        t0 = time.time()
        while time.time() - t0 < timeout:
            hist = json.loads(self._http("/history/" + prompt_id))
            if prompt_id in hist:
                h = hist[prompt_id]
                if h.get("status", {}).get("status_str") == "error":
                    raise RuntimeError("ComfyUI error: %s" % json.dumps(h["status"].get("messages", []))[-600:])
                imgs = [i for o in h.get("outputs", {}).values() for i in o.get("images", [])]
                if imgs:
                    return imgs
            time.sleep(poll)
        raise TimeoutError("render timed out after %d s" % timeout)

    def fetch(self, ref, delete=True):
        """Download one output image (bytes) via /view; optionally delete ComfyUI's copy from its output folder."""
        q = urllib.parse.urlencode({"filename": ref["filename"], "subfolder": ref.get("subfolder", ""),
                                    "type": ref.get("type", "output")})
        data = self._http("/view?" + q, timeout=120)
        if delete and self.comfy_dir and ref.get("type", "output") == "output":
            try:
                (self.comfy_dir / "output" / ref.get("subfolder", "") / ref["filename"]).unlink()
            except OSError:
                pass
        return data

    def render(self, workflow, timeout=900, delete=True):
        """Submit, wait, and return the first output image as bytes."""
        imgs = self.wait(self.submit(workflow), timeout)
        return self.fetch(imgs[0], delete)

    def render_pil(self, workflow, timeout=900, delete=True):
        """Same as render() but returns a PIL RGB image (needs Pillow)."""
        from PIL import Image
        return Image.open(io.BytesIO(self.render(workflow, timeout, delete))).convert("RGB")
