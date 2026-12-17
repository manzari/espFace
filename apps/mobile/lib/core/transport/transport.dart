import 'dart:convert';

import 'package:flutter/foundation.dart';

enum TransportState { connecting, open, closed }

/// The media a saved device can be reached over, in fallback order (PLAN 6.2).
enum TransportKind {
  wifi('WiFi'),
  ble('BLE'),
  usb('USB'),
  bt('Bluetooth'),

  /// A device simulated inside the app (features/demo); it has no address.
  demo('Demo');

  const TransportKind(this.label);
  final String label;

  static TransportKind? parse(String? s) => s == null ? null : values.where((k) => k.name == s).firstOrNull;
}

/// How a transport saw an inbound unit: a WebSocket text frame or a stream `{` line is [text]; a WebSocket
/// binary frame or a stream `~` line is [record]; a BLE message cannot be told apart and is [raw].
enum InboundKind { text, record, raw }

/// One inbound unit, delivered in arrival order so the session can switch to records between two units.
class Inbound {
  const Inbound(this.kind, this.bytes);
  Inbound.text(String text) : this(InboundKind.text, Uint8List.fromList(utf8.encode(text)));
  final InboundKind kind;
  final Uint8List bytes;
  String get text => utf8.decode(bytes, allowMalformed: true);
}

/// One connection to a device: text messages in both directions, binary frames for OTA.
/// WsTransport, BleTransport and StreamTransport (USB, Bluetooth Classic) implement the same
/// contract so the session never knows the medium.
abstract class Transport {
  /// Human readable endpoint, e.g. `ws://192.168.4.1/ws`.
  String get label;

  /// Whether binary frames (OTA push) are supported on this medium.
  bool get supportsBinary;

  bool get isOpen;

  /// Every unit from the device, one per frame, in order: plaintext messages and encrypted records alike.
  Stream<Inbound> get inbound;

  /// Connection lifecycle; emits `closed` exactly once per connect, with the reason when known.
  Stream<TransportEvent> get events;

  Future<void> connect();

  /// Returns false when the transport is not open.
  bool send(String text);

  bool sendBinary(Uint8List data);

  /// Sends one sealed record (PROTOCOL.md 8.3) in the medium's own framing.
  bool sendRecord(Uint8List record);

  Future<void> close();
}

extension TransportMessages on Transport {
  /// Plaintext view of [inbound]: text frames and raw units as strings, records skipped.
  Stream<String> get messages => inbound.where((i) => i.kind != InboundKind.record).map((i) => i.text);
}

class TransportEvent {
  const TransportEvent(this.state, [this.error]);
  final TransportState state;
  final Object? error;
  @override
  String toString() => 'TransportEvent($state${error != null ? ', $error' : ''})';
}

/// Creates a fresh [Transport] per connection attempt so the session can reconnect.
typedef TransportFactory = Transport Function();

/// A transport that delivers messages in chunks (BLE): true while a message is being reassembled,
/// so the renderer can show progress for the multi-KB `ui`.
abstract class ChunkedTransport {
  ValueListenable<bool> get receiving;
}

/// Thrown by connect() when the OS refused a permission the medium needs; the UI shows settings help.
class PermissionDenied implements Exception {
  const PermissionDenied(this.what);
  final String what;
  @override
  String toString() => 'permission denied: $what';
}
