// Encrypted channel (PROTOCOL.md 8): primitives and handshake against protocol/enc/vectors.json, record rules,
// and the session against the in-process fake device.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeAll, describe, expect, it } from "vitest";
import { Channel, aeadOpen, aeadSeal, fromHex, initiate, pskOf, toHex, x25519, x25519Public } from "../src/proto/enc";
import { hmacPin } from "../src/proto/hmac";
import { Session } from "../src/session";
import { Store } from "../src/store";
import { protoDir } from "./vectors";
// eslint-disable-next-line @typescript-eslint/ban-ts-comment
// @ts-ignore plain JS module from tools/
import { FakeDevice } from "../../tools/fake-device/src/index.mjs";

interface Rec { dir: "c2d" | "d2c"; msg: number; ctr: number; flags: number; record: string; text?: string; bin?: string }
const V = JSON.parse(readFileSync(join(protoDir, "enc", "vectors.json"), "utf8")) as {
  x25519: { priv: string; pub: string; peer: string; shared: string }[];
  aead: { key: string; n: number; ad: string; plain: string; sealed: string }[];
  psk: { tok: string; psk: string };
  handshakes: { m: "nn" | "psk"; e_c: string; msg1: string; msg2: string; h: string; c2d: string; d2c: string }[];
  pin: { pin: string; nonce: string; id: string; h: string; mac: string };
  records: { c2d: string; d2c: string; list: Rec[] };
};
const un = (s: string) => fromHex(s)!;
const utf8 = (s: string) => new TextEncoder().encode(s);

describe("primitives", () => {
  it("x25519 matches every vector", () => {
    expect(V.x25519.length).toBe(6);
    for (const v of V.x25519) {
      expect(toHex(x25519Public(un(v.priv)))).toBe(v.pub);
      expect(toHex(x25519(un(v.priv), un(v.peer)))).toBe(v.shared);
    }
    expect(x25519(un(V.x25519[0].priv), new Uint8Array(32)).every((b) => b === 0)).toBe(true);
  });

  it("chacha20-poly1305 seals and opens every vector and rejects changes", () => {
    expect(V.aead.length).toBe(9);
    for (const v of V.aead) {
      const key = un(v.key), ad = un(v.ad), n = BigInt(v.n);
      expect(toHex(aeadSeal(key, n, ad, un(v.plain)))).toBe(v.sealed);
      expect(toHex(aeadOpen(key, n, ad, un(v.sealed))!)).toBe(v.plain);
      const bad = un(v.sealed); bad[bad.length - 1] ^= 1;
      expect(aeadOpen(key, n, ad, bad)).toBeNull();
      expect(aeadOpen(key, n + 1n, ad, un(v.sealed))).toBeNull();
      expect(aeadOpen(key, n, utf8("x"), un(v.sealed))).toBeNull();
    }
    expect(aeadOpen(un(V.aead[0].key), 0n, new Uint8Array(0), new Uint8Array(15))).toBeNull();
  });

  it("derives the psk from the token and binds the PIN proof to the handshake hash", async () => {
    expect(toHex(pskOf(V.psk.tok))).toBe(V.psk.psk);
    expect(await hmacPin(V.pin.pin, V.pin.nonce, V.pin.id + V.pin.h)).toBe(V.pin.mac);
  });

  it("hex helpers reject what is not lowercase hex", () => {
    expect(fromHex("0g")).toBeNull(); expect(fromHex("abc")).toBeNull(); expect(fromHex("AB")).toBeNull();
    expect(toHex(fromHex("00ff10")!)).toBe("00ff10");
  });
});

describe("handshake", () => {
  it("reproduces both vectors byte for byte", () => {
    for (const v of V.handshakes) {
      const hs = initiate(v.m, v.m === "psk" ? pskOf(V.psk.tok) : undefined, un(v.e_c));
      expect(toHex(hs.msg1)).toBe(v.msg1);
      const keys = hs.finish(un(v.msg2))!;
      expect(keys.h).toBe(v.h);
      expect(toHex(keys.c2d)).toBe(v.c2d);
      expect(toHex(keys.d2c)).toBe(v.d2c);
    }
  });

  it("refuses an altered, short or low-order answer", () => {
    for (const v of V.handshakes) {
      const mk = () => initiate(v.m, v.m === "psk" ? pskOf(V.psk.tok) : undefined, un(v.e_c));
      const bad = un(v.msg2); bad[40] ^= 1;
      expect(mk().finish(bad)).toBeNull();
      expect(mk().finish(un(v.msg2).subarray(0, 47))).toBeNull();
      expect(mk().finish(new Uint8Array(48))).toBeNull();
    }
    const wrong = initiate("psk", pskOf("f".repeat(32)), un(V.handshakes[1].e_c));
    expect(wrong.finish(un(V.handshakes[1].msg2))).toBeNull();
  });
});

