import 'dart:async';
import 'dart:convert';
import 'dart:math' as math;
import 'dart:typed_data';

import '../../core/proto/enc.dart';
import '../../core/proto/hmac.dart';
import '../../core/proto/messages.dart' show Json;
import '../../core/transport/transport.dart';

/// Library version the demo devices report. The store screenshots show it.
const demoFirmware = '1.2.0';

const _flush = Duration(milliseconds: 100);
const _second = Duration(seconds: 1);
const _lockAfter = 5;
const _lockSeconds = 60;
const _lockMaxSeconds = 3600;
const _lockForget = Duration(hours: 6);
const _maxClients = 4;
const _maxMessage = 2048;
const _logHistory = 20;

/// How far back a device simulates when it is opened, and how much chart history it keeps.
const demoHistory = Duration(minutes: 10);

abstract final class DemoErr {
  static const json = 1, big = 2, unauth = 3, locked = 4, pin = 5, id = 6, value = 7, cap = 8, busy = 9, ota = 10, enc = 11;
}

/// What a demo device takes from outside: its clock, the seed of its simulation, whether it may serve
/// pictures on the loopback address, and a tap on every message before it is sealed.
class DemoEnv {
  const DemoEnv({required this.clock, required this.seed, this.media = true, this.tap});
  final DateTime Function() clock;
  final int seed;
  final bool media;
  final void Function(String deviceId, Json msg)? tap;
}

/// The far end of a connection to a [DemoDevice]; DemoTransport is the only implementation.
abstract interface class DemoLink {
  void deliver(Inbound unit);
  void drop([Object? error]);
}

class _Client {
  _Client(this.link, this.page);
  final DemoLink link;
  String page;
  bool hello = false, authed = false, keyed = false, allPages = false;
  String? nonce;
  Channel? chan;
  String h = '';
  final dirty = <String>{};
  Timer? flush;
}

class _Ota {
  _Ota({this.client, this.size = 0});
  final _Client? client;
  final int size;
  int got = 0;
  int lastPct = -1;
  DateTime? lastAt;
}

typedef DialogAnswer = ({bool ok, String? v});

/// Device side of protocol v1 for a device that exists only inside the app: hello, key exchange, PIN pairing and
/// lockout, page filtering, the 100 ms `upd` flush, dialogs, every `sys` command and OTA, after tools/fake-device.
/// Subclasses add the widgets and the simulation. State lives here, so it survives reconnects; timers only run
/// while a client is attached.
abstract class DemoDevice {
  DemoDevice(this.env, {required this.id, required this.name, required this.icon, required List<Json> widgets, required Json values})
      : widgets = [for (final w in widgets) Map<String, dynamic>.of(w)],
        values = Map<String, dynamic>.of(values),
        rng = math.Random(env.seed ^ id.codeUnits.fold(0, (a, c) => a * 31 + c)),
        bootAt = env.clock().subtract(const Duration(days: 3, hours: 7, minutes: 21));

  final DemoEnv env;
  final String id;
  final String name;
  final String icon;
  final List<Json> widgets;
  final Json values;
  final math.Random rng;

  String? pin;
  final tokens = <String>{};
  DateTime bootAt;
  String rebootReason = 'power';
  Json wifi = {'st': 'connected', 'ip': '192.168.1.50', 'ssid': 'Home', 'rssi': -58};

  int _failed = 0;
  int _lockLevel = 0;
  DateTime? _lockUntil;
  DateTime? _lastFail;
  DateTime? _refuseUntil;
  DateTime? _simAt;
  DateTime? _stamp;
  bool _replaying = false;
  int _dialogSeq = 0;
  _Ota? _ota;
  Future<void>? _waking;
  int _attaching = 0;
  Timer? _sim;
  final _clients = <DemoLink, _Client>{};
  final _timers = <Timer>{};
  final _dialogs = <String, void Function(DialogAnswer)>{};
  final _charts = <String, Map<String, List<List<num>>>>{};
  final _logs = <String, List<Json>>{};

