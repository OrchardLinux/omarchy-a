"""Ported ALS policy and power-daemon cooperation, tested against the C99 binary."""
import atexit
import functools
import json
import math
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

PROJECT = Path(__file__).resolve().parents[1]
SOURCE = PROJECT / 'desktop/configuration/auto-brightness.c'


@functools.lru_cache(maxsize=1)
def compiled_binary():
    tmp = Path(tempfile.mkdtemp(prefix='omarchy-auto-brightness-test-'))
    atexit.register(shutil.rmtree, tmp, True)
    binary = tmp / 'arch-ipad-auto-brightness'
    cc = os.environ.get('CC', 'cc')
    subprocess.run(
        [cc, '-O2', '-Wall', '-Wextra', '-Werror', '-std=c99', str(SOURCE), '-lm', '-o', str(binary)],
        check=True,
    )
    return binary


def setUpModule():
    compiled_binary()


class MockPowerd:
    """Minimal Unix-socket powerd stand-in recording requests and replying."""

    def __init__(self, path, reply='lit'):
        self.path = str(path)
        self.reply = reply
        self.requests = []
        self._stop = False
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.bind(self.path)
        self._sock.listen(5)
        self._sock.settimeout(0.05)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        while not self._stop:
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                data = conn.recv(256).decode().strip()
                self.requests.append(data)
                if self.reply:
                    conn.sendall((self.reply + '\n').encode())

    def close(self):
        self._stop = True
        self._sock.close()
        self._thread.join(timeout=2)


