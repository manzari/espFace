import 'dart:async';
import 'dart:typed_data';

import '../../core/transport/transport.dart';
import 'demo_device.dart';

/// The app's [Transport] to a [DemoDevice]: real protocol messages and sealed records, handed over in memory.
class DemoTransport implements Transport, DemoLink {
  DemoTransport(this.device);
  final DemoDevice device;
  final _inbound = StreamController<Inbound>.broadcast();
  final _events = StreamController<TransportEvent>.broadcast();
  bool _open = false;
  bool _closed = false;
  bool _ended = false;

  @override
  String get label => 'simulated device';
  @override
  bool get supportsBinary => true;
  @override
  bool get isOpen => _open;
  @override
  Stream<Inbound> get inbound => _inbound.stream;
  @override
  Stream<TransportEvent> get events => _events.stream;

  @override
  Future<void> connect() async {
    _events.add(const TransportEvent(TransportState.connecting));
    final accepted = await device.attach(this);
    if (_closed) {
      if (accepted) device.detach(this);
      return;
    }
    if (!accepted) return _end('connection refused');
    _open = true;
    _events.add(const TransportEvent(TransportState.open));
  }

  @override
  bool send(String text) {
    if (!_open) return false;
    device.receiveText(this, text);
    return true;
  }

  @override
  bool sendBinary(Uint8List data) {
    if (!_open) return false;
    device.receiveBinary(this, data);
    return true;
  }

  @override
  bool sendRecord(Uint8List record) {
    if (!_open) return false;
    device.receiveRecord(this, record);
    return true;
  }

  @override
  void deliver(Inbound unit) {
    if (_open && !_inbound.isClosed) _inbound.add(unit);
  }

  @override
  void drop([Object? error]) {
    if (!_open) return;
    _open = false;
    device.detach(this);
    _end(error);
  }

  void _end(Object? error) {
    if (_ended || _events.isClosed) return;
    _ended = true;
    _events.add(TransportEvent(TransportState.closed, error));
  }

  @override
  Future<void> close() async {
    _closed = true;
    if (_open) {
      _open = false;
      device.detach(this);
    }
    await _inbound.close();
    await _events.close();
  }
}
