import 'dart:math' as math;

import '../../core/proto/messages.dart' show Json;
import 'demo_device.dart';
import 'demo_media.dart';

const demoGreenhouseId = 'de3000000001';
const demoGreenhouseName = 'Demo greenhouse';
const demoGreenhouseIcon = 'yard';

const _orange = '#ff8800', _red = '#ff0000', _blue = '#2196f3', _green = '#00c853';

const _pages = <Json>[
  {'id': 'climate', 'ty': 'page', 'lbl': 'Climate', 'icon': 'thermostat'},
  {'id': 'beds', 'ty': 'page', 'lbl': 'Beds', 'icon': 'water_drop'},
  {'id': 'sched', 'ty': 'page', 'lbl': 'Schedule', 'icon': 'schedule'},
  {'id': 'try', 'ty': 'page', 'lbl': 'Try it', 'icon': 'science'},
];

const _climate = <Json>[
  {'id': 'hdr', 'ty': 'header', 'lbl': demoGreenhouseName, 'icon': 'yard'},
  {'id': 'air', 'ty': 'group', 'lbl': 'Air'},
  {'id': 'ra', 'ty': 'row', 'grp': 'air'},
  {'id': 'temp', 'ty': 'gauge', 'lbl': 'Temperature', 'min': 0, 'max': 40, 'unit': '°C', 'style': 'round', 'zones': [{'from': 0, 'to': 5, 'color': _blue}, {'from': 30, 'to': 40, 'color': _red}], 'row': 'ra', 'grp': 'air', 'ro': true},
  {'id': 'hum', 'ty': 'gauge', 'lbl': 'Humidity', 'min': 0, 'max': 100, 'unit': '%', 'style': 'arc', 'zones': [{'from': 85, 'to': 100, 'color': _orange}], 'row': 'ra', 'grp': 'air', 'ro': true},
  {'id': 'hist', 'ty': 'chart', 'lbl': 'Temperature history', 'series': [{'id': 'air', 'lbl': 'Air', 'color': _orange}, {'id': 'set', 'lbl': 'Setpoint', 'color': '#0088ff'}], 'win': 600, 'unit': '°C', 'legend': true, 'vals': true, 'grp': 'air'},
  {'id': 'rb', 'ty': 'row', 'grp': 'air'},
  {'id': 'co2', 'ty': 'display', 'lbl': 'CO₂', 'digits': 4, 'unit': 'ppm', 'row': 'rb', 'grp': 'air'},
  {'id': 'dew', 'ty': 'label', 'lbl': 'Dew point', 'unit': '°C', 'fmt': '%.1f', 'row': 'rb', 'grp': 'air'},
  {'id': 'light', 'ty': 'gauge', 'lbl': 'Daylight', 'min': 0, 'max': 100, 'unit': 'klx', 'style': 'linear', 'grp': 'air', 'ro': true},
  {'id': 'rc', 'ty': 'row', 'grp': 'air'},
  {'id': 'ok', 'ty': 'led', 'lbl': 'Climate OK', 'color': _green, 'row': 'rc', 'grp': 'air'},
  {'id': 'lampled', 'ty': 'led', 'lbl': 'Grow light', 'rgb': true, 'row': 'rc', 'grp': 'air'},
  {'id': 'now', 'ty': 'clock', 'lbl': 'Device time', 'fmt': 'HH:mm:ss', 'grp': 'air'},
  {'id': 'ctl', 'ty': 'group', 'lbl': 'Control'},
  {'id': 'mode', 'ty': 'select', 'lbl': 'Mode', 'opts': ['Off', 'Auto', 'Manual'], 'style': 'seg', 'grp': 'ctl'},
  {'id': 'target', 'ty': 'slider', 'lbl': 'Setpoint', 'min': 10, 'max': 30, 'step': 0.5, 'unit': '°C', 'grp': 'ctl'},
  {'id': 'rd', 'ty': 'row', 'grp': 'ctl'},
  {'id': 'heat', 'ty': 'switch', 'lbl': 'Heater', 'on': 'ON', 'off': 'OFF', 'color': _orange, 'hint': 'Automatic in mode Auto', 'row': 'rd', 'grp': 'ctl', 'dis': true},
  {'id': 'fan', 'ty': 'switch', 'lbl': 'Fan', 'on': 'ON', 'off': 'OFF', 'row': 'rd', 'grp': 'ctl', 'dis': false},
  {'id': 'vent', 'ty': 'slider', 'lbl': 'Roof vent', 'min': 0, 'max': 100, 'step': 5, 'unit': '%', 'hint': 'Automatic in mode Auto', 'grp': 'ctl', 'dis': true},
  {'id': 'log', 'ty': 'log', 'lbl': 'Events', 'rows': 6, 'cap': 200},
];