  // ---- for subclasses ----------------------------------------------------

  /// One simulated second, ending at [t]. Runs live while a client is attached and to catch up when one attaches.
  void tick(DateTime t);
  void onSet(String id, dynamic v) {}
  void onEv(String id, dynamic v) {}

  /// Called before the first client of a session is served, and after the last one left.
  Future<void> wake() async {}
  Future<void> sleep() async {}

  /// The time of the simulated second inside [tick], the clock otherwise.
  DateTime get now => _stamp ?? env.clock();
  int get up => math.max(0, now.difference(bootAt).inMilliseconds);
  int get unix => now.millisecondsSinceEpoch ~/ 1000;

  Json? widget(String id) {
    for (final w in widgets) {
      if (w['id'] == id) return w;
    }
    return null;
  }

  void set(String id, dynamic v) {
    values[id] = v;
    for (final c in _clients.values) {
      if (c.authed) _markDirty(c, id);
    }
  }

  void pushPoint(String chart, String series, num value) {
    final ts = up;
    final pts = _charts.putIfAbsent(chart, () => {}).putIfAbsent(series, () => []);
    pts.add([ts, value]);
    final cut = pts.indexWhere((p) => p[0] >= ts - demoHistory.inMilliseconds);
    if (cut > 0) pts.removeRange(0, cut);
    _broadcast({'t': 'pts', 'id': chart, 's': series, 'p': [[ts, value]]});
  }

  /// Not while the simulation makes up for time the app spent frozen: nobody wants those all at once.
  void toast(String lvl, String msg) {
    if (!_replaying) _broadcast({'t': 'toast', 'lvl': lvl, 'msg': msg});
  }

  void logLine(String id, String msg, [String? color]) {
    final line = <String, dynamic>{'msg': msg, 'ts': up, 'c': ?color};
    final lines = _logs.putIfAbsent(id, () => []);
    lines.add(line);
    if (lines.length > _logHistory) lines.removeAt(0);
    _broadcast({'t': 'log', 'id': id, ...line});
  }

  void prop(String id, Json p) {
    final w = widget(id);
    if (w == null) return;
    w.addAll(p);
    _broadcast({'t': 'prop', 'id': id, 'p': p});
  }

  /// A dialog on every client; answers `ok: false` after [timeout] seconds or when the last client leaves.
  Future<DialogAnswer> dialog(String kind, String msg, {String? title, String? def, int timeout = 60}) {
    final id = 'd${++_dialogSeq}';
    final done = Completer<DialogAnswer>();
    late final Timer timer;
    void finish(DialogAnswer a) {
      if (_dialogs.remove(id) == null) return;
      timer.cancel();
      _timers.remove(timer);
      _broadcast({'t': 'dlg', 'id': id, 'close': true});
      done.complete(a);
    }

    timer = later(Duration(seconds: timeout), () => finish((ok: false, v: null)));
    _dialogs[id] = finish;
    _broadcast({'t': 'dlg', 'id': id, 'kind': kind, 'msg': msg, 'title': ?title, 'def': ?def, 'timeout': timeout});
    return done.future;
  }

  /// A timer that dies with the session: it is cancelled when the last client leaves.
  Timer later(Duration d, void Function() f) {
    if (_waking == null) return Timer(Duration.zero, () {})..cancel();
    late final Timer t;
    t = Timer(d, () {
      _timers.remove(t);
      f();
    });
    _timers.add(t);
    return t;
  }

  /// Closes every connection and refuses new ones for [d].
  void dropFor(Duration d) {
    _refuseUntil = env.clock().add(d);
    _dropAll('connection lost');
  }

  void reboot(String reason) {
    bootAt = env.clock();
    rebootReason = reason;
    _simAt = bootAt;
    _charts.clear();
    _logs.clear();
    _ota = null;
    if (wifi['st'] == 'connecting') wifi = {...wifi, 'st': 'connected', 'ip': '192.168.1.50', 'rssi': -60};
    _dropAll('device rebooted');
  }

