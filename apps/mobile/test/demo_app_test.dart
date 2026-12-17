// The way into the demo devices and what the app shows of them: seven taps, the list entries, a session.
import 'package:espface/app/app.dart';
import 'package:espface/app/flavor.dart';
import 'package:espface/app/providers.dart';
import 'package:espface/app/router.dart';
import 'package:espface/core/session/token_store.dart';
import 'package:espface/core/transport/transport.dart';
import 'package:espface/features/demo/demo.dart';
import 'package:espface/features/devices/devices_repository.dart';
import 'package:espface/features/render/device_screen.dart';
import 'package:espface/features/system/system_page.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'support/demo.dart';

late DemoHost _host;

Future<ProviderContainer> _boot(WidgetTester t, {Map<String, Object> saved = const {}, Flavor? flavor}) async {
  SharedPreferences.setMockInitialValues(saved);
  final prefs = await SharedPreferences.getInstance();
  final clock = testClock(t);
  _host = testHost(clock);
  final c = ProviderContainer(overrides: [
    prefsProvider.overrideWithValue(prefs),
    tokenStoreProvider.overrideWithValue(MemoryTokenStore()),
    serialSupportedProvider.overrideWithValue(false),
    demoHostProvider.overrideWithValue(_host),
    clockProvider.overrideWithValue(clock),
    if (flavor != null) flavorProvider.overrideWithValue(flavor),
  ]);
  await t.pumpWidget(UncontrolledProviderScope(container: c, child: const EspFaceApp()));
  await t.pump();
  return c;
}

Future<void> _taps(WidgetTester t, int n, {String title = 'espFace'}) async {
  for (var i = 0; i < n; i++) {
    await t.tap(find.text(title));
    await t.pump(const Duration(milliseconds: 150));
  }
}

Future<void> _finish(WidgetTester t, ProviderContainer c) async {
  await t.pumpWidget(const SizedBox());
  await elapse(t, const Duration(seconds: 5));
  c.dispose();
  await elapse(t);
}

List<String> _names(ProviderContainer c) => [for (final d in c.read(devicesProvider)) d.name];

