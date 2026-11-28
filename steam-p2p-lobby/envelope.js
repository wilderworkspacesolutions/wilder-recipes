// Tiny wire envelope for Steam P2P packets. Pure: no Steam, no Electron.
// Every packet is JSON: { v, t, s, p } = protocol version, type, sequence, payload.

const MAX_RELIABLE = 512 * 1024;
const MAX_UNRELIABLE = 1100; // Steam's unreliable limit is 1200 bytes; leave headroom

// Built-in control messages used by the transport for the join handshake.
const BUILTIN = {
  hello: { reliable: true, guest: true, host: true },
  bye: { reliable: true, guest: true, host: true },
};

/**
 * createEnvelope({ version, types })
 * types: { name: { reliable: bool, guest: bool (guest may send), host: bool (host may send) } }
 */
function createEnvelope({ version = 1, types = {} } = {}) {
  const TYPES = { ...types, ...BUILTIN };

  function encode(type, payload, seq) {
    const spec = Object.prototype.hasOwnProperty.call(TYPES, type) ? TYPES[type] : null;
    if (!spec) throw new Error(`unknown packet type: ${type}`);
    const buf = Buffer.from(JSON.stringify({ v: version, t: type, s: seq >>> 0, p: payload ?? null }));
    const max = spec.reliable ? MAX_RELIABLE : MAX_UNRELIABLE;
    if (buf.length > max) throw new Error(`${type} packet too large: ${buf.length}`);
    return { buf, reliable: !!spec.reliable };
  }

  /** Returns { type, seq, payload } or null for junk, wrong version, or a sender not allowed that type. */
  function decode(buf, senderRole) {
    if (!buf || buf.length > MAX_RELIABLE) return null;
    let msg;
    try {
      msg = JSON.parse(Buffer.from(buf).toString("utf8"));
    } catch {
      return null;
    }
    if (!msg || msg.v !== version || typeof msg.t !== "string") return null;
    const spec = Object.prototype.hasOwnProperty.call(TYPES, msg.t) ? TYPES[msg.t] : null;
    if (!spec) return null;
    if (senderRole === "guest" && !spec.guest) return null;
    if (senderRole === "host" && !spec.host) return null;
    return { type: msg.t, seq: Number(msg.s) >>> 0, payload: msg.p ?? null };
  }

  return { version, types: TYPES, encode, decode };
}

module.exports = { createEnvelope, MAX_RELIABLE, MAX_UNRELIABLE };