  // ---- connections -------------------------------------------------------

  /// True when nothing runs: no client, no timer. The media of a subclass is closed by [sleep].
  bool get idle => _clients.isEmpty && _timers.isEmpty && _sim == null && _attaching == 0;
  bool get refusing => _refuseUntil != null && env.clock().isBefore(_refuseUntil!);

  /// False when the device refuses the connection (see [dropFor]).
  Future<bool> attach(DemoLink link) async {
    if (refusing) return false;
    _attaching++;
    try {
      await (_waking ??= _wake());
    } finally {
      _attaching--;
    }
    _clients[link] = _Client(link, _firstPage);
    return true;
  }

  void detach(DemoLink link) {
    final c = _clients.remove(link);
    c?.flush?.cancel();
    if (c != null && _ota?.client == c) _ota = null;
    if (_clients.isEmpty && _attaching == 0) _sleep();
  }

  Future<void> _wake() async {
    try {
      await wake();
    } catch (_) {}
    final t = env.clock();
    final from = _simAt;
    if (from == null || t.difference(from) > demoHistory) _simAt = t.subtract(demoHistory);
    _advance();
    _sim = Timer.periodic(_second, (_) => _advance());
  }

  void _sleep() {
    if (_waking == null) return;
    _waking = null;
    _sim?.cancel();
    _sim = null;
    for (final t in _timers.toList()) {
      t.cancel();
    }
    _timers.clear();
    for (final f in _dialogs.values.toList()) {
      f((ok: false, v: null));
    }
    _ota = null;
    if (wifi['st'] == 'connecting') wifi = {...wifi, 'st': 'connected', 'ip': '192.168.1.50', 'rssi': -60};
    unawaited(sleep().catchError((_) {}));
  }

  void _advance() {
    final t = env.clock();
    var at = _simAt ?? t;
    if (t.difference(at) > demoHistory) at = t.subtract(demoHistory);
    while (!at.add(_second).isAfter(t)) {
      at = at.add(_second);
      _stamp = at;
      _replaying = t.difference(at) > const Duration(seconds: 3);
      try {
        tick(at);
      } finally {
        _stamp = null;
        _replaying = false;
      }
    }
    _simAt = at;
  }

  void _dropAll(String reason) {
    for (final c in _clients.values.toList()) {
      c.link.drop(reason);
    }
  }

  String get _firstPage {
    for (final w in widgets) {
      if (w['ty'] == 'page') return w['id'] as String;
    }
    return '';
  }

  bool _shows(_Client c, Json w) => c.allPages || (w['page'] ?? _firstPage) == c.page;

  // In an encrypted session a message leaves as sealed records (PROTOCOL.md 8.3).
  void _send(_Client c, Json msg) {
    if (!_clients.containsKey(c.link)) return;
    env.tap?.call(id, msg);
    final text = jsonEncode(msg);
    final ch = c.chan;
    if (ch == null) return c.link.deliver(Inbound.text(text));
    for (final r in ch.sealMessage(utf8.encode(text))) {
      c.link.deliver(Inbound(InboundKind.record, r));
    }
  }

  void _err(_Client c, int code, String msg, [String? ref]) => _send(c, {'t': 'err', 'code': code, 'msg': msg, 'ref': ?ref});

  void _broadcast(Json msg) {
    for (final c in _clients.values.toList()) {
      if (c.authed) _send(c, msg);
    }
  }

  void _markDirty(_Client c, String id) {
    c.dirty.add(id);
    c.flush ??= Timer(_flush, () {
      c.flush = null;
      final v = <String, dynamic>{};
      for (final id in c.dirty) {
        final w = widget(id);
        if (w != null && _shows(c, w) && values.containsKey(id)) v[id] = values[id];
      }
      c.dirty.clear();
      if (v.isNotEmpty) _send(c, {'t': 'upd', 'v': v});
    });
  }

