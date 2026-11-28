// Game high scores: one small Cloudflare Worker + D1 database for any number of browser games (free tier).
//
//   GET  /scores/:game?mode=m        top 10 for one game mode: {game, mode, rows:[{name, score, at}]}
//   POST /scores/:game               {mode, player, name, score} -> {counted, best, rank, rows}
//                                    Keeps each player's best score per mode.
//
// Scores come from the player's browser, so this is a friendly leaderboard, not a cheat-proof one.
// Guards: known games and modes only, a score ceiling, a name filter, and a daily post limit per hashed IP.
//
// Environment (see wrangler.example.toml):
//   DB               D1 binding (required)
//   SALT             Worker secret used to hash IPs (required; `wrangler secret put SALT`)
//   ALLOWED_ORIGINS  comma-separated list of origins allowed by CORS, e.g. "https://example.com"
//   ALLOWED_ORIGIN_PATTERNS  optional comma-separated regexes for whole families of origins
//   ALLOW_LOCALHOST  "1" to also allow http://localhost:<port> and http://127.0.0.1:<port> (for dev)

// Edit this to list your own games. Each game has fixed modes, optional daily boards
// ("daily-YYYY-MM-DD", accepted for yesterday, today and tomorrow) and a score ceiling.
const GAMES = {
  "example-game": { modes: ["easy", "normal", "hard"], daily: true, max: 2000000 },
};
const NAME_RE = /^[\p{L}\p{N} _.\-']{2,16}$/u;
// A small, deliberately blunt blocklist. Matching is done on the name with everything but a-z removed,
// so it catches spacing tricks but will also reject some innocent names. Tune it for your audience.
const BLOCK = ["fuck", "shit", "cunt", "nigg", "fag", "rape", "nazi", "hitler", "porn", "sex", "dick", "cock", "pussy", "whore", "slut", "kike", "spic", "retard", "twat", "wank"];
const PLAYER_RE = /^[a-zA-Z0-9_-]{12,64}$/;
const DAILY_RE = /^daily-([0-9]{4}-[0-9]{2}-[0-9]{2})$/;
const TOP = 10;
const POSTS_PER_DAY = 40;

function list(value) {
  return String(value || "").split(",").map((s) => s.trim()).filter(Boolean);
}

function cors(env, req) {
  const origin = req.headers.get("Origin") || "";
  const allowed = list(env.ALLOWED_ORIGINS);
  const patterns = list(env.ALLOWED_ORIGIN_PATTERNS).map((p) => new RegExp(p));
  const ok =
    allowed.includes(origin) ||
    patterns.some((re) => re.test(origin)) ||
    (env.ALLOW_LOCALHOST === "1" && /^http:\/\/(localhost|127\.0\.0\.1):\d+$/.test(origin));
  return {
    // Unknown origins get the first allowed origin back, so the browser blocks them.
    "Access-Control-Allow-Origin": ok ? origin : allowed[0] || "null",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
    Vary: "Origin",
  };
}

function json(data, status, headers, cache) {
  return new Response(JSON.stringify(data), {
    status: status || 200,
    headers: { "content-type": "application/json", "cache-control": cache || "no-store", ...headers },
  });
}

async function sha(text) {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("").slice(0, 32);
}

export function cleanName(raw) {
  const name = String(raw || "").trim().replace(/\s+/g, " ");
  if (!NAME_RE.test(name)) return null;
  const flat = name.toLowerCase().replace(/[^a-z]/g, "");
  if (BLOCK.some((w) => flat.includes(w))) return null;
  return name;
}

export function validMode(game, mode, now = Date.now()) {
  const g = GAMES[game];
  if (!g) return false;
  if (g.modes.includes(mode)) return true;
  const m = g.daily && DAILY_RE.exec(mode);
  if (!m) return false;
  // Daily boards only for yesterday, today and tomorrow (players' time zones differ).
  const d = Date.parse(m[1] + "T12:00:00Z");
  return !isNaN(d) && Math.abs(d - now) < 2 * 86400000;
}

async function top(env, game, mode) {
  const { results } = await env.DB.prepare(
    "SELECT name, score, at FROM game_scores WHERE game = ? AND mode = ? ORDER BY score DESC, at ASC LIMIT ?"
  ).bind(game, mode, TOP).all();
  return results;
}

export default {
  async fetch(req, env) {
    const h = cors(env, req);
    if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: h });
    const url = new URL(req.url);
    const parts = url.pathname.replace(/^\/+|\/+$/g, "").split("/");

    try {
      if (parts[0] === "scores" && parts[1] && Object.hasOwn(GAMES, parts[1])) {
        const game = parts[1];

        if (req.method === "GET") {
          const mode = url.searchParams.get("mode") || "";
          if (!validMode(game, mode)) return json({ error: "bad mode" }, 400, h);
          return json({ game, mode, rows: await top(env, game, mode) }, 200, h, "public, max-age=15");
        }

        if (req.method === "POST") {
          // No default salt on purpose: a public default would make the IP hashes guessable.
          if (!env.SALT) return json({ error: "server not configured" }, 500, h);
          const body = await req.json().catch(() => ({}));
          const mode = String(body.mode || "");
          const player = String(body.player || "");
          const score = Number(body.score);
          const name = cleanName(body.name);
          if (!validMode(game, mode) || !PLAYER_RE.test(player)) return json({ error: "bad request" }, 400, h);
          if (!Number.isInteger(score) || score < 1 || score > GAMES[game].max) return json({ error: "bad score" }, 400, h);
          if (!name) return json({ error: "Pick a name of 2 to 16 letters or numbers (keep it friendly)." }, 400, h);

          // The IP is never stored: only a salted hash that changes every day.
          const day = new Date().toISOString().slice(0, 10);
          const ip = await sha((req.headers.get("CF-Connecting-IP") || "") + day + env.SALT);
          const seen = await env.DB.prepare("SELECT n FROM ip_posts WHERE day = ? AND ip = ?").bind(day, ip).first();
          if (seen && seen.n >= POSTS_PER_DAY) return json({ error: "That's a lot of games today. Try again tomorrow." }, 429, h);

          const at = new Date().toISOString();
          const existing = await env.DB.prepare("SELECT score FROM game_scores WHERE game = ? AND mode = ? AND player = ?")
            .bind(game, mode, player).first();
          const counted = !existing || score > existing.score;
          const stmts = [
            env.DB.prepare("INSERT INTO ip_posts (day, ip, n) VALUES (?, ?, 1) ON CONFLICT(day, ip) DO UPDATE SET n = n + 1").bind(day, ip),
          ];
          if (counted) {
            stmts.push(env.DB.prepare(
              "INSERT INTO game_scores (game, mode, player, name, score, at) VALUES (?, ?, ?, ?, ?, ?) " +
              "ON CONFLICT(game, mode, player) DO UPDATE SET name = excluded.name, score = excluded.score, at = excluded.at"
            ).bind(game, mode, player, name, score, at));
          } else {
            // A lower score still updates the name shown for this player.
            stmts.push(env.DB.prepare("UPDATE game_scores SET name = ? WHERE game = ? AND mode = ? AND player = ?").bind(name, game, mode, player));
          }
          await env.DB.batch(stmts);
          const best = counted ? score : existing.score;
          const row = await env.DB.prepare(
            "SELECT COUNT(*) + 1 AS r FROM game_scores WHERE game = ? AND mode = ? AND player != ? AND (score > ? OR (score = ? AND at < (SELECT at FROM game_scores WHERE game = ? AND mode = ? AND player = ?)))"
          ).bind(game, mode, player, best, best, game, mode, player).first();
          return json({ counted, best, rank: row.r, rows: await top(env, game, mode) }, 200, h);
        }
      }
      return json({ error: "not found" }, 404, h);
    } catch (e) {
      return json({ error: "server error" }, 500, h);
    }
  },
};
