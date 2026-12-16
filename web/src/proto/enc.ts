// Encrypted channel (PROTOCOL.md 8): Noise NN / NNpsk0 as initiator, then sealed records.
// Device pages are plain http, where Web Crypto is missing, so X25519 and ChaCha20-Poly1305 are written out here.
import { hmacSha256, sha256 } from "./hmac";

export const FLAG_LAST = 1, FLAG_FIRST = 2, FLAG_BIN = 4;
export const CHUNK = 1024;
export type KxMethod = "nn" | "psk";
export interface Keys { c2d: Uint8Array; d2c: Uint8Array; h: string }

const PROLOGUE = "espface/1";
const NAMES: Record<KxMethod, string> = { nn: "Noise_NN_25519_ChaChaPoly_SHA256", psk: "Noise_NNpsk0_25519_ChaChaPoly_SHA256" };
const EMPTY = new Uint8Array(0);
const utf8 = (s: string) => new TextEncoder().encode(s);

export const toHex = (b: Uint8Array) => Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
export function fromHex(s: string): Uint8Array | null {
  if (s.length % 2 || /[^0-9a-f]/.test(s)) return null;
  const o = new Uint8Array(s.length / 2);
  for (let i = 0; i < o.length; i++) o[i] = parseInt(s.substr(2 * i, 2), 16);
  return o;
}
function concat(...parts: Uint8Array[]): Uint8Array {
  const o = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let off = 0;
  for (const p of parts) { o.set(p, off); off += p.length; }
  return o;
}

// ---- X25519 (RFC 7748) on BigInt --------------------------------------------------------------
const P = 2n ** 255n - 19n;
const mod = (a: bigint) => { const r = a % P; return r < 0n ? r + P : r; };
function le(b: Uint8Array): bigint { let r = 0n; for (let i = b.length - 1; i >= 0; i--) r = (r << 8n) | BigInt(b[i]); return r; }
function toLe(v: bigint, n: number): Uint8Array { const o = new Uint8Array(n); for (let i = 0; i < n; i++) { o[i] = Number(v & 255n); v >>= 8n; } return o; }
function inv(a: bigint): bigint { let r = 1n, e = P - 2n; a = mod(a); while (e > 0n) { if (e & 1n) r = (r * a) % P; a = (a * a) % P; e >>= 1n; } return r; }

export function x25519(scalar: Uint8Array, point: Uint8Array): Uint8Array {
  const k = scalar.slice(0, 32); k[0] &= 248; k[31] = (k[31] & 127) | 64;
  const kn = le(k), x1 = mod(le(point) & ((1n << 255n) - 1n));
  let x2 = 1n, z2 = 0n, x3 = x1, z3 = 1n, swap = 0n;
  for (let t = 254n; t >= 0n; t--) {
    const bit = (kn >> t) & 1n;
    if (swap ^ bit) { [x2, x3] = [x3, x2]; [z2, z3] = [z3, z2]; }
    swap = bit;
    const a = mod(x2 + z2), aa = (a * a) % P, b = mod(x2 - z2), bb = (b * b) % P, e = mod(aa - bb);
    const da = (mod(x3 - z3) * a) % P, cb = (mod(x3 + z3) * b) % P;
    x3 = mod(da + cb); x3 = (x3 * x3) % P;
    z3 = mod(da - cb); z3 = (x1 * ((z3 * z3) % P)) % P;
    x2 = (aa * bb) % P;
    z2 = (e * mod(aa + 121665n * e)) % P;
  }
  if (swap) { [x2, x3] = [x3, x2]; [z2, z3] = [z3, z2]; }
  return toLe((x2 * inv(z2)) % P, 32);
}

const BASE = new Uint8Array(32); BASE[0] = 9;
export const x25519Public = (priv: Uint8Array) => x25519(priv, BASE);

// ---- ChaCha20-Poly1305 (RFC 8439), nonce = 4 zero bytes + n little-endian ------------------------
function chachaBlock(st: Uint32Array, out: Uint8Array) {
  const x = new Uint32Array(st);
  const qr = (a: number, b: number, c: number, d: number) => {
    x[a] += x[b]; x[d] ^= x[a]; x[d] = (x[d] << 16) | (x[d] >>> 16);
    x[c] += x[d]; x[b] ^= x[c]; x[b] = (x[b] << 12) | (x[b] >>> 20);
    x[a] += x[b]; x[d] ^= x[a]; x[d] = (x[d] << 8) | (x[d] >>> 24);
    x[c] += x[d]; x[b] ^= x[c]; x[b] = (x[b] << 7) | (x[b] >>> 25);
  };
  for (let i = 0; i < 10; i++) {
    qr(0, 4, 8, 12); qr(1, 5, 9, 13); qr(2, 6, 10, 14); qr(3, 7, 11, 15);
    qr(0, 5, 10, 15); qr(1, 6, 11, 12); qr(2, 7, 8, 13); qr(3, 4, 9, 14);
  }
  const dv = new DataView(out.buffer, out.byteOffset);
  for (let i = 0; i < 16; i++) dv.setUint32(4 * i, (x[i] + st[i]) >>> 0, true);
}