  // ---- client to device --------------------------------------------------

  void receiveText(DemoLink link, String text) {
    final c = _clients[link];
    if (c != null && c.chan == null) _onText(c, text);
  }

  void receiveRecord(DemoLink link, Uint8List record) {
    final c = _clients[link];
    final ch = c?.chan;
    if (c == null || ch == null) return;
    final m = ch.open(record);
    if (m == null) return;
    if (m.oversize) return _err(c, DemoErr.big, 'message too large');
    if (m.binary) return _onBinary(c, m.data!);
    _onText(c, utf8.decode(m.data!, allowMalformed: true));
  }

  void receiveBinary(DemoLink link, Uint8List data) {
    final c = _clients[link];
    if (c != null && c.chan == null) _onBinary(c, data);
  }

  void _onText(_Client c, String text) {
    if (text.length > _maxMessage) return _err(c, DemoErr.big, 'message too large');
    Json m;
    try {
      m = Map<String, dynamic>.from(jsonDecode(text) as Map);
    } catch (_) {
      return _err(c, DemoErr.json, 'bad json');
    }
    final t = m['t'];
    if (t is! String) return _err(c, DemoErr.json, 'missing t');
    if (t == 'hello') return _onHello(c, m);
    if (t == 'auth') return _onAuth(c, m);
    if (!c.authed) return _err(c, DemoErr.unauth, 'unauthorized', t.length > 16 ? t.substring(0, 16) : t);
    switch (t) {
      case 'time':
        if (m['unix'] is! int) _err(c, DemoErr.value, 'bad time', 'time');
      case 'page':
        _onPage(c, m);
      case 'set':
        _onSet(c, m);
      case 'ev':
        if (widget('${m['id']}') == null) return _err(c, DemoErr.id, 'unknown widget', 'ev');
        onEv(m['id'] as String, m['v']);
      case 'dlg':
        final finish = _dialogs['${m['id']}'];
        if (finish == null) return _err(c, DemoErr.id, 'unknown dialog', 'dlg');
        finish((ok: m['ok'] == true, v: m['v'] is String ? m['v'] as String : null));
      case 'sys':
        _onSys(c, m);
    }
  }

  // Key exchange asked for in hello (PROTOCOL.md 8.1). The kx answer is the last plaintext frame.
  void _onKx(_Client c, Json m) {
    final kx = m['kx'] as Map;
    final name = kx['m'] is String ? kx['m'] as String : '';
    final method = KxMethod.values.where((x) => x.name == name).firstOrNull;
    final d = kx['d'];
    Uint8List? msg1;
    if (d is String && RegExp(r'^([0-9a-f]{2})+$').hasMatch(d)) msg1 = unhex(d);
    (Uint8List, SessionKeys)? hs;
    if (msg1 != null && method == KxMethod.nn) {
      hs = respondHandshake(KxMethod.nn, msg1);
    } else if (msg1 != null && method == KxMethod.psk) {
      for (final tok in tokens) {
        hs = respondHandshake(KxMethod.psk, msg1, psk: pskOf(tok));
        if (hs != null) break;
      }
    }
    if (hs == null) {
      return _send(c, {'t': 'kx', 'm': name.length > 32 ? name.substring(0, 32) : name, 'ms': [for (final x in KxMethod.values) x.name]});
    }
    _send(c, {'t': 'kx', 'm': name, 'd': hexOf(hs.$1)});
    final k = hs.$2;
    c.chan = Channel(SessionKeys(k.d2c, k.c2d, k.h), maxText: _maxMessage);
    c.h = k.h;
    c.keyed = method == KxMethod.psk;
    _onHello(c, m);
  }

