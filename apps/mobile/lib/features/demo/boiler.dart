import 'dart:math' as math;

import '../../core/proto/messages.dart' show Json;
import 'demo_device.dart';

const demoBoilerId = 'de3000000002';
const demoBoilerName = 'Demo boiler';
const demoBoilerIcon = 'thermostat';

// The Boiler page of tools/fake-device/src/demo-ui.mjs, so phone and web pictures show the same dashboard.
// One difference: the pump switch is 2 wide instead of 1, or a phone has no room for its label.
const _widgets = <Json>[
  {'id': 'main', 'ty': 'page', 'lbl': 'Boiler', 'icon': 'home'},
  {'id': 'setup', 'ty': 'page', 'lbl': 'Setup', 'icon': 'settings'},

  {'id': 'hdr', 'ty': 'header', 'lbl': demoBoilerName},
  {'id': 'sensors', 'ty': 'group', 'lbl': 'Sensors'},
  {'id': 'temp', 'ty': 'gauge', 'lbl': 'Temperature', 'min': 0, 'max': 120, 'unit': '°C', 'style': 'round', 'zones': [{'from': 90, 'to': 120, 'color': '#ff0000'}], 'grp': 'sensors', 'ro': true},
  {'id': 'tchart', 'ty': 'chart', 'lbl': 'Temp history', 'series': [{'id': 'temp', 'lbl': 'Temp', 'color': '#ff8800'}, {'id': 'target', 'lbl': 'Target', 'color': '#0088ff'}], 'win': 600, 'unit': '°C', 'legend': true, 'vals': true, 'grp': 'sensors'},
  {'id': 'level', 'ty': 'progress', 'lbl': 'Tank', 'min': 0, 'max': 100, 'grp': 'sensors'},
  {'id': 'bal', 'ty': 'progress', 'lbl': 'Balance', 'min': -100, 'max': 100, 'center': true, 'grp': 'sensors'},
  {'id': 'disp', 'ty': 'display', 'lbl': 'Pressure', 'digits': 5, 'unit': 'bar', 'grp': 'sensors'},
  {'id': 'ok', 'ty': 'led', 'lbl': 'OK', 'color': '#00ff00', 'grp': 'sensors'},
  {'id': 'rgb', 'ty': 'led', 'lbl': 'Status', 'rgb': true, 'grp': 'sensors'},
  {'id': 'now', 'ty': 'clock', 'lbl': 'Device time', 'fmt': 'HH:mm:ss', 'grp': 'sensors'},

  {'id': 'control', 'ty': 'group', 'lbl': 'Control'},
  {'id': 'r1', 'ty': 'row', 'grp': 'control'},
  {'id': 'pump', 'ty': 'switch', 'lbl': 'Pump', 'on': 'ON', 'off': 'OFF', 'row': 'r1', 'size': 2, 'grp': 'control'},
  {'id': 'target', 'ty': 'slider', 'lbl': 'Target', 'min': 20, 'max': 90, 'step': 1, 'unit': '°C', 'row': 'r1', 'size': 3, 'grp': 'control'},
  {'id': 'mode', 'ty': 'select', 'lbl': 'Mode', 'opts': ['Off', 'Auto', 'Manual'], 'style': 'seg', 'grp': 'control'},
  {'id': 'n', 'ty': 'number', 'lbl': 'Cycles', 'min': 0, 'max': 10, 'step': 1, 'spin': true, 'grp': 'control'},
  {'id': 'r2', 'ty': 'row', 'grp': 'control'},
  {'id': 'reset', 'ty': 'button', 'lbl': 'Reset error', 'hint': 'Clears the error latch', 'icon': 'restart_alt', 'row': 'r2', 'grp': 'control'},
  {'id': 'erase', 'ty': 'button', 'lbl': 'Erase', 'color': '#ff0000', 'hint': 'Opens a confirm dialog', 'row': 'r2', 'grp': 'control'},
  {'id': 'rename', 'ty': 'button', 'lbl': 'Rename', 'hint': 'Opens a prompt dialog', 'row': 'r2', 'grp': 'control'},
  {'id': 'horn', 'ty': 'button', 'lbl': 'Horn', 'hold': true, 'color': '#ff8800', 'grp': 'control'},
  {'id': 'term', 'ty': 'log', 'lbl': 'Log', 'rows': 8, 'cap': 200},

  {'id': 'help', 'ty': 'textblock', 'text': 'Set the target and enable the pump.\nThe horn button is momentary.', 'page': 'setup'},
  {'id': 'name', 'ty': 'text', 'lbl': 'Name', 'maxlen': 32, 're': r'^[A-Za-z ]*$', 'page': 'setup'},
  {'id': 'pw', 'ty': 'text', 'lbl': 'Password', 'maxlen': 64, 'secret': true, 'page': 'setup'},
  {'id': 'notes', 'ty': 'textarea', 'lbl': 'Notes', 'maxlen': 512, 'rows': 4, 'page': 'setup'},
  {'id': 'sp', 'ty': 'spacer', 'size': [1, 16], 'page': 'setup'},
];

