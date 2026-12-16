// Encrypted channel (PROTOCOL.md 8): Noise NN / NNpsk0 handshake and sealed records, on node:crypto.
// Reference for both roles; the protocol vectors in protocol/enc/vectors.json are generated from it.
import { createHmac, createHash, createCipheriv, createDecipheriv, createPrivateKey, createPublicKey, diffieHellman, randomBytes } from "node:crypto";

export const PROLOGUE = "espface/1";
export const METHODS = ["nn", "psk"];
export const FLAG_LAST = 1, FLAG_FIRST = 2, FLAG_BIN = 4;
export const CHUNK = 1024;
const NAMES = { nn: "Noise_NN_25519_ChaChaPoly_SHA256", psk: "Noise_NNpsk0_25519_ChaChaPoly_SHA256" };
const PKCS8 = Buffer.from("302e020100300506032b656e04220420", "hex");
const SPKI = Buffer.from("302a300506032b656e032100", "hex");
const EMPTY = Buffer.alloc(0);

const sha256 = (...parts) => { const h = createHash("sha256"); for (const p of parts) h.update(p); return h.digest(); };
const hmac = (key, ...parts) => { const h = createHmac("sha256", key); for (const p of parts) h.update(p); return h.digest(); };
const privKey = (raw) => createPrivateKey({ key: Buffer.concat([PKCS8, raw]), format: "der", type: "pkcs8" });

export function x25519Public(priv) {
  return createPublicKey(privKey(priv)).export({ type: "spki", format: "der" }).subarray(-32);
}

// OpenSSL throws on a low-order public key; that is the all-zero output the handshake refuses.
export function x25519(priv, pub) {
  try { return diffieHellman({ privateKey: privKey(priv), publicKey: createPublicKey({ key: Buffer.concat([SPKI, pub]), format: "der", type: "spki" }) }); }
  catch { return Buffer.alloc(32); }
}

function nonce(n) { const b = Buffer.alloc(12); b.writeBigUInt64LE(BigInt(n), 4); return b; }

export function aeadSeal(key, n, ad, plain) {
  const c = createCipheriv("chacha20-poly1305", key, nonce(n), { authTagLength: 16 });
  c.setAAD(ad, { plaintextLength: plain.length });
  return Buffer.concat([c.update(plain), c.final(), c.getAuthTag()]);
}

export function aeadOpen(key, n, ad, sealed) {
  if (sealed.length < 16) return null;
  const d = createDecipheriv("chacha20-poly1305", key, nonce(n), { authTagLength: 16 });
  d.setAAD(ad, { plaintextLength: sealed.length - 16 });
  d.setAuthTag(sealed.subarray(sealed.length - 16));
  try { return Buffer.concat([d.update(sealed.subarray(0, sealed.length - 16)), d.final()]); } catch { return null; }
}

// The pre-shared key of the psk method: derived from the 32-hex session token.
export function pskOf(token) { return hmac(Buffer.from(token, "utf8"), PROLOGUE + " psk"); }

// Noise SymmetricState for the two patterns; payloads are always empty.
class Symmetric {
  constructor(method) {
    const name = Buffer.from(NAMES[method]);
    this.h = name.length <= 32 ? Buffer.concat([name, Buffer.alloc(32 - name.length)]) : sha256(name);
    this.ck = this.h;
    this.k = null;
    this.psk = method === "psk";
    this.mixHash(Buffer.from(PROLOGUE));
  }
  mixHash(d) { this.h = sha256(this.h, d); }
  hkdf(ikm, n) {
    const t = hmac(this.ck, ikm);
    const o1 = hmac(t, Buffer.from([1])), o2 = hmac(t, o1, Buffer.from([2]));
    return n === 2 ? [o1, o2] : [o1, o2, hmac(t, o2, Buffer.from([3]))];
  }
  mixKey(ikm) { [this.ck, this.k] = this.hkdf(ikm, 2); }
  mixKeyAndHash(ikm) { const [ck, th, k] = this.hkdf(ikm, 3); this.ck = ck; this.mixHash(th); this.k = k; }
  ephemeral(pub) { this.mixHash(pub); if (this.psk) this.mixKey(pub); }
  // EncryptAndHash / DecryptAndHash of the empty payload: a bare tag once a key is set, nothing before.
  seal() { const c = this.k ? aeadSeal(this.k, 0, this.h, EMPTY) : EMPTY; this.mixHash(c); return c; }
  open(c) { if (this.k ? !aeadOpen(this.k, 0, this.h, c) : c.length) return false; this.mixHash(c); return true; }
  split() { const [c2d, d2c] = this.hkdf(EMPTY, 2); return { c2d, d2c, h: this.h.toString("hex") }; }
}