function chachaState(key: Uint8Array, n: bigint): Uint32Array {
  const st = new Uint32Array(16), kv = new DataView(key.buffer, key.byteOffset, 32);
  st[0] = 0x61707865; st[1] = 0x3320646e; st[2] = 0x79622d32; st[3] = 0x6b206574;
  for (let i = 0; i < 8; i++) st[4 + i] = kv.getUint32(4 * i, true);
  st[14] = Number(n & 0xffffffffn); st[15] = Number((n >> 32n) & 0xffffffffn);
  return st;
}

// Keystream from block counter 1 on.
function chachaXor(st: Uint32Array, data: Uint8Array): Uint8Array {
  const out = new Uint8Array(data.length), ks = new Uint8Array(64);
  for (let off = 0; off < data.length; off += 64) {
    st[12]++;
    chachaBlock(st, ks);
    for (let i = 0; i < 64 && off + i < data.length; i++) out[off + i] = data[off + i] ^ ks[i];
  }
  return out;
}

const P1305 = (1n << 130n) - 5n;
function tagOf(st: Uint32Array, ad: Uint8Array, ct: Uint8Array): Uint8Array {
  const otk = new Uint8Array(64);
  st[12] = 0;
  chachaBlock(st, otk);
  const pad = (n: number) => (16 - (n % 16)) % 16;
  const msg = new Uint8Array(ad.length + pad(ad.length) + ct.length + pad(ct.length) + 16);
  msg.set(ad); msg.set(ct, ad.length + pad(ad.length));
  const mv = new DataView(msg.buffer);
  mv.setBigUint64(msg.length - 16, BigInt(ad.length), true); mv.setBigUint64(msg.length - 8, BigInt(ct.length), true);
  const r = le(otk.subarray(0, 16)) & 0x0ffffffc0ffffffc0ffffffc0fffffffn, s = le(otk.subarray(16, 32));
  let acc = 0n;
  for (let off = 0; off < msg.length; off += 16) acc = ((acc + (mv.getBigUint64(off, true) | (mv.getBigUint64(off + 8, true) << 64n)) + (1n << 128n)) * r) % P1305;
  return toLe((acc + s) & ((1n << 128n) - 1n), 16);
}

export function aeadSeal(key: Uint8Array, n: bigint, ad: Uint8Array, plain: Uint8Array): Uint8Array {
  const st = chachaState(key, n), ct = chachaXor(st, plain);
  return concat(ct, tagOf(st, ad, ct));
}

export function aeadOpen(key: Uint8Array, n: bigint, ad: Uint8Array, sealed: Uint8Array): Uint8Array | null {
  if (sealed.length < 16) return null;
  const st = chachaState(key, n), ct = sealed.subarray(0, sealed.length - 16), tag = tagOf(st, ad, ct);
  let diff = 0;
  for (let i = 0; i < 16; i++) diff |= tag[i] ^ sealed[ct.length + i];
  if (diff) return null;
  st[12] = 0;
  return chachaXor(st, ct);
}

// ---- Noise handshake, client side ---------------------------------------------------------------
export function pskOf(token: string): Uint8Array { return hmacSha256(utf8(token), utf8(PROLOGUE + " psk")); }

