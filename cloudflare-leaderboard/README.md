# cloudflare-leaderboard

Top-10 high score boards for browser games, on one Cloudflare Worker and one D1 (SQLite) database.

## What it solves

Small web games want a "best scores" table without running a server, paying for a backend, or adding
player accounts. This Worker gives every game and mode its own top 10, keeps each player's best score,
and supports daily boards, all inside Cloudflare's free tier.

## Why this way

- **No accounts.** The game makes a random player id once and keeps it in `localStorage`.
  The Worker keeps one row per player per board and only replaces it when the new score is higher.
- **Friendly guards, not anti-cheat.** Known games and modes only, a score ceiling per game,
  a display name regex plus a small word blocklist, and at most 40 posts per IP per day.
- **No raw IPs stored.** The rate limit uses a SHA-256 of IP + date + a secret salt, so the hash
  changes daily and cannot be reversed without the salt.

## Requirements (all free)

- A Cloudflare account (Workers free plan includes D1).
- Node.js 20+ and `wrangler` (installed as a dev dependency, or use `npx wrangler`).
- Node 22.5+ only if you want to run the local schema check (`node:sqlite`).

## Setup and deploy

```sh
npm install
cp wrangler.example.toml wrangler.toml
npx wrangler login
npx wrangler d1 create game-scores        # paste the printed database_id into wrangler.toml
npm run db:remote                         # creates the tables from schema.sql
npx wrangler secret put SALT              # any long random string; there is no default
# edit ALLOWED_ORIGINS in wrangler.toml, and GAMES at the top of src/index.js
npm run deploy
```

Local dev: `npm run db:local`, put `SALT=anything` in a `.dev.vars` file (keep it out of git), then `npm run dev`.

## Usage

```
GET  /scores/:game?mode=normal
  -> { game, mode, rows: [{ name, score, at }] }        (cached 15 s)

POST /scores/:game
  body { mode, player, name, score }
  -> { counted, best, rank, rows }
```

- `player`: 12 to 64 chars of `a-z A-Z 0-9 _ -`. Generate once, e.g. `crypto.randomUUID()`.
- `name`: 2 to 16 letters, digits, spaces, `_ . - '`. A lower score still updates the shown name.
- `score`: integer from 1 to the game's `max`.
- Daily boards: `mode = "daily-YYYY-MM-DD"` (UTC date), accepted for yesterday, today and tomorrow.
- `rank` counts ties by time: whoever reached the score first ranks higher.

```js
const API = "https://game-scores.your-subdomain.workers.dev";
const player = localStorage.player || (localStorage.player = crypto.randomUUID());
const res = await fetch(`${API}/scores/example-game`, {
  method: "POST", headers: { "content-type": "application/json" },
  body: JSON.stringify({ mode: "normal", player, name: "Ada", score: 1234 }),
}).then((r) => r.json());
```

## Options

| Where | Setting | Meaning |
| --- | --- | --- |
| `src/index.js` | `GAMES` | Games, their modes, `daily` on/off and the score ceiling `max` |
| `src/index.js` | `BLOCK`, `NAME_RE` | Name filter |
| `src/index.js` | `TOP`, `POSTS_PER_DAY` | Board size and daily post limit per IP |
| `wrangler.toml` | `ALLOWED_ORIGINS` | Comma-separated exact origins for CORS |
| `wrangler.toml` | `ALLOWED_ORIGIN_PATTERNS` | Optional comma-separated regexes |
| `wrangler.toml` | `ALLOW_LOCALHOST` | `"1"` allows `http://localhost:*` and `http://127.0.0.1:*` |
| secret | `SALT` | Required for POST; the Worker refuses posts without it |

## Testing

`npm run test:schema` runs the Worker against `schema.sql` in an in-memory SQLite with a tiny D1
stand-in, and checks ranking, ties, name updates, daily windows, ceilings, the blocklist and the rate limit.

## Limitations

- **Not cheat-proof.** Scores come from the player's browser. Anyone can post any score up to the
  ceiling with a few lines of script. Use this for friendly boards, not for prizes.
- CORS only stops other websites' pages; it does nothing against scripts or curl.
- The blocklist is small and English-centric, and substring matching rejects some innocent names.
- `ip_posts` grows by one row per IP per day. Delete old rows now and then:
  `DELETE FROM ip_posts WHERE day < date('now', '-7 day');`
- The daily-limit check and the insert are not atomic, so a burst can slightly exceed 40.

Licence: MIT (see repo root)
