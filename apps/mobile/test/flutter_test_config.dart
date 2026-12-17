import 'dart:async';
import 'dart:ffi';
import 'dart:io';

import 'package:espface/core/proto/enc.dart';
import 'package:espface/core/proto/primitives_os.dart';

// ESPFACE_OSCRYPTO_LIB (scripts/oscrypto-test.sh) runs every test on the system primitives instead of the Dart ones.
Future<void> testExecutable(FutureOr<void> Function() testMain) async {
  final lib = Platform.environment['ESPFACE_OSCRYPTO_LIB'] ?? '';
  if (lib.isNotEmpty) primitives = OsPrimitives(DynamicLibrary.open(lib));
  await testMain();
}