class Symmetric {
  h: Uint8Array;
  ck: Uint8Array;
  k: Uint8Array | null = null;
  psk: boolean;
  constructor(method: KxMethod) {
    const name = utf8(NAMES[method]);
    this.h = name.length <= 32 ? concat(name, new Uint8Array(32 - name.length)) : sha256(name);
    this.ck = this.h;
    this.psk = method === "psk";
    this.mixHash(utf8(PROLOGUE));
  }
  mixHash(d: Uint8Array) { this.h = sha256(concat(this.h, d)); }
  hkdf(ikm: Uint8Array, n: 2 | 3): Uint8Array[] {
    const t = hmacSha256(this.ck, ikm), o1 = hmacSha256(t, Uint8Array.of(1)), o2 = hmacSha256(t, concat(o1, Uint8Array.of(2)));
    return n === 2 ? [o1, o2] : [o1, o2, hmacSha256(t, concat(o2, Uint8Array.of(3)))];
  }
  mixKey(ikm: Uint8Array) { [this.ck, this.k] = this.hkdf(ikm, 2); }
  mixKeyAndHash(ikm: Uint8Array) { const [ck, th, k] = this.hkdf(ikm, 3); this.ck = ck; this.mixHash(th); this.k = k; }
  ephemeral(pub: Uint8Array) { this.mixHash(pub); if (this.psk) this.mixKey(pub); }
  // The payload is always empty: a bare tag once a key is set, nothing before.
  seal(): Uint8Array { const c = this.k ? aeadSeal(this.k, 0n, this.h, EMPTY) : EMPTY; this.mixHash(c); return c; }
  open(c: Uint8Array): boolean { if (this.k ? !aeadOpen(this.k, 0n, this.h, c) : c.length) return false; this.mixHash(c); return true; }
  split(): Keys { const [c2d, d2c] = this.hkdf(EMPTY, 2); return { c2d, d2c, h: toHex(this.h) }; }
}

export interface Handshake { method: KxMethod; msg1: Uint8Array; finish(msg2: Uint8Array): Keys | null }

export function randomKey(): Uint8Array { const k = new Uint8Array(32); globalThis.crypto.getRandomValues(k); return k; }

export function initiate(method: KxMethod, psk?: Uint8Array, ePriv: Uint8Array = randomKey()): Handshake {
  const s = new Symmetric(method);
  if (s.psk) s.mixKeyAndHash(psk!);
  const e = x25519Public(ePriv);
  s.ephemeral(e);
  const msg1 = concat(e, s.seal());
  return {
    method, msg1,
    finish(msg2) {
      if (msg2.length !== 48) return null;
      const re = msg2.subarray(0, 32);
      s.ephemeral(re);
      const dh = x25519(ePriv, re);
      if (dh.every((x) => x === 0)) return null;
      s.mixKey(dh);
      return s.open(msg2.subarray(32)) ? s.split() : null;
    },
  };
}

// ---- Records --------------------------------------------------------------------------------------
export interface Opened { binary: boolean; data: Uint8Array }

export class Channel {
  private tx = 0n;
  private last = -1n;
  private part: { binary: boolean; chunks: Uint8Array[]; size: number } | null = null;
  constructor(private txKey: Uint8Array, private rxKey: Uint8Array, private maxMsg = 1 << 24) {}

  seal(flags: number, payload: Uint8Array): Uint8Array {
    const rec = new Uint8Array(payload.length + 25);
    new DataView(rec.buffer).setBigUint64(0, this.tx, true);
    rec.set(aeadSeal(this.txKey, this.tx, EMPTY, concat(Uint8Array.of(flags), payload)), 8);
    this.tx++;
    return rec;
  }

  // JSON goes out in chunks of at most CHUNK bytes, a binary frame as one record.
  sealMessage(data: Uint8Array, binary = false): Uint8Array[] {
    if (binary) return [this.seal(FLAG_FIRST | FLAG_LAST | FLAG_BIN, data)];
    const out: Uint8Array[] = [];
    for (let off = 0; off === 0 || off < data.length; off += CHUNK) {
      const end = Math.min(data.length, off + CHUNK);
      out.push(this.seal((off === 0 ? FLAG_FIRST : 0) | (end >= data.length ? FLAG_LAST : 0), data.subarray(off, end)));
    }
    return out;
  }

  // Null for a dropped record and for a message that is not complete yet (PROTOCOL.md 8.3).
  open(rec: Uint8Array): Opened | null {
    if (rec.length < 25) return null;
    const ctr = new DataView(rec.buffer, rec.byteOffset).getBigUint64(0, true);
    if (ctr <= this.last) return null;
    const plain = aeadOpen(this.rxKey, ctr, EMPTY, rec.subarray(8));
    if (!plain) return null;
    const prev = this.last;
    this.last = ctr;
    const flags = plain[0], payload = plain.subarray(1);
    if (flags & FLAG_FIRST) this.part = { binary: !!(flags & FLAG_BIN), chunks: [], size: 0 };
    else if (!this.part || ctr !== prev + 1n) { this.part = null; return null; }
    const p = this.part;
    p.chunks.push(payload); p.size += payload.length;
    if (p.size > this.maxMsg) { this.part = null; return null; }
    if (!(flags & FLAG_LAST)) return null;
    this.part = null;
    return { binary: p.binary, data: concat(...p.chunks) };
  }
}