const _beds = <Json>[
  {'id': 'plan', 'ty': 'image', 'lbl': 'Bed plan', 'src': ''},
  {'id': 'soil', 'ty': 'table', 'lbl': 'Soil moisture', 'cols': [{'lbl': 'Bed', 'w': 1, 'align': 'left'}, {'lbl': 'Crop', 'w': 3, 'align': 'left'}, {'lbl': '%', 'w': 1, 'align': 'right'}]},
  {'id': 'irr', 'ty': 'group', 'lbl': 'Irrigation'},
  {'id': 're', 'ty': 'row', 'grp': 'irr'},
  {'id': 'valve', 'ty': 'switch', 'lbl': 'Valve', 'on': 'OPEN', 'off': 'CLOSED', 'color': _blue, 'row': 're', 'grp': 'irr'},
  {'id': 'secs', 'ty': 'number', 'lbl': 'Run time', 'min': 5, 'max': 120, 'step': 5, 'unit': 's', 'spin': true, 'row': 're', 'grp': 'irr'},
  {'id': 'tank', 'ty': 'progress', 'lbl': 'Rain tank', 'min': 0, 'max': 100, 'color': _blue, 'grp': 'irr'},
  {'id': 'water', 'ty': 'button', 'lbl': 'Water now', 'icon': 'water_drop', 'hint': 'Opens the valve for the run time', 'grp': 'irr'},
  {'id': 'camg', 'ty': 'group', 'lbl': 'Camera'},
  {'id': 'cam', 'ty': 'stream', 'lbl': 'Camera', 'src': '', 'grp': 'camg'},
  {'id': 'rf', 'ty': 'row', 'grp': 'camg'},
  {'id': 'ptz', 'ty': 'dpad', 'lbl': 'Pan and tilt', 'row': 'rf', 'grp': 'camg'},
  {'id': 'aim', 'ty': 'joystick', 'lbl': 'Look around', 'center': true, 'sq': true, 'row': 'rf', 'grp': 'camg'},
  {'id': 'view', 'ty': 'label', 'lbl': 'View', 'grp': 'camg'},
  {'id': 'site', 'ty': 'map', 'lbl': 'Site', 'zoom': 17},
];

