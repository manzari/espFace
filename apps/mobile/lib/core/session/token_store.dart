import 'package:flutter_secure_storage/flutter_secure_storage.dart';

/// Session tokens per device id (PROTOCOL.md 3.1 step 3), plus the record that a device encrypts (8.1).
abstract class TokenStore {
  Future<String?> get(String deviceId);
  Future<void> put(String deviceId, String token);
  Future<void> remove(String deviceId);
  Future<bool> encrypts(String deviceId);
  Future<void> setEncrypts(String deviceId, bool value);
}

class MemoryTokenStore implements TokenStore {
  final Map<String, String> tokens = {};
  final Set<String> encrypting = {};
  @override
  Future<String?> get(String deviceId) async => tokens[deviceId];
  @override
  Future<void> put(String deviceId, String token) async => tokens[deviceId] = token;
  @override
  Future<void> remove(String deviceId) async => tokens.remove(deviceId);
  @override
  Future<bool> encrypts(String deviceId) async => encrypting.contains(deviceId);
  @override
  Future<void> setEncrypts(String deviceId, bool value) async => value ? encrypting.add(deviceId) : encrypting.remove(deviceId);
}

class SecureTokenStore implements TokenStore {
  SecureTokenStore([FlutterSecureStorage? storage]) : _s = storage ?? const FlutterSecureStorage();
  final FlutterSecureStorage _s;
  String _key(String id) => 'espface.tok.$id';
  String _encKey(String id) => 'espface.enc.$id';

  @override
  Future<String?> get(String deviceId) async {
    try {
      return await _s.read(key: _key(deviceId));
    } catch (_) {
      return null;
    }
  }

  @override
  Future<void> put(String deviceId, String token) async {
    try {
      await _s.write(key: _key(deviceId), value: token);
    } catch (_) {}
  }

  @override
  Future<void> remove(String deviceId) async {
    try {
      await _s.delete(key: _key(deviceId));
    } catch (_) {}
  }

  @override
  Future<bool> encrypts(String deviceId) async {
    try {
      return await _s.read(key: _encKey(deviceId)) == '1';
    } catch (_) {
      return false;
    }
  }

  @override
  Future<void> setEncrypts(String deviceId, bool value) async {
    try {
      if (value) {
        await _s.write(key: _encKey(deviceId), value: '1');
      } else {
        await _s.delete(key: _encKey(deviceId));
      }
    } catch (_) {}
  }
}
