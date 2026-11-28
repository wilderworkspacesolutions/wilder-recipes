# cdp-lite

A zero-dependency Chrome DevTools Protocol driver for Node 22+, in one file (`cdp.mjs`).

## What it solves

You want a quick smoke test of a web page or an Electron app: launch it, run some JavaScript in it,
take screenshots, and fail if the console shows errors. Puppeteer and Playwright do this, but they
download browsers and pull in many packages. This uses the Chrome or Electron you already have,
plus Node's built-in `fetch` and `WebSocket`.

## Why this way

- **Throwaway profile.** Every launch gets a fresh temp `--user-data-dir` (deleted on close), so tests
  never touch your real browser profile, cookies or an app's real save data.
- **Screenshots that cannot hang.** A window that is not painting never answers
  `Page.captureScreenshot`, so each shot has a timeout and retries.
- **Clean shutdown.** Close asks the page to close, waits, then kills the whole process tree
  (`taskkill /T /F` on Windows, SIGTERM then SIGKILL plus `pkill -P` elsewhere). Leftover helper
  processes otherwise keep the profile locked and the next launch exits straight away.

## Requirements (all free)

- Node.js 22 or newer (global `WebSocket`).
- Any Chromium-based exe: Chrome, Edge, Chromium, or an Electron app.

## Setup

Copy `cdp.mjs` into your project (or install this folder). No `npm install` needed.

```sh
node example.mjs https://example.com/
node example.mjs https://example.com/ "C:/Program Files/Google/Chrome/Application/chrome.exe"
```

## Usage

```js
import { launch } from "./cdp.mjs";

const app = await launch({
  exe: process.env.CHROME_PATH,      // or your Electron app's exe
  url: "http://localhost:5173/",      // omit for Electron apps that open their own window
  match: /localhost:5173/,            // which page target to attach to
  outDir: "test-output/shots",
});
try {
  const title = await app.s.eval("document.title");
  await app.s.eval("document.querySelector('button.start').click()");
  await app.s.shot("after-start");    // writes test-output/shots/after-start.png
  if (app.s.console.length) throw new Error("console errors:\n" + app.s.console.join("\n"));
} finally {
  await app.close();
}
```

`app.s` also has `send(method, params)` for any raw CDP command, for example
`app.s.send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true })`.

## Options

`launch({...})`

| Option | Default | Meaning |
| --- | --- | --- |
| `exe` | required | Browser or Electron executable |
| `url` | none | URL passed as the last argument |
| `match` | any non-blank page | RegExp or substring of the target URL, or `(target) => boolean` |
| `port` | `9333` | Remote debugging port (use different ports for parallel runs) |
| `userData` | new temp folder | Profile folder. If you pass one, it is kept after close |
| `outDir` | `cdp-shots` | Screenshot folder |
| `args` | `[]` | Extra flags, e.g. `--window-size=1280,800`, `--headless=new` |
| `env` | `{}` | Extra environment variables for the child |
| `mute` | `true` | Adds `--mute-audio` |
| `timeoutMs` | `60000` | How long to wait for a matching page |

`session(wsUrl, { outDir, shotTimeoutMs = 6000, shotTries = 3 })` attaches to an already running target.

`console` collects `error` and `warning` console calls and uncaught exceptions (each cut to 300 chars).
Only messages after attaching are seen; reload the page if you need errors from the very first load.

## Limitations

- Attaches to one page target. Workers, iframes in other processes and new windows need their own `session()`.
- No auto-waiting or selectors like Playwright: you write the waits (`eval` + `sleep`).
- The remote debugging port is open to any local process while the browser runs. Use it on dev machines only.
- `eval` returns values by JSON, so DOM nodes and functions come back as `undefined`.

Licence: MIT (see repo root)
