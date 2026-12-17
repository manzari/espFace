import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:espface/core/proto/enc.dart';
import 'package:espface/core/proto/hmac.dart';
import 'package:espface/core/proto/primitives_os.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/vectors.dart';

void main() {
  final v = jsonDecode(File('${protocolDir().path}/enc/vectors.json').readAsStringSync()) as Map<String, dynamic>;
  List<Map<String, dynamic>> list(String k) => (v[k] as List).map((e) => Map<String, dynamic>.from(e as Map)).toList();
  Uint8List h(Map<String, dynamic> m, String k) => unhex(m[k] as String);

  test('the primitives are the system ones exactly when ESPFACE_OSCRYPTO_LIB names a library', () {
    expect(primitives is OsPrimitives, (Platform.environment['ESPFACE_OSCRYPTO_LIB'] ?? '').isNotEmpty);
  });

  group('x25519', () {
    for (final (i, x) in list('x25519').indexed) {
      test('vector $i', () {
        expect(hexOf(x25519Public(h(x, 'priv'))), x['pub']);
        expect(hexOf(x25519(h(x, 'priv'), h(x, 'peer'))), x['shared']);
      });
    }

    test('low order point gives the all-zero output', () {
      expect(x25519(Uint8List(32)..fillRange(0, 32, 7), Uint8List(32)).every((b) => b == 0), isTrue);
    });
  });

  group('aead', () {
    for (final (i, a) in list('aead').indexed) {
      test('vector $i seals, opens and rejects tampering', () {
        final key = h(a, 'key'), ad = h(a, 'ad'), plain = h(a, 'plain'), n = a['n'] as int;
        final sealed = aeadSeal(key, n, ad, plain);
        expect(hexOf(sealed), a['sealed']);
        expect(aeadOpen(key, n, ad, sealed), plain);
        for (final bad in [Uint8List.fromList(sealed)..[0] ^= 1, Uint8List.fromList(sealed)..[sealed.length - 1] ^= 1, sealed.sublist(0, sealed.length - 1)]) {
          expect(aeadOpen(key, n, ad, bad), isNull);
        }
        expect(aeadOpen(key, n + 1, ad, sealed), isNull);
        expect(aeadOpen(key, n, [...ad, 0], sealed), isNull);
        expect(aeadOpen(key, n, ad, Uint8List(5)), isNull);
      });
    }
  });

  test('psk derivation', () {
    final p = v['psk'] as Map<String, dynamic>;
    expect(hexOf(pskOf(p['tok'] as String)), p['psk']);
  });

  group('handshakes', () {
    for (final hs in list('handshakes')) {
      test(hs['m'] as String, () {
        final m = hs['m'] == 'psk' ? KxMethod.psk : KxMethod.nn;
        final init = Handshake.initiate(m, psk: m == KxMethod.psk ? pskOf(hs['tok'] as String) : null, ePriv: h(hs, 'e_c'));
        expect(hexOf(init.msg1), hs['msg1']);
        final keys = init.finish(h(hs, 'msg2'))!;
        expect(keys.h, hs['h']);
        expect(hexOf(keys.c2d), hs['c2d']);
        expect(hexOf(keys.d2c), hs['d2c']);
      });

      test('${hs['m']} rejects a damaged second message', () {
        final m = hs['m'] == 'psk' ? KxMethod.psk : KxMethod.nn;
        Handshake fresh() => Handshake.initiate(m, psk: m == KxMethod.psk ? pskOf(hs['tok'] as String) : null, ePriv: h(hs, 'e_c'));
        final msg2 = h(hs, 'msg2');
        expect(fresh().finish(Uint8List.fromList(msg2)..[40] ^= 1), isNull);
        expect(fresh().finish(Uint8List.fromList(msg2)..[3] ^= 1), isNull);
        expect(fresh().finish(msg2.sublist(1)), isNull);
        expect(fresh().finish(Uint8List(48)), isNull);
      });
    }

    for (final hs in list('handshakes')) {
      final m = hs['m'] == 'psk' ? KxMethod.psk : KxMethod.nn;
      final psk = m == KxMethod.psk ? pskOf(hs['tok'] as String) : null;

      test('${hs['m']} device side (demo devices)', () {
        final (msg2, keys) = respondHandshake(m, h(hs, 'msg1'), psk: psk, ePriv: h(hs, 'e_d'))!;
        expect(hexOf(msg2), hs['msg2']);
        expect(keys.h, hs['h']);
        expect(hexOf(keys.c2d), hs['c2d']);
        expect(hexOf(keys.d2c), hs['d2c']);
      });

      test('${hs['m']} device side rejects a damaged first message', () {
        final msg1 = h(hs, 'msg1');
        expect(respondHandshake(m, msg1.sublist(1), psk: psk), isNull);
        expect(respondHandshake(m, Uint8List(msg1.length), psk: psk), isNull);
        if (m == KxMethod.psk) {
          expect(respondHandshake(m, Uint8List.fromList(msg1)..[40] ^= 1, psk: psk), isNull);
          expect(respondHandshake(m, msg1, psk: pskOf('0' * 32)), isNull);
          expect(respondHandshake(m, msg1), isNull);
        }
      });
    }

    test('random ephemeral keys differ', () {
      expect(Handshake.initiate(KxMethod.nn).msg1, isNot(Handshake.initiate(KxMethod.nn).msg1));
    });
  });

  test('PIN proof bound to the handshake hash', () {
    final p = v['pin'] as Map<String, dynamic>;
    expect(hmacPin(p['pin'] as String, p['nonce'] as String, p['id'] as String, p['h'] as String), p['mac']);
    expect(hmacPin('1234', '00112233445566778899aabbccddeeff', 'a1b2c3'), '03cc85f2b0409c8d81d2648f5f68c212d8feea811ba59f01908e213163e596a8');
  });

  group('records', () {
    final r = v['records'] as Map<String, dynamic>;
    final recs = (r['list'] as List).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    Channel chan() => Channel(SessionKeys(unhex(r['c2d'] as String), unhex(r['d2c'] as String), ''));

    test('seals the listed client records with the listed counters', () {
      final c = chan();
      final mine = recs.where((e) => e['dir'] == 'c2d').toList();
      final byMsg = <int, List<Map<String, dynamic>>>{};
      for (final e in mine) {
        byMsg.putIfAbsent(e['msg'] as int, () => []).add(e);
      }
      final out = <String>[];
      for (final g in byMsg.values) {
        final last = g.last;
        final sealed = last['bin'] != null ? c.sealMessage(unhex(last['bin'] as String), binary: true) : c.sealMessage(utf8.encode(last['text'] as String));
        out.addAll(sealed.map(hexOf));
      }
      expect(out, mine.map((e) => e['record']).toList());
    });

    test('opens the listed device records', () {
      final c = chan();
      for (final e in recs.where((e) => e['dir'] == 'd2c')) {
        final o = c.open(unhex(e['record'] as String));
        if (e['text'] == null) {
          expect(o, isNull);
        } else {
          expect(o!.binary, isFalse);
          expect(utf8.decode(o.data!), e['text']);
        }
      }
    });

    test('stream lines carry the record in base64', () {
      for (final l in list('lines')) {
        expect(base64.decode((l['line'] as String).substring(1)), unhex(l['record'] as String));
        expect(l['line'], '~${base64.encode(unhex(l['record'] as String))}');
      }
    });

    Channel pair(Channel Function(SessionKeys) mk) => mk(SessionKeys(Uint8List(32)..fillRange(0, 32, 1), Uint8List(32)..fillRange(0, 32, 1), 'h'));

    test('the receiver rules', () {
      final tx = pair(Channel.new);
      final rx = pair(Channel.new);
      final a = tx.seal(flagFirst | flagLast, utf8.encode('{"a":1}'));
      final b = tx.seal(flagFirst, utf8.encode('{"b":'));
      final c = tx.seal(0, utf8.encode('2'));
      final d = tx.seal(flagLast, utf8.encode('}'));
      expect(rx.open(a)!.data, utf8.encode('{"a":1}'));
      expect(rx.open(a), isNull, reason: 'replay');
      expect(rx.open(Uint8List(24)), isNull, reason: 'too short');
      expect(rx.open(d), isNull, reason: 'continuation without an open message');
      expect(rx.open(b), isNull);
      expect(rx.open(c), isNull);
      expect(rx.open(b), isNull, reason: 'older counter');
      final e = tx.seal(flagFirst | flagLast, utf8.encode('x'));
      expect(utf8.decode(rx.open(e)!.data!), 'x');
    });

    test('a gap discards the open message and the late chunk', () {
      final tx = pair(Channel.new);
      final rx = pair(Channel.new);
      final b = tx.seal(flagFirst, utf8.encode('ab'));
      tx.seal(0, utf8.encode('lost'));
      final d = tx.seal(flagLast, utf8.encode('cd'));
      rx.open(b);
      expect(rx.open(d), isNull);
      final ok = tx.seal(flagFirst | flagLast, utf8.encode('fine'));
      expect(utf8.decode(rx.open(ok)!.data!), 'fine');
    });

    test('a new first chunk discards an unfinished message', () {
      final tx = pair(Channel.new);
      final rx = pair(Channel.new);
      rx.open(tx.seal(flagFirst, utf8.encode('half')));
      expect(utf8.decode(rx.open(tx.seal(flagFirst | flagLast, utf8.encode('whole')))!.data!), 'whole');
    });

    test('out of order records are dropped, a tampered record does not count', () {
      final tx = pair(Channel.new);
      final rx = pair(Channel.new);
      final r0 = tx.seal(flagFirst | flagLast, [1]);
      final r1 = tx.seal(flagFirst | flagLast, [2]);
      expect(rx.open(Uint8List.fromList(r0)..[12] ^= 1), isNull);
      expect(rx.open(r1)!.data, [2]);
      expect(rx.open(r0), isNull);
    });

    test('limits: an oversize message is reported once and then nothing is open', () {
      final k = SessionKeys(Uint8List(32)..fillRange(0, 32, 1), Uint8List(32)..fillRange(0, 32, 1), 'h');
      final tx = Channel(k), rx = Channel(k, maxText: 2000);
      final rs = tx.sealMessage(Uint8List(3000));
      expect(rx.open(rs[0]), isNull);
      expect(rx.open(rs[1])!.oversize, isTrue);
      expect(rx.open(rs[2]), isNull);
    });

    test('sealMessage splits at 1024 bytes and a binary frame is one record', () {
      final tx = pair(Channel.new);
      final rx = pair(Channel.new);
      final data = Uint8List.fromList(List.generate(2500, (i) => i % 251));
      final rs = tx.sealMessage(data);
      expect(rs.map((x) => x.length - recordOverhead), [1024, 1024, 452]);
      Opened? o;
      for (final x in rs) {
        o = rx.open(x);
      }
      expect(o!.data, data);
      expect(tx.sealMessage(Uint8List(0)).length, 1);
      final bin = tx.sealMessage(Uint8List(4096), binary: true);
      expect(bin.length, 1);
      final ob = rx.open(bin.first)!;
      expect(ob.binary, isTrue);
      expect(ob.data!.length, 4096);
    });
  });
}