  void _onHello(_Client c, Json m) {
    final others = _clients.values.where((x) => x.authed && x != c).length;
    if (others >= _maxClients) {
      _err(c, DemoErr.busy, 'too many clients', 'hello');
      return c.link.drop();
    }
    if (c.chan == null && m['kx'] is Map) return _onKx(c, m);
    c.hello = true;
    final base = <String, dynamic>{
      't': 'hello', 'v': 1, 'name': name, 'id': id, 'proj': demoProject, 'icon': icon, 'fw': demoFirmware,
      'auth': pin != null ? 'pin' : 'none', 'up': up, 'caps': ['wifi', 'ota', 'otaurl', 'chart', 'pin', 'reboot', 'info'],
    };
    if (pin == null || c.keyed || tokens.contains(m['tok'])) {
      _send(c, {...base, 'ok': true});
      return _authenticated(c);
    }
    final lock = _lockLeft;
    if (lock > 0) return _send(c, {...base, 'ok': false, 'lock': lock});
    c.nonce = _randomHex(16);
    _send(c, {...base, 'ok': false, 'nonce': c.nonce});
  }

  int get _lockLeft {
    final u = _lockUntil;
    return u == null ? 0 : math.max(0, (u.difference(env.clock()).inMilliseconds / 1000).ceil());
  }

  void _onAuth(_Client c, Json m) {
    final p = pin;
    if (!c.hello || p == null) return _err(c, DemoErr.unauth, 'hello first', 'auth');
    final lock = _lockLeft;
    if (lock > 0) return _send(c, {'t': 'auth', 'ok': false, 'lock': lock});
    final nonce = c.nonce;
    final mac = m['mac'];
    if (nonce == null || mac is! String) return _err(c, DemoErr.pin, 'bad auth', 'auth');
    c.nonce = null;
    if (!_sameText(mac, hmacPin(p, nonce, id, c.h))) {
      final t = env.clock();
      if (_lockLevel > 0 && _lastFail != null && t.difference(_lastFail!) > _lockForget) _lockLevel = 0;
      _lastFail = t;
      if (++_failed >= _lockAfter) {
        _failed = 0;
        var secs = _lockSeconds * (1 << _lockLevel);
        if (secs >= _lockMaxSeconds) {
          secs = _lockMaxSeconds;
        } else {
          _lockLevel++;
        }
        _lockUntil = t.add(Duration(seconds: secs));
        return _send(c, {'t': 'auth', 'ok': false, 'lock': secs});
      }
      c.nonce = _randomHex(16);
      return _send(c, {'t': 'auth', 'ok': false, 'left': _lockAfter - _failed});
    }
    _failed = 0;
    _lockLevel = 0;
    final tok = _randomHex(16);
    tokens.add(tok);
    _send(c, {'t': 'auth', 'ok': true, 'tok': tok});
    _authenticated(c);
  }

  void _authenticated(_Client c) {
    c.authed = true;
    c.dirty.clear();
    _send(c, {'t': 'ui', 'rev': 1, 'w': widgets});
    _send(c, {'t': 'upd', 'v': _visible(c)});
    for (final MapEntry(key: chart, value: series) in _charts.entries) {
      for (final MapEntry(key: s, value: pts) in series.entries) {
        for (var i = 0; i < pts.length; i += 500) {
          _send(c, {'t': 'pts', 'id': chart, 's': s, 'p': pts.sublist(i, math.min(pts.length, i + 500))});
        }
      }
    }
    for (final MapEntry(key: log, value: lines) in _logs.entries) {
      for (final l in lines) {
        _send(c, {'t': 'log', 'id': log, ...l});
      }
    }
  }

  Json _visible(_Client c) => {
        for (final w in widgets)
          if (values.containsKey(w['id']) && _shows(c, w)) w['id'] as String: values[w['id']],
      };

