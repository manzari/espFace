import { c2d, decode, encode } from "./proto/codec";
import { Channel, fromHex, initiate, pskOf, toHex, type Handshake } from "./proto/enc";
import { hmacPin } from "./proto/hmac";
import type { D2C, ErrMsg, KxMsg, Value } from "./proto/types";
import type { Store } from "./store";
import { WsClient } from "./transport/ws";

const ls = {
  get(k: string) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k: string, v: string) { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
  del(k: string) { try { localStorage.removeItem(k); } catch { /* ignore */ } },
};

// Handshake state machine (PROTOCOL.md 3): hello -> auth (PIN) -> time -> traffic, plus reconnect.
// The first hello of a connection asks for the encrypted channel (PROTOCOL.md 8); a device without it answers in plaintext.
export class Session {
  ws: WsClient;
  private chan: Channel | null = null;
  private hs: Handshake | null = null;
  private h = "";
  private lockTimer: ReturnType<typeof setTimeout> | null = null;
  private pendingPin: string | null = null;
  private lastPin: string | null = null;
  private pinRetried = false;
  private onVisibility = () => { if (typeof document === "undefined") return; if (document.hidden) this.ws.pause(); else this.ws.resume(); };

  constructor(public store: Store, public host: string, opts: { backoff?: (attempt: number) => number } = {}) {
    this.ws = new WsClient(host, { onOpen: () => this.onOpen(), onClose: () => this.onClose(), onMessage: (t) => this.onText(t), onBinary: (b) => this.onRecord(b) }, opts);
  }

  start() {
    this.store.setConn("connecting");
    this.ws.connect();
    if (typeof document !== "undefined") document.addEventListener("visibilitychange", this.onVisibility);
  }

  stop() {
    if (typeof document !== "undefined") document.removeEventListener("visibilitychange", this.onVisibility);
    if (this.lockTimer) clearTimeout(this.lockTimer);
    this.lockTimer = null;
    this.ws.close();
  }

  private tokenKey(id: string) { return `espface.tok.${id}`; }
  private encKey(id: string) { return `espface.enc.${id}`; }
  private knownId() { return this.store.device?.id ?? ls.get(`espface.id.${this.host}`); }
  private knowsEnc(id: string | null | undefined) { return !!id && ls.get(this.encKey(id)) === "1"; }
  private token(): string | undefined {
    const id = this.knownId();
    return (id && ls.get(this.tokenKey(id))) || undefined;
  }

  private onOpen() {
    this.chan = null; this.h = "";
    this.store.setConn("connecting");
    this.helloKx();
  }

  // psk when a token is stored and the device is known to encrypt: the token then stays off the wire. Else nn.
  private helloKx() {
    const tok = this.token(), psk = !!tok && this.knowsEnc(this.knownId());
    try { this.hs = initiate(psk ? "psk" : "nn", psk ? pskOf(tok!) : undefined); } catch { this.hs = null; }
    const hs = this.hs;
    this.ws.send(encode(c2d.hello(psk ? undefined : tok, hs ? { m: hs.method, d: toHex(hs.msg1) } : undefined)));
  }

  // The UI model stays (last known state is shown while reconnecting); only per-connection state is reset.
  private onClose() {
    this.chan = null; this.hs = null; this.h = "";
    this.setEncrypted(false);
    if (this.store.conn !== "locked" && this.store.conn !== "downgrade") this.store.setConn("offline");
    this.store.reset();
  }

  private setEncrypted(on: boolean) { if (this.store.encrypted !== on) { this.store.encrypted = on; this.store.emit("conn"); } }

  // Plaintext frames: everything before the kx answer, and whole sessions of a device without the channel.
  private onText(text: string) {
    if (this.chan) return;
    const m = decode(text);
    if (!m) return;
    if (m.t === "kx") return this.onKx(m);
    if (m.t === "hello" && this.hs) {
      this.hs = null;
      if (this.knowsEnc(m.id) || this.knowsEnc(this.knownId())) return this.downgrade();
    }
    this.handle(m);
  }

  private onRecord(rec: Uint8Array) {
    const o = this.chan?.open(rec);
    if (!o || o.binary) return;
    const m = decode(new TextDecoder().decode(o.data));
    if (m) this.handle(m);
  }

  private onKx(m: KxMsg) {
    const hs = this.hs;
    this.hs = null;
    if (!hs) return;
    if (typeof m.d === "string") {
      const msg2 = fromHex(m.d), keys = msg2 && hs.finish(msg2);
      if (!keys) return this.ws.drop();
      this.chan = new Channel(keys.c2d, keys.d2c);
      this.h = keys.h;
      this.setEncrypted(true);
      return;
    }
    const id = this.knownId();
    if (hs.method === "psk") { if (id) ls.del(this.tokenKey(id)); return this.helloKx(); }
    if (this.knowsEnc(id)) return this.downgrade();
    this.send(c2d.hello(this.token()));
  }