const _sched = <Json>[
  {'id': 'help', 'ty': 'textblock', 'text': 'Watering runs on the chosen days at the start time.\nNothing here is real, so change whatever you like.'},
  {'id': 'wat', 'ty': 'group', 'lbl': 'Watering'},
  {'id': 'start', 'ty': 'datetime', 'lbl': 'Start', 'mode': 'time', 'grp': 'wat'},
  {'id': 'days', 'ty': 'flags', 'lbl': 'Days', 'opts': ['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su'], 'grp': 'wat'},
  {'id': 'plang', 'ty': 'group', 'lbl': 'Planning'},
  {'id': 'sow', 'ty': 'datetime', 'lbl': 'Next sowing', 'mode': 'date', 'grp': 'plang'},
  {'id': 'service', 'ty': 'datetime', 'lbl': 'Next service', 'mode': 'datetime', 'grp': 'plang'},
  {'id': 'lampg', 'ty': 'group', 'lbl': 'Grow light'},
  {'id': 'rg', 'ty': 'row', 'grp': 'lampg'},
  {'id': 'lamp', 'ty': 'switch', 'lbl': 'Light', 'on': 'ON', 'off': 'OFF', 'row': 'rg', 'grp': 'lampg'},
  {'id': 'lampcol', 'ty': 'color', 'lbl': 'Colour', 'row': 'rg', 'grp': 'lampg'},
  {'id': 'notesg', 'ty': 'group', 'lbl': 'Notes', 'fold': true},
  {'id': 'gname', 'ty': 'text', 'lbl': 'Greenhouse name', 'maxlen': 24, 're': r'^[A-Za-z0-9 ]*$', 'grp': 'notesg'},
  {'id': 'code', 'ty': 'text', 'lbl': 'Door code', 'maxlen': 8, 'secret': true, 're': r'^[0-9]*$', 'grp': 'notesg'},
  {'id': 'notes', 'ty': 'textarea', 'lbl': 'Notes', 'maxlen': 256, 'rows': 3, 'grp': 'notesg'},
  {'id': 'sp', 'ty': 'spacer', 'size': [1, 24]},
];

const _try = <Json>[
  {'id': 't_help', 'ty': 'textblock', 'text': 'These buttons trigger what a device does only now and then.'},
  {'id': 't_dlg', 'ty': 'group', 'lbl': 'Dialogs'},
  {'id': 't_r1', 'ty': 'row', 'grp': 't_dlg'},
  {'id': 't_confirm', 'ty': 'button', 'lbl': 'Confirm', 'row': 't_r1', 'grp': 't_dlg'},
  {'id': 't_prompt', 'ty': 'button', 'lbl': 'Prompt', 'row': 't_r1', 'grp': 't_dlg'},
  {'id': 't_answer', 'ty': 'label', 'lbl': 'Last answer', 'grp': 't_dlg'},
  {'id': 't_msg', 'ty': 'group', 'lbl': 'Messages'},
  {'id': 't_r2', 'ty': 'row', 'grp': 't_msg'},
  {'id': 't_info', 'ty': 'button', 'lbl': 'Info', 'row': 't_r2', 'grp': 't_msg'},
  {'id': 't_warn', 'ty': 'button', 'lbl': 'Warning', 'color': _orange, 'row': 't_r2', 'grp': 't_msg'},
  {'id': 't_err', 'ty': 'button', 'lbl': 'Error', 'color': _red, 'row': 't_r2', 'grp': 't_msg'},
  {'id': 't_chg', 'ty': 'group', 'lbl': 'Widgets that change'},
  {'id': 't_r3', 'ty': 'row', 'grp': 't_chg'},
  {'id': 't_recolor', 'ty': 'button', 'lbl': 'Change colour', 'color': _green, 'row': 't_r3', 'grp': 't_chg'},
  {'id': 't_led', 'ty': 'led', 'lbl': 'Lamp', 'color': _green, 'row': 't_r3', 'grp': 't_chg'},
  {'id': 't_toggle', 'ty': 'button', 'lbl': 'Hide or show the bar', 'grp': 't_chg'},
  {'id': 't_ghost', 'ty': 'progress', 'lbl': 'This bar hides and comes back', 'min': 0, 'max': 100, 'grp': 't_chg'},
  {'id': 't_enable', 'ty': 'switch', 'lbl': 'Enable the slider', 'grp': 't_chg'},
  {'id': 't_slider', 'ty': 'slider', 'lbl': 'Slider', 'min': 0, 'max': 100, 'step': 1, 'grp': 't_chg', 'dis': true},
  {'id': 't_r4', 'ty': 'row', 'grp': 't_chg'},
  {'id': 't_hold', 'ty': 'button', 'lbl': 'Hold me', 'hold': true, 'row': 't_r4', 'grp': 't_chg'},
  {'id': 't_held', 'ty': 'led', 'lbl': 'Held', 'color': _orange, 'row': 't_r4', 'grp': 't_chg'},
  {'id': 't_con', 'ty': 'group', 'lbl': 'Connection'},
  {'id': 't_drop', 'ty': 'button', 'lbl': 'Lose the connection for 10 s', 'color': _red, 'hint': 'The device refuses connections for ten seconds. The app reconnects by itself.', 'grp': 't_con'},
];

