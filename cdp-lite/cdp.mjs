// cdp-lite: a zero-dependency Chrome DevTools Protocol driver for Node 22+ (uses the built-in fetch and WebSocket).
// Launches a Chrome, Edge, Chromium or Electron exe with a remote debugging port and a throwaway profile,
// attaches to a page, and gives you eval, screenshots and collected console errors. Dev tool, not for production.
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/**
 * Launch `exe` and attach to the first page target whose URL matches `match`.
 *
 * @param {object} o
 * @param {string} o.exe          Path to chrome.exe / msedge / chromium / your Electron app.
 * @param {string} [o.url]        URL to open (passed as the last argument). Omit for Electron apps that open their own window.
 * @param {RegExp|string|function} [o.match]  Which page to attach to: regex or substring of the target URL,
 *                                or a function (target) => boolean. Default: any page that is not about:blank or devtools.
 * @param {number} [o.port=9333]  Remote debugging port.
 * @param {string} [o.userData]   Profile folder. Default: a new temp folder, deleted on close().
 * @param {string} [o.outDir]     Where shot() writes PNGs. Default: ./cdp-shots
 * @param {string[]} [o.args]     Extra command line flags.
 * @param {object} [o.env]        Extra environment variables for the child process.
 * @param {boolean} [o.mute=true] Pass --mute-audio.
 * @param {number} [o.timeoutMs=60000] How long to wait for the page to appear.
 */
export async function launch({
  exe, url, match, port = 9333, userData, outDir = "cdp-shots", args = [], env = {}, mute = true, timeoutMs = 60000,
} = {}) {
  if (!exe) throw new Error("launch: exe is required");
  const tempProfile = !userData;
  userData = userData || fs.mkdtempSync(path.join(os.tmpdir(), "cdp-lite-"));
  fs.mkdirSync(userData, { recursive: true });
  const test = pageMatcher(match);

  const flags = [`--remote-debugging-port=${port}`, `--user-data-dir=${userData}`, "--no-first-run", "--no-default-browser-check"];
  if (mute) flags.push("--mute-audio");
  const proc = spawn(exe, [...flags, ...args, ...(url ? [url] : [])], {
    env: { ...process.env, ...env },
    stdio: ["ignore", "pipe", "pipe"],
  });
  const log = [];
  proc.stdout.on("data", (d) => log.push(String(d)));
  proc.stderr.on("data", (d) => log.push(String(d)));
  let exited = null;
  proc.on("exit", (c) => (exited = c ?? "signal"));
  proc.on("error", (e) => { exited = "error"; log.push(String(e)); });

  let page = null;
  for (const end = Date.now() + timeoutMs; Date.now() < end && !page;) {
    await sleep(500);
    // Chrome exits right away (code 0) when another instance already holds the profile.
    if (exited !== null) throw new Error("exited early " + exited + "\n" + log.join("").slice(-2000));
    try {
      const list = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
      page = list.find((t) => t.type === "page" && test(t));
    } catch {}
  }
  if (!page) { await kill(proc); throw new Error("no matching page\n" + log.join("").slice(-2000)); }
  const s = await session(page.webSocketDebuggerUrl, { outDir });

  return {
    proc, log, s, port, page, userData, exited: () => exited,
    async close() {
      try { await s.eval("window.close()"); } catch {}
      s.close();
      for (let i = 0; i < 20 && exited === null; i++) await sleep(500);
      // Kill the whole tree: helper processes left behind hold the profile lock and the next launch exits early.
      if (exited === null) await kill(proc);
      await sleep(1500);
      if (tempProfile) { try { fs.rmSync(userData, { recursive: true, force: true, maxRetries: 5, retryDelay: 500 }); } catch {} }
    },
  };
}

function pageMatcher(match) {
  if (typeof match === "function") return match;
  if (match instanceof RegExp) return (t) => match.test(t.url);
  if (typeof match === "string") return (t) => t.url.includes(match);
  return (t) => !/^(about:blank|devtools:|chrome-extension:)/.test(t.url);
}

/** Kill a process and its children: taskkill /T on Windows, process group or plain SIGKILL elsewhere. */
export async function kill(proc) {
  if (!proc || proc.exitCode !== null) return;
  if (process.platform === "win32") {
    await new Promise((r) => {
      try { spawn("taskkill", ["/PID", String(proc.pid), "/T", "/F"], { stdio: "ignore" }).on("exit", r).on("error", () => { proc.kill(); r(); }); }
      catch { proc.kill(); r(); }
    });
    return;
  }
  try { proc.kill("SIGTERM"); } catch {}
  for (let i = 0; i < 10 && proc.exitCode === null; i++) await sleep(300);
  if (proc.exitCode === null) {
    // Chrome children usually die with the parent; pkill catches stragglers that still hold the profile.
    try { spawn("pkill", ["-KILL", "-P", String(proc.pid)], { stdio: "ignore" }).on("error", () => {}); } catch {}
    try { proc.kill("SIGKILL"); } catch {}
  }
}

/**
 * Open a CDP session on a target's webSocketDebuggerUrl.
 * Returns { send, eval, shot, console, close }. `console` collects errors, warnings and uncaught exceptions.
 */
export async function session(wsUrl, { outDir = "cdp-shots", shotTimeoutMs = 6000, shotTries = 3 } = {}) {
  const ws = new WebSocket(wsUrl);
  await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
  let id = 0;
  const pending = new Map();
  const console_ = [];
  ws.onmessage = (m) => {
    const msg = JSON.parse(m.data);
    if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id); }
    else if (msg.method === "Runtime.exceptionThrown") console_.push("EXC " + (msg.params.exceptionDetails.exception?.description || msg.params.exceptionDetails.text).slice(0, 300));
    else if (msg.method === "Runtime.consoleAPICalled" && ["error", "warning"].includes(msg.params.type))
      console_.push(msg.params.type + " " + msg.params.args.map((a) => a.value ?? a.description ?? "").join(" ").slice(0, 300));
  };
  ws.onclose = () => { for (const r of pending.values()) r({ error: { message: "socket closed" } }); pending.clear(); };
  const send = (method, params = {}) => new Promise((r) => {
    if (ws.readyState !== WebSocket.OPEN) return r({ error: { message: "socket closed" } });
    const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params }));
  });
  await send("Runtime.enable");
  await send("Page.enable");
  fs.mkdirSync(outDir, { recursive: true });

  return {
    send, console: console_,
    /** Evaluate an expression in the page (promises are awaited) and return its JSON value. */
    async eval(expr) {
      const r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
      if (r.error) throw new Error(r.error.message);
      if (r.result?.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || r.result.exceptionDetails.text);
      return r.result?.result?.value;
    },
    /** Save a PNG to outDir/<name>.png. Returns the path, or null if the window never answered. */
    async shot(name) {
      // A window that isn't painting never answers; retry with a timeout instead of hanging the run.
      let r = null;
      for (let i = 0; i < shotTries && !r?.result?.data; i++) r = await Promise.race([send("Page.captureScreenshot", { format: "png" }), sleep(shotTimeoutMs).then(() => null)]);
      if (!r?.result?.data) return null;
      const file = path.join(outDir, name + ".png");
      fs.writeFileSync(file, Buffer.from(r.result.data, "base64"));
      return file;
    },
    close() { try { ws.close(); } catch {} },
  };
}
