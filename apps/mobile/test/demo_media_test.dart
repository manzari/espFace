// The loopback server behind the greenhouse's image and camera. Real sockets: no fake time here, and the
// HttpClient override of flutter_test (every request answers 400) is lifted.
import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

import 'package:espface/core/proto/messages.dart';
import 'package:espface/core/session/session.dart';
import 'package:espface/core/session/token_store.dart';
import 'package:espface/features/demo/demo.dart';
import 'package:espface/features/demo/demo_media.dart';
import 'package:espface/features/render/common.dart';
import 'package:espface/features/render/ui_store.dart';
import 'package:espface/features/render/widgets/media.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/fake_transport.dart';

Future<void> _until(bool Function() done, [String what = 'condition']) async {
  for (var i = 0; i < 200 && !done(); i++) {
    await Future<void>.delayed(const Duration(milliseconds: 25));
  }
  if (!done()) fail('timed out waiting for $what');
}

/// Reads complete parts of the MJPEG stream until [n] frames have arrived.
Future<List<Uint8List>> _frames(HttpClient client, String url, int n, {void Function(int have)? onFrame}) async {
  final res = await (await client.getUrl(Uri.parse(url))).close();
  expect(res.statusCode, 200);
  expect(res.headers.value(HttpHeaders.contentTypeHeader), contains('multipart/x-mixed-replace'));
  final frames = <Uint8List>[];
  final buf = BytesBuilder();
  final done = Completer<void>();
  final sub = res.listen((chunk) {
    buf.add(chunk);
    final b = buf.toBytes();
    var start = 0;
    while (true) {
      final head = String.fromCharCodes(b, start).indexOf('\r\n\r\n');
      if (head < 0) break;
      final len = int.parse(RegExp(r'Content-Length: (\d+)').firstMatch(String.fromCharCodes(b, start, start + head))![1]!);
      final from = start + head + 4;
      if (b.length < from + len + 2) break;
      frames.add(Uint8List.sublistView(b, from, from + len));
      onFrame?.call(frames.length);
      start = from + len + 2;
    }
    buf.clear();
    buf.add(b.sublist(start));
    if (frames.length >= n && !done.isCompleted) done.complete();
  });
  await done.future.timeout(const Duration(seconds: 10));
  await sub.cancel();
  return frames;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() => HttpOverrides.global = null);

  test('the greenhouse serves its plan and its camera while a session is open, and closes the port after it', () async {
    final host = DemoHost(seed: 7);
    final store = UiStore();
    final s = Session(transportFactory: () => host.connect(DemoHost.entries.first), tokens: MemoryTokenStore(), store: store, deviceId: demoGreenhouseId);
    s.start();
    await _until(() => s.state == ConnState.ready && store.widgets.containsKey('cam'), 'the session');
    final plan = store.widgets['plan']!.src!, cam = store.widgets['cam']!.src!;
    expect(plan, startsWith('http://127.0.0.1:'));
    expect(cam, startsWith('http://127.0.0.1:'));
    final port = Uri.parse(cam).port;

    final client = HttpClient();
    final res = await (await client.getUrl(Uri.parse(plan))).close();
    final png = await res.fold<List<int>>([], (a, b) => a..addAll(b));
    expect(res.statusCode, 200);
    expect(png.sublist(0, 4), [0x89, 0x50, 0x4e, 0x47]);
    final other = await (await client.getUrl(Uri.parse('http://127.0.0.1:$port/elsewhere'))).close();
    expect(other.statusCode, 404);
    await other.drain<void>();

    // The pad turns the camera: the frames after it differ from the ones before.
    final frames = await _frames(client, cam, 4, onFrame: (have) => have == 2 ? s.ev('ptz', 'l') : null);
    for (final f in frames) {
      expect([f[0], f[1], f[f.length - 2], f[f.length - 1]], [0xff, 0xd8, 0xff, 0xd9]);
    }
    expect(frames.last, isNot(frames.first));
    expect(store.values['view'] ?? host.device(demoGreenhouseId).values['view'], 'left');

    client.close(force: true);
    s.dispose();
    await _until(() => host.device(demoGreenhouseId).idle, 'the device to go idle');
    await Future<void>.delayed(const Duration(milliseconds: 100));
    await expectLater(Socket.connect('127.0.0.1', port, timeout: const Duration(seconds: 2)), throwsA(isA<SocketException>()));
  });

  test('every camera frame and the plan are in the bundle', () async {
    expect((await loadDemoAsset('plan.png')).length, greaterThan(1000));
    for (var pan = 0; pan < 3; pan++) {
      for (var tilt = 0; tilt < 3; tilt++) {
        for (final phase in ['a', 'b']) {
          final f = await loadDemoAsset('cam_$pan${tilt}_$phase.jpg');
          expect([f[0], f[1]], [0xff, 0xd8], reason: 'cam_$pan${tilt}_$phase.jpg');
        }
      }
    }
  });

  testWidgets('the image and stream widgets draw what the device serves', (t) async {
    final media = DemoMedia(image: 'plan.png', frame: () => 'cam_11_a.jpg', interval: const Duration(milliseconds: 50));
    await t.runAsync(media.start);
    final store = UiStore();
    store.apply(UiMsg({
      't': 'ui', 'rev': 1,
      'w': [
        {'id': 'plan', 'ty': 'image', 'lbl': 'Bed plan', 'src': media.imageUrl},
        {'id': 'cam', 'ty': 'stream', 'lbl': 'Camera', 'src': media.streamUrl},
      ],
    }));
    await t.pumpWidget(MaterialApp(
      home: Scaffold(
        body: RenderScope(
          store: store,
          actions: RecordingActions(),
          child: ListView(children: [ImageWidget(store.widgets['plan']!), StreamWidget(store.widgets['cam']!)]),
        ),
      ),
    ));
    bool drawn() => t.widgetList<RawImage>(find.byType(RawImage)).where((i) => i.image != null).length == 2;
    for (var i = 0; i < 100 && !drawn(); i++) {
      await t.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 30)));
      await t.pump();
    }
    expect(drawn(), isTrue);
    expect(find.text('image unavailable'), findsNothing);
    expect(find.textContaining('Stream unavailable'), findsNothing);
    await t.pumpWidget(const SizedBox());
    await t.runAsync(media.stop);
    // The image loader keeps its connection for a while; its idle timer is fake time.
    await t.pump(const Duration(seconds: 20));
  });
}
