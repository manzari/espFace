// Store screenshots: renders the real app with its own demo devices (lib/features/demo) behind the normal transport
// path and writes 1080x1920 PNGs to fastlane/metadata/android/en-US/images/phoneScreenshots when ESPFACE_SCREENSHOTS=1.
// ESPFACE_PROMO_SHOTS=1 writes every scene in both themes at 1080x2424 to build/promo-shots (scripts/promo-shots.sh).
// Clock and seed of the devices are fixed, so a second run writes the same files.
import 'dart:io';
import 'dart:ui' as ui;

import 'package:espface/app/app.dart';
import 'package:espface/app/providers.dart';
import 'package:espface/app/router.dart';
import 'package:espface/core/session/token_store.dart';
import 'package:espface/features/demo/demo.dart';
import 'package:espface/features/devices/device.dart';
import 'package:espface/features/devices/devices_repository.dart';
import 'package:espface/features/render/device_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'support/demo.dart';

final _promo = Platform.environment['ESPFACE_PROMO_SHOTS'] == '1';
final _out = _promo ? 'build/promo-shots' : 'fastlane/metadata/android/en-US/images/phoneScreenshots';
final _size = _promo ? const Size(1080, 2424) : const Size(1080, 1920);
final _write = _promo || Platform.environment['ESPFACE_SCREENSHOTS'] == '1';

// A moment at which the boiler is at 60 °C and rising, well away from its overheating warning.
final _t0 = DateTime(2026, 10, 1, 9, 30, 47);

// Entries of the list scene that are never opened; an entry needs no device behind it.
const _invented = [
  SavedDevice(key: 'h:10.0.0.12', host: '10.0.0.12', name: 'Garage door', id: 'c0ffee', proj: 'Home', icon: 'garage', fw: '1.0.3', bleId: 'AA:BB:CC:00:11:22'),
  SavedDevice(key: 'h:livingroom.local', host: 'livingroom.local', name: 'Living room lights', id: 'b16b00', proj: 'Home', icon: 'lightbulb', fw: '2.0.1'),
  SavedDevice(key: 'h:10.0.0.31', host: '10.0.0.31', name: 'Rain barrel', id: '9a7e11', proj: 'Garden', icon: 'water_drop', fw: '0.9.0', bleId: 'AA:BB:CC:00:33:55'),
  SavedDevice(key: 'u:303a:1001', name: 'Weather station', id: '5ea7e2', proj: 'Garden', icon: 'air', usbPort: '303a:1001'),
  SavedDevice(key: 'h:10.0.0.60', host: '10.0.0.60', name: 'Bench PSU', id: '0dd5e7', proj: 'Lab', icon: 'bolt', fw: '1.1.0'),
];

Future<void> _loadFonts() async {
  final root = Platform.environment['FLUTTER_ROOT'] ?? '/sdks/flutter';
  final dir = Directory('$root/bin/cache/artifacts/material_fonts');
  Future<void> load(String family, Iterable<File> files) async {
    final l = FontLoader(family);
    for (final f in files) {
      l.addFont(Future.value(ByteData.sublistView(f.readAsBytesSync())));
    }
    await l.load();
  }

  final all = dir.listSync().whereType<File>().toList();
  await load('Roboto', all.where((f) => f.path.split('/').last.startsWith('Roboto-')));
  await load('MaterialIcons', all.where((f) => f.path.endsWith('MaterialIcons-Regular.otf')));
  final mono = File('/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf');
  if (mono.existsSync()) await load('monospace', [mono]);
}

final _pageScroll = find.descendant(of: find.byType(DeviceScreen), matching: find.byWidgetPredicate((w) => w is Scrollable && w.axisDirection == AxisDirection.down)).first;

