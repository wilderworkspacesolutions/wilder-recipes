// Example: open a page in a throwaway Chrome profile, read its title, take a screenshot, report console errors.
// Usage: node example.mjs [url] [path-to-chrome]
//   or set CHROME_PATH. Examples of default install paths:
//   Windows: C:/Program Files/Google/Chrome/Application/chrome.exe
//   macOS:   /Applications/Google Chrome.app/Contents/MacOS/Google Chrome
//   Linux:   /usr/bin/google-chrome
import fs from "node:fs";
import { launch, sleep } from "./cdp.mjs";

const url = process.argv[2] || "https://example.com/";
const guesses = {
  win32: ["C:/Program Files/Google/Chrome/Application/chrome.exe", "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"],
  darwin: ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"],
  linux: ["/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"],
}[process.platform] || [];
const exe = process.argv[3] || process.env.CHROME_PATH || guesses.find((p) => fs.existsSync(p));
if (!exe) { console.error("No browser found. Pass its path as the second argument or set CHROME_PATH."); process.exit(2); }

const app = await launch({
  exe, url,
  // file: and data: URLs have no real origin, so match on the scheme for those.
  match: (t) => { const o = new URL(url).origin; return o === "null" ? t.url.startsWith(new URL(url).protocol) : t.url.startsWith(o); },
  outDir: "cdp-shots",
  args: ["--window-size=1280,800"],
});
try {
  // Wait for the page to finish loading.
  for (let i = 0; i < 40 && (await app.s.eval("document.readyState")) !== "complete"; i++) await sleep(250);
  console.log("title:", await app.s.eval("document.title"));
  await app.s.eval("console.error('demo error from example.mjs')");
  console.log("screenshot:", (await app.s.shot("example")) || "(window did not paint)");
  console.log("console errors:", app.s.console.length ? app.s.console : "none");
} finally {
  await app.close();
}
