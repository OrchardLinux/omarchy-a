"""desktop/configuration/rotate-output.c: iio-sensor-proxy orientations to output transforms."""
import atexit
import contextlib
import functools
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

SOURCE = Path(__file__).resolve().parents[1] / 'desktop/configuration/rotate-output.c'


@functools.lru_cache(maxsize=1)
def compiled_binary():
    tmp = Path(tempfile.mkdtemp(prefix='omarchy-rotate-output-test-'))
    atexit.register(shutil.rmtree, tmp, True)
    binary = tmp / 'arch-ipad-rotate-output'
    cc = os.environ.get('CC', 'cc')
    subprocess.run(
        [cc, '-O2', '-Wall', '-Wextra', '-Werror', '-std=c99', str(SOURCE), '-lm', '-o', str(binary)],
        check=True,
    )
    return binary


def setUpModule():
    compiled_binary()

RANDR = '''#!/bin/sh
if [ "$#" -eq 0 ]; then
  printf 'Unknown-1 "Apple panel"\\n  Enabled: yes\\n'
else
  echo "$*" >> "$RANDR_LOG"
fi
'''


def monitor(events, hold=False):
    """A monitor-sensor stand-in: (delay before the line in seconds, line).
    With hold it stays open afterwards, as the real one does."""
    lines = ['#!/bin/sh', 'echo $$ >> "$RANDR_LOG.monitor"',
             "echo '    Waiting for iio-sensor-proxy to appear'"]
    for delay, line in events:
        lines += [f'sleep {delay}', f'echo "{line}"']
    if hold:
        lines.append('exec sleep 60')
    return '\n'.join(lines) + '\n'


