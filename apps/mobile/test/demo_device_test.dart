// The demo devices behind the real Session and UiStore. testWidgets gives every test fake time: the devices
// run on timers and on the clock handed to them, and a timer left behind fails the test.
import 'dart:typed_data';

import 'package:espface/core/proto/messages.dart';
import 'package:espface/core/session/session.dart';
import 'package:espface/core/session/token_store.dart';
import 'package:espface/features/demo/demo.dart';
import 'package:espface/features/devices/device.dart';
import 'package:espface/features/render/icons.dart';
import 'package:espface/features/render/ui_store.dart';
import 'package:espface/features/render/widgets/registry.dart';
import 'package:espface/features/system/ota.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/demo.dart';

final _log = D2cLog('demo-d2c');
final _greenhouse = DemoHost.entries.firstWhere((d) => d.id == demoGreenhouseId);
final _boiler = DemoHost.entries.firstWhere((d) => d.id == demoBoilerId);

class _Rig {
  _Rig(WidgetTester t, this.entry) : clock = testClock(t) {
    host = newHost();
    store = UiStore(now: clock);
    session = Session(transportFactory: () => host.connect(entry), tokens: tokens, store: store, deviceId: entry.id);
  }
  final SavedDevice entry;
  final DateTime Function() clock;
  final tokens = MemoryTokenStore();
  final msgs = <Json>[];
  late DemoHost host;
  late final UiStore store;
  late final Session session;

  DemoHost newHost() => testHost(clock, tap: (m) {
        msgs.add(m);
        _log.add(m);
      });
  DemoDevice get device => host.device(entry.id);
  List<Json> of(String type) => msgs.where((m) => m['t'] == type).toList();
  dynamic value(String id) => store.values[id];

  Future<void> open(WidgetTester t) async {
    session.start();
    await elapse(t);
    expect(session.state, ConnState.ready);
  }

  Future<void> close(WidgetTester t) async {
    session.dispose();
    await elapse(t);
    expect(device.idle, isTrue, reason: 'no client and no timer once the session is closed');
  }
}