void main() {
  testWidgets('six taps add nothing, a pause starts the count again, the seventh tap adds both devices', (t) async {
    final c = await _boot(t);
    await _taps(t, 3);
    expect(find.textContaining('more tap'), findsNothing);
    await _taps(t, 1);
    expect(find.text('3 more taps'), findsOneWidget);
    await _taps(t, 2);
    expect(find.text('1 more tap'), findsOneWidget);
    expect(_names(c), isEmpty);

    await t.pump(const Duration(milliseconds: 2100));
    await _taps(t, 6);
    expect(_names(c), isEmpty);
    await _taps(t, 1);
    expect(_names(c), [demoGreenhouseName, demoBoilerName]);
    expect(find.textContaining('Added $demoGreenhouseName and $demoBoilerName'), findsOneWidget);
    expect(find.text(demoProject), findsOneWidget);
    expect(find.text('Simulated · $demoFirmware'), findsNWidgets(2));

    await _taps(t, 7);
    expect(_names(c), [demoGreenhouseName, demoBoilerName]);
    expect(find.text('The demo devices are already in the list.'), findsOneWidget);
    await _finish(t, c);
  });

  testWidgets('the entries survive a restart, Remove resets a device and seven taps bring only that one back', (t) async {
    var c = await _boot(t);
    await _taps(t, 7);
    final saved = c.read(prefsProvider).getString('espface.devices')!;
    await _finish(t, c);

    c = await _boot(t, saved: {'espface.devices': saved});
    final list = c.read(devicesProvider);
    expect(_names(c), [demoGreenhouseName, demoBoilerName]);
    for (final d in list) {
      expect(d.demo, isTrue);
      expect(d.candidates(serialSupported: false), [TransportKind.demo]);
      expect(d.addressSummary, 'Simulated');
    }

    final boiler = _host.device(demoBoilerId)..pin = '1234';
    await t.tap(find.byType(PopupMenuButton<String>).last);
    await t.pump();
    await t.pump(const Duration(milliseconds: 400));
    await t.tap(find.text('Remove'));
    await t.pump();
    await t.pump(const Duration(milliseconds: 400));
    expect(_names(c), [demoGreenhouseName]);
    expect(_host.device(demoBoilerId), isNot(same(boiler)));
    expect(_host.device(demoBoilerId).pin, isNull);

    await _taps(t, 7);
    expect(_names(c), [demoGreenhouseName, demoBoilerName]);
    expect(find.textContaining('Added $demoBoilerName under'), findsOneWidget);
    await _finish(t, c);
  });

  testWidgets('seven taps do nothing in a build with a locked list or a fixed project', (t) async {
    var c = await _boot(t, flavor: Flavor.parse(name: 'AcmeCtl', devices: 'Pump@10.0.0.9'));
    await _taps(t, 8, title: 'AcmeCtl');
    expect(_names(c), ['Pump']);
    expect(find.textContaining('more tap'), findsNothing);
    await _finish(t, c);

    c = await _boot(t, flavor: Flavor.parse(proj: 'Acme'));
    await _taps(t, 8);
    expect(_names(c), isEmpty);
    await _finish(t, c);
  });

  testWidgets('a demo device opens like any other: live dashboard, marked as a demo, encrypted', (t) async {
    final c = await _boot(t);
    await _taps(t, 7);
    await t.tap(find.text(demoBoilerName));
    await t.pump(const Duration(milliseconds: 400));
    await t.pump(const Duration(milliseconds: 400));
    expect(find.text('Temperature'), findsOneWidget);
    expect(find.text('Temp history'), findsOneWidget);
    expect(find.descendant(of: find.byType(DeviceScreen), matching: find.text('Demo')), findsNWidgets(2), reason: 'the transport chip and the project');
    expect(find.textContaining('unsupported'), findsNothing);

    c.read(routerProvider).go('/d/$demoBoilerId/system');
    await t.pump(const Duration(milliseconds: 400));
    await t.pump(const Duration(milliseconds: 400));
    await t.scrollUntilVisible(find.text('Encrypted'), 300, scrollable: find.descendant(of: find.byType(SystemPage), matching: find.byType(Scrollable)).first);
    expect(find.text('Demo · simulated device'), findsOneWidget);
    expect(find.text('yes'), findsOneWidget);
    expect(find.text('Simulated'), findsOneWidget);
    expect(find.text('The device does not publish a repository.', skipOffstage: false), findsNothing, reason: 'the release check is off by default');

    final device = _host.device(demoBoilerId);
    expect(device.idle, isFalse);
    c.read(routerProvider).go('/');
    await elapse(t, const Duration(seconds: 1));
    expect(device.idle, isTrue, reason: 'leaving the device closes its session');
    await _finish(t, c);
    expect(device.idle, isTrue);
  });

  testWidgets('every page of the greenhouse renders without an unsupported widget', (t) async {
    t.view.physicalSize = const Size(1080, 6000);
    t.view.devicePixelRatio = 2;
    addTearDown(t.view.reset);
    final c = await _boot(t);
    c.read(devicesProvider.notifier).addDemoDevices();
    c.read(routerProvider).go('/d/$demoGreenhouseId');
    await t.pump(const Duration(milliseconds: 400));
    await t.pump(const Duration(milliseconds: 400));
    for (final page in ['Climate', 'Beds', 'Schedule', 'Try it']) {
      await t.tap(find.text(page).last);
      await t.pump(const Duration(milliseconds: 400));
      await t.pump(const Duration(milliseconds: 400));
      expect(find.textContaining('unsupported'), findsNothing, reason: page);
      expect(t.takeException(), isNull, reason: page);
    }
    await _finish(t, c);
  });
}