describe("records", () => {
  const list = V.records.list;
  const client = () => new Channel(un(V.records.c2d), un(V.records.d2c));

  it("seals the client records of the vectors and opens the device records", () => {
    const ch = client();
    const byMsg = new Map<number, Rec[]>();
    for (const r of list) byMsg.set(r.msg, [...(byMsg.get(r.msg) ?? []), r]);
    let sealed = 0, opened = 0;
    for (const recs of byMsg.values()) {
      const lastRec = recs[recs.length - 1];
      if (recs[0].dir === "c2d") {
        const out = lastRec.bin !== undefined ? ch.sealMessage(un(lastRec.bin), true) : ch.sealMessage(utf8(lastRec.text!));
        expect(out.map(toHex)).toEqual(recs.map((r) => r.record));
        sealed += out.length;
      } else {
        const got = recs.map((r) => ch.open(un(r.record)));
        expect(got.slice(0, -1).every((g) => g === null)).toBe(true);
        expect(new TextDecoder().decode(got[got.length - 1]!.data)).toBe(lastRec.text);
        opened += recs.length;
      }
    }
    expect(sealed).toBeGreaterThanOrEqual(4);
    expect(opened).toBeGreaterThanOrEqual(6);
  });

  it("drops replays, short and altered records, and messages with a missing chunk", () => {
    const dev = new Channel(un(V.records.d2c), un(V.records.c2d)), ch = client();
    const text = (s: string) => dev.sealMessage(utf8(s));
    const [a] = text("{\"a\":1}");
    expect(new TextDecoder().decode(ch.open(a)!.data)).toBe("{\"a\":1}");
    expect(ch.open(a)).toBeNull();
    expect(ch.open(a.subarray(0, 24))).toBeNull();
    const [b] = text("{\"b\":1}"); const bad = b.slice(); bad[10] ^= 1;
    expect(ch.open(bad)).toBeNull();
    expect(ch.open(b)).not.toBeNull();
    const long = "x".repeat(2500), parts = text(long);
    expect(parts.length).toBe(3);
    expect(ch.open(parts[0])).toBeNull(); expect(ch.open(parts[2])).toBeNull();     // chunk 2 lost
    expect(ch.open(parts[1])).toBeNull();                                           // and it cannot come late
    const again = text(long);
    expect(ch.open(again[0])).toBeNull(); expect(ch.open(again[1])).toBeNull();
    expect(new TextDecoder().decode(ch.open(again[2])!.data)).toBe(long);
    const stray = dev.seal(1, utf8("}"));                                             // a last chunk without a first
    expect(ch.open(stray)).toBeNull();
    const [bin] = dev.sealMessage(Uint8Array.of(1, 2, 3), true);
    expect(ch.open(bin)).toEqual({ binary: true, data: Uint8Array.of(1, 2, 3) });
    const small = new Channel(un(V.records.c2d), un(V.records.d2c), 100);
    const d2 = new Channel(un(V.records.d2c), un(V.records.c2d));
    expect(small.open(d2.sealMessage(utf8("y".repeat(101)))[0])).toBeNull();          // over the size limit
    expect(small.open(d2.sealMessage(utf8("ok"))[0])).not.toBeNull();
  });
});

type Fake = { listen(port: number, host: string): Promise<number>; close(): Promise<void>; clients: Set<{ keyed?: boolean; chan?: unknown; authed: boolean }>; tokens: Set<string>; values: Record<string, unknown>; id: string };
const devices: Fake[] = [];
const sessions: Session[] = [];
const storage = new Map<string, string>();

async function device(opts: Record<string, unknown>, port = 0): Promise<{ dev: Fake; host: string; port: number }> {
  const dev = new FakeDevice({ quiet: true, simulate: false, ...opts }) as Fake;
  devices.push(dev);
  const p = await dev.listen(port, "127.0.0.1");
  return { dev, host: `127.0.0.1:${p}`, port: p };
}
function session(host: string) {
  const s = new Session(new Store(), host, { backoff: () => 15 });
  sessions.push(s);
  s.start();
  return s;
}
async function until(cond: () => boolean, what: string, ms = 8000) {
  const end = Date.now() + ms;
  while (!cond()) { if (Date.now() > end) throw new Error(`timeout: ${what}`); await new Promise((r) => setTimeout(r, 5)); }
}
const only = (d: Fake) => [...d.clients][0];

beforeAll(() => {
  (globalThis as unknown as { localStorage: unknown }).localStorage = { getItem: (k: string) => storage.get(k) ?? null, setItem: (k: string, v: string) => storage.set(k, v), removeItem: (k: string) => storage.delete(k) };
});
afterEach(async () => {
  for (const s of sessions.splice(0)) s.stop();
  for (const d of devices.splice(0)) await d.close();
  storage.clear();
});

