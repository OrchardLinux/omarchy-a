"""Replay the ALS policy and its power-daemon exchanges without sensor hardware."""
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import json
import math
import os
from pathlib import Path
import socketserver
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from session_replay import PROJECT, binary, replay

loader = SourceFileLoader('auto_brightness', str(PROJECT/'desktop/configuration/auto-brightness'))
a = module_from_spec(spec_from_loader(loader.name, loader))
loader.exec_module(a)


class AutoBrightness(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.panel = self.root/'backlight/panel'
        self.panel.mkdir(parents=True)
        (self.panel/'max_brightness').write_text('1000\n')
        self.set_raw(500)
        self.sock = self.root/'power.sock'
        env = patch.dict(os.environ, {'XDG_CONFIG_HOME': str(self.root/'config'),
            'XDG_STATE_HOME': str(self.root/'state'), 'XDG_RUNTIME_DIR': str(self.root),
            'IPAD_ALS_BACKLIGHT_ROOT': str(self.root/'backlight'), 'IPAD_ALS_POWER_SOCKET': str(self.sock),
            'IPAD_ALS_IIO_ROOT': str(self.root/'iio')})
        env.start()
        self.addCleanup(env.stop)
        self.conf = a.load_conf()

    def set_raw(self, value):
        (self.panel/'brightness').write_text(str(value)+'\n')

    def test_default_off_and_persisted_switch(self):
        self.assertFalse(a.is_enabled(self.conf))
        a.set_state('auto_brightness', 'on')
        self.assertTrue(a.is_enabled(self.conf))
        a.set_state('auto_brightness', 'off')
        self.assertFalse(a.is_enabled(self.conf))

    def test_curve_and_median_ignore_one_spike(self):
        send = replay(self, 'light')
        self.assertEqual(float(send('curve 80')), 58)
        self.assertEqual(float(send('curve 100000')), 100)
        for t, lux in enumerate((20, 20, 20, 20000, 20)):
            smoothed = float(send(f'feed {t} {lux}'))
        self.assertAlmostEqual(smoothed, 20)

    def test_brightening_is_fast_and_darkening_slow(self):
        up, down = replay(self, 'light'), replay(self, 'light')
        for t in (0, .25, .5):
            up(f'feed {t} 20')
            down(f'feed {t} 2000')
        for t in (.75, 1, 1.25, 1.5):
            bright, dark = float(up(f'feed {t} 2000')), float(down(f'feed {t} 20'))
        self.assertGreater(bright, 800)
        self.assertGreater(dark, 300)
        up('ref 0 10')
        self.assertTrue(math.isfinite(float(up(f'decide 10.3 {math.log1p(1000)} 30'))))
        down(f'ref {math.log1p(1000)} 10')
        self.assertTrue(math.isnan(float(down(f'decide 10.3 {math.log1p(.5)} 90'))))

    def start(self):
        self.requests = []
        self.reply = 'lit'
        sensor = self.root/'iio/iio:device0'
        sensor.mkdir(parents=True)
        (sensor/'in_illuminance_input').write_text('1500')
        a.set_state('auto_brightness', 'on')
        child = subprocess.Popen([binary(), '--source', 'iio'])
        def stop():
            child.terminate()
            child.wait(timeout=3)
        self.addCleanup(stop)

    def serve(self):
        case = self
        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                request = self.rfile.readline().decode().strip()
                case.requests.append(request)
                if request == 'als-state':
                    reply = case.reply
                else:
                    _, panel, new, old = request.split()
                    current = (case.panel/'brightness').read_text().strip()
                    reply = 'held'
                    if case.reply == 'lit' and panel == 'panel' and old == current and int(old) > 0:
                        case.set_raw(new)
                        reply = 'ok'
                self.wfile.write((reply+'\n').encode())
        server = socketserver.UnixStreamServer(str(self.sock), Handler)
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .02})
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        os.utime(self.sock)

    def status(self, predicate):
        path = self.root/'omarchy-auto-brightness.json'
        end = time.monotonic() + 5
        data = {}
        while time.monotonic() < end:
            if path.exists():
                data = json.loads(path.read_text())
                if predicate(data):
                    return data
            time.sleep(.02)
        self.fail(f'status deadline: {data}')

    def test_powerd_missing_or_dark_is_a_hold(self):
        self.start()
        self.status(lambda d: d['hold'] == ['powerd'] and d['lux'] is None)
        self.reply = 'dark'
        self.serve()
        time.sleep(.1)
        self.assertFalse(any(r.startswith('brightness ') for r in self.requests))
        self.reply = 'lit'
        os.utime(self.sock)
        self.status(lambda d: not d['hold'] and d['lux'] == 1500)

    def test_automatic_write_is_compare_and_set_through_powerd(self):
        self.start()
        self.serve()
        self.status(lambda d: d['moves'] >= 1)
        writes = [r.split() for r in self.requests if r.startswith('brightness ')]
        self.assertEqual(writes[0][1::2], ['panel', '500'])
        for before, after in zip(writes, writes[1:]):
            self.assertEqual(before[2], after[3])
        self.set_raw(0)
        os.utime(self.sock)
        self.status(lambda d: d['hold'] == ['backlight'])
        self.assertEqual((self.panel/'brightness').read_text().strip(), '0')

    def test_hysteresis_and_manual_override(self):
        self.start()
        self.serve()
        self.status(lambda d: d['moves'] > 0)
        self.set_raw(300)
        os.utime(self.sock)
        self.status(lambda d: d['override_secs_left'] > 0)
        self.assertEqual((self.panel/'brightness').read_text().strip(), '300')

    def test_ramp_is_a_smooth_perceptual_fade(self):
        send = replay(self, 'light')
        seconds = float(send('ramp 1000 100 800'))
        self.assertTrue(.3 <= seconds <= 3)
        written = [int(send(f'step {i/30}')) for i in range(math.ceil(seconds*30)+1)]
        self.assertEqual(written[-1], 800)
        self.assertEqual(written, sorted(written))
        self.assertGreater(len(set(written)), 10)
        p = [(v/1000)**(1/2.2) for v in written]
        steps = [b-a for a,b in zip(p,p[1:])]
        self.assertLess(max(steps), .08)
        self.assertLess(steps[0], max(steps))

    def test_the_package_stages_the_helper_and_the_session_starts_it(self):
        install = (PROJECT/'desktop/install-tree').read_text()
        self.assertIn('$config/auto-brightness usr/libexec/arch-ipad-auto-brightness 755', install)
        self.assertIn('exec /usr/libexec/arch-ipad-auto-brightness', (PROJECT/'desktop/shell/bin/omarchy-auto-brightness').read_text())
        self.assertIn('/usr/libexec/omarchy-session-helper', (PROJECT/'desktop/shell/default/labwc/autostart').read_text())