  // {"id":"x"} filters upd to one page; {"all":true} without id sends every page.
  void _onPage(_Client c, Json m) {
    if (m['id'] == null && m['all'] == true) {
      c.allPages = true;
    } else {
      if (widget('${m['id']}')?['ty'] != 'page') return _err(c, DemoErr.id, 'unknown page', 'page');
      c.page = m['id'] as String;
      c.allPages = false;
    }
    c.dirty.clear();
    _send(c, {'t': 'upd', 'v': _visible(c)});
  }

  void _onSet(_Client c, Json m) {
    final w = widget('${m['id']}');
    if (w == null) return _err(c, DemoErr.id, 'unknown widget', 'set');
    final wid = w['id'] as String;
    var v = m['v'];
    if (w['ro'] == true || w['dis'] == true || !validValue(w, v)) {
      _err(c, DemoErr.value, 'bad value', 'set');
      return _markDirty(c, wid);
    }
    if (v is double && v == v.truncateToDouble() && _whole(w)) v = v.toInt();
    set(wid, v);
    onSet(wid, v);
  }

  static bool _whole(Json w) => const {'select', 'flags', 'color', 'datetime'}.contains(w['ty']);

  void _onSys(_Client c, Json m) {
    final cmd = m['cmd'];
    void reply(Json extra) => _send(c, {'t': 'sys', 'cmd': cmd, ...extra});
    switch (cmd) {
      case 'info':
        reply({
          'chip': 'ESP32-S3', 'fw': demoFirmware, 'about': 'Simulated inside the app', 'rr': rebootReason,
          'heap': 181240 - (unix % 7) * 512, 'heapmin': 152800, 'up': up, 'ip': wifi['ip'] ?? '', 'ssid': wifi['ssid'],
          'rssi': wifi['rssi'] ?? -60, 'mac': _mac, 'time': unix, 'clients': _clients.values.where((x) => x.authed).length,
        });
      case 'wifi.scan':
        reply({'ap': [for (final (ssid, rssi, enc) in _aps) {'ssid': ssid, 'rssi': rssi, 'enc': enc}]});
      case 'wifi.status':
        reply(wifi);
      case 'wifi.set':
        final ssid = m['ssid'];
        if (ssid is! String || ssid.isEmpty || ssid.length > 32) return _err(c, DemoErr.value, 'ssid required', 'wifi.set');
        wifi = {'st': 'connecting', 'ssid': ssid};
        _broadcast({'t': 'sys', 'cmd': 'wifi.status', ...wifi});
        later(const Duration(milliseconds: 1500), () {
          final rssi = _aps.where((a) => a.$1 == ssid).firstOrNull?.$2 ?? -67;
          wifi = {'st': 'connected', 'ssid': ssid, 'ip': '192.168.1.50', 'rssi': rssi};
          _broadcast({'t': 'sys', 'cmd': 'wifi.status', ...wifi});
        });
      case 'reboot':
        reply({'ok': true});
        later(const Duration(milliseconds: 500), () => reboot('sw'));
      case 'pin.set':
        final p = m['pin'];
        if (p is! String || (p.isNotEmpty && (p.length < 4 || p.length > 32))) return _err(c, DemoErr.value, 'pin 4..32 chars', 'pin.set');
        pin = p.isEmpty ? null : p;
        tokens.clear();
        _failed = 0;
        reply({'ok': true});
      case 'revoke':
        tokens.clear();
        reply({'ok': true});
        for (final x in _clients.values.toList()) {
          if (x != c) x.link.drop('revoked');
        }
      case 'ota.begin':
        if (_ota != null) return _err(c, DemoErr.busy, 'ota in progress', 'ota.begin');
        final size = m['size'], md5 = m['md5'];
        if (size is! int || size < 1 || md5 is! String || !RegExp(r'^[0-9a-f]{32}$').hasMatch(md5)) return _err(c, DemoErr.value, 'size and md5 required', 'ota.begin');
        _ota = _Ota(client: c, size: size);
        reply({'ok': true});
      case 'ota.abort':
        _ota = null;
        reply({'ok': true});
      case 'ota.url':
        if (_ota != null) return _err(c, DemoErr.busy, 'ota in progress', 'ota.url');
        final url = m['url'];
        if (url is! String || !RegExp(r'^https?://').hasMatch(url)) return _err(c, DemoErr.value, 'bad url', 'ota.url');
        reply({'ok': true});
        final o = _ota = _Ota();
        void step(int pct) => later(const Duration(milliseconds: 500), () {
              if (_ota != o) return;
              _broadcast({'t': 'sys', 'cmd': 'ota.progress', 'pct': pct});
              if (pct < 100) return step(pct + 20);
              _otaDone();
            });
        step(20);
      default:
        _err(c, DemoErr.value, 'unknown cmd', 'sys');
    }
  }

