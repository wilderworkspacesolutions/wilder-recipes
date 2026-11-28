const test = require("node:test");
const assert = require("node:assert/strict");
const { createTransport, SEND_RELIABLE, SEND_UNRELIABLE } = require("../transport");
const { createEnvelope } = require("../envelope");
const { createNetwork } = require("./fake-steam");

const TYPES = {
  state: { reliable: false, guest: true, host: true }, // frequent position updates
  chat: { reliable: true, guest: true, host: true },
  world: { reliable: true, guest: false, host: true }, // host only
};

// No real timers: tests call poll() by hand.
const noTimer = { setTimer: () => 1, clearTimer: () => {} };

function player(net, id, extra = {}) {
  const events = [];
  const client = net.client(id);
  const t = createTransport({
    client,
    types: TYPES,
    version: 3,
    appTag: "spacewar-demo",
    emit: (kind, data) => events.push({ kind, data }),
    getHello: () => ({ name: "player-" + id }),
    ...noTimer,
    ...extra,
  });
  t.start();
  return { t, client, events, of: (k) => events.filter((e) => e.kind === k).map((e) => e.data) };
}

test("envelope round trip and role checks", () => {
  const env = createEnvelope({ version: 3, types: TYPES });
  const { buf, reliable } = env.encode("world", { tick: 1 }, 7);
  assert.equal(reliable, true);
  assert.deepEqual(env.decode(buf, "host"), { type: "world", seq: 7, payload: { tick: 1 } });
  assert.equal(env.decode(buf, "guest"), null, "guests may not send world");
  assert.equal(env.decode(Buffer.from("not json"), "host"), null);
  assert.equal(createEnvelope({ version: 2, types: TYPES }).decode(buf, "host"), null, "version mismatch");
  assert.throws(() => env.encode("state", { blob: "x".repeat(2000) }, 1), /too large/);
  assert.throws(() => env.encode("nope", null, 1), /unknown packet type/);
});

test("host, join, hello handshake, send reliable and unreliable", async () => {
  const net = createNetwork();
  const host = player(net, 76561190000000001n);
  const guest = player(net, 76561190000000002n);

  const hs = await host.t.host();
  assert.equal(hs.role, "host");
  assert.equal(host.client.localplayer.richPresence.connect, `+lobby ${hs.lobbyId}`);

  const gs = await guest.t.join(hs.lobbyId);
  assert.equal(gs.role, "guest");
  assert.equal(gs.host, hs.me);

  host.t.poll(); // host reads guest hello, admits, replies hello
  assert.equal(host.of("joined").length, 1);
  assert.deepEqual(host.of("joined")[0].payload, { name: "player-76561190000000002" });

  guest.t.poll(); // guest reads host hello
  assert.equal(guest.of("packet")[0].type, "hello");

  host.t.send("world", { tick: 42 });
  host.t.send("state", { x: 1 });
  guest.t.poll();
  const got = guest.of("packet").slice(1);
  assert.deepEqual(got.map((p) => [p.type, p.role]), [["world", "host"], ["state", "host"]]);

  const types = net.sent.filter((s) => s.from === 76561190000000001n).map((s) => s.sendType);
  assert.deepEqual(types.slice(-2), [SEND_RELIABLE, SEND_UNRELIABLE]);

  guest.t.send("chat", { text: "hi" });
  guest.t.send("world", { tick: 0 }); // not allowed from a guest: host drops it
  host.t.poll();
  assert.deepEqual(host.of("packet").map((p) => p.type), ["chat"]);
});

test("host turns a guest away when admit() returns a reason", async () => {
  const net = createNetwork();
  const host = player(net, 11n, { admit: (hello) => (hello && hello.name === "player-22" ? "banned" : "") });
  const guest = player(net, 22n);
  const { lobbyId } = await host.t.host();
  await guest.t.join(lobbyId);
  host.t.poll();
  assert.equal(host.of("joined").length, 0);
  host.t.send("world", { tick: 1 }); // broadcast skips unadmitted guests
  guest.t.poll();
  assert.deepEqual(guest.of("removed"), [{ reason: "banned" }]);
  assert.equal(guest.t.status().inSession, false);
  assert.equal(guest.of("packet").length, 0);
});

test("join refuses a lobby with another protocol version", async () => {
  const net = createNetwork();
  const host = player(net, 1n);
  const old = player(net, 2n, { version: 2 });
  const { lobbyId } = await host.t.host();
  await assert.rejects(old.t.join(lobbyId), /version-mismatch/);
  assert.equal(old.t.status().inSession, false);
});

test("guest leaves when the host leaves", async () => {
  const net = createNetwork();
  const host = player(net, 1n);
  const guest = player(net, 2n);
  const { lobbyId } = await host.t.host();
  await guest.t.join(lobbyId);
  host.t.poll();
  host.t.leave();
  assert.equal(guest.t.status().inSession, false, "LobbyChatUpdate callback saw the host go");
});
