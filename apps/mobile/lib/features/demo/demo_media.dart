import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/services.dart' show rootBundle;

typedef DemoAssetLoader = Future<Uint8List> Function(String name);

Future<Uint8List> loadDemoAsset(String name) async => (await rootBundle.load('assets/demo/$name')).buffer.asUint8List();

/// Pictures for the `image` and `stream` widgets of a demo device. Those widgets only read from a URL, so the
/// bundled files are served on the loopback address: one still and an MJPEG stream. It listens only between
/// [start] and [stop], which the device calls for the first and after the last client of a session.
class DemoMedia {
  DemoMedia({required this.image, required this.frame, this.load = loadDemoAsset, this.interval = const Duration(milliseconds: 500)});

  /// Asset name of the still picture.
  final String image;

  /// Asset name of the camera frame to send next.
  final String Function() frame;
  final DemoAssetLoader load;
  final Duration interval;

  HttpServer? _server;
  Timer? _timer;
  final _streams = <HttpResponse>{};
  final _busy = <HttpResponse>{};
  final _cache = <String, Uint8List>{};

  int get port => _server?.port ?? 0;
  String get imageUrl => 'http://127.0.0.1:$port/image';
  String get streamUrl => 'http://127.0.0.1:$port/stream';

  Future<void> start() async {
    final s = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    _server = s;
    s.listen(_serve, onError: (_) {});
  }

  Future<void> stop() async {
    _timer?.cancel();
    _timer = null;
    _streams.clear();
    final s = _server;
    _server = null;
    await s?.close(force: true);
  }

  Future<Uint8List> _asset(String name) async => _cache[name] ??= await load(name);

  Future<void> _serve(HttpRequest req) async {
    final res = req.response;
    try {
      if (req.method == 'GET' && req.uri.path == '/image') {
        res.headers.contentType = ContentType('image', 'png');
        res.add(await _asset(image));
      } else if (req.method == 'GET' && req.uri.path == '/stream') {
        return await _stream(res);
      } else {
        res.statusCode = HttpStatus.notFound;
      }
      await res.close();
    } catch (_) {}
  }

  Future<void> _stream(HttpResponse res) async {
    res.headers.set(HttpHeaders.contentTypeHeader, 'multipart/x-mixed-replace; boundary=frame');
    res.headers.set(HttpHeaders.cacheControlHeader, 'no-store');
    res.bufferOutput = false;
    _streams.add(res);
    unawaited(res.done.then((_) {}, onError: (_) {}).whenComplete(() => _gone(res)));
    await _push(res);
    _timer ??= Timer.periodic(interval, (_) {
      for (final r in _streams.toList()) {
        _push(r);
      }
    });
  }

  void _gone(HttpResponse res) {
    _streams.remove(res);
    if (_streams.isEmpty) {
      _timer?.cancel();
      _timer = null;
    }
  }

  // A frame is skipped while the one before it is still being written.
  Future<void> _push(HttpResponse res) async {
    if (!_busy.add(res)) return;
    try {
      final jpg = await _asset(frame());
      if (!_streams.contains(res)) return;
      res.add(ascii.encode('--frame\r\nContent-Type: image/jpeg\r\nContent-Length: ${jpg.length}\r\n\r\n'));
      res.add(jpg);
      res.add(const [13, 10]);
      await res.flush();
    } catch (_) {
      _gone(res);
    } finally {
      _busy.remove(res);
    }
  }
}
