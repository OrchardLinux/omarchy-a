"""Idle-power and wakeup discipline for shell status helpers and daemons."""

import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]


def load_module(name, relpath):
    loader = importlib.machinery.SourceFileLoader(name, str(PROJECT / relpath))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class BatteryStatusScriptTests(unittest.TestCase):
    SCRIPT = PROJECT / 'desktop/shell/bin/omarchy-battery-status'

    def run_script(self, supplies):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for name, files in supplies.items():
                d = base / name
                d.mkdir()
                for key, value in files.items():
                    (d / key).write_text(value)
            # Run with an empty PATH so any external fork (awk, etc.) fails.
            env = {'PATH': '', 'OMARCHY_POWER_SUPPLY_PATH': str(base)}
            res = subprocess.run(['/bin/bash', str(self.SCRIPT), '--shell'],
                                 capture_output=True, text=True, env=env, check=True)
            return dict(line.split('\t', 1) for line in res.stdout.splitlines() if '\t' in line)

    def test_pure_bash_computes_size_and_rate_from_current_and_voltage(self):
        out = self.run_script({
            'battery': {
                'type': 'Battery\n',
                'present': '1\n',
                'capacity': '36\n',
                'energy_full': '30450000\n',
                'cycle_count': '1110\n',
                'current_now': '-195000\n',
                'voltage_now': '3769000\n',
            },
            'lightning': {
                'type': 'USB\n',
                'online': '1\n',
            },
        })
        self.assertEqual(out['percentage'], '36%')
        self.assertEqual(out['external_power'], 'connected')
        self.assertEqual(out['size'], '30.5Wh')
        self.assertEqual(out['cycles'], '1110')
        # 195000 * 3769000 / 1e12 = 0.734955 -> 0.7W
        self.assertEqual(out['rate'], '0.7W')

    def test_handles_leading_zeros_empty_optional_files_and_overflow_guards(self):
        out = self.run_script({
            'BAT0': {
                'type': 'Battery\n',
                'capacity': '08\n',
                'energy_full': '99999999999999999999\n',  # out-of-range: ignored
                'power_now': '',  # empty optional file: must not abort under set -e
            },
            'AC': {
                'type': 'Mains\n',
                'online': '0\n',
            },
        })
        self.assertEqual(out['percentage'], '8%')
        self.assertEqual(out['external_power'], 'disconnected')
        self.assertNotIn('size', out)
        self.assertNotIn('rate', out)

        out2 = self.run_script({
            'BAT0': {
                'type': 'Battery\n',
                'capacity': '80\n',
                'power_now': '-00150000\n',
            },
        })
        self.assertEqual(out2['rate'], '0.2W')


class ShellSingletonTests(unittest.TestCase):
    def test_battery_and_rotation_status_are_thin_singleton_proxies(self):
        qmldir = (PROJECT / 'desktop/shell/shell/Commons/qmldir').read_text()
        self.assertIn('singleton BatteryStatus 1.0 BatteryStatus.qml', qmldir)
        self.assertIn('singleton RotationLockState 1.0 RotationLockState.qml', qmldir)

        power_status = (PROJECT / 'desktop/shell/shell/plugins/panels/power/Status.qml').read_text()
        self.assertNotIn('Timer {', power_status)
        self.assertNotIn('Process {', power_status)
        self.assertIn('BatteryStatus.batteryInfo', power_status)

        battery_singleton = (PROJECT / 'desktop/shell/shell/Commons/BatteryStatus.qml').read_text()
        self.assertIn('refreshPending', battery_singleton)

        rotation_lock = (PROJECT / 'desktop/shell/shell/plugins/status/RotationLock.qml').read_text()
        self.assertNotIn('Timer {', rotation_lock)
        self.assertNotIn('Process {', rotation_lock)
        self.assertIn('RotationLockState.locked', rotation_lock)
        self.assertIn('function setLocked(', rotation_lock)

        rotation_singleton = (PROJECT / 'desktop/shell/shell/Commons/RotationLockState.qml').read_text()
        self.assertIn('watchChanges: true', rotation_singleton)
        self.assertIn('parentDirWatcher', rotation_singleton)
        self.assertNotIn('repeat: true', rotation_singleton)

        # Both callers route through rotation.toggle() rather than writing read-only locked.
        display_page = (PROJECT / 'desktop/shell/shell/settings/DisplayPage.qml').read_text()
        self.assertIn('rotation.toggle()', display_page)
        self.assertNotIn('rotation.locked =', display_page)
        control_center = (PROJECT / 'desktop/shell/shell/controlcenter/ControlCenter.qml').read_text()
        self.assertIn('rotation.toggle()', control_center)
        self.assertNotIn('rotation.locked =', control_center)