List<Json> _on(String page, List<Json> widgets) => [for (final w in widgets) {...w, 'page': page}];

const _crops = ['Tomatoes', 'Cucumbers', 'Basil', 'Lettuce'];
const _drying = [0.016, 0.02, 0.012, 0.024];
const _colors = [_green, _blue, _orange, '#e91e63'];
const _modes = ['Off', 'Auto', 'Manual'];
const _outage = Duration(seconds: 10);

/// The full tour: every widget type, a camera with pan and tilt, and a page of buttons for the rare events.
class DemoGreenhouse extends DemoDevice {
  DemoGreenhouse(super.env)
      : super(id: demoGreenhouseId, name: demoGreenhouseName, icon: demoGreenhouseIcon, widgets: [
          ..._pages,
          ..._climate,
          ..._on('beds', _beds),
          ..._on('sched', _sched),
          ..._on('try', _try),
        ], values: _initial(env.clock()));

  static Json _initial(DateTime t) => {
        'temp': 21.4, 'hum': 63, 'co2': 610, 'dew': 14.0, 'light': 40.0, 'ok': true, 'lampled': 0, 'now': t.millisecondsSinceEpoch ~/ 1000,
        'mode': 1, 'target': 22.0, 'heat': false, 'fan': false, 'vent': 0,
        'soil': [['A', 'Tomatoes', 62], ['B', 'Cucumbers', 57], ['C', 'Basil', 49], ['D', 'Lettuce', 70]],
        'valve': false, 'secs': 20, 'tank': 78, 'aim': [0, 0], 'view': 'centre',
        'site': [[52.47310, 13.40290, 'Greenhouse'], [52.47322, 13.40325, 'Rain tank'], [52.47290, 13.40330, 'Weather mast']],
        'start': 6 * 3600 + 30 * 60, 'days': 21,
        'sow': DateTime(t.year, t.month, t.day + 9).millisecondsSinceEpoch ~/ 1000,
        'service': DateTime(t.year, t.month, t.day + 23, 10).millisecondsSinceEpoch ~/ 1000,
        'lamp': false, 'lampcol': 0xd05ce3, 'gname': 'North house', 'code': '', 'notes': 'Tomatoes: side shoots out on Friday.',
        't_answer': 'none yet', 't_led': true, 't_ghost': 60, 't_enable': false, 't_slider': 30, 't_held': false,
      };

  double _temp = 21.4, _hum = 63, _co2 = 610, _tank = 78;
  final _soil = [62.0, 57.0, 49.0, 70.0];
  int _valveLeft = 0;
  int _pan = 0, _tilt = 0;
  int _color = 0;
  DemoMedia? _media;

  double get _noise => rng.nextDouble() - 0.5;
  static double _r1(double v) => (v * 10).round() / 10;

  @override
  Future<void> wake() async {
    if (!env.media) return;
    final m = DemoMedia(image: 'plan.png', frame: _frame);
    await m.start();
    _media = m;
    widget('plan')!['src'] = m.imageUrl;
    widget('cam')!['src'] = m.streamUrl;
  }

  @override
  Future<void> sleep() async {
    final m = _media;
    _media = null;
    await m?.stop();
  }

  // cam_<pan><tilt>_<phase>.jpg: pan 0 left to 2 right, tilt 0 up to 2 down, two phases one second apart.
  String _frame() {
    final (pan, tilt) = _view;
    return 'cam_${pan + 1}${tilt + 1}_${env.clock().second.isEven ? 'a' : 'b'}.jpg';
  }

