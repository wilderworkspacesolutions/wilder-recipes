# steam-p2p-lobby

A small transport for **friends-only Steam lobbies** with **reliable and unreliable P2P packets**, built on [steamworks.js](https://github.com/ceifa/steamworks.js). Steam relays the traffic, so there is no server to run and no ports to open.

## What it solves

- Host a friends-only lobby, let friends join from an invite or the Steam friends list ("Join game").
- Send small messages to one player or everyone, reliable (chat, world sync) or unreliable (frequent position updates).
- A **hello / admit handshake**: the host checks each guest's hello payload before anything else from that guest counts.
- The Steam client is **injected**, so the whole thing runs under `node --test` with a fake client. No Steam needed for tests.

## Why

steamworks.js gives you the raw calls but no structure around them, and some of its constants are missing at runtime in plain JavaScript (see below). This recipe is the minimum taken from an Electron app's main process: one envelope, one handshake, one poll loop.

## Requirements (all free)

- Node.js 18 or newer
- `steamworks.js` (only for the real thing; tests do not need it)
- The Steam client running and logged in. For development use Valve's public test app ID **480** (Spacewar).

## Setup

```
npm install steamworks.js
npm test
```

## Usage

```js
const steamworks = require("steamworks.js");
const { createTransport } = require("./transport");

const client = steamworks.init(480); // Spacewar test app; use your own app ID when you ship

const net = createTransport({
  client,
  version: 1,                 // guests refuse lobbies with another version
  appTag: "my-app",
  types: {
    state: { reliable: false, guest: true, host: true },  // ~15 Hz, under 1100 bytes
    chat:  { reliable: true,  guest: true, host: true },
    world: { reliable: true,  guest: false, host: true }, // only the host may send
  },
  getHello: () => ({ name: "player" }),
  admit: (hello) => (hello && hello.name ? "" : "bad-hello"), // "" admits
  emit: (kind, data) => console.log(kind, data),
});

net.start();                        // registers Steam callbacks
const { lobbyId } = await net.host(); // or: await net.join(lobbyId)
net.invite();                       // Steam overlay invite dialog
net.send("chat", { text: "hi" });   // to everyone admitted
net.send("state", { x: 1 }, someSteamId64);
net.leave();
net.stop();
```

When a friend accepts an invite while your app is already running, you get `emit("joinRequested", { lobbyId })`; call `net.join(lobbyId)`.

### Events

| kind | data |
| --- | --- |
| `status` | `{ inSession, role, lobbyId, me, host, members, max }` |
| `joined` | host only: `{ from, payload }` after a guest's hello passed `admit()` |
| `packet` | `{ from, role, type, seq, payload }` |
| `removed` | guest only: `{ reason }` when the host sent `bye` (turned away or left) |
| `joinRequested` | `{ lobbyId }` from Steam's "Join game" |

### Options

`client`, `types`, `version` (default 1), `appTag`, `maxPlayers` (default 4), `pollMs` (default 33), `getHello`, `admit`, `emit`, `log(level, ...args)`, `setTimer` / `clearTimer` (default `setInterval` / `clearInterval`; tests pass no-ops and call `poll()` by hand).

### Wire format

Every packet is JSON `{ v, t, s, p }`: protocol version, type, sequence number, payload. `hello` and `bye` are built in. Packets from senders not allowed that type (for example a guest sending a host-only type) are dropped, as is junk and anything from Steam IDs not in the lobby.

## steamworks.js enum constants missing at runtime

steamworks.js declares its enums as TypeScript `const enum`s. Those exist only in the `.d.ts` and are inlined by the TypeScript compiler, so `require("steamworks.js").SendType` is `undefined` in plain JavaScript. The transport uses the numbers directly:

| Enum | Member | Value |
| --- | --- | --- |
| `LobbyType` | `Private` / `FriendsOnly` / `Public` / `Invisible` | 0 / **1** / 2 / 3 |
| `SendType` | `Unreliable` / `UnreliableNoDelay` / `Reliable` / `ReliableWithBuffering` | **0** / 1 / **2** / 3 |
| `SteamCallback` | `LobbyChatUpdate` | **5** |
| `SteamCallback` | `P2PSessionRequest` | **6** |
| `SteamCallback` | `P2PSessionConnectFail` | **7** |
| `SteamCallback` | `GameLobbyJoinRequested` | **8** |

Bold values are the ones used here. Check them against the `.d.ts` of the version you install if you upgrade.

## Optional: rich presence and Steam Cloud

Not part of the transport, but handy in the same app. Guard each call, since older steamworks.js builds lack some namespaces:

```js
// Text friends see in their list (needs rich presence localization set up for your app ID)
client.localplayer.setRichPresence("status", "In the lobby");

// Small save file in Steam Cloud (enable Cloud for your app in Steamworks first)
if (client.cloud && typeof client.cloud.writeFile === "function") {
  client.cloud.writeFile("settings.json", JSON.stringify({ v: 1, at: Date.now() }));
}
```

## Limitations

- Uses the older `ISteamNetworking` P2P calls that steamworks.js exposes (`sendP2PPacket` / `readP2PPacket`), not Steam Networking Sockets.
- Polling, not push: packets are read every `pollMs`.
- Unreliable packets must stay under about 1100 bytes; reliable ones under 512 KB.
- If Steam hands lobby ownership to a guest, the transport keeps treating the original host as host; guests leave when that host leaves.
- No encryption or anti-cheat beyond Steam's own relay; the host's `admit()` is your only gate.
- Test app 480 is shared by everyone; only use it for development.

Licence: MIT (see repo root)
