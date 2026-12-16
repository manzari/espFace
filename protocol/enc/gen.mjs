// Generates vectors.json for the encrypted channel (PROTOCOL.md 8) from the reference implementation
// in tools/fake-device. `node enc/gen.mjs` rewrites the file, `--check` fails when it differs.
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { createHash } from "node:crypto";
import { PROLOGUE, x25519, x25519Public, aeadSeal, pskOf, initiate, respond, Channel, hmacPin, FLAG_FIRST, FLAG_LAST } from "../../tools/fake-device/src/enc.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const hex = (b) => Buffer.from(b).toString("hex");
const un = (s) => Buffer.from(s, "hex");
// Deterministic filler so the vectors never depend on a random source.
const fill = (label, n) => { let out = Buffer.alloc(0); for (let i = 0; out.length < n; i++) out = Buffer.concat([out, createHash("sha256").update(`${label}/${i}`).digest()]); return out.subarray(0, n); };
const must = (cond, msg) => { if (!cond) { console.error("FAIL " + msg); process.exit(1); } };

// RFC 7748 section 6.1
const rfc = {
  a: "77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a", A: "8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a",
  b: "5dab087e624a8a4b79e17f8b83800ee66f3bb1292618b6fd1c2f8b27ff88e0eb", B: "de9edb7d7b7dc1b4d35b61c2ece435373f8343c85b78674dadfc7e146f882b4f",
  k: "4a5d9d5ba4ce2de1728e3bf480350f25e07e21c947d19e3376f09b3c1e161742",
};
must(hex(x25519Public(un(rfc.a))) === rfc.A && hex(x25519Public(un(rfc.b))) === rfc.B && hex(x25519(un(rfc.a), un(rfc.B))) === rfc.k, "RFC 7748 vector");

const x = [{ priv: rfc.a, peer: rfc.B, shared: rfc.k }, { priv: rfc.b, peer: rfc.A, shared: rfc.k }];
for (let i = 0; i < 4; i++) {
  const priv = fill("x25519 priv " + i, 32), peer = x25519Public(fill("x25519 peer " + i, 32));
  x.push({ priv: hex(priv), peer: hex(peer), shared: hex(x25519(priv, peer)) });
}
const x25519Vec = x.map((v) => ({ priv: v.priv, pub: hex(x25519Public(un(v.priv))), peer: v.peer, shared: v.shared }));

const aead = [];
for (const [i, [n, adLen, len]] of [[0, 32, 0], [0, 0, 1], [1, 0, 15], [2, 0, 16], [3, 0, 17], [4, 32, 64], [255, 0, 65], [256, 0, 1025], [4294967296, 0, 300]].entries()) {
  const key = fill("aead key " + i, 32), ad = fill("aead ad " + i, adLen), plain = fill("aead plain " + i, len);
  aead.push({ key: hex(key), n, ad: hex(ad), plain: hex(plain), sealed: hex(aeadSeal(key, n, ad, plain)) });
}

const tok = "0123456789abcdef0123456789abcdef";
const psk = pskOf(tok);
const handshakes = [];
for (const m of ["nn", "psk"]) {
  const eC = fill(`${m} client ephemeral`, 32), eD = fill(`${m} device ephemeral`, 32);
  const opt = m === "psk" ? { psk } : {};
  const ini = initiate(m, { ...opt, ePriv: eC });
  const res = respond(m, ini.msg1, { ...opt, ePriv: eD });
  const fin = ini.finish(res.msg2);
  must(fin && fin.h === res.h && fin.c2d.equals(res.c2d) && fin.d2c.equals(res.d2c), `${m} handshake agrees`);
  handshakes.push({ m, ...(m === "psk" ? { tok } : {}), e_c: hex(eC), e_d: hex(eD), msg1: hex(ini.msg1), msg2: hex(res.msg2), h: res.h, c2d: hex(res.c2d), d2c: hex(res.d2c) });
}
must(!respond("psk", un(handshakes[1].msg1), { psk: pskOf("f".repeat(32)) }), "wrong psk refused");

const nn = handshakes[0];
const pin = { pin: "1234", nonce: "00112233445566778899aabbccddeeff", id: "a1b2c3", h: nn.h };
pin.mac = hmacPin(pin.pin, pin.nonce, pin.id, pin.h);

// Records of one session in the order they are sent; `msg` groups the records of one message.
const client = new Channel(un(nn.c2d), un(nn.d2c)), device = new Channel(un(nn.d2c), un(nn.c2d), { maxText: 1 << 20 });
const records = [];
const add = (dir, ch, data, binary = false, chunk = 1024) => {
  const msg = records.length ? records[records.length - 1].msg + 1 : 0;
  const recs = ch.sealMessage(data, { binary, chunk });
  for (const [i, r] of recs.entries()) {
    const ctr = Number(r.readBigUInt64LE(0));
    const flags = binary ? 7 : (i === 0 ? FLAG_FIRST : 0) | (i === recs.length - 1 ? FLAG_LAST : 0);
    records.push({ dir, msg, ctr, flags, record: hex(r), ...(i === recs.length - 1 ? (binary ? { bin: hex(data) } : { text: data.toString("utf8") }) : {}) });
  }
};
add("d2c", device, Buffer.from(JSON.stringify({ t: "hello", v: 1, name: "Boiler", id: "a1b2c3", auth: "pin", ok: false, nonce: pin.nonce, up: 5000, caps: ["wifi"] })));
add("c2d", client, Buffer.from(JSON.stringify({ t: "auth", mac: pin.mac })));
add("d2c", device, Buffer.from(JSON.stringify({ t: "auth", ok: true, tok })));
add("d2c", device, Buffer.from(JSON.stringify({ t: "upd", v: { notes: "ä€😀 ".repeat(40) } })), false, 100);
add("c2d", client, Buffer.from(JSON.stringify({ t: "set", id: "notes", v: "x".repeat(1500) })));
add("c2d", client, fill("ota frame", 257), true);
add("d2c", device, Buffer.from("{}"));

const lines = records.slice(0, 3).map((r) => ({ record: r.record, line: "~" + un(r.record).toString("base64") }));

const out = {
  about: "Encrypted channel vectors (PROTOCOL.md 8). Generated by enc/gen.mjs; do not edit. All binary values are lowercase hex.",
  prologue: PROLOGUE,
  x25519: x25519Vec,
  aead,
  psk: { tok, psk: hex(psk) },
  handshakes,
  pin,
  records: { c2d: nn.c2d, d2c: nn.d2c, list: records },
  lines,
};
const text = JSON.stringify(out, null, 1) + "\n";
const file = join(here, "vectors.json");
if (process.argv.includes("--check")) {
  must(readFileSync(file, "utf8") === text, "enc/vectors.json is stale, run node enc/gen.mjs");
  console.log(`enc vectors: ${x25519Vec.length} x25519, ${aead.length} aead, ${handshakes.length} handshakes, ${records.length} records ok`);
} else {
  writeFileSync(file, text);
  console.log("wrote " + file);
}