  (int, int) get _view {
    final aim = values['aim'];
    int stick(int i, int sign) {
      final v = aim is List && aim.length == 2 && aim[i] is num ? aim[i] as num : 0;
      return v > 40 ? sign : (v < -40 ? -sign : 0);
    }

    return ((_pan + stick(0, 1)).clamp(-1, 1), (_tilt + stick(1, -1)).clamp(-1, 1));
  }

  void _showView() {
    final (pan, tilt) = _view;
    final parts = [if (pan != 0) pan < 0 ? 'left' : 'right', if (tilt != 0) tilt < 0 ? 'up' : 'down'];
    final text = parts.isEmpty ? 'centre' : parts.join(', ');
    if (values['view'] != text) set('view', text);
  }

  // Off: nothing runs. Auto: the device drives heater and vent. Manual: every control is the user's.
  void _applyMode() {
    final mode = values['mode'];
    void dis(String id, bool d) {
      if (widget(id)!['dis'] != d) prop(id, {'dis': d});
    }

    dis('heat', mode != 2);
    dis('vent', mode != 2);
    dis('fan', mode == 0);
  }

  void _change(String id, dynamic v) {
    if (values[id] != v) set(id, v);
  }

  @override
  void tick(DateTime t) {
    final s = t.millisecondsSinceEpoch / 1000;
    final n = unix;
    final mode = values['mode'];
    final target = (values['target'] as num).toDouble();
    var heat = values['heat'] == true, fan = values['fan'] == true, valve = values['valve'] == true;
    var vent = (values['vent'] as num).toDouble();
    if (mode == 0) {
      heat = false;
      fan = false;
      vent = 0;
    } else if (mode == 1) {
      if (_temp < target - 0.6) heat = true;
      if (_temp > target + 0.6) heat = false;
      vent = _temp > target + 1.5 ? math.min(100, ((_temp - target - 1.5) * 10).round() * 5).toDouble() : 0;
    }
    if (heat != values['heat']) logLine('log', 'heater ${heat ? 'on' : 'off'} at ${_temp.toStringAsFixed(1)} °C', heat ? _orange : null);
    _change('heat', heat);
    _change('fan', fan);
    _change('vent', vent.round());

    final ambient = 14 + 4 * math.sin(s / 150) + 1.2 * math.sin(s / 23);
    final lamp = values['lamp'] == true;
    _temp += (ambient - _temp) * (0.006 + vent / 100 * 0.02 + (fan ? 0.006 : 0)) + (heat ? 0.09 : 0) + (lamp ? 0.004 : 0) + _noise * 0.04;
    _hum += (80 - (_temp - 14) * 2 - (fan ? 9 : 0) - vent * 0.15 + (valve ? 8 : 0) - _hum) * 0.04 + _noise * 0.3;
    _hum = _hum.clamp(20, 99);
    _co2 += (640 + 60 * math.sin(s / 71) - vent * 2.5 - (fan ? 70 : 0) - _co2) * 0.03 + _noise * 4;
    final g = math.log(_hum / 100) + 17.62 * _temp / (243.12 + _temp);
    final temp = _r1(_temp);
    set('temp', temp);
    set('hum', _hum.round());
    set('co2', _co2.round());
    set('dew', _r1(243.12 * g / (17.62 - g)));
    set('light', _r1((40 + 35 * math.sin(s / 400) + 3 * math.sin(s / 17)).clamp(0, 100)));
    _change('ok', temp >= 8 && temp <= 30 && _hum < 85);
    if (n % 5 == 0) {
      pushPoint('hist', 'air', temp);
      pushPoint('hist', 'set', target);
    }
    if (n % 10 == 0) set('now', n);
    if (n % 60 == 0) logLine('log', 'air $temp °C, ${_hum.round()} %, CO₂ ${_co2.round()} ppm');

    if (valve) {
      _tank -= 0.25;
      for (var i = 0; i < _soil.length; i++) {
        _soil[i] = math.min(95, _soil[i] + 0.5);
      }
      if (_tank <= 2) {
        _closeValve('rain tank empty, valve closed', _red);
        toast('warn', 'Rain tank empty, valve closed');
      } else if (_valveLeft > 0 && --_valveLeft == 0) {
        _closeValve('watering done');
      }
    } else {
      _tank = math.min(100, _tank + 0.01);
      for (var i = 0; i < _soil.length; i++) {
        _soil[i] = math.max(20, _soil[i] - _drying[i]);
      }
    }
    _change('tank', _tank.round());
    final rows = [for (var i = 0; i < _soil.length; i++) [String.fromCharCode(65 + i), _crops[i], _soil[i].round()]];
    if ('$rows' != '${values['soil']}') set('soil', rows);
  }

