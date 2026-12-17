import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/proto/messages.dart' show Json;
import '../../core/transport/transport.dart';
import '../devices/device.dart';
import 'boiler.dart';
import 'demo_device.dart';
import 'demo_transport.dart';
import 'greenhouse.dart';

export 'boiler.dart' show DemoBoiler, demoBoilerId, demoBoilerName;
export 'demo_device.dart' show DemoDevice, DemoEnv, demoFirmware, demoHistory, demoProject;
export 'greenhouse.dart' show DemoGreenhouse, demoGreenhouseId, demoGreenhouseName;

/// Taps on the app name of the start page that add the demo devices.
const demoTaps = 7;

/// The devices the app plays itself (docs/PLAN-DEMO-DEVICE.md). Their state lives here, outside session and
/// transport, so it survives a reconnect; it is gone when the app restarts or the entry is removed.
class DemoHost {
  DemoHost({DateTime Function()? clock, int? seed, bool media = true, void Function(String deviceId, Json msg)? tap})
      : env = DemoEnv(clock: clock ?? DateTime.now, seed: seed ?? DateTime.now().microsecondsSinceEpoch, media: media, tap: tap);

  final DemoEnv env;
  final _devices = <String, DemoDevice>{};

  // The hello of a device repeats name, project and icon, and the list entry learns them on every connect.
  // The ids have twelve hex digits: firmware ids have six, so the two cannot meet.
  static const entries = [
    SavedDevice(key: demoGreenhouseId, id: demoGreenhouseId, name: demoGreenhouseName, proj: demoProject, icon: demoGreenhouseIcon, fw: demoFirmware, demo: true),
    SavedDevice(key: demoBoilerId, id: demoBoilerId, name: demoBoilerName, proj: demoProject, icon: demoBoilerIcon, fw: demoFirmware, order: 1, demo: true),
  ];

  DemoDevice device(String? id) => _devices.putIfAbsent(id ?? '', () {
        return switch (id) {
          demoGreenhouseId => DemoGreenhouse(env),
          demoBoilerId => DemoBoiler(env),
          _ => throw StateError('no demo device $id'),
        };
      });

  Transport connect(SavedDevice d) => DemoTransport(device(d.id));

  /// Forgets the state of a device: values, PIN, tokens and lockout.
  void reset(String? id) => _devices.remove(id);
}

final demoHostProvider = Provider<DemoHost>((_) => DemoHost());