const _green = 0x00ff00, _blue = 0x0000ff;

/// A small dashboard, the size of a typical sketch.
class DemoBoiler extends DemoDevice {
  DemoBoiler(super.env)
      : super(id: demoBoilerId, name: demoBoilerName, icon: demoBoilerIcon, widgets: _widgets, values: {
          'temp': 42.0, 'level': 70, 'bal': 10, 'disp': 1.85, 'ok': true, 'rgb': _green, 'now': env.clock().millisecondsSinceEpoch ~/ 1000,
          'pump': false, 'target': 60, 'mode': 1, 'n': 3, 'name': 'Boiler', 'pw': '', 'notes': '',
        });

  bool _hot = false;

  @override
  void tick(DateTime t) {
    final n = unix;
    final temp = ((60 + 30 * math.sin(n / 20) + (values['pump'] == true ? 5 : 0)) * 10).round() / 10;
    set('temp', temp);
    set('level', (50 + 40 * math.cos(n / 37)).round());
    set('bal', (80 * math.sin(n / 11)).round());
    set('disp', ((1.5 + 0.5 * math.sin(n / 9)) * 100).round() / 100);
    if (n % 5 == 0) {
      pushPoint('tchart', 'temp', temp);
      pushPoint('tchart', 'target', values['target'] as num);
      set('rgb', values['rgb'] == _green ? _blue : _green);
    }
    if (n % 10 == 0) set('now', n);
    if (n % 15 == 0) logLine('term', 'temp $temp °C, ${values['disp']} bar');
    if (temp > 85 && !_hot) {
      _hot = true;
      set('ok', false);
      prop('temp', {'color': '#ff0000', 'lbl': 'Temperature (HOT)'});
      toast('warn', 'Overheating');
      logLine('term', 'overheating, $temp °C', '#ff0000');
    }
    if (temp < 80 && _hot) {
      _hot = false;
      prop('temp', {'color': '#00ff00', 'lbl': 'Temperature'});
    }
  }

  @override
  void onSet(String id, dynamic v) {
    if (id == 'pump') logLine('term', 'pump ${v == true ? 'on' : 'off'}');
    if (id == 'target') pushPoint('tchart', 'target', v as num);
  }

  @override
  void onEv(String id, dynamic v) {
    switch (id) {
      case 'reset':
        set('ok', true);
        prop('temp', {'color': '#00ff00'});
        toast('info', 'Error cleared');
      case 'horn':
        logLine('term', 'horn ${v == 1 ? 'pressed' : 'released'}', '#ff8800');
      case 'erase':
        dialog('confirm', 'Erase all stored data?', title: 'Erase').then((a) {
          if (!a.ok) return toast('info', 'Erase cancelled');
          set('n', 0);
          set('notes', '');
          toast('warn', 'Erased');
          logLine('term', 'erased by client', '#ff0000');
        });
      case 'rename':
        // The entry in the device list keeps its name: it has to stay recognisable as a demo.
        dialog('prompt', 'New boiler name', def: '${values['name']}').then((a) {
          final v = a.v?.trim() ?? '';
          if (!a.ok || v.isEmpty) return;
          final name = v.length > 32 ? v.substring(0, 32) : v;
          set('name', name);
          toast('info', 'Renamed to $name');
        });
    }
  }
}