class AutoBrightness(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.panel = self.root / 'backlight/panel'
        self.panel.mkdir(parents=True)
        (self.panel / 'max_brightness').write_text('1000\n')
        self.set_raw(500)
        self.sock_path = self.root / 'powerd.sock'
        self.env = {
            **os.environ,
            'XDG_CONFIG_HOME': str(self.root / 'config'),
            'XDG_STATE_HOME': str(self.root / 'state'),
            'XDG_RUNTIME_DIR': str(self.root),
            'IPAD_ALS_BACKLIGHT_ROOT': str(self.root / 'backlight'),
            'IPAD_ALS_POWER_SOCKET': str(self.sock_path),
        }

    def set_raw(self, value):
        (self.panel / 'brightness').write_text(str(value) + '\n')

    def run_cli(self, *args):
        return subprocess.run(
            [str(compiled_binary()), *args],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=5,
        )

    def run_harness(self, *commands):
        res = subprocess.run(
            [str(compiled_binary()), '--test'],
            input='\n'.join(commands) + '\n',
            env=self.env,
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        return res.stdout.splitlines()

    def test_default_off_and_persisted_switch(self):
        self.assertEqual(self.run_cli('enabled').returncode, 1)
        self.assertEqual(self.run_cli('on').returncode, 0)
        self.assertEqual(self.run_cli('enabled').returncode, 0)
        self.assertEqual(self.run_cli('off').returncode, 0)
        self.assertEqual(self.run_cli('enabled').returncode, 1)

    def test_curve_and_median_ignore_one_spike(self):
        out = self.run_harness(
            'curve_pct 80',
            'curve_pct 100000',
            'smoother_init 0 0 0',
            'smoother_feed 20 0',
            'smoother_feed 20 1',
            'smoother_feed 20 2',
            'smoother_feed 20000 3',
            'smoother_feed 20 4',
        )
        self.assertAlmostEqual(float(out[0].split()[1]), 58.0)
        self.assertAlmostEqual(float(out[1].split()[1]), 100.0)
        self.assertAlmostEqual(float(out[-1].split()[1]), 20.0)

    def test_brightening_is_fast_and_darkening_slow(self):
        # Hands-on test 2026-11-08: a flashlight took seconds to register, then moved in steps.
        up_out = self.run_harness(
            'smoother_init 3.0 1 0.4',
            *[f'smoother_feed 20 {t}' for t in (0.0, 0.25, 0.5)],
            *[f'smoother_feed 2000 {t}' for t in (0.75, 1.0, 1.25, 1.5)],
        )
        down_out = self.run_harness(
            'smoother_init 3.0 1 0.4',
            *[f'smoother_feed 2000 {t}' for t in (0.0, 0.25, 0.5)],
            *[f'smoother_feed 20 {t}' for t in (0.75, 1.0, 1.25, 1.5)],
        )
        self.assertGreater(float(up_out[-1].split()[1]), 800)    # most of the way within ~1 s of a flashlight
        self.assertGreater(float(down_out[-1].split()[1]), 300)  # a shadow does not dim at once

        pol_out = self.run_harness(
            'policy_reset',
            'policy_state 0.0 10.0',
            'policy_decide 1000 10.3 30.0',
            f'policy_state {math.log1p(1000):.9f} 10.0',
            'policy_decide 0.5 10.3 90.0',
        )
        self.assertTrue(pol_out[2].startswith('VAL '))  # brighter: 0.25 s spacing
        self.assertEqual(pol_out[4], 'NONE')            # darker: keeps the 2 s spacing

    def test_powerd_missing_or_dark_is_a_hold(self):
        # Missing socket -> hold
        self.assertEqual(self.run_harness('holds'), ['VAL powerd'])
        # Dark reply -> hold
        dark = MockPowerd(self.sock_path, reply='dark')
        try:
            self.assertEqual(self.run_harness('holds'), ['VAL powerd'])
        finally:
            dark.close()
            self.sock_path.unlink(missing_ok=True)
        # Lit reply -> no hold
        lit = MockPowerd(self.sock_path, reply='lit')
        try:
            self.assertEqual(self.run_harness('holds'), ['VAL '])
        finally:
            lit.close()

    def test_automatic_write_is_compare_and_set_through_powerd(self):
        srv = MockPowerd(self.sock_path, reply='ok')
        try:
            self.assertEqual(self.run_harness('bl_write panel 600 500'), ['VAL 1'])
            self.assertEqual(srv.requests, ['brightness panel 600 500'])
            for raw in (0, 501):
                self.set_raw(raw)
                self.assertEqual(self.run_harness('bl_write panel 600 500'), ['VAL 0'])
            self.assertEqual(len(srv.requests), 1)
        finally:
            srv.close()

    def test_hysteresis_and_manual_override(self):
        self.set_raw(300)
        out = self.run_harness('override_test panel 500 1500 10.0')
        _, override_until, moves = out[0].split()
        self.assertGreater(float(override_until), 10.0)
        self.assertEqual(int(moves), 0)

    def test_ramp_is_a_smooth_perceptual_fade(self):
        self.set_raw(100)
        out = self.run_harness('ramp_test panel 100 800')
        ramp_secs = float(out[0].split()[1])
        self.assertGreaterEqual(ramp_secs, 0.3)
        self.assertLessEqual(ramp_secs, 3.0)
        written = []
        perceived = [pow(100 / 1000.0, 1.0 / 2.2)]
        for line in out[1:]:
            if line.startswith('STEP '):
                _, raw_s, p_s = line.split()
                written.append(int(raw_s))
                perceived.append(float(p_s))
        self.assertEqual(written[-1], 800)
        self.assertEqual(written, sorted(written))  # monotonic, no overshoot
        self.assertGreater(len(written), 10)  # a fade of many small steps, not a few jumps
        steps = [b - c for c, b in zip(perceived, perceived[1:])]
        self.assertLess(max(steps), 0.08)  # no single step brighter than ~8% perceived
        self.assertLess(steps[0], max(steps))  # eased in: starts gentler than the middle

    def with_board(self, *compatibles, profiles=PROJECT / 'desktop/configuration/auto-brightness'):
        compatible = self.root / 'compatible'
        compatible.write_bytes(b''.join(c.encode() + b'\0' for c in compatibles))
        self.env['IPAD_ALS_COMPATIBLE_FILE'] = str(compatible)
        self.env['IPAD_ALS_PROFILE_DIR'] = str(profiles)

    def test_the_ipad_2_takes_its_profile_and_no_other_board_does(self):
        profile = PROJECT / 'desktop/configuration/auto-brightness/ipad-2.conf'
        self.with_board('apple,k93ap', 'apple,s5l8940x', 'apple,arm-platform')
        self.assertEqual(self.run_harness('profile')[0], f'VAL {profile}')
        # No per-board curve: the generic curve applies (15% at 0 lux, 58% at 80 lux).
        goals = [float(v.split()[1]) for v in self.run_harness('goal 0', 'goal 80', 'goal 100000')]
        for got, want in zip(goals, (15.0, 58.0, 100.0)):
            self.assertAlmostEqual(got, want, delta=0.01)
        # The Apple DT 3.0% floor (12/400 nits) clamps a dimmer user curve when user sets no min_pct.
        config = self.root / 'config/omarchy'
        config.mkdir(parents=True)
        (config / 'als-brightness.conf').write_text('curve = 0:1.0, 100:50.0\n')
        self.assertAlmostEqual(float(self.run_harness('goal 0')[0].split()[1]), 3.0, delta=0.01)
        self.with_board('apple,n41ap', 'apple,s5l8950x', 'apple,arm-platform')
        self.assertNotEqual(self.run_harness('profile')[0], f'VAL {profile}')

    def test_the_iphone_5_takes_its_profile_on_both_models(self):
        profile = PROJECT / 'desktop/configuration/auto-brightness/iphone-5.conf'
        for board in ('apple,n41ap', 'apple,n42ap'):
            self.with_board(board, 'apple,s5l8950x', 'apple,arm-platform')
            self.assertEqual(self.run_harness('profile')[0], f'VAL {profile}')
        # iOS's curve, as a share of the 465-nit product maximum: 5.81 nits
        # dark, 100 at 30 lux, 287.6 at 2000 lux, the maximum at 3234 lux.
        lux = (0, 30, 2000, 100000)
        goals = [float(v.split()[1]) for v in self.run_harness(*(f'goal {x}' for x in lux))]
        for got, nits in zip(goals, (5.81, 100.0, 287.62, 465.0)):
            self.assertAlmostEqual(got, nits / 465 * 100, delta=0.1)
        # Between the points the helper interpolates in log lux; the iOS
        # pieces are straight in lux. They stay within a point of each other.
        for x, nits in ((12, 5.81 + (100 - 5.81) * 12 / 30), (1200, 100 + 1170 * 40 / 420),
                        (2700, 287.62 / 2000 * 2700)):
            got = float(self.run_harness(f'goal {x}')[0].split()[1])
            self.assertAlmostEqual(got, nits / 465 * 100, delta=1.0)

    def test_the_iphone_8_plus_takes_its_profile_on_both_models(self):
        profile = PROJECT / 'desktop/configuration/auto-brightness/iphone-8-plus.conf'
        for board in ('apple,d21', 'apple,d211'):
            self.with_board(board, 'apple,t8015', 'apple,arm-platform')
            self.assertEqual(self.run_harness('profile')[0], f'VAL {profile}')
        # iOS's curve as levels of the logarithmic backlight: 2.8 nits dark,
        # 41.7 at 12 lux, 100 at 30, 155 at 450, 253 at 1200, 358 at 2000 and
        # the 650-nit maximum from 5000 lux.
        lux = (0, 12, 30, 450, 1200, 2000, 100000)
        goals = [float(v.split()[1]) for v in self.run_harness(*(f'goal {x}' for x in lux))]
        for got, level in zip(goals, (229, 1067, 1352, 1498, 1670, 1790, 1991)):
            self.assertAlmostEqual(got, level / 2047 * 100, delta=0.5)

    def test_the_iphone_xr_takes_its_profile(self):
        profile = PROJECT / 'desktop/configuration/auto-brightness/iphone-xr.conf'
        self.with_board('apple,n841', 'apple,t8020', 'apple,arm-platform')
        self.assertEqual(self.run_harness('profile')[0], f'VAL {profile}')
        # iOS's curve on N841: 2.8 nits (6.5 %) dark, ending at 91.9 %.
        goals = [float(v.split()[1]) for v in self.run_harness('goal 0', 'goal 30', 'goal 100000')]
        for got, want in zip(goals, (6.5, 62.5, 91.9)):
            self.assertAlmostEqual(got, want, delta=0.01)

    def test_a_dark_room_reaches_the_floor_through_wide_hysteresis(self):
        # Hands-on test 2026-12-31, iPhone XR: covering the notch dimmed to
        # 15.2 % and stopped. The last move came at 0.6 lux; dark is 0.47
        # from it in log lux, inside hysteresis = 0.80 (0.59).
        self.with_board('apple,n841', 'apple,t8020', 'apple,arm-platform')
        out = self.run_harness(
            'policy_reset',
            f'policy_state {math.log1p(0.6):.9f} 0.0',
            'policy_decide 0.05 100.0 15.2',
            f'policy_state {math.log1p(11.0):.9f} 0.0',
            'policy_decide 31 100.0 57.2',
        )
        self.assertTrue(out[2].startswith('VAL '))
        self.assertAlmostEqual(float(out[2].split()[1]), 7.1, delta=0.3)
        self.assertEqual(out[4], 'NONE')  # mid-curve tilts still held by the gates

    def test_other_boards_keep_the_generic_curve(self):
        self.with_board('apple,j71bap', 'apple,t8010', 'apple,arm-platform')
        self.assertEqual(self.run_harness('profile', 'curve_pct 80'), ['VAL ', 'VAL 58.000000000'])
        self.env['IPAD_ALS_COMPATIBLE_FILE'] = str(self.root / 'missing')
        self.assertEqual(self.run_harness('profile', 'curve_pct 80'), ['VAL ', 'VAL 58.000000000'])

    def test_the_users_settings_override_the_board_profile(self):
        self.with_board('apple,n42ap')
        config = self.root / 'config/omarchy'
        config.mkdir(parents=True)
        (config / 'als-brightness.conf').write_text('curve = 0:40, 100:60\nmin_pct = 30\n')
        self.assertEqual(self.run_harness('goal 0', 'goal 100'), ['VAL 40.000000000', 'VAL 60.000000000'])
        # An unreadable curve of the user's falls back to the board's, not the generic one.
        (config / 'als-brightness.conf').write_text('curve = nonsense\n')
        self.assertAlmostEqual(float(self.run_harness('goal 30')[0].split()[1]), 21.5, delta=0.1)

    def test_the_most_specific_compatible_picks_the_profile(self):
        profiles = self.root / 'profiles'
        profiles.mkdir()
        (profiles / 'a-chip.conf').write_text('compatible = apple,s5l8950x\ncurve = 0:10, 100:20\n')
        (profiles / 'b-board.conf').write_text('compatible = apple,n42ap\ncurve = 0:30, 100:40\n')
        self.with_board('apple,n42ap', 'apple,s5l8950x', profiles=profiles)
        self.assertEqual(self.run_harness('profile', 'curve_pct 0'),
                         [f'VAL {profiles / "b-board.conf"}', 'VAL 30.000000000'])

    def test_the_package_ships_the_board_profiles(self):
        install = (PROJECT / 'desktop/install-tree').read_text()
        for profile in (PROJECT / 'desktop/configuration/auto-brightness').glob('*.conf'):
            self.assertIn(f'$config/auto-brightness/{profile.name} usr/share/omarchy/auto-brightness/{profile.name} 644',
                          install)

    def test_the_package_stages_the_helper_and_the_session_starts_it(self):
        install = (PROJECT / 'desktop/install-tree').read_text()
        self.assertIn('put "$build/arch-ipad-auto-brightness" "$root/usr/libexec/arch-ipad-auto-brightness" 755', install)
        self.assertIn('exec /usr/libexec/arch-ipad-auto-brightness', (PROJECT / 'desktop/shell/bin/omarchy-auto-brightness').read_text())
        self.assertIn('/usr/libexec/arch-ipad-auto-brightness', (PROJECT / 'desktop/shell/default/labwc/autostart').read_text())

    def make_fake_monitor(self, pidfile, startsfile):
        script = self.root / 'fake-monitor-sensor'
        script.write_text(
            '#!/bin/sh\n'
            f'echo $$ > "{pidfile}"\n'
            f'echo start >> "{startsfile}"\n'
            'echo "    Light changed: 100 (lux)"\n'
            'trap "exit 0" TERM INT\n'
            'while :; do sleep 10 & wait $!; done\n'
        )
        script.chmod(0o755)
        return script

    def wait_for(self, predicate, timeout=3.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            val = predicate()
            if val:
                return val
            time.sleep(0.02)
        return predicate()

    @unittest.skipUnless(sys.platform == 'linux', 'inotify and pidfd are Linux-only')
    def test_disabled_daemon_sleeps_without_rewriting_status_or_starting_proxy(self):
        pidfile = self.root / 'monitor.pid'
        startsfile = self.root / 'monitor.starts'
        script = self.make_fake_monitor(pidfile, startsfile)
        status_file = self.root / 'omarchy-auto-brightness.json'
        env = {**self.env, 'IPAD_ALS_MONITOR_CMD': str(script)}
        proc = subprocess.Popen(
            [str(compiled_binary()), '--source', 'proxy'],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            self.assertTrue(self.wait_for(lambda: status_file.exists()))
            first_mtime = status_file.stat().st_mtime_ns
            first_data = json.loads(status_file.read_text())
            self.assertFalse(first_data['enabled'])
            time.sleep(1.3)
            self.assertEqual(status_file.stat().st_mtime_ns, first_mtime)
            self.assertFalse(startsfile.exists())
        finally:
            proc.terminate()
            proc.communicate(timeout=5)

    @unittest.skipUnless(sys.platform == 'linux', 'inotify and pidfd are Linux-only')
    def test_toggle_off_and_powerd_hold_stop_monitor_sensor_and_inotify_wakes(self):
        pidfile = self.root / 'monitor.pid'
        startsfile = self.root / 'monitor.starts'
        script = self.make_fake_monitor(pidfile, startsfile)
        status_file = self.root / 'omarchy-auto-brightness.json'
        srv = MockPowerd(self.sock_path, reply='lit')
        env = {**self.env, 'IPAD_ALS_MONITOR_CMD': str(script)}
        proc = subprocess.Popen(
            [str(compiled_binary()), '--source', 'proxy'],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            self.assertTrue(self.wait_for(lambda: status_file.exists()))
            # Turn on directly via state file (no SIGHUP) to verify inotify wakeup.
            state_dir = self.root / 'state/omarchy'
            state_dir.mkdir(parents=True)
            (state_dir / 'display').write_text('auto_brightness=on\n')
            self.assertTrue(self.wait_for(lambda: pidfile.exists()))
            mon_pid = int(pidfile.read_text().strip())

            # Switch to dark hold: monitor-sensor must be stopped.
            srv.reply = 'dark'
            def pid_dead(p):
                try:
                    os.kill(p, 0)
                    return False
                except ProcessLookupError:
                    return True
            self.assertTrue(self.wait_for(lambda: pid_dead(mon_pid), timeout=3.0))

            # Back to lit + settle, then CLI off: monitor-sensor restarts and stops on off.
            pidfile.unlink()
            srv.reply = 'lit'
            self.assertTrue(self.wait_for(lambda: pidfile.exists(), timeout=4.0))
            mon_pid2 = int(pidfile.read_text().strip())
            self.assertEqual(self.run_cli('off').returncode, 0)
            self.assertTrue(self.wait_for(lambda: pid_dead(mon_pid2), timeout=3.0))
            self.assertTrue(self.wait_for(
                lambda: not json.loads(status_file.read_text())['enabled'],
                timeout=3.0,
            ))
        finally:
            srv.close()
            proc.terminate()
            proc.communicate(timeout=5)

    @unittest.skipUnless(sys.platform == 'linux', 'inotify and pidfd are Linux-only')
    def test_disabled_daemon_exits_promptly_when_compositor_exits(self):
        status_file = self.root / 'omarchy-auto-brightness.json'
        comp = subprocess.Popen(['sleep', '30'])
        try:
            env = {**self.env, 'LABWC_PID': str(comp.pid)}
            proc = subprocess.Popen(
                [str(compiled_binary()), '--source', 'proxy'],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                self.assertTrue(self.wait_for(lambda: status_file.exists()))
                t0 = time.monotonic()
                comp.terminate()
                comp.wait(timeout=5)
                rc = proc.wait(timeout=2.0)
                self.assertEqual(rc, 0)
                self.assertLess(time.monotonic() - t0, 1.5)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                proc.communicate(timeout=5)
        finally:
            if comp.poll() is None:
                comp.terminate()
                comp.wait(timeout=5)

    @unittest.skipUnless(sys.platform == 'linux', 'inotify and pidfd are Linux-only')
    def test_probe_does_not_overwrite_or_unlink_running_daemon_status(self):
        status_file = self.root / 'omarchy-auto-brightness.json'
        mock_file = self.root / 'lux.txt'
        mock_file.write_text('50\n')
        proc = subprocess.Popen(
            [str(compiled_binary()), '--source', 'proxy'],
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            self.assertTrue(self.wait_for(lambda: status_file.exists()))
            before = json.loads(status_file.read_text())
            probe = self.run_cli('--mock', str(mock_file), '--probe', '0.2')
            self.assertEqual(probe.returncode, 0)
            self.assertTrue(status_file.exists())
            after = json.loads(status_file.read_text())
            self.assertEqual(after['pid'], before['pid'])
            self.assertFalse(after['enabled'])
        finally:
            proc.terminate()
            proc.communicate(timeout=5)


if __name__ == '__main__':
    unittest.main()