  private downgrade() {
    this.store.setConn("downgrade");
    this.ws.close();
  }

  // The user accepts a plaintext session with a device that encrypted before: its token and that record go.
  allowPlaintext() {
    const id = this.knownId();
    if (id) { ls.del(this.tokenKey(id)); ls.del(this.encKey(id)); }
    this.store.setConn("connecting");
    this.ws.connect();
  }

  private handle(m: D2C) {
    this.store.apply(m);
    if (m.t === "hello") this.onHello(m);
    else if (m.t === "auth") this.onAuth(m);
    else if (m.t === "err") this.onErr(m);
  }

  private onHello(m: Extract<D2C, { t: "hello" }>) {
    ls.set(`espface.id.${this.host}`, m.id);
    if (this.chan) ls.set(this.encKey(m.id), "1");
    if (m.ok) return this.authenticated();
    if (m.lock) return this.locked(m.lock);
    if (this.token()) ls.del(this.tokenKey(m.id));
    if (this.pendingPin && m.nonce) { const pin = this.pendingPin; this.pendingPin = null; void this.submitPin(pin); return; }
    this.store.setConn("pin", this.store.authLeft);
  }

  private onAuth(m: Extract<D2C, { t: "auth" }>) {
    if (m.ok) {
      if (m.tok && this.store.device) ls.set(this.tokenKey(this.store.device.id), m.tok);
      return this.authenticated();
    }
    if (m.lock) return this.locked(m.lock);
    this.lastPin = null;
    this.store.setConn("pin", m.left);
    this.send(c2d.hello());
  }

  // err 5 on auth without an auth reply (flaky device): retry the same PIN once with a fresh nonce, then ask again.
  private onErr(m: ErrMsg) {
    if (m.ref !== "auth" || this.store.conn === "ready") return;
    if (this.lastPin && !this.pinRetried) { this.pinRetried = true; this.pendingPin = this.lastPin; this.send(c2d.hello()); return; }
    this.lastPin = null;
    this.store.setConn("pin", this.store.authLeft);
    this.send(c2d.hello());
  }

  private locked(seconds: number) {
    this.store.lockUntil = Date.now() + seconds * 1000;
    this.store.setConn("locked");
    if (this.lockTimer) clearTimeout(this.lockTimer);
    this.lockTimer = setTimeout(() => { this.lockTimer = null; if (this.ws.open) this.send(c2d.hello(this.token())); else this.ws.reconnect(); }, seconds * 1000 + 500);
  }

  private authenticated() {
    this.lastPin = null;
    this.pinRetried = false;
    this.store.setConn("ready");
    this.send(c2d.time());
    const first = this.store.firstPage();
    if (this.store.page && this.store.page !== first) this.send(c2d.page(this.store.page));
  }

  async submitPin(pin: string) {
    const d = this.store.device;
    this.lastPin = pin;
    if (!d?.nonce) { this.pendingPin = pin; this.send(c2d.hello()); return; }
    const mac = await hmacPin(pin, d.nonce, d.id + this.h);
    d.nonce = undefined;
    this.send(c2d.auth(mac));
  }

  forget() { if (this.store.device) ls.del(this.tokenKey(this.store.device.id)); }

  send(msg: object): boolean {
    if (!this.chan) return this.ws.send(encode(msg));
    let ok = true;
    for (const r of this.chan.sealMessage(new TextEncoder().encode(encode(msg)))) ok = this.ws.sendBinary(r) && ok;
    return ok;
  }
  set(id: string, v: Value) { this.store.setLocal(id, v); return this.send(c2d.set(id, v)); }
  ev(id: string, v?: 0 | 1 | "u" | "d" | "l" | "r" | "c") { return this.send(c2d.ev(id, v)); }
  dlg(id: string, ok: boolean, v?: string) { this.store.closeDialog(id); return this.send(c2d.dlg(id, ok, v)); }
  page(id: string) { this.store.setPage(id); return this.send(c2d.page(id)); }
  sys(cmd: string, extra: Record<string, unknown> = {}) { return this.send(c2d.sys(cmd, extra)); }
  sendBinary(b: Uint8Array) { return this.ws.sendBinary(this.chan ? this.chan.sealMessage(b, true)[0] : b); }
  bufferedAmount() { return this.ws.bufferedAmount; }
}

// Dev page (index.html with data-dev) uses ?host= or the remembered host; a device-served page uses its own host.
export function resolveHost(): string | null {
  const q = new URLSearchParams(location.search).get("host");
  if (q) { ls.set("espface.host", q); return q; }
  const dev = document.getElementById("app")?.hasAttribute("data-dev");
  if (!dev) return location.host;
  return ls.get("espface.host");
}

export function rememberHost(h: string) { ls.set("espface.host", h); }
