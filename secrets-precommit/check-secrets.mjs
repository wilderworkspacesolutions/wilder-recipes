#!/usr/bin/env node
// Pre-commit safety check for game projects. Blocks (exit 1) on secrets and forbidden files; warns on the rest.
// Usage: node check-secrets.mjs [--all] [--config path] [--dir path] [file ...]
//   (no files)  scan staged files (git diff --cached)
//   --all       scan every tracked file
//   file ...    scan just these paths (handy for testing without git)
//   --config    JSON config (default: .secrets-check.json in the current folder, if present)
import { execSync } from "node:child_process";
import { readFileSync, existsSync, readdirSync, statSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const argv = process.argv.slice(2);
const flag = (name) => { const i = argv.indexOf(name); if (i < 0) return null; const v = argv[i + 1]; argv.splice(i, 2); return v; };
const all = argv.includes("--all"); if (all) argv.splice(argv.indexOf("--all"), 1);
const configPath = flag("--config") || ".secrets-check.json";
const dir = flag("--dir");
if (dir) process.chdir(dir);

// ---- config -------------------------------------------------------------------------------------
// {
//   "allow":        ["regex", ...]   paths never blocked by name rules (e.g. "^assets/demo\\.env\\.example$")
//   "deny":         [["regex", "reason"], ...]   extra forbidden path rules
//   "secrets":      [["regex", "reason"], ...]   extra content rules
//   "skipContent":  ["regex", ...]   paths whose content is not scanned
//   "emailAllow":   ["regex", ...]   emails that never warn (e.g. your public support address)
//   "disable":      ["reason substring", ...]   turn off built-in rules whose reason contains this
//   "maxBytes":     3000000
// }
let cfg = {};
if (existsSync(configPath)) cfg = JSON.parse(readFileSync(configPath, "utf8"));
const rx = (s, f = "i") => (s instanceof RegExp ? s : new RegExp(s, f));
const off = (why) => (cfg.disable || []).some((d) => why.toLowerCase().includes(String(d).toLowerCase()));

// The tracked-file list can outgrow the 1 MB default, so allow 64 MB.
const sh = (c) => execSync(c, { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"], maxBuffer: 64 * 1024 * 1024 });
const walk = (p) => (statSync(p).isDirectory() ? readdirSync(p).flatMap((n) => (n === ".git" || n === "node_modules" ? [] : walk(path.join(p, n)))) : [p]);
const files = (argv.length
  ? argv.flatMap((p) => (existsSync(p) ? walk(p) : [p]))
  : sh(all ? "git ls-files" : "git diff --cached --name-only --diff-filter=ACMR").split(/\r?\n/)
).filter(Boolean).map((f) => f.replace(/\\/g, "/"));

const blocks = [], warns = [];

// ---- forbidden file names / paths (block) ---------------------------------------------------------
const forbiddenName = [
  [/(^|\/)ssfn\w*$/i, "Steam cached login file (ssfn*)"],
  [/(^|\/)(config|loginusers)\.vdf$/i, "Steam / steamcmd login or config file"],
  [/(^|\/)steam_appid\.txt$/i, "steam_appid.txt (keep it local; commit a .example instead)"],
  [/(^|\/)\.env(\..+)?$/i, ".env file"],
  [/(^|\/)\.dev\.vars$/i, "Cloudflare .dev.vars file"],
  [/(^|\/)(id_rsa|id_ed25519|id_ecdsa)$/i, "SSH private key"],
  [/\.(pfx|pem|key|p12|jks|keystore|mobileprovision)$/i, "certificate / private key / signing keystore"],
  [/(^|\/)(credentials|service-account|client_secret)[^/]*\.json$/i, "cloud credentials JSON"],
  [/(^|\/)\.npmrc$/i, ".npmrc (often holds an auth token)"],
  [/\.(exe|dll|so|dylib|pdb)$/i, "binary build output"],
  [/(^|\/)(dist|build|Builds?)\//, "build output folder"],
  ...(cfg.deny || []).map(([re, why]) => [rx(re), why]),
].filter(([, why]) => !off(why));
const allow = [/\.example$/i, /\.sample$/i, ...(cfg.allow || []).map((s) => rx(s))];

for (const f of files) {
  if (allow.some((re) => re.test(f))) continue;
  for (const [re, why] of forbiddenName) if (re.test(f)) blocks.push(`${f}: ${why}`);
}

// ---- secret literals in content (block) -----------------------------------------------------------
const secretPatterns = [
  [/STEAM_PASSWORD\s*[=:]\s*["']?(?!\s*["']?$)(?!%|\$|process\.env|<|your)[^\s"']{3,}/i, "literal STEAM_PASSWORD value"],
  [/\+login\s+\S+\s+(?!%|\$)[^\s+"]{3,}/i, "steamcmd +login with inline password"],
  [/-----BEGIN (RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----/, "private key block"],
  [/\b(sk|ghp|gho|ghs|ghu|xox[bpa])[-_][A-Za-z0-9_-]{20,}/, "API token pattern"],
  [/\bgithub_pat_[A-Za-z0-9_]{40,}/, "GitHub fine-grained token"],
  [/\bAKIA[0-9A-Z]{16}\b/, "AWS access key id"],
  [/\bAIza[0-9A-Za-z_-]{35}\b/, "Google API key"],
  [/client_secret["']?\s*[:=]\s*["'][^"']{8,}/i, "client_secret literal"],
  [/https:\/\/discord(app)?\.com\/api\/webhooks\/\d+\/[\w-]{20,}/i, "Discord webhook URL"],
  ...(cfg.secrets || []).map(([re, why]) => [rx(re), why]),
].filter(([, why]) => !off(why));
const emailRe = /[\w.+-]+@[\w-]+\.[\w.-]+/g;
const phoneRe = /\b\(?\d{3}\)?[-. ]\d{3}[-. ]\d{4}\b/g;
const emailOk = [/@(example\.(com|org|net)|test\.com|noreply|users\.noreply\.github\.com)/i, ...(cfg.emailAllow || []).map((s) => rx(s))];
const skipContent = [/\.(png|jpg|jpeg|gif|webp|ico|psd|mp3|ogg|wav|mp4|webm|zip|7z|woff2?|ttf|otf|pdf|unitypackage|uasset)$/i, ...(cfg.skipContent || []).map((s) => rx(s))];
const self = path.relative(process.cwd(), fileURLToPath(import.meta.url)).replace(/\\/g, "/");
const maxBytes = cfg.maxBytes || 3_000_000;

for (const f of files) {
  if (!existsSync(f) || skipContent.some((re) => re.test(f))) continue;
  if (f === self) continue;   // this file contains the patterns themselves
  let t; try { t = readFileSync(f, "utf8"); } catch { continue; }
  if (t.length > maxBytes) continue;
  for (const [re, why] of secretPatterns) if (re.test(t)) blocks.push(`${f}: ${why}`);
  const emails = [...new Set((t.match(emailRe) || []).filter((e) => !emailOk.some((re) => re.test(e)) && !/^[^@]+@\d/.test(e)))];
  if (emails.length) warns.push(`${f}: email address(es): ${emails.slice(0, 3).join(", ")}`);
  const phones = (t.match(phoneRe) || []).filter((p) => !/555[-. ]01\d\d/.test(p));
  if (phones.length) warns.push(`${f}: phone number(s)`);
}

// ---- tracked but ignored (warn) -------------------------------------------------------------------
if (!argv.length) {
  try {
    for (const f of sh("git ls-files -ci --exclude-standard").split(/\r?\n/).filter(Boolean))
      warns.push(`${f}: tracked but matches .gitignore`);
  } catch {}
}

for (const w of warns) console.warn(`  warn: ${w}`);
if (blocks.length) {
  console.error("\nCommit blocked by safety check:");
  for (const b of blocks) console.error(`  BLOCK: ${b}`);
  console.error("\nFix or unstage these files, then commit again.\n");
  process.exit(1);
}
console.log(`Safety check passed (${files.length} files${warns.length ? `, ${warns.length} warning(s)` : ""}).`);
