// Steam friends-only lobby + P2P relay transport for steamworks.js (main process).
// The Steam client is injected so tests can use a fake (see test/fake-steam.js).
const { createEnvelope } = require("./envelope");

// steamworks.js declares these as TypeScript `const enum`s. They live only in the .d.ts and are
// inlined by the TS compiler, so plain JavaScript reading them gets `undefined`. Use the numbers.
const LOBBY_FRIENDS_ONLY = 1; // LobbyType.FriendsOnly
const SEND_UNRELIABLE = 0; // SendType.Unreliable
const SEND_RELIABLE = 2; // SendType.Reliable
const CB = { LobbyChatUpdate: 5, P2PSessionRequest: 6, P2PSessionConnectFail: 7, GameLobbyJoinRequested: 8 }; // SteamCallback

/**
 * createTransport(options)
 *   client      steamworks.js client (require("steamworks.js").init(480)) or a fake
 *   types       app message types for the envelope: { name: { reliable, guest, host } }
 *   version     protocol version; guests refuse lobbies with a different one
 *   appTag      string stored as lobby data "app"
 *   maxPlayers  lobby size (default 4)
 *   getHello()  this player's hello payload
 *   admit(p)    host-side check of a guest hello; return "" to admit or a reason string to turn away
 *   emit(kind, data)  events: status, joined, packet, removed, joinRequested
 *   log(level, ...args)
 *   setTimer / clearTimer  polling timer (default setInterval / clearInterval)
 */
function createTransport({
  client,
  types = {},
  version = 1,
  appTag = "app",
  maxPlayers = 4,
  pollMs = 33,
  log = () => {},
  emit = () => {},
  getHello = () => ({}),
  admit = () => "",
  setTimer = setInterval,
  clearTimer = clearInterval,
}) {
  const env = createEnvelope({ version, types });
  let lobby = null;
  let hostId = null; // original host; Steam may hand ownership to a guest, we don't follow
  let seq = 0;
  let timer = null;
  const handles = [];
  const admitted = new Set(); // host: guests whose hello passed admit()

  const meId = () => client.localplayer.getSteamId().steamId64;
  const ownerId = () => (lobby ? hostId : null);
  const isHost = () => !!lobby && ownerId() === meId();
  const memberIds = () => (lobby ? lobby.getMembers().map((m) => m.steamId64) : []);
  const inLobby = (id) => memberIds().some((m) => m === id);

  function status() {
    return {
      inSession: !!lobby,
      role: lobby ? (isHost() ? "host" : "guest") : null,
      lobbyId: lobby ? String(lobby.id) : null,
      me: String(meId()),
      host: lobby ? String(ownerId()) : null,
      members: memberIds().map(String),
      max: maxPlayers,
    };
  }

  /** Send to one member (to = steamId64 string or bigint) or everyone. Hosts broadcast only to admitted guests. */
  function send(type, payload, to) {
    if (!lobby) return false;
    const { buf, reliable } = env.encode(type, payload, ++seq);
    const others = memberIds().filter((id) => id !== meId());
    const targets = to ? [BigInt(to)] : isHost() ? others.filter((id) => admitted.has(id)) : others;
    let ok = true;
    for (const id of targets) {
      if (!inLobby(id)) continue;
      ok = client.networking.sendP2PPacket(id, reliable ? SEND_RELIABLE : SEND_UNRELIABLE, buf) && ok;
    }
    return ok;
  }

  function poll() {
    let size;
    let guard = 0;
    while ((size = client.networking.isP2PPacketAvailable()) > 0 && guard++ < 256) {
      const pkt = client.networking.readP2PPacket(size);
      const from = pkt.steamId.steamId64;
      if (!inLobby(from)) continue; // ignore anyone not in our lobby
      const role = from === ownerId() ? "host" : "guest";
      const msg = env.decode(pkt.data, role);
      if (!msg) continue;
      if (isHost() && role === "guest") {
        if (msg.type === "hello") {
          const reason = admit(msg.payload);
          if (reason) {
            send("bye", { reason }, from);
            log("INFO", "p2p: turned guest away", String(from), reason);
            continue;
          }
          admitted.add(from);
          send("hello", getHello(), from);
          emit("joined", { from: String(from), payload: msg.payload });
          continue;
        }
        if (!admitted.has(from)) continue; // nothing counts until the guest is admitted
        if (msg.type === "bye") admitted.delete(from);
      }
      if (!isHost() && role === "host" && msg.type === "bye") {
        const reason = (msg.payload && msg.payload.reason) || "host-left";
        leave();
        emit("removed", { reason });
        continue;
      }
      emit("packet", { from: String(from), role, ...msg });
    }
  }

  function startPolling() {
    if (!timer) timer = setTimer(poll, pollMs);
  }

  function stopPolling() {
    if (timer) clearTimer(timer);
    timer = null;
  }

  async function host() {
    if (lobby) return status();
    lobby = await client.matchmaking.createLobby(LOBBY_FRIENDS_ONLY, maxPlayers);
    hostId = meId();
    lobby.setData("app", appTag);
    lobby.setData("proto", String(version));
    // Lets friends use "Join game" from the Steam friends list.
    client.localplayer.setRichPresence("connect", `+lobby ${lobby.id}`);
    startPolling();
    log("INFO", "p2p: hosting", String(lobby.id));
    emit("status", status());
    return status();
  }

  async function join(lobbyId) {
    if (lobby) leave();
    const next = await client.matchmaking.joinLobby(BigInt(lobbyId));
    if (next.getData("proto") !== String(version)) {
      next.leave();
      throw new Error("version-mismatch");
    }
    if (Number(next.getMemberCount()) > maxPlayers) {
      next.leave();
      throw new Error("full");
    }
    lobby = next;
    hostId = next.getOwner().steamId64;
    startPolling();
    send("hello", getHello(), hostId);
    log("INFO", "p2p: joined", String(lobby.id));
    emit("status", status());
    return status();
  }

  function leave() {
    if (!lobby) return status();
    try {
      send("bye", null);
    } catch {}
    lobby.leave();
    lobby = null;
    hostId = null;
    admitted.clear();
    client.localplayer.setRichPresence("connect", null);
    stopPolling();
    emit("status", status());
    return status();
  }

  function invite() {
    if (lobby) lobby.openInviteDialog();
  }

  /** Register Steam callbacks. Call once after creating the transport. */
  function start() {
    const reg = client.callback.register;
    handles.push(
      reg(CB.P2PSessionRequest, ({ remote }) => {
        if (inLobby(remote)) client.networking.acceptP2PSession(remote);
      }),
      reg(CB.LobbyChatUpdate, (e) => {
        if (lobby && e.lobby === lobby.id) {
          emit("status", status());
          if (!inLobby(hostId)) leave(); // host gone: guests drop out
        }
      }),
      reg(CB.GameLobbyJoinRequested, ({ lobby_steam_id }) => emit("joinRequested", { lobbyId: String(lobby_steam_id) })),
      reg(CB.P2PSessionConnectFail, ({ remote, error }) => log("WARN", "p2p: session fail", String(remote), error)),
    );
  }

  function stop() {
    leave();
    for (const h of handles) h && h.disconnect && h.disconnect();
    handles.length = 0;
  }

  return { start, stop, host, join, leave, invite, send, status, poll };
}

module.exports = { createTransport, LOBBY_FRIENDS_ONLY, SEND_UNRELIABLE, SEND_RELIABLE, CB };