@contextlib.contextmanager
def fake_session(events, locked=False, extra_env=None, randr=RANDR):
    """monitor-sensor and wlr-randr stand-ins on PATH: yields the helper's
    environment, the wlr-randr log and the lock file."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        bin_dir = root / 'bin'
        bin_dir.mkdir()
        body = events if isinstance(events, str) else monitor(events)
        for name, body in (('monitor-sensor', body), ('wlr-randr', randr)):
            (bin_dir / name).write_text(body)
            (bin_dir / name).chmod(0o755)
        lock = root / 'config/omarchy/rotation-lock'
        if locked:
            lock.parent.mkdir(parents=True)
            lock.touch()
        log = root / 'randr.log'
        yield ({**os.environ, 'PATH': f'{bin_dir}:{os.environ["PATH"]}',
                'XDG_CONFIG_HOME': str(root / 'config'), 'RANDR_LOG': str(log),
                'ROTATE_SETTLE': '0.1', 'ROTATE_COOLDOWN': '0', **(extra_env or {})},
               log, lock)


@contextlib.contextmanager
def compositor(seconds):
    """A labwc stand-in living `seconds`, reaped the moment it ends as the
    session manager reaps labwc, and ended with the test if still there."""
    proc = subprocess.Popen(['sleep', str(seconds)])
    reaper = threading.Thread(target=proc.wait)
    reaper.start()
    try:
        yield proc.pid
    finally:
        proc.terminate()
        reaper.join()


BASH = shutil.which('bash')


def bash_major():
    out = subprocess.run([BASH, '-c', 'echo ${BASH_VERSINFO[0]}'], capture_output=True, text=True)
    return int(out.stdout.strip() or 0)


def claims(log):
    """monitor-sensor stand-ins started so far, and how many still run."""
    path = Path(f'{log}.monitor')
    pids = [int(p) for p in path.read_text().split()] if path.exists() else []
    running = 0
    for pid in pids:
        try:
            os.kill(pid, 0)
            running += 1
        except ProcessLookupError:
            pass
    return len(pids), running


def wakeups(pid):
    """Times the process went to sleep and woke again, so far."""
    status = Path(f'/proc/{pid}/status').read_text()
    return int(status.split('voluntary_ctxt_switches:')[1].split()[0])


class RotateOutput(unittest.TestCase):
    def run_script(self, events, locked=False, extra_env=None, timeout=20, randr=RANDR):
        with fake_session(events, locked, extra_env, randr) as (env, log, _):
            subprocess.run([str(compiled_binary())], env=env, check=True, timeout=timeout)
            return log.read_text().splitlines() if log.exists() else []

    def test_held_orientations_become_transforms_of_the_panel(self):
        events = [(0, '=== Has accelerometer (orientation: normal)'),
                  (0.3, '    Accelerometer orientation changed: left-up'),
                  (0.3, '    Accelerometer orientation changed: bottom-up'),
                  (0.3, '    Accelerometer orientation changed: undefined'),
                  (0.3, '    Accelerometer orientation changed: right-up'),
                  (0.3, '    Accelerometer orientation changed: normal')]
        self.assertEqual(self.run_script(events), [
            '--output Unknown-1 --transform normal',
            '--output Unknown-1 --transform 90',
            '--output Unknown-1 --transform 180',
            '--output Unknown-1 --transform 270',
            '--output Unknown-1 --transform normal',
        ])

    def test_passing_through_an_orientation_rotates_once(self):
        events = [(0, '=== Has accelerometer (orientation: normal)'),
                  (0.3, '    Accelerometer orientation changed: left-up'),
                  (0.02, '    Accelerometer orientation changed: bottom-up'),
                  (0.3, '    Accelerometer orientation changed: bottom-up')]
        self.assertEqual(self.run_script(events), [
            '--output Unknown-1 --transform normal',
            '--output Unknown-1 --transform 180',
        ])

    def test_the_panel_is_looked_up_once_and_again_after_a_failed_turn(self):
        # The first request fails: the name is forgotten and found anew.
        randr = ('#!/bin/sh\nif [ "$#" -eq 0 ]; then echo query >> "$RANDR_LOG"; '
                 'echo \'Unknown-1 "Apple panel"\'; exit 0; fi\necho "$*" >> "$RANDR_LOG"\n'
                 '[ -e "$RANDR_LOG.failed" ] || { : > "$RANDR_LOG.failed"; exit 1; }\n')
        events = [(0, '=== Has accelerometer (orientation: normal)'),
                  (1.5, '    Accelerometer orientation changed: left-up'),
                  (0.6, '    Accelerometer orientation changed: bottom-up')]
        self.assertEqual(self.run_script(events, randr=randr), [
            'query', '--output Unknown-1 --transform normal',
            'query', '--output Unknown-1 --transform normal',
            '--output Unknown-1 --transform 90',
            '--output Unknown-1 --transform 180',
        ])

    def test_lock_holds_the_orientation(self):
        events = [(0, '=== Has accelerometer (orientation: normal)'),
                  (0.3, '    Accelerometer orientation changed: left-up')]
        # Locked, it lets go of the sensor and waits: the compositor's end ends it.
        with compositor(1) as labwc:
            self.assertEqual(self.run_script(events, locked=True,
                                             extra_env={'LABWC_PID': str(labwc)}), [])

    @unittest.skipUnless(Path('/proc/self/status').exists(), 'counts wakeups in /proc (Linux)')
    def test_locked_it_lets_go_of_the_sensor_and_unlocking_claims_it_again(self):
        # Locked, the sensor streamed for nothing; a pending turn woke the helper ten times a second.
        sensor = monitor([(0, '=== Has accelerometer (orientation: normal)'),
                          (0, '    Accelerometer orientation changed: left-up')], hold=True)
        with compositor(30) as labwc, \
                fake_session(sensor, locked=True,
                             extra_env={'LABWC_PID': str(labwc)}) as (env, log, lock):
            helper = subprocess.Popen([str(compiled_binary())], env=env)
            try:
                time.sleep(0.5)
                self.assertEqual(claims(log), (1, 0), 'holds the sensor while locked')
                before = wakeups(helper.pid)
                time.sleep(1)
                self.assertLessEqual(wakeups(helper.pid) - before, 1, 'awake while locked')

                lock.unlink()
                unlocked = time.monotonic()
                while not log.exists() and time.monotonic() - unlocked < 2:
                    time.sleep(0.01)
                self.assertLess(time.monotonic() - unlocked, 0.3, 'slow to follow the unlock')
                self.assertEqual(log.read_text().splitlines(), ['--output Unknown-1 --transform 90'])
                self.assertEqual(claims(log), (2, 1))

                time.sleep(0.3)
                before = wakeups(helper.pid)
                time.sleep(2)
                self.assertLessEqual(wakeups(helper.pid) - before, 1, 'awake while idle')
            finally:
                helper.terminate()  # an untimed wait still ends on SIGTERM
                self.assertEqual(helper.wait(timeout=5), 0)

    @unittest.skipUnless(Path('/proc/self/status').exists(), 'inotify (Linux)')
    def test_a_moved_config_directory_still_follows_the_lock(self):
        # A watch follows a renamed directory, so the lock's path must be rechecked.
        with tempfile.TemporaryDirectory() as tmp, compositor(30) as labwc:
            facing = Path(tmp) / 'facing'
            facing.write_text('left-up')
            # Each claim reports the orientation the tablet has then, as the real one does.
            sensor = monitor([(0, f"=== Has accelerometer (orientation: $(cat '{facing}'))")], hold=True)
            with fake_session(sensor, locked=True,
                              extra_env={'LABWC_PID': str(labwc)}) as (env, log, lock):
                helper = subprocess.Popen([str(compiled_binary())], env=env)
                try:
                    time.sleep(0.4)
                    lock.parent.rename(lock.parent.with_name('omarchy.bak'))  # no lock: left-up
                    time.sleep(0.6)
                    lock.parent.mkdir()
                    lock.touch()  # locked again, in a directory nothing watches
                    facing.write_text('bottom-up')
                    time.sleep(1.5)  # checked once a second
                    self.assertEqual(claims(log), (2, 0), 'holds the sensor while locked')
                    lock.unlink()
                    time.sleep(1.5)
                    self.assertEqual(log.read_text().splitlines() if log.exists() else [],
                                     ['--output Unknown-1 --transform 90',
                                      '--output Unknown-1 --transform 180'])
                    self.assertEqual(claims(log), (3, 1))
                finally:
                    helper.terminate()
                    self.assertEqual(helper.wait(timeout=5), 0)

    def test_no_fitting_output_is_retried_at_the_cooldown_pace(self):
        # Two outputs, neither the panel: every try finds nothing to turn.
        randr = ('#!/bin/sh\necho query >> "$RANDR_LOG"\n'
                 'printf \'DP-1 "Monitor"\\nHDMI-A-1 "TV"\\n\'\n')
        sensor = monitor([(0, '=== Has accelerometer (orientation: left-up)')], hold=True)
        with compositor(1.5) as labwc:
            lines = self.run_script(sensor, randr=randr, timeout=10,
                                    extra_env={'LABWC_PID': str(labwc), 'ROTATE_COOLDOWN': '0.5'})
        # one try per cooldown in the compositor's 1.5 s, not one per 100 ms
        self.assertLessEqual(len(lines), 5)

    def test_ends_with_the_compositor(self):
        # monitor-sensor never ends by itself; the helper must stop it once
        # the compositor is gone instead of outliving the session
        sensor = monitor([(0, '=== Has accelerometer (orientation: normal)')], hold=True)
        # The compositor outlives the helper's start and first rotation,
        # also on a loaded test machine (1 s was too short there).
        with compositor(2) as labwc:
            lines = self.run_script(sensor, extra_env={'LABWC_PID': str(labwc)}, timeout=10)
        self.assertEqual(lines, ['--output Unknown-1 --transform normal'])

    def test_exits_cleanly_when_board_has_no_accelerometer(self):
        # On boards without an accelerometer (e.g. J96), exit instead of sitting
        # in memory polling forever.
        sensor = monitor([(0, '=== No accelerometer')], hold=True)
        with compositor(15) as labwc:
            lines = self.run_script(sensor, extra_env={'LABWC_PID': str(labwc),
                                                       'ROTATE_ACCEL': '/nonexistent'},
                                    timeout=5)
        self.assertEqual(lines, [])

    def test_exits_cleanly_when_proxy_never_appears(self):
        # When iio-sensor-proxy is not running on a board with no IIO accel,
        # monitor-sensor only prints 'Waiting for iio-sensor-proxy to appear'.
        with compositor(15) as labwc:
            lines = self.run_script(monitor([], hold=True),
                                    extra_env={'LABWC_PID': str(labwc),
                                               'ROTATE_ACCEL': '/nonexistent',
                                               'ROTATE_DISCOVERY_TIMEOUT': '0.3'},
                                    timeout=5)
        self.assertEqual(lines, [])

    def test_sensor_reader_ending_inside_a_session_is_restarted(self):
        # At login iio-sensor-proxy may not answer yet: the first reader ends
        # at once. Rotation must come back without a new login.
        sensor = ('#!/bin/sh\nif [ ! -e "$RANDR_LOG.started" ]; then : > "$RANDR_LOG.started"; exit 1; fi\n'
                  "echo '=== Has accelerometer (orientation: left-up)'\nexec sleep 60\n")
        with compositor(4) as labwc:
            lines = self.run_script(sensor, extra_env={'LABWC_PID': str(labwc)}, timeout=15)
        self.assertEqual(lines, ['--output Unknown-1 --transform 90'])


class TestHarness:
    def __init__(self):
        self._proc = subprocess.Popen(
            [str(compiled_binary()), '--test'],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )

    def ask(self, cmd):
        self._proc.stdin.write(cmd + '\n')
        self._proc.stdin.flush()
        reply = self._proc.stdout.readline()
        if not reply:
            raise AssertionError('rotate-output --test exited unexpectedly')
        reply = reply.rstrip('\n')
        if reply == 'NONE':
            return None
        if reply.startswith('VAL '):
            return reply[4:]
        if reply == 'OK':
            return True
        raise AssertionError(f'Unexpected reply: {reply!r}')

    def close(self):
        if self._proc.stdin and not self._proc.stdin.closed:
            self._proc.stdin.close()
        if self._proc.stdout and not self._proc.stdout.closed:
            self._proc.stdout.close()
        self._proc.wait(timeout=5)


class COrientation:
    def __init__(self, harness, settle=0.4, cooldown=0.75, hold=0.6, lag=1.2):
        self._h = harness
        self._h.ask(f'orient_init {settle} {cooldown} {hold} {lag}')

    def observe(self, value, now):
        self._h.ask(f'observe {value} {now}')

    def committed(self, value, now):
        self._h.ask(f'committed {value} {now}')

    def ready(self, now, locked=False, turning=False, facing=None):
        return self._h.ask(
            f'ready {now} {1 if locked else 0} {1 if turning else 0} {facing or "none"}'
        )


class CTurning:
    def __init__(self, harness):
        self._h = harness
        self._h.ask('turning_reset')
        self.read = None

    @property
    def matrix(self):
        raise NotImplementedError

    @matrix.setter
    def matrix(self, rows):
        flat = [v for row in rows for v in row]
        self._h.ask('turning_matrix ' + ' '.join(str(v) for v in flat))

    def sample(self, now):
        x, y, z = self.read()
        self._h.ask(f'turning_sample {now} {x} {y} {z}')

    def judged(self, applied):
        self._h.ask(f'turning_judged {applied}')

    def trusted_facing(self):
        return self._h.ask('turning_facing')

    def turning(self):
        return self._h.ask('turning_is') == '1'


class RotationPolicy(unittest.TestCase):
    def setUp(self):
        self.harness = TestHarness()

    def tearDown(self):
        self.harness.close()

    def test_monitor_sensor_tilt_suffix_is_not_part_of_orientation(self):
        parse = lambda line: self.harness.ask('parse ' + line)
        self.assertEqual(parse('=== Has accelerometer (orientation: normal, tilt: face-up)'), 'normal')
        self.assertEqual(parse('Accelerometer orientation changed: left-up, tilt: upright'), 'left-up')
        self.assertEqual(parse('Accelerometer orientation changed: undefined'), 'undefined')
        self.assertIsNone(parse('Accelerometer tilt changed: face-up'))

    def policy(self, **kwargs):
        return COrientation(self.harness, **kwargs)

    def test_repeated_messages_do_not_restart_stability_window(self):
        p = self.policy()
        p.observe('left-up', 0)
        p.observe('left-up', .3)
        self.assertEqual(p.ready(.41), 'left-up')

    def test_cooldown_stops_flip_flopping(self):
        p = self.policy()
        p.observe('normal', 0)
        p.committed('normal', 1)
        p.observe('left-up', 1.1)
        self.assertIsNone(p.ready(1.6))
        self.assertEqual(p.ready(1.8), 'left-up')

    def test_undefined_cancels_and_unlock_uses_current_reading(self):
        p = self.policy()
        p.observe('left-up', 0)
        p.observe('undefined', .5)
        self.assertIsNone(p.ready(3))
        p.observe('right-up', 4)
        self.assertIsNone(p.ready(5, locked=True))
        self.assertEqual(p.ready(6, locked=False), 'right-up')

    def test_still_turning_holds_a_settled_reading_for_a_bounded_time(self):
        state = self.policy(settle=0.4, cooldown=0, hold=0.6)
        state.observe('left-up', 0.0)
        self.assertEqual(state.ready(0.45, turning=False), 'left-up')
        self.assertIsNone(state.ready(0.45, turning=True))
        state.observe('bottom-up', 0.5)
        self.assertIsNone(state.ready(0.6, turning=True))
        self.assertEqual(state.ready(0.95, turning=False), 'bottom-up')
        # a tablet that never stops moving still rotates
        self.assertEqual(state.ready(1.6, turning=True), 'bottom-up')

    def test_report_lagging_behind_gravity_is_waited_for(self):
        # J71b, 2026-11-10: half turn over the side, gravity at the final
        # orientation at 0.3 s, the proxy still said right-up until 0.9 s later.
        state = self.policy(settle=0.4, cooldown=0, hold=0.6, lag=1.2)
        state.observe('right-up', 0.0)
        self.assertIsNone(state.ready(0.5, facing='normal'))
        self.assertEqual(state.ready(0.5, facing='right-up'), 'right-up')
        self.assertEqual(state.ready(0.5, facing=None), 'right-up')
        self.assertEqual(state.ready(1.7, facing='normal'), 'right-up')
        state.observe('normal', 1.2)
        self.assertEqual(state.ready(1.65, facing='normal'), 'normal')

    def test_facing_follows_the_mount_matrix_and_gives_up_when_never_agreeing(self):
        motion = CTurning(self.harness)
        motion.matrix = [[-1.0, 0.0, 0.0], [0.0, -1.0, 0.0]]  # J71b
        for raw, name in (((2000, 65000, 3000), 'normal'), ((1000, -66000, 600), 'bottom-up'),
                          ((57000, -2000, 9000), 'right-up'), ((-60000, 900, 9000), 'left-up')):
            motion.read = lambda raw=raw: raw
            motion.sample(0.0)
            self.assertEqual(motion.trusted_facing(), name)
        for _ in range(3):
            motion.judged('normal')
        self.assertIsNone(motion.trusted_facing())

    def test_turning_is_read_from_the_gravity_angle(self):
        motion = CTurning(self.harness)
        readings = iter([(65000, 0, 3000), (60000, 25000, 3000), (46000, 46000, 3000)])
        motion.read = lambda: next(readings)
        for now in (0.0, 0.1, 0.2):
            motion.sample(now)
        self.assertTrue(motion.turning())
        still = CTurning(self.harness)
        still.read = lambda: (65000, 200, 3000)
        for now in (0.0, 0.1, 0.2):
            still.sample(now)
        self.assertFalse(still.turning())
        flat = CTurning(self.harness)
        flat.read = lambda: (5000, 1300, 65900)
        for now in (0.0, 0.1, 0.2):
            flat.sample(now)
        self.assertFalse(flat.turning())


if __name__ == '__main__':
    unittest.main()