describe("session over the encrypted channel", () => {
  it("pairs with nn and a bound PIN proof, then reconnects with psk and no token on the wire", async () => {
    const { dev, host } = await device({ pin: "1234" });
    const s = session(host);
    await until(() => s.store.conn === "pin", "pin prompt");
    expect(s.store.encrypted).toBe(true);
    expect(only(dev).chan).toBeTruthy();
    await s.submitPin("0000");
    await until(() => s.store.authLeft === 4, "wrong pin counted");
    await until(() => !!s.store.device?.nonce, "fresh nonce");
    await s.submitPin("1234");
    await until(() => s.store.conn === "ready" && s.store.order.length > 30, "ready with ui");
    expect(storage.get(`espface.enc.${dev.id}`)).toBe("1");
    const tok = storage.get(`espface.tok.${dev.id}`)!;
    expect(dev.tokens.has(tok)).toBe(true);
    s.set("target", 44);
    await until(() => dev.values.target === 44, "set arrives through the channel");

    s.ws.reconnect(0);
    await until(() => s.store.conn !== "ready", "dropped");
    await until(() => s.store.conn === "ready" && dev.clients.size === 1 && only(dev).authed, "ready again");
    expect(only(dev).keyed).toBe(true);
    expect(s.store.encrypted).toBe(true);

    dev.tokens.clear();                                    // revoked: psk refused, nn follows on the same socket
    s.ws.reconnect(0);
    await until(() => s.store.conn === "pin", "pin prompt after the refusal");
    expect(storage.has(`espface.tok.${dev.id}`)).toBe(false);
    expect(s.store.encrypted).toBe(true);
    expect(s.ws.attempts).toBeLessThanOrEqual(3);
  });

  it("sends a token from a plaintext session along with nn once, then switches to psk", async () => {
    const { dev, host } = await device({ pin: "1234" });
    const tok = "0123456789abcdef0123456789abcdef";
    dev.tokens.add(tok);
    storage.set(`espface.id.${host}`, dev.id); storage.set(`espface.tok.${dev.id}`, tok);
    const s = session(host);
    await until(() => s.store.conn === "ready", "ready");
    expect(s.store.encrypted).toBe(true); expect(only(dev).keyed).toBe(false);
    s.ws.reconnect(0);
    await until(() => s.store.conn !== "ready", "dropped");
    await until(() => s.store.conn === "ready" && dev.clients.size === 1, "ready again");
    expect(only(dev).keyed).toBe(true);
  });

  it("works in plaintext with a device that has no channel, and with one that requires it", async () => {
    const old = await device({ enc: false, pin: "1234" });
    const a = session(old.host);
    await until(() => a.store.conn === "pin", "pin prompt");
    expect(a.store.encrypted).toBe(false);
    await a.submitPin("1234");
    await until(() => a.store.conn === "ready", "ready in plaintext");
    expect(storage.has(`espface.enc.${old.dev.id}`)).toBe(false);
    a.set("target", 33);
    await until(() => old.dev.values.target === 33, "plaintext set");
    a.stop();
    const strict = await device({ requireEnc: true, id: "b1b2b3" });
    const b = session(strict.host);
    await until(() => b.store.conn === "ready", "ready");
    expect(b.store.encrypted).toBe(true);
  });

  it("stops when a device that encrypted before answers in plaintext, until the user allows it", async () => {
    const first = await device({ pin: "1234" });
    const s = session(first.host);
    await until(() => s.store.conn === "pin", "pin prompt");
    await s.submitPin("1234");
    await until(() => s.store.conn === "ready", "ready");
    const tok = storage.get(`espface.tok.${first.dev.id}`)!;
    await first.dev.close(); devices.splice(devices.indexOf(first.dev), 1);
    const seen: unknown[] = [];
    const old = await device({ enc: false, pin: "1234" }, first.port);   // same address and id, no channel any more
    const onHello = (old.dev as unknown as { onHello: (c: unknown, m: unknown) => void }).onHello.bind(old.dev);
    (old.dev as unknown as { onHello: (c: unknown, m: unknown) => void }).onHello = (c, m) => { seen.push(m); onHello(c, m); };
    await until(() => s.store.conn === "downgrade", "downgrade reported");
    expect(JSON.stringify(seen)).not.toContain(tok);
    const attempts = s.ws.attempts;
    await new Promise((r) => setTimeout(r, 120));
    expect(s.ws.attempts).toBe(attempts);                  // no reconnect loop
    expect(old.dev.clients.size).toBe(0);
    s.allowPlaintext();
    await until(() => s.store.conn === "pin", "pin prompt in plaintext");
    expect(storage.has(`espface.enc.${first.dev.id}`)).toBe(false);
    expect(storage.has(`espface.tok.${first.dev.id}`)).toBe(false);
    expect(s.store.encrypted).toBe(false);
  });

  it("carries a huge ui sent in slow records", async () => {
    const { host } = await device({ slowUi: true, hugeUi: 300, fragmentSize: 700, fragmentDelay: 1 });
    const s = session(host);
    await until(() => s.store.conn === "ready" && s.store.order.length >= 300, "huge ui");
    expect(s.store.encrypted).toBe(true);
  });
});
