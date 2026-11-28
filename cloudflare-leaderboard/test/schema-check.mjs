// Runs the Worker against schema.sql in an in-memory SQLite (node:sqlite, Node 22.5+), through a tiny
// stand-in for the D1 binding. Checks that every query matches the schema and the main rules hold.
// Usage: node test/schema-check.mjs
import { DatabaseSync } from "node:sqlite";
import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
import worker from "../src/index.js";

const db = new DatabaseSync(":memory:");
db.exec(readFileSync(new URL("../schema.sql", import.meta.url), "utf8"));

// Minimal D1 look-alike: prepare().bind().first()/all()/run(), and batch() in a transaction.
const D1 = {
  prepare(sql) {
    const stmt = { sql, args: [] };
    stmt.bind = (...args) => ({ ...stmt, args });
    stmt.first = async function () { return db.prepare(this.sql).get(...this.args) ?? null; };
    stmt.all = async function () { return { results: db.prepare(this.sql).all(...this.args) }; };
    stmt.run = async function () { return db.prepare(this.sql).run(...this.args); };
    return stmt;
  },
  async batch(stmts) {
    db.exec("BEGIN");
    try { for (const s of stmts) db.prepare(s.sql).run(...s.args); db.exec("COMMIT"); }
    catch (e) { db.exec("ROLLBACK"); throw e; }
  },
};
const env = { DB: D1, SALT: "test-salt", ALLOWED_ORIGINS: "https://game.example" };

const call = async (method, path, body, ip = "203.0.113.1", e = env) => {
  const res = await worker.fetch(new Request("https://api.example" + path, {
    method, headers: { "content-type": "application/json", "CF-Connecting-IP": ip, Origin: "https://game.example" },
    body: body ? JSON.stringify(body) : undefined,
  }), e);
  return { status: res.status, body: await res.json(), headers: res.headers };
};
const post = (player, name, score, mode = "normal", ip) => call("POST", "/scores/example-game", { mode, player, name, score }, ip);
const P = (n) => "player-" + String(n).padStart(6, "0");

let r = await post(P(1), "Alice", 100);
assert.equal(r.status, 200); assert.equal(r.body.counted, true); assert.equal(r.body.rank, 1);
r = await post(P(2), "Bob", 200);
assert.equal(r.body.rank, 1);
r = await post(P(1), "Alice B", 50);   // lower score: not counted, name still updated
assert.equal(r.body.counted, false); assert.equal(r.body.best, 100); assert.equal(r.body.rank, 2);
assert.equal(r.body.rows.find((x) => x.score === 100).name, "Alice B");
r = await post(P(3), "Cara", 200);     // tie: earlier score ranks first
assert.equal(r.body.rank, 2);
assert.equal(r.headers.get("Access-Control-Allow-Origin"), "https://game.example");

r = await call("GET", "/scores/example-game?mode=normal");
assert.deepEqual(r.body.rows.map((x) => x.score), [200, 200, 100]);

const today = new Date().toISOString().slice(0, 10);
assert.equal((await post(P(1), "Alice", 5, "daily-" + today)).status, 200);
assert.equal((await post(P(1), "Alice", 5, "daily-2000-01-01")).status, 400, "old daily board");
assert.equal((await post(P(1), "Alice", 5, "nope")).status, 400, "unknown mode");
assert.equal((await post(P(1), "Alice", 2000001)).status, 400, "over the ceiling");
assert.equal((await post(P(1), "x", 5)).status, 400, "name too short");
assert.equal((await post(P(1), "Big Wank", 5)).status, 400, "blocklist");
assert.equal((await call("GET", "/scores/other-game?mode=normal")).status, 404, "unknown game");
assert.equal((await call("POST", "/scores/example-game", { mode: "normal", player: P(9), name: "Dee", score: 1 }, "1.1.1.1", { ...env, SALT: "" })).status, 500, "no salt");

for (let i = 0; i < 40; i++) await post(P(100 + i), "Spammer", 1, "easy", "198.51.100.7");
assert.equal((await post(P(200), "Spammer", 1, "easy", "198.51.100.7")).status, 429, "daily IP limit");

assert.ok(db.prepare("SELECT COUNT(*) AS n FROM ip_posts WHERE ip LIKE '%.%'").get().n === 0, "raw IPs never stored");
console.log("schema check passed");
