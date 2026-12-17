import 'dart:convert';
import 'dart:io';

import 'package:espface/features/demo/demo.dart';
import 'package:flutter_test/flutter_test.dart';

/// A clock that starts at [start] and moves with the fake time of the test, so a run repeats exactly.
DateTime Function() testClock(WidgetTester t, [DateTime? start]) {
  final t0 = start ?? DateTime(2026, 10, 1, 9, 30);
  final b0 = t.binding.clock.now();
  return () => t0.add(t.binding.clock.now().difference(b0));
}

/// Collects what the demo devices send, before it is sealed, and writes it for the schema check:
/// `cd protocol && node test/validate.mjs --d2c ../apps/mobile/test_output/demo-d2c.jsonl`.
class D2cLog {
  D2cLog(this.name);
  final String name;
  final _lines = <String>[];

  void add(Map<String, dynamic> msg) => _lines.add(jsonEncode(msg));

  void write() {
    Directory('test_output').createSync(recursive: true);
    File('test_output/$name.jsonl').writeAsStringSync(_lines.map((l) => '$l\n').join());
  }
}

/// A host whose devices take the clock of the test, a fixed seed and no loopback server.
DemoHost testHost(DateTime Function() clock, {void Function(Map<String, dynamic> msg)? tap}) =>
    DemoHost(clock: clock, seed: 7, media: false, tap: tap == null ? null : (_, m) => tap(m));

/// Moves the fake time on by [d]. A cancelled stream subscription answers on the real event loop, which
/// testWidgets only reaches through runAsync; without it a session never gets past closing its transport,
/// so it neither reconnects nor lets go of the device.
Future<void> elapse(WidgetTester t, [Duration d = const Duration(milliseconds: 300)]) async {
  for (var i = 0; i < 4; i++) {
    await t.pump(d ~/ 4);
    await t.runAsync(() async {});
  }
  await t.pump();
}
