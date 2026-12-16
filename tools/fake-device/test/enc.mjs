// Encrypted channel (PROTOCOL.md 8): both key exchanges, the bound PIN proof, records, limits and the knobs on top.
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { createHash } from "node:crypto";
import WebSocket from "ws";
import { FakeDevice } from "../src/index.mjs";
import { initiate, pskOf, Channel, hmacPin, aeadSeal } from "../src/enc.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const { makeValidator } = await import(join(here, "..", "..", "..", "protocol", "test", "validate.mjs"));
const v = makeValidator();

let failures = 0, checks = 0;
setTimeout(() => { console.log("FAIL: enc test timed out"); process.exit(1); }, 60000).unref();
const assert = (cond, msg) => { checks++; if (!cond) { failures++; console.log("FAIL", msg); } else if (process.env.DEBUG) console.log("ok", msg); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// A client that speaks plaintext until a kx answer arrives, then records.
function connect(port) {
  const ws = new WebSocket(`ws://127.0.0.1:${port}/ws`);
  const queue = [], waiters = [];
  const c = { ws, chan: null, hs: null, h: "", frames: { text: 0, bin: 0 }, closed: null };
  const push = (m) => {
    if (!v.d2c(m)) { failures++; console.log("FAIL schema d2c:", JSON.stringify(m).slice(0, 200), v.d2c.errors?.slice(0, 2)); }
    if (waiters.length) waiters.shift()(m); else queue.push(m);
  };
  ws.on("message", (d, bin) => {
    if (bin) { c.frames.bin++; const m = c.chan?.open(d); if (m && !m.oversize) push(JSON.parse(m.data.toString())); return; }
    c.frames.text++;
    const m = JSON.parse(d.toString());
    if (m.t === "kx" && m.d && c.hs) {
      const keys = c.hs.finish(Buffer.from(m.d, "hex"));
      if (keys) { c.chan = new Channel(keys.c2d, keys.d2c, { maxText: 1 << 22 }); c.h = keys.h; }
    }
    push(m);
  });
  ws.on("close", (code) => { c.closed = code; while (waiters.length) waiters.shift()(null); });
  c.next = () => queue.length ? Promise.resolve(queue.shift()) : new Promise((r) => waiters.push(r));
  c.until = async (pred, max = 400) => { for (let i = 0; i < max; i++) { const m = await c.next(); if (m === null) return null; if (pred(m)) return m; } throw new Error("message not seen"); };
  c.hello = (method, extra = {}, opt = {}) => {
    c.hs = initiate(method, opt);
    const msg = { t: "hello", v: 1, client: "app", ...extra, kx: { m: method, d: c.hs.msg1.toString("hex") } };
    assert(v.c2d(msg), "c2d schema hello kx");
    ws.send(JSON.stringify(msg));
  };
  c.send = (m) => { assert(v.c2d(m), "c2d schema " + JSON.stringify(m).slice(0, 80)); for (const r of c.chan.sealMessage(Buffer.from(JSON.stringify(m)))) ws.send(r); };
  return new Promise((r) => ws.on("open", () => r(c)));
}

// 1. nn with a PIN: kx is the only text frame, the proof is bound to the handshake hash
const dev = new FakeDevice({ pin: "1234", quiet: true, simulate: false });
const port = await dev.listen(0, "127.0.0.1");
dev.widget("notes").maxlen = 2000;
let c = await connect(port);
c.hello("nn");
let k = await c.next();
assert(k.t === "kx" && k.m === "nn" && /^[0-9a-f]{96}$/.test(k.d) && c.chan, "kx accepted");
let h = await c.next();
assert(h.t === "hello" && h.ok === false && h.auth === "pin" && /^[0-9a-f]{32}$/.test(h.nonce), "hello arrives as a record and asks for the pin");
c.send({ t: "set", id: "pump", v: true });
let e = await c.next();
assert(e.t === "err" && e.code === 3, "unauthenticated set inside the channel is err 3");
c.send({ t: "auth", mac: hmacPin("1234", h.nonce, h.id) });
let a = await c.next();
assert(a.t === "auth" && a.ok === false && a.left === 4, "a proof without the handshake hash is rejected");
c.send({ t: "hello", v: 1, client: "app" });
h = await c.next();
assert(h.t === "hello" && h.ok === false && h.nonce, "hello inside the channel gives a fresh nonce");
c.send({ t: "auth", mac: hmacPin("1234", h.nonce, h.id, c.h) });
a = await c.next();
assert(a.t === "auth" && a.ok === true && /^[0-9a-f]{32}$/.test(a.tok), "bound proof yields a token");
const tok = a.tok;
const ui = await c.next();
assert(ui.t === "ui" && ui.w.length > 30, "ui reassembled from records");
assert(JSON.stringify(ui).length > 2048 && c.frames.bin > 6, "ui spans several records");
const upd = await c.next();
assert(upd.t === "upd" && "temp" in upd.v, "upd follows");
assert(c.frames.text === 1, "exactly one plaintext frame (kx)");

// 2. traffic, a replayed record, plaintext ignored, a lost chunk, oversize
c.send({ t: "set", id: "target", v: 40 });
let u = await c.until((m) => m.t === "upd" && m.v.target === 40);
assert(u, "set echoed");
const one = c.chan.seal(3, Buffer.from(JSON.stringify({ t: "set", id: "target", v: 41 })));
c.ws.send(one);
await c.until((m) => m.t === "upd" && m.v.target === 41);
c.ws.send(one);
c.ws.send(JSON.stringify({ t: "set", id: "target", v: 42 }));
const big = Buffer.from(JSON.stringify({ t: "set", id: "notes", v: "y".repeat(1500) }));
const parts = c.chan.sealMessage(big, { chunk: 400 });
assert(parts.length === 4, "message split in 4 records");
c.ws.send(parts[0]); c.ws.send(parts[1]); c.ws.send(parts[3]);
c.send({ t: "sys", cmd: "info" });
let info = await c.until((m) => m.t === "sys" || m.t === "upd" || m.t === "err");
assert(info.t === "sys" && info.cmd === "info", "replay, plaintext and a message with a lost chunk are all dropped silently");
assert(dev.values.target === 41 && dev.values.notes !== "y".repeat(1500), "dropped frames changed nothing");
for (const r of c.chan.sealMessage(big, { chunk: 400 })) c.ws.send(r);
c.send({ t: "sys", cmd: "info" });
await c.until((m) => m.t === "sys");
assert(dev.values.notes.length === 1500, "chunked client message reassembled");
for (const r of c.chan.sealMessage(Buffer.from(JSON.stringify({ t: "set", id: "notes", v: "z".repeat(2100) })))) c.ws.send(r);
e = await c.until((m) => m.t === "err");
assert(e.code === 2, "oversize message is err 2, sent as a record");
const forged = Buffer.concat([Buffer.alloc(8, 0xff), aeadSeal(Buffer.alloc(32, 7), 0xffffffffffffffffn, Buffer.alloc(0), Buffer.from([3, 0x7b, 0x7d]))]);
c.ws.send(forged);
c.send({ t: "set", id: "target", v: 43 });
u = await c.until((m) => m.t === "upd" && m.v.target === 43);
assert(u, "a record under a wrong key does not advance the counter");

// 3. OTA through the channel
const image = Buffer.alloc(9000, 0x5a);
c.send({ t: "sys", cmd: "ota.begin", size: image.length, md5: createHash("md5").update(image).digest("hex") });
await c.until((m) => m.t === "sys" && m.cmd === "ota.begin" && m.ok);
for (let off = 0; off < image.length; off += 4096) for (const r of c.chan.sealMessage(image.subarray(off, off + 4096), { binary: true })) c.ws.send(r);
const done = await c.until((m) => m.t === "sys" && m.cmd === "ota.done");
assert(done.ok === true, "ota image accepted through binary records");
c.ws.close();

// 4. psk reconnect: no token on the wire, authenticated by the handshake
c = await connect(port);
c.hello("psk", {}, { psk: pskOf(tok) });
k = await c.next();
assert(k.t === "kx" && k.m === "psk" && k.d && c.chan, "psk accepted");
h = await c.next();
assert(h.t === "hello" && h.ok === true && h.auth === "pin" && !h.nonce, "psk session is authenticated without auth");
assert((await c.next()).t === "ui", "ui follows a psk hello");
c.ws.close();

// 5. psk with an unknown token is refused, the same connection goes on with nn
c = await connect(port);
c.hello("psk", {}, { psk: pskOf("f".repeat(32)) });
k = await c.next();
assert(k.t === "kx" && k.m === "psk" && !k.d && k.ms.includes("nn") && k.ms.includes("psk") && !c.chan, "unknown token refused with the method list");
c.hello("nn");
k = await c.next();
h = await c.next();
assert(k.d && h.t === "hello" && h.ok === false && h.nonce, "nn on the same connection after the refusal");
c.ws.close();

// 6. unknown method and malformed d are refused
c = await connect(port);
c.ws.send(JSON.stringify({ t: "hello", v: 1, client: "app", kx: { m: "cpace", d: "00".repeat(40) } }));
k = await c.next();
assert(k.t === "kx" && k.m === "cpace" && !k.d && k.ms.length === 2, "unknown method refused");
c.ws.send(JSON.stringify({ t: "hello", v: 1, client: "app", kx: { m: "nn", d: "zz" } }));
k = await c.next();
assert(k.t === "kx" && !k.d, "malformed d refused");
c.ws.send(JSON.stringify({ t: "hello", v: 1, client: "app", kx: { m: "nn", d: "00".repeat(32) } }));
k = await c.next();
assert(k.t === "kx" && !k.d, "all-zero public key refused");
c.ws.close();

// 7. nn with a token from a plaintext session in clear: authenticated at once
c = await connect(port);
c.hello("nn", { tok });
k = await c.next();
h = await c.next();
assert(k.d && h.ok === true, "legacy token in the plaintext hello authenticates the nn session");
c.ws.close();

// 8. plaintext hello still works on the same device
c = await connect(port);
c.ws.send(JSON.stringify({ t: "hello", v: 1, client: "app", tok }));
h = await c.next();
assert(h.t === "hello" && h.ok === true && c.frames.bin === 0, "plaintext session unchanged");
c.ws.close();
await dev.close();

// 9. a device without the channel ignores kx
{
  const old = new FakeDevice({ quiet: true, simulate: false, enc: false });
  const p = await old.listen(0, "127.0.0.1");
  const x = await connect(p);
  x.hello("nn");
  const hh = await x.next();
  assert(hh.t === "hello" && hh.ok === true && !x.chan, "device without encryption answers a plain hello");
  assert((await x.next()).t === "ui", "and goes on in plaintext");
  x.ws.close();
  await old.close();
}

// 10. require-enc: plaintext hello is err 11, kx works, no PIN means nn is ready at once
{
  const strict = new FakeDevice({ quiet: true, simulate: false, requireEnc: true });
  const p = await strict.listen(0, "127.0.0.1");
  const x = await connect(p);
  x.ws.send(JSON.stringify({ t: "hello", v: 1, client: "app" }));
  const er = await x.next();
  assert(er.t === "err" && er.code === 11 && er.ref === "hello", "plaintext hello refused with err 11");
  x.hello("nn");
  const kk = await x.next(), hh = await x.next();
  assert(kk.d && hh.ok === true && hh.auth === "none", "nn on a device without a PIN is ready at once");
  assert((await x.next()).t === "ui", "ui follows");
  x.ws.close();
  await strict.close();
}

// 11. knobs on top of the channel: slow ui, latency, huge ui, drop-every
{
  const slow = new FakeDevice({ quiet: true, simulate: false, slowUi: true, latency: 5, hugeUi: 300, fragmentSize: 700, fragmentDelay: 1 });
  const p = await slow.listen(0, "127.0.0.1");
  const x = await connect(p);
  x.hello("nn");
  await x.next();
  const hh = await x.next(), uu = await x.next(), vv = await x.next();
  assert(hh.ok === true && uu.t === "ui" && uu.w.length >= 300 && vv.t === "upd", "huge ui through slow records");
  x.ws.close();
  await slow.close();
  const drop = new FakeDevice({ quiet: true, simulate: false, dropEvery: 3 });
  const dp = await drop.listen(0, "127.0.0.1");
  const y = await connect(dp);
  y.hello("nn");
  await y.until((m) => m === null).catch(() => null);
  await sleep(50);
  assert(y.closed === 4000, "drop-every still closes the socket");
  await drop.close();
}

console.log(failures ? `${failures} of ${checks} checks failed` : `enc: ${checks} checks ok`);
process.exit(failures ? 1 : 0);