void main() {
  tearDownAll(_log.write);

  for (final entry in DemoHost.entries) {
    testWidgets('${entry.name}: encrypted session, PIN pairing, lockout, reconnect, and a device that forgot the token', (t) async {
      final r = _Rig(t, entry);
      await r.open(t);
      final s = r.session, store = r.store;

      expect(s.encrypted, isTrue);
      expect(r.msgs.first, containsPair('t', 'kx'));
      expect(r.msgs.first, containsPair('m', 'nn'));
      final hello = store.device!;
      expect(hello.auth, 'none');
      expect(hello.up, greaterThan(const Duration(days: 1).inMilliseconds));
      // The hello must repeat what the seventh tap wrote, or the list entry would change on connect.
      final learned = entry.learn(hello);
      expect([learned.id, learned.name, learned.proj, learned.icon, learned.fw], [entry.id, entry.name, entry.proj, entry.icon, entry.fw]);
      expect(entry.name, startsWith('Demo'));
      expect(entry.proj, demoProject);

      // It looks as if it has been running: ten minutes of chart and some log lines.
      final chart = store.charts.values.single;
      expect(chart.length, 2);
      for (final pts in chart.values) {
        expect(pts.length, greaterThan(100));
        expect(pts.last.$1 - pts.first.$1, greaterThan(const Duration(minutes: 9).inMilliseconds));
        expect(r.clock().millisecondsSinceEpoch - pts.last.$1, lessThan(6000));
      }
      expect(store.logs.values.single, isNotEmpty);
      final points = chart.values.first.length;
      final temp = r.value('temp');
      await elapse(t, const Duration(seconds: 11));
      expect(chart.values.first.length, greaterThan(points));
      expect(r.value('temp'), isNot(temp));

      // A PIN does not end the session; the next connect asks for it.
      s.sys('pin.set', {'pin': '123'});
      await elapse(t);
      expect(r.of('err').last, containsPair('code', 7));
      await s.forget();
      s.sys('pin.set', {'pin': '4321'});
      await elapse(t);
      expect(s.state, ConnState.ready);
      s.sys('reboot');
      await elapse(t, const Duration(milliseconds: 600));
      expect(s.state, ConnState.offline);
      await elapse(t, const Duration(seconds: 2));
      expect(s.state, ConnState.pin);
      expect(store.device!.auth, 'pin');
      expect(store.device!.up, lessThan(5000));

      for (var wrong = 1; wrong < 5; wrong++) {
        s.submitPin('0000');
        await elapse(t);
        expect(s.state, ConnState.pin);
        expect(s.authLeft, 5 - wrong);
      }
      s.submitPin('0000');
      await elapse(t);
      expect(s.state, ConnState.locked);
      expect(r.of('auth').last, containsPair('lock', 60));
      s.submitPin('4321');
      await elapse(t, const Duration(seconds: 30));
      expect(s.state, ConnState.locked, reason: 'the right PIN does not help during the lockout');
      // The session kept the PIN and sends it once the device takes answers again.
      await elapse(t, const Duration(seconds: 31));
      expect(s.state, ConnState.ready);
      expect(r.tokens.tokens[entry.id], matches(RegExp(r'^[0-9a-f]{32}$')));
      expect(r.tokens.encrypting, contains(entry.id));

      // Reconnect: the token keys the exchange and is not sent; no PIN.
      r.msgs.clear();
      s.reconnect();
      await elapse(t);
      expect(s.state, ConnState.ready);
      expect(s.encrypted, isTrue);
      expect(r.of('kx').single, allOf(containsPair('m', 'psk'), contains('d')));
      expect(r.of('auth'), isEmpty);

      // App restart: the app still has the token, the device has lost everything. It refuses the key
      // exchange, the app drops the token and gets in without a PIN.
      final old = r.device;
      r.host = r.newHost();
      r.msgs.clear();
      s.reconnect();
      await elapse(t);
      expect(old.idle, isTrue);
      expect(s.state, ConnState.ready);
      expect(s.encrypted, isTrue);
      expect(r.of('kx').first, allOf(containsPair('m', 'psk'), contains('ms'), isNot(contains('d'))));
      expect(r.of('kx').last, allOf(containsPair('m', 'nn'), contains('d')));
      expect(r.tokens.tokens[entry.id], isNull);
      expect(store.device!.auth, 'none');
      await r.close(t);
    });

    testWidgets('${entry.name}: system pages on invented data', (t) async {
      final r = _Rig(t, entry);
      await r.open(t);
      final s = r.session, store = r.store;

      s.sys('info');
      s.sys('wifi.status');
      s.sys('wifi.scan');
      await elapse(t);
      expect(store.sysInfo!.chip, 'ESP32-S3');
      expect(store.sysInfo!.fw, demoFirmware);
      expect(store.sysInfo!.repo, isNull, reason: 'no repository, so the release check stays off');
      expect(store.sysInfo!.rr, 'power');
      expect(store.wifi!.st, 'connected');
      expect(store.wifiScan!.map((a) => a.ssid), contains('Cafe'));
      s.sys('wifi.set', {'ssid': 'Cafe', 'pass': ''});
      await elapse(t);
      expect(store.wifi!.st, 'connecting');
      await elapse(t, const Duration(milliseconds: 1500));
      expect([store.wifi!.st, store.wifi!.ssid], ['connected', 'Cafe']);

      // By URL: any http(s) address, nothing is fetched, progress, then a reboot.
      s.sys('ota.url', {'url': 'ftp://example.invalid/fw.bin'});
      await elapse(t);
      expect(r.of('err').last, containsPair('ref', 'ota.url'));
      s.sys('ota.url', {'url': 'https://example.invalid/fw.bin'});
      await elapse(t, const Duration(milliseconds: 1100));
      expect(store.ota!.pct, 40);
      await elapse(t, const Duration(milliseconds: 1600));
      expect([store.ota!.done, store.ota!.ok], [true, true]);
      await elapse(t, const Duration(milliseconds: 1100));
      expect(s.state, ConnState.offline);
      await elapse(t, const Duration(seconds: 2));
      expect(s.state, ConnState.ready);
      expect(store.device!.up, lessThan(5000));
      s.sys('info');
      await elapse(t);
      expect(store.sysInfo!.rr, 'ota');

      // Upload: any file, counted and thrown away.
      final push = OtaPush(session: s, store: store);
      final done = push.run(Uint8List(10000));
      await elapse(t);
      expect(await done, isTrue);
      expect(r.of('sys').where((m) => m['cmd'] == 'ota.progress').last, containsPair('pct', 100));
      push.dispose();
      await elapse(t, const Duration(milliseconds: 1100));
      expect(s.state, ConnState.offline);
      await elapse(t, const Duration(seconds: 2));
      expect(s.state, ConnState.ready);

      s.sys('revoke');
      await elapse(t);
      expect(r.of('sys').last, allOf(containsPair('cmd', 'revoke'), containsPair('ok', true)));
      await r.close(t);
    });

    testWidgets('${entry.name}: nothing is left running when the session closes in the middle of things', (t) async {
      final r = _Rig(t, entry);
      await r.open(t);
      r.session.sys('ota.url', {'url': 'http://example.invalid/fw.bin'});
      r.session.sys('wifi.set', {'ssid': 'Workshop', 'pass': 'x'});
      r.session.ev(entry.id == demoGreenhouseId ? 't_confirm' : 'erase');
      r.session.set('target', 25);
      await elapse(t, const Duration(milliseconds: 50));
      expect(r.device.idle, isFalse);
      await r.close(t);
      expect(r.device.wifi['st'], 'connected');
    });

    test('${entry.name}: widgets carry known icons and every value widget has a value', () {
      final dev = DemoHost(media: false).device(entry.id);
      const noValue = {'button', 'dpad', 'chart', 'log', 'image', 'stream', 'textblock', 'header', 'group', 'page', 'row', 'spacer'};
      final ids = <String>{};
      for (final w in dev.widgets) {
        expect(ids.add(w['id'] as String), isTrue, reason: 'duplicate id ${w['id']}');
        expect(kWidgetTypes, contains(w['ty']));
        if (w['icon'] != null) expect(hasIcon(w['icon'] as String), isTrue, reason: 'icon ${w['icon']}');
        if (!noValue.contains(w['ty'])) expect(dev.values, contains(w['id']), reason: 'no value for ${w['id']}');
        for (final ref in ['grp', 'row', 'page']) {
          if (w[ref] != null) expect(ids, contains(w[ref]), reason: '${w['id']} names $ref ${w[ref]} before it is declared');
        }
      }
      expect(hasIcon(entry.icon), isTrue);
    });
  }

  test('the greenhouse shows every type in the widget registry', () {
    final types = {for (final w in DemoHost(media: false).device(demoGreenhouseId).widgets) w['ty']};
    expect(widgetRegistry.keys.where((ty) => !types.contains(ty)), isEmpty);
    expect(kWidgetTypes.difference(types), isEmpty);
  });

  testWidgets('greenhouse: controls change the readings and bad values are refused', (t) async {
    final r = _Rig(t, _greenhouse);
    await r.open(t);
    final s = r.session, store = r.store;
    final chart = store.charts['hist']!;

    s.set('target', 27.5);
    await elapse(t);
    expect(chart['set']!.last.$2, 27.5);
    await elapse(t, const Duration(seconds: 3));
    expect(r.value('heat'), isTrue, reason: 'Auto heats towards the new setpoint');
    final before = r.value('temp') as num;
    await elapse(t, const Duration(seconds: 20));
    expect(r.value('temp'), greaterThan(before));

    // Refused the way firmware refuses: err 7 and the old value again.
    s.set('target', 99);
    await elapse(t);
    expect(r.of('err').last, allOf(containsPair('code', 7), containsPair('ref', 'set')));
    expect(r.value('target'), 27.5);
    expect(store.widgets['heat']!.dis, isTrue);
    s.set('heat', false);
    await elapse(t);
    expect(r.value('heat'), isTrue, reason: 'the heater is the device\'s in Auto');
    s.set('mode', 2);
    await elapse(t);
    expect(store.widgets['heat']!.dis, isFalse);
    s.set('heat', false);
    await elapse(t);
    expect(r.value('heat'), isFalse);

    // The Beds page only arrives once it is shown.
    expect(store.values.containsKey('tank'), isFalse);
    s.page('beds');
    await elapse(t);
    final soil = '${r.value('soil')}';
    s.ev('water');
    await elapse(t, const Duration(seconds: 8));
    expect(r.value('valve'), isTrue);
    expect('${r.value('soil')}', isNot(soil));
    await elapse(t, const Duration(seconds: 14));
    expect(r.value('valve'), isFalse, reason: 'the run time is over');

    // Camera: the pad steps the view, the stick looks around while it is held.
    s.ev('ptz', 'l');
    s.ev('ptz', 0);
    await elapse(t);
    expect(r.value('view'), 'left');
    s.set('aim', [0, 90]);
    await elapse(t);
    expect(r.value('view'), 'left, up');
    s.set('aim', [0, 0]);
    s.ev('ptz', 'c');
    await elapse(t);
    expect(r.value('view'), 'centre');

    s.page('sched');
    s.set('lamp', true);
    s.set('gname', 'no_underscores');
    await elapse(t);
    expect(r.value('gname'), 'North house');
    s.page('climate');
    await elapse(t);
    expect(r.value('lampled'), r.device.values['lampcol']);
    await r.close(t);
  });

  testWidgets('greenhouse: the Try it page shows dialogs, toasts, changing widgets and a connection loss', (t) async {
    final r = _Rig(t, _greenhouse);
    await r.open(t);
    final s = r.session, store = r.store;
    s.page('try');
    await elapse(t);

    s.ev('t_confirm');
    await elapse(t);
    expect(store.dialogs.single.kind, 'confirm');
    s.dlg(store.dialogs.single.id, true);
    await elapse(t);
    expect(store.dialogs, isEmpty);
    expect(r.value('t_answer'), 'confirmed');
    s.ev('t_prompt');
    await elapse(t);
    expect([store.dialogs.single.kind, store.dialogs.single.def], ['prompt', 'Tomatoes']);
    s.dlg(store.dialogs.single.id, true, 'Peppers');
    await elapse(t);
    expect(r.value('t_answer'), '"Peppers"');
    s.ev('t_prompt');
    await elapse(t, const Duration(seconds: 61));
    expect(store.dialogs, isEmpty, reason: 'the device closes a dialog nobody answered');
    expect(r.value('t_answer'), 'cancelled');

    store.toasts = [];
    for (final id in ['t_info', 't_warn', 't_err']) {
      s.ev(id);
    }
    await elapse(t);
    expect(store.toasts.map((x) => x.lvl), ['info', 'warn', 'err']);

    final color = store.widgets['t_led']!.color;
    s.ev('t_recolor');
    await elapse(t);
    expect(store.widgets['t_led']!.color, isNot(color));
    expect(store.widgets['t_ghost']!.vis, isTrue);
    s.ev('t_toggle');
    await elapse(t);
    expect(store.widgets['t_ghost']!.vis, isFalse);
    s.ev('t_toggle');
    await elapse(t);
    expect(store.widgets['t_ghost']!.vis, isTrue);

    expect(store.widgets['t_slider']!.dis, isTrue);
    s.set('t_slider', 80);
    await elapse(t);
    expect(r.value('t_slider'), 30);
    s.set('t_enable', true);
    await elapse(t);
    expect(store.widgets['t_slider']!.dis, isFalse);
    s.set('t_slider', 80);
    await elapse(t);
    expect(r.value('t_slider'), 80);
    s.ev('t_hold', 1);
    await elapse(t);
    expect(r.value('t_held'), isTrue);
    s.ev('t_hold', 0);
    await elapse(t);
    expect(r.value('t_held'), isFalse);

    // Ten seconds without the device; the backoff of the session brings it back a little later.
    s.ev('t_drop');
    await elapse(t, const Duration(seconds: 1));
    expect(s.state, ConnState.offline);
    var away = 1;
    while (s.state != ConnState.ready && away < 40) {
      await elapse(t, const Duration(seconds: 1));
      away++;
    }
    expect(away, inInclusiveRange(10, 21));
    expect(s.attempts, greaterThan(3));
    expect(r.value('t_slider'), 80, reason: 'the device kept its state');
    await r.close(t);
  });

  testWidgets('boiler: the pump changes the readings, the slider moves its line, the buttons answer', (t) async {
    final r = _Rig(t, _boiler);
    await r.open(t);
    final s = r.session, store = r.store;
    expect(store.pages().map((p) => p.lbl), ['Boiler', 'Setup']);

    s.set('target', 72);
    await elapse(t);
    expect(store.charts['tchart']!['target']!.last.$2, 72);
    await elapse(t, const Duration(seconds: 2));
    final off = r.value('temp') as num;
    s.set('pump', true);
    await elapse(t);
    expect(store.logs['term']!.last.msg, 'pump on');
    await elapse(t, const Duration(seconds: 1));
    expect((r.value('temp') as num) - off, greaterThan(2));
    s.set('n', 11);
    await elapse(t);
    expect(r.value('n'), 3);

    s.ev('horn', 1);
    s.ev('horn', 0);
    await elapse(t);
    expect(store.logs['term']!.map((l) => l.msg), containsAllInOrder(['horn pressed', 'horn released']));
    s.set('n', 7);
    s.ev('erase');
    await elapse(t);
    s.dlg(store.dialogs.single.id, true);
    await elapse(t);
    expect(r.value('n'), 0);
    s.ev('rename');
    await elapse(t);
    s.dlg(store.dialogs.single.id, true, 'Cellar');
    await elapse(t);
    expect(store.device!.name, demoBoilerName, reason: 'the entry stays recognisable as a demo');
    s.page('setup');
    await elapse(t);
    expect(r.value('name'), 'Cellar');

    // The latch: the boiler overheats on every wave until someone resets it.
    s.page('main');
    await elapse(t, const Duration(seconds: 130));
    expect(r.value('ok'), isFalse);
    expect(r.of('toast').map((m) => m['msg']), contains('Overheating'));
    s.ev('reset');
    await elapse(t);
    expect(r.value('ok'), isTrue);
    await r.close(t);
  });

  testWidgets('a PIN on one device does not touch the other, and a removed device starts over', (t) async {
    final host = testHost(testClock(t));
    host.device(demoBoilerId).pin = '1234';
    expect(host.device(demoGreenhouseId).pin, isNull);
    expect(identical(host.device(demoBoilerId), host.device(demoBoilerId)), isTrue);
    host.reset(demoBoilerId);
    expect(host.device(demoBoilerId).pin, isNull);
    expect(() => host.device('a1b2c3'), throwsStateError);
  });
}
