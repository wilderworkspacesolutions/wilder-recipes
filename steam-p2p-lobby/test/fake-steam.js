// In-memory stand-in for the parts of a steamworks.js client the transport uses.
// createNetwork() is one shared "Steam backend"; network.client(id) gives each player a client.

function createNetwork() {
  const lobbies = new Map(); // lobbyId (bigint) -> { owner, members: bigint[], data: Map }
  const inboxes = new Map(); // steamId64 (bigint) -> [{ from, data, sendType }]
  const callbacks = new Map(); // steamId64 -> Map(cbType -> Set(fn))
  let nextLobby = 109775240000000000n;
  const sent = []; // every packet, for assertions: { from, to, sendType, data }

  function fire(id, type, payload) {
    const set = callbacks.get(id) && callbacks.get(id).get(type);
    if (set) for (const fn of set) fn(payload);
  }

  function lobbyHandle(lobbyId, me) {
    const L = () => lobbies.get(lobbyId);
    return {
      id: lobbyId,
      getMembers: () => (L() ? L().members.map((steamId64) => ({ steamId64 })) : []),
      getMemberCount: () => BigInt(L() ? L().members.length : 0),
      getOwner: () => ({ steamId64: L().owner }),
      setData: (k, v) => (L().data.set(k, v), true),
      getData: (k) => (L() && L().data.has(k) ? L().data.get(k) : null),
      openInviteDialog: () => {},
      leave: () => {
        const l = L();
        if (!l) return;
        l.members = l.members.filter((m) => m !== me);
        if (l.owner === me && l.members.length) l.owner = l.members[0];
        for (const m of l.members) fire(m, 5, { lobby: lobbyId, user_changed: me });
        if (!l.members.length) lobbies.delete(lobbyId);
      },
    };
  }

  function client(id) {
    const me = BigInt(id);
    inboxes.set(me, []);
    callbacks.set(me, new Map());
    return {
      localplayer: {
        getSteamId: () => ({ steamId64: me }),
        richPresence: {},
        setRichPresence(k, v) {
          if (v == null) delete this.richPresence[k];
          else this.richPresence[k] = v;
        },
      },
      matchmaking: {
        async createLobby(type, max) {
          const lobbyId = nextLobby++;
          lobbies.set(lobbyId, { owner: me, members: [me], data: new Map(), type, max });
          return lobbyHandle(lobbyId, me);
        },
        async joinLobby(lobbyId) {
          const l = lobbies.get(lobbyId);
          if (!l) throw new Error("no such lobby");
          l.members.push(me);
          for (const m of l.members) if (m !== me) fire(m, 5, { lobby: lobbyId, user_changed: me });
          return lobbyHandle(lobbyId, me);
        },
      },
      networking: {
        sendP2PPacket(to, sendType, data) {
          const box = inboxes.get(to);
          if (!box) return false;
          box.push({ from: me, data: Buffer.from(data), sendType });
          sent.push({ from: me, to, sendType, data: Buffer.from(data) });
          return true;
        },
        isP2PPacketAvailable: () => (inboxes.get(me).length ? inboxes.get(me)[0].data.length : 0),
        readP2PPacket() {
          const p = inboxes.get(me).shift();
          return { data: p.data, size: p.data.length, steamId: { steamId64: p.from } };
        },
        acceptP2PSession: () => true,
      },
      callback: {
        register(type, fn) {
          const m = callbacks.get(me);
          if (!m.has(type)) m.set(type, new Set());
          m.get(type).add(fn);
          return { disconnect: () => m.get(type).delete(fn) };
        },
      },
    };
  }

  return { client, sent, lobbies };
}

module.exports = { createNetwork };