class AutoBrightnessIdleTests(unittest.TestCase):
    def setUp(self):
        self.a = load_module('auto_brightness_idle', 'desktop/configuration/auto-brightness')
        temp = tempfile.TemporaryDirectory(dir='/tmp')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.panel = self.root / 'backlight/panel'
        self.panel.mkdir(parents=True)
        (self.panel / 'max_brightness').write_text('1000\n')
        (self.panel / 'brightness').write_text('500\n')
        self.env = patch.dict(os.environ, {
            'XDG_CONFIG_HOME': str(self.root / 'config'),
            'XDG_STATE_HOME': str(self.root / 'state'),
            'XDG_RUNTIME_DIR': str(self.root),
            'IPAD_ALS_BACKLIGHT_ROOT': str(self.root / 'backlight'),
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_off_mode_writes_once_caches_after_replace_and_probe_never_clobbers(self):
        a = self.a
        conf = a.load_conf()
        source = type('Source', (), {'kind': 'test', 'stop': lambda self: None, 'close': lambda self: None})()
        bl = a.Backlight('panel')
        daemon = a.Daemon(conf, source, bl, False, False, publish_status=True)

        # Failed replace must not poison the cache.
        with patch.object(a.os, 'replace', side_effect=OSError('disk full')):
            daemon.write_status(10.0, enabled=False)
        self.assertIsNone(daemon.last_status_payload)

        # Succeeding write publishes once and skips repeat off-state writes.
        daemon.write_status(10.0, enabled=False)
        status_file = Path(a.status_path())
        self.assertTrue(status_file.exists())
        first_mtime = status_file.stat().st_mtime_ns
        daemon.write_status(12.0, enabled=False)
        self.assertEqual(status_file.stat().st_mtime_ns, first_mtime)

        # A --probe / dry-run Daemon (publish_status=False) must neither overwrite nor unlink status.json.
        probe_daemon = a.Daemon(conf, source, bl, True, False, publish_status=False)
        probe_daemon.run(seconds=0.05)
        self.assertTrue(status_file.exists())
        self.assertEqual(status_file.stat().st_mtime_ns, first_mtime)

        # cmd_status reports live brightness even after a manual change while off.
        (self.panel / 'brightness').write_text('250\n')
        buf = io.StringIO()
        with patch('sys.stdout', buf):
            rc = a.cmd_status(conf)
        self.assertEqual(rc, 0)
        lines = [ln for ln in buf.getvalue().splitlines() if ln.startswith('{')]
        self.assertEqual(json.loads(lines[0])['brightness_pct'], 25.0)

    def test_wake_socket_interrupts_disabled_and_enabled_waits_and_resets_stale_lux(self):
        a = self.a
        conf = a.load_conf()
        conf['poll_hz'] = 0.5  # 2 s poll interval to prove wake socket interrupts enabled waits too
        a.set_state('auto_brightness', 'on')

        class SlowSource:
            kind = 'iio'
            def __init__(self):
                self.interval = 2.0
                self.stopped = 0
                self.polls = 0
            def poll(self, timeout, wake_fds=()):
                self.polls += 1
                if self.polls == 1:
                    return [1000.0]
                a.wait_interruptible(timeout, wake_fds)
                return []
            def stop(self):
                self.stopped += 1
            def close(self):
                pass

        src = SlowSource()
        bl = a.Backlight('panel')
        daemon = a.Daemon(conf, src, bl, False, False, publish_status=True)
        with patch.object(a, 'holds', return_value=[]):
            th = threading.Thread(target=daemon.run)
            th.start()
            try:
                # Wait until daemon publishes enabled status and binds wake socket.
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    if Path(a.wake_socket_path()).exists() and daemon.latest == 1000.0:
                        break
                    time.sleep(0.02)
                self.assertTrue(Path(a.wake_socket_path()).exists())
                self.assertEqual(daemon.latest, 1000.0)

                # Toggle off via CLI (uses wake socket, not SIGUSR1); must react well under the 2 s poll.
                t0 = time.monotonic()
                with patch('sys.stdout', io.StringIO()):
                    a.cmd_switch('off', conf)
                while time.monotonic() - t0 < 1.0:
                    data = json.loads(Path(a.status_path()).read_text())
                    if data['enabled'] is False:
                        break
                    time.sleep(0.02)
                self.assertLess(time.monotonic() - t0, 0.8)
                self.assertFalse(json.loads(Path(a.status_path()).read_text())['enabled'])
                self.assertGreaterEqual(src.stopped, 1)
                self.assertIsNone(daemon.latest)
                self.assertIsNone(daemon.smoother.lux)
            finally:
                daemon.stop = True
                daemon.wake()
                th.join(timeout=2)
                self.assertFalse(th.is_alive())

    def test_exiting_daemon_does_not_unlink_successors_socket_or_status(self):
        a = self.a
        conf = a.load_conf()
        src1 = type('Source', (), {'kind': 'test', 'stop': lambda self: None, 'close': lambda self: None})()
        src2 = type('Source', (), {'kind': 'test', 'stop': lambda self: None, 'close': lambda self: None})()
        bl = a.Backlight('panel')
        d1 = a.Daemon(conf, src1, bl, False, False, publish_status=True)
        d2 = a.Daemon(conf, src2, bl, False, False, publish_status=True)

        t1 = threading.Thread(target=d1.run)
        t1.start()
        try:
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and (d1.sock_ino is None or d1.status_ino is None):
                time.sleep(0.02)
            self.assertIsNotNone(d1.sock_ino)
            self.assertIsNotNone(d1.status_ino)

            # Start a successor daemon in the same runtime directory.
            t2 = threading.Thread(target=d2.run)
            t2.start()
            try:
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and (d2.sock_ino is None or d2.status_ino is None):
                    time.sleep(0.02)
                self.assertNotEqual(d1.sock_ino, d2.sock_ino)
                self.assertNotEqual(d1.status_ino, d2.status_ino)

                # Stop the first daemon; the second's socket and status must remain intact.
                d1.stop = True
                d1.wake()
                t1.join(timeout=2)
                self.assertFalse(t1.is_alive())
                self.assertTrue(Path(a.wake_socket_path()).exists())
                self.assertTrue(Path(a.status_path()).exists())
                self.assertEqual(os.stat(a.wake_socket_path()).st_ino, d2.sock_ino)
                self.assertEqual(os.stat(a.status_path()).st_ino, d2.status_ino)
            finally:
                d2.stop = True
                d2.wake()
                t2.join(timeout=2)
                self.assertFalse(t2.is_alive())
        finally:
            if t1.is_alive():
                d1.stop = True
                d1.wake()
                t1.join(timeout=2)

    def test_proxy_start_closes_pty_fds_on_popen_error(self):
        a = self.a
        closed = []
        with patch.object(a.pty, 'openpty', return_value=(101, 102)), \
             patch.object(a.subprocess, 'Popen', side_effect=OSError('missing')), \
             patch.object(a.os, 'close', side_effect=closed.append):
            with self.assertRaises(OSError):
                a.ProxySource().start()
        self.assertEqual(sorted(closed), [101, 102])


class PowerdIdleTimeoutTests(unittest.TestCase):
    def test_steady_on_timeout_and_inhibitor_deadlines(self):
        powerd = load_module('powerd_idle', 'system/overlay/usr/libexec/omarchy-powerd')
        daemon = powerd.Daemon()
        daemon.want_inhibitor = True
        daemon.inhibitor = type('Proc', (), {'poll': lambda self: None})()
        daemon.inhibitor_fd = 99
        daemon.scan_keys = lambda: None
        with patch.object(powerd.time, 'monotonic', return_value=100.0):
            daemon.next_scan = 105.0
            self.assertAlmostEqual(daemon.timeout(), 5.0)
            # Without a pidfd, falls back to 1 s polling so exit isn't missed.
            daemon.inhibitor_fd = None
            self.assertAlmostEqual(daemon.timeout(), 1.0)
            # Missing inhibitor respects next_inhibitor and logind_busy_until.
            daemon.inhibitor = None
            daemon.next_inhibitor = 100.3
            self.assertAlmostEqual(daemon.timeout(), 0.3)
            daemon.logind_asleep = True
            daemon.logind_busy_until = 101.7
            self.assertAlmostEqual(daemon.timeout(), 1.7)
            # Waiting indefinitely for logind PrepareForSleep(false) must not spin at 0.0.
            daemon.next_inhibitor = 99.0
            daemon.logind_busy_until = float('inf')
            self.assertAlmostEqual(daemon.timeout(), 5.0)
            # Deadlines and inflight still tighten the timeout.
            daemon.logind_asleep = False
            daemon.inhibitor = type('Proc', (), {'poll': lambda self: None})()
            daemon.inhibitor_fd = 99
            daemon.grace_at = 100.4
            self.assertAlmostEqual(daemon.timeout(), 0.4)
            daemon.grace_at = None
            daemon.machine.inflight = True
            self.assertAlmostEqual(daemon.timeout(), powerd.TICK_SECONDS)

        src = (PROJECT / 'system/overlay/usr/libexec/omarchy-powerd').read_text()
        self.assertIn('self.dark.wait()', src)
        self.assertNotIn('self.dark.wait(1)', src)


if __name__ == '__main__':
    unittest.main()