void main() {
  setUpAll(_loadFonts);

  Future<ProviderContainer> boot(WidgetTester t, {required bool dark}) async {
    t.view.physicalSize = _size;
    t.view.devicePixelRatio = 2.625;
    FocusManager.instance.highlightStrategy = FocusHighlightStrategy.alwaysTouch;
    // Tests paint shadows as black outlines; the promo set wants the real ones. finish() restores the default.
    debugDisableShadows = !_promo;
    t.platformDispatcher.platformBrightnessTestValue = dark ? Brightness.dark : Brightness.light;
    addTearDown(t.view.reset);
    addTearDown(t.platformDispatcher.clearPlatformBrightnessTestValue);
    SharedPreferences.setMockInitialValues({});
    final prefs = await SharedPreferences.getInstance();
    final clock = testClock(t, _t0);
    final c = ProviderContainer(overrides: [
      prefsProvider.overrideWithValue(prefs),
      tokenStoreProvider.overrideWithValue(MemoryTokenStore()),
      serialSupportedProvider.overrideWithValue(true),
      demoHostProvider.overrideWithValue(DemoHost(clock: clock, seed: 26, media: false)),
      clockProvider.overrideWithValue(clock),
    ]);
    final repo = c.read(devicesProvider.notifier);
    for (final d in _invented) {
      repo.upsert(d);
    }
    repo.addDemoDevices();
    await t.pumpWidget(UncontrolledProviderScope(container: c, child: const RepaintBoundary(child: EspFaceApp())));
    await t.pump();
    return c;
  }

  Future<void> shot(WidgetTester t, String name) async {
    await t.pump(const Duration(milliseconds: 600));
    await t.pump(const Duration(milliseconds: 600));
    if (!_write) return;
    final boundary = t.renderObject<RenderRepaintBoundary>(find.byType(RepaintBoundary).first);
    await t.runAsync(() async {
      final img = await boundary.toImage(pixelRatio: 2.625);
      final png = await img.toByteData(format: ui.ImageByteFormat.png);
      Directory(_out).createSync(recursive: true);
      File('$_out/$name.png').writeAsBytesSync(png!.buffer.asUint8List());
    });
  }

  Future<void> go(WidgetTester t, ProviderContainer c, String path) async {
    c.read(routerProvider).go(path);
    await t.pump();
    await t.pump(const Duration(milliseconds: 100));
  }

  Future<void> finish(WidgetTester t, ProviderContainer c) async {
    debugDisableShadows = true;
    await t.pumpWidget(const SizedBox());
    await elapse(t, const Duration(seconds: 1));
    c.dispose();
    await elapse(t);
  }

  Future<void> open(WidgetTester t, ProviderContainer c, String key) async {
    await go(t, c, '/d/${Uri.encodeComponent(key)}');
    await t.pump(const Duration(milliseconds: 300));
  }

  // The boiler latches its overheating error; the pictures show it after someone pressed "Reset error".
  Future<void> openBoiler(WidgetTester t, ProviderContainer c) async {
    await open(t, c, demoBoilerId);
    c.read(demoHostProvider).device(demoBoilerId).set('ok', true);
    await t.pump(const Duration(milliseconds: 200));
  }

  // Scene name -> (store file per theme, steps); the store set keeps one theme per scene, the promo set takes both.
  final scenes = <String, (Map<bool, String>, Future<void> Function(WidgetTester, ProviderContainer))>{
    'devices': ({false: '1_devices_light', true: '5_devices_dark'}, (t, c) async {
      expect(find.text(demoGreenhouseName), findsOneWidget);
      expect(find.text('Bench PSU'), findsOneWidget);
    }),
    'device': ({false: '2_device_light'}, (t, c) async {
      await openBoiler(t, c);
      expect(find.text('Temperature'), findsOneWidget);
      expect(find.text('Temp history'), findsOneWidget);
    }),
    'controls': ({true: '6_controls_dark'}, (t, c) async {
      await openBoiler(t, c);
      await t.scrollUntilVisible(find.text('Reset error'), 300, scrollable: _pageScroll);
      expect(find.text('Pump'), findsWidgets);
    }),
    'inputs': ({false: '3_inputs_light'}, (t, c) async {
      await open(t, c, demoGreenhouseId);
      await t.tap(find.text('Schedule').last);
      await t.pump(const Duration(milliseconds: 400));
      expect(find.text('Days'), findsOneWidget);
    }),
    'system': ({true: '7_system_dark'}, (t, c) async {
      await open(t, c, demoBoilerId);
      await go(t, c, '/d/$demoBoilerId/system');
      await t.pump(const Duration(milliseconds: 300));
      expect(find.text('ESP32-S3'), findsWidgets);
    }),
    'pin': ({false: '4_pin_light'}, (t, c) async {
      c.read(demoHostProvider).device(demoBoilerId).pin = '1234';
      await open(t, c, demoBoilerId);
      expect(find.textContaining('asks for a PIN'), findsOneWidget);
      await t.enterText(find.byType(TextField), '1234');
    }),
  };

  for (final MapEntry(key: scene, value: (store, steps)) in scenes.entries) {
    for (final dark in [false, true]) {
      if (!_promo && !store.containsKey(dark)) continue;
      final mode = dark ? 'dark' : 'light';
      testWidgets('$scene ($mode)', (t) async {
        final c = await boot(t, dark: dark);
        await steps(t, c);
        await shot(t, _promo ? '$scene-$mode' : store[dark]!);
        await finish(t, c);
      });
    }
  }
}