  void _closeValve(String line, [String? color]) {
    _valveLeft = 0;
    set('valve', false);
    logLine('log', line, color);
  }

  @override
  void onSet(String id, dynamic v) {
    switch (id) {
      case 'mode':
        _applyMode();
        logLine('log', 'mode ${_modes[v as int]}');
      case 'target':
        pushPoint('hist', 'set', v as num);
      case 'heat' || 'fan':
        logLine('log', '${id == 'heat' ? 'heater' : 'fan'} ${v == true ? 'on' : 'off'} by hand');
      case 'valve':
        _valveLeft = 0;
        logLine('log', 'valve ${v == true ? 'opened' : 'closed'} by hand');
      case 'lamp' || 'lampcol':
        final on = values['lamp'] == true;
        set('lampled', on ? values['lampcol'] : 0);
        if (id == 'lamp') logLine('log', 'grow light ${on ? 'on' : 'off'}');
      case 'aim':
        _showView();
      case 't_enable':
        prop('t_slider', {'dis': v != true});
    }
  }

  @override
  void onEv(String id, dynamic v) {
    switch (id) {
      case 'water':
        if (values['valve'] == true) return toast('info', 'Already watering');
        if (_tank < 5) return toast('warn', 'Rain tank is empty');
        _valveLeft = (values['secs'] as num).round();
        set('valve', true);
        logLine('log', 'watering for $_valveLeft s', _blue);
        toast('info', 'Watering for $_valveLeft s');
      case 'ptz':
        switch (v) {
          case 'l':
            _pan = math.max(-1, _pan - 1);
          case 'r':
            _pan = math.min(1, _pan + 1);
          case 'u':
            _tilt = math.max(-1, _tilt - 1);
          case 'd':
            _tilt = math.min(1, _tilt + 1);
          case 'c':
            _pan = _tilt = 0;
        }
        _showView();
      case 't_confirm':
        dialog('confirm', 'Open every roof vent for ten minutes?', title: 'Airing').then((a) {
          set('t_answer', a.ok ? 'confirmed' : 'cancelled');
          toast('info', a.ok ? 'Confirmed' : 'Cancelled');
        });
      case 't_prompt':
        dialog('prompt', 'What grows in bed A?', title: 'Bed A', def: _crops[0]).then((a) {
          final text = (a.v ?? '').trim();
          set('t_answer', a.ok ? '"${text.length > 40 ? text.substring(0, 40) : text}"' : 'cancelled');
        });
      case 't_info':
        toast('info', 'This is an info message');
      case 't_warn':
        toast('warn', 'This is a warning');
      case 't_err':
        toast('err', 'This is an error message');
      case 't_recolor':
        _color = (_color + 1) % _colors.length;
        prop('t_led', {'color': _colors[_color]});
        prop('t_recolor', {'color': _colors[_color]});
      case 't_toggle':
        prop('t_ghost', {'vis': widget('t_ghost')!['vis'] == false});
      case 't_hold':
        set('t_held', v == 1);
      case 't_drop':
        toast('warn', 'The connection drops now for ${_outage.inSeconds} s');
        later(const Duration(milliseconds: 600), () => dropFor(_outage));
    }
  }
}
