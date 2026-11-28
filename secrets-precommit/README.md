# secrets-precommit

A zero-dependency git pre-commit check for game projects. It blocks the commit when staged files
include Steam login files, `.env` files, private keys, API tokens or binaries, and warns about
email addresses and phone numbers.

## What it solves

Game repos collect dangerous files: `steamcmd` leaves `ssfn*` and `config.vdf` files that can log in
as your Steam account, upload scripts end up with a password inline, and build folders full of `.exe`
files get staged by accident. Generic secret scanners often miss the Steam-specific ones. Once pushed,
a secret is public forever, even after you delete it, so the cheapest fix is to never commit it.

## Why this way

- One Node file, no packages, runs in well under a second on staged files.
- Path rules catch files by name; content rules catch secrets pasted into ordinary files.
- `*.example` and `*.sample` files are always allowed, so you can commit `steam_appid.txt.example`
  or `.env.example` as templates.
- Everything is configurable from a small JSON file, without editing the script.

## Requirements (all free)

- Node.js 18 or newer
- git

## Setup

1. Copy `check-secrets.mjs` into your repo, for example as `scripts/check-secrets.mjs`.
2. Install the hook. Plain git (works everywhere, nothing to install):

   ```sh
   cp pre-commit .git/hooks/pre-commit
   chmod +x .git/hooks/pre-commit      # macOS / Linux
   ```

   `.git/hooks` is not committed, so every clone needs this step. To share it, commit a
   `.githooks/pre-commit` and have everyone run `git config core.hooksPath .githooks` once.

3. Optional, with husky (npm projects): `npx husky init`, then put
   `node scripts/check-secrets.mjs` in `.husky/pre-commit`.

4. Run it once over everything already tracked: `node scripts/check-secrets.mjs --all`

## Usage

```sh
node check-secrets.mjs                    # staged files (what the hook runs)
node check-secrets.mjs --all              # every tracked file
node check-secrets.mjs path/to/folder a.txt   # just these paths, no git needed
node check-secrets.mjs --config my.json   # another config file
```

Exit code 1 means blocked; 0 means passed (warnings do not block).
`git commit --no-verify` skips the hook. Do that only when you are sure.

## What it checks

Blocks by path: `ssfn*`, `config.vdf`, `loginusers.vdf`, `steam_appid.txt`, `.env` and `.env.*`,
`.dev.vars`, SSH keys, `.pem .key .pfx .p12 .jks .keystore .mobileprovision`, cloud credentials JSON,
`.npmrc`, `.exe .dll .so .dylib .pdb`, and `dist/ build/ Build/ Builds/` folders.

Blocks by content: a literal `STEAM_PASSWORD=...` (variables like `$STEAM_PASSWORD` or
`process.env...` are fine), `steamcmd +login user password`, private key blocks, common token
shapes (`sk-`, `ghp_`, `github_pat_`, Slack `xox*`, AWS `AKIA...`, Google `AIza...`),
`client_secret` literals and Discord webhook URLs.

Warns: email addresses (except `example.com`, `noreply` and your `emailAllow` list), US-style phone
numbers (except 555-01xx), and tracked files that match `.gitignore`.

## Options

Put a `.secrets-check.json` in the repo root (see `secrets-check.example.json`). All keys are optional;
patterns are JavaScript regexes as strings (case-insensitive), matched against forward-slash paths.

| Key | Meaning |
| --- | --- |
| `allow` | Paths never blocked by path rules |
| `deny` | Extra `[regex, reason]` path rules |
| `secrets` | Extra `[regex, reason]` content rules |
| `skipContent` | Paths whose content is not scanned |
| `emailAllow` | Emails that never warn, e.g. your public support address |
| `disable` | Turn off built-in rules whose reason contains this text, e.g. `"binary"` or `"build output"` |
| `maxBytes` | Skip content scan for bigger files (default 3,000,000) |

## Limitations

- Pattern matching, not a full secret scanner: it will miss secrets with no recognisable shape.
  For deeper scans also run a tool such as gitleaks or trufflehog (both free) in CI.
- Hooks are local and can be skipped with `--no-verify`. Use server-side secret scanning too
  (GitHub push protection is free for public repos).
- It checks the file on disk, not the staged blob, so a partly staged file is scanned as a whole.
- If a secret was already committed, removing the file is not enough: rotate the secret.

Licence: MIT (see repo root)