  // The image is counted and thrown away; nothing is downloaded or flashed.
  void _onBinary(_Client c, Uint8List data) {
    final o = _ota;
    if (o == null || o.client != c) return _err(c, DemoErr.ota, 'no ota session', 'ota');
    o.got += data.length;
    final pct = math.min(100, o.got * 100 ~/ o.size);
    final t = env.clock();
    if (pct != o.lastPct && pct < 100 && (o.lastAt == null || t.difference(o.lastAt!) >= const Duration(milliseconds: 500))) {
      o.lastPct = pct;
      o.lastAt = t;
      _send(c, {'t': 'sys', 'cmd': 'ota.progress', 'pct': pct});
    }
    if (o.got < o.size) return;
    _broadcast({'t': 'sys', 'cmd': 'ota.progress', 'pct': 100});
    _otaDone();
  }

  void _otaDone() {
    _ota = null;
    _broadcast({'t': 'sys', 'cmd': 'ota.done', 'ok': true});
    later(_second, () => reboot('ota'));
  }

  String get _mac {
    final h = id.padLeft(12, '0');
    return [for (var i = 0; i < 12; i += 2) h.substring(i, i + 2)].join(':');
  }

  static const _aps = [('Home', -55, true), ('Workshop', -71, true), ('Cafe', -80, false), ('Neighbour', -88, true)];
  static final _secure = math.Random.secure();
  static String _randomHex(int bytes) => hexOf(List.generate(bytes, (_) => _secure.nextInt(256)));

  static bool _sameText(String a, String b) {
    if (a.length != b.length) return false;
    var diff = 0;
    for (var i = 0; i < a.length; i++) {
      diff |= a.codeUnitAt(i) ^ b.codeUnitAt(i);
    }
    return diff == 0;
  }
}

/// The project of every demo device, and the group they are listed under.
const demoProject = 'Demo';

/// Whether a client may set [v] on widget [w], per widget type; firmware refuses the rest with err 7.
bool validValue(Json w, dynamic v) {
  bool whole(dynamic x) => x is num && x.isFinite && x == x.truncateToDouble();
  num lim(String k, num d) => w[k] is num ? w[k] as num : d;
  final opts = w['opts'] is List ? (w['opts'] as List).length : 0;
  switch (w['ty']) {
    case 'switch':
      return v is bool;
    case 'slider' || 'number':
      return v is num && v.isFinite && v >= lim('min', 0) && v <= lim('max', 100);
    case 'text':
      return v is String && v.length <= lim('maxlen', 64) && (w['re'] is! String || RegExp(w['re'] as String).hasMatch(v));
    case 'textarea':
      return v is String && v.length <= lim('maxlen', 256);
    case 'select':
      return whole(v) && v >= 0 && v < opts;
    case 'flags':
      return whole(v) && v >= 0 && v < math.pow(2, opts);
    case 'color':
      return whole(v) && v >= 0 && v <= 0xffffff;
    case 'datetime':
      return whole(v) && v >= 0;
    case 'joystick':
      return v is List && v.length == 2 && v.every((x) => x is num && x.isFinite && x >= -100 && x <= 100);
    default:
      return false;
  }
}