const allZero = (b) => b.every((x) => x === 0);

// Client side. Returns { msg1, finish(msg2) -> { c2d, d2c, h } | null }.
export function initiate(method, { psk, ePriv = randomBytes(32) } = {}) {
  const s = new Symmetric(method);
  if (s.psk) s.mixKeyAndHash(psk);
  const e = x25519Public(ePriv);
  s.ephemeral(e);
  const msg1 = Buffer.concat([e, s.seal()]);
  return {
    msg1,
    finish(msg2) {
      if (msg2.length !== 48) return null;
      const re = msg2.subarray(0, 32);
      s.ephemeral(re);
      const dh = x25519(ePriv, re);
      if (allZero(dh)) return null;
      s.mixKey(dh);
      return s.open(msg2.subarray(32)) ? s.split() : null;
    },
  };
}

// Device side. Returns { msg2, c2d, d2c, h } or null when msg1 does not verify (wrong psk, bad length).
export function respond(method, msg1, { psk, ePriv = randomBytes(32) } = {}) {
  const s = new Symmetric(method);
  if (msg1.length !== (s.psk ? 48 : 32)) return null;
  if (s.psk) s.mixKeyAndHash(psk);
  const re = msg1.subarray(0, 32);
  s.ephemeral(re);
  if (!s.open(msg1.subarray(32))) return null;
  const e = x25519Public(ePriv);
  s.ephemeral(e);
  const dh = x25519(ePriv, re);
  if (allZero(dh)) return null;
  s.mixKey(dh);
  const msg2 = Buffer.concat([e, s.seal()]);
  return { msg2, ...s.split() };
}

// Record layer of one side: seal() numbers records, open() reassembles messages.
export class Channel {
  constructor(txKey, rxKey, { maxText = 2048, maxBin = 4096 } = {}) {
    this.txKey = txKey; this.rxKey = rxKey;
    this.tx = 0n; this.last = -1n; this.part = null;
    this.maxText = maxText; this.maxBin = maxBin;
  }
  seal(flags, payload) {
    const ctr = Buffer.alloc(8); ctr.writeBigUInt64LE(this.tx);
    const rec = Buffer.concat([ctr, aeadSeal(this.txKey, this.tx, EMPTY, Buffer.concat([Buffer.from([flags]), payload]))]);
    this.tx++;
    return rec;
  }
  // One message as records of at most `chunk` payload bytes; a binary frame is a single record.
  sealMessage(data, { binary = false, chunk = CHUNK } = {}) {
    if (binary) return [this.seal(FLAG_FIRST | FLAG_LAST | FLAG_BIN, data)];
    const out = [];
    for (let off = 0; off === 0 || off < data.length; off += chunk) {
      const end = Math.min(data.length, off + chunk);
      out.push(this.seal((off === 0 ? FLAG_FIRST : 0) | (end >= data.length ? FLAG_LAST : 0), data.subarray(off, end)));
    }
    return out;
  }
  // null: dropped or message still incomplete. { oversize: true }: message over the limit. Else { binary, data }.
  open(rec) {
    if (rec.length < 25) return null;
    const ctr = rec.readBigUInt64LE(0);
    if (ctr <= this.last) return null;
    const plain = aeadOpen(this.rxKey, ctr, EMPTY, rec.subarray(8));
    if (!plain) return null;
    const prev = this.last; this.last = ctr;
    const flags = plain[0], payload = plain.subarray(1);
    if (flags & FLAG_FIRST) this.part = { binary: !!(flags & FLAG_BIN), chunks: [], size: 0 };
    else if (!this.part || ctr !== prev + 1n) { this.part = null; return null; }
    const p = this.part;
    p.chunks.push(payload); p.size += payload.length;
    if (p.size > (p.binary ? this.maxBin : this.maxText)) { this.part = null; return { oversize: true }; }
    if (!(flags & FLAG_LAST)) return null;
    this.part = null;
    return { binary: p.binary, data: Buffer.concat(p.chunks) };
  }
}

export function hmacPin(pin, nonceHex, deviceId, h = "") {
  return createHmac("sha256", Buffer.from(pin, "utf8")).update(nonceHex + deviceId + h).digest("hex");
}
