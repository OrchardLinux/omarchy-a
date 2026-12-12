"""omarchy-powerprofilesd and powerprofilesctl: D-Bus API, sysfs tuning, holds, and CLI integration."""
import atexit
import functools
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from package_tree import system_files

PROJECT = Path(__file__).resolve().parents[1]
DAEMON_SRC = PROJECT / 'desktop/configuration/powerprofilesd.c'
CTL_SRC = PROJECT / 'desktop/configuration/powerprofilesctl.c'
LIST_SCRIPT = PROJECT / 'desktop/shell/bin/omarchy-powerprofiles-list'
SET_SCRIPT = PROJECT / 'desktop/shell/bin/omarchy-powerprofiles-set'


@functools.lru_cache(maxsize=1)
def compiled_binaries():
    pkg = subprocess.run(['pkg-config', '--cflags', '--libs', 'libsystemd'],
                         capture_output=True, text=True)
    if pkg.returncode != 0:
        return None
    flags = shlex.split(pkg.stdout)
    tmp = Path(tempfile.mkdtemp(prefix='omarchy-powerprofiles-test-'))
    atexit.register(shutil.rmtree, tmp, True)
    cc = os.environ.get('CC', 'cc')
    daemon = tmp / 'omarchy-powerprofilesd'
    ctl = tmp / 'powerprofilesctl'
    subprocess.run(
        [cc, '-O2', '-Wall', '-Wextra', '-Werror', '-std=c99', str(DAEMON_SRC), *flags, '-o', str(daemon)],
        check=True,
    )
    subprocess.run(
        [cc, '-O2', '-Wall', '-Wextra', '-Werror', '-std=c99', str(CTL_SRC), *flags, '-o', str(ctl)],
        check=True,
    )
    return daemon, ctl


def make_sysroot(root, *, include_aspm=True, include_thresholds=True, include_iio=True,
                 gpu_autosuspend_ms=1000):
    files = {}
    if include_aspm:
        p = root / 'sys/module/pcie_aspm/parameters/policy'
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('default\n')
        files['pcie_aspm'] = p

    p = root / 'proc/sys/kernel/sched_util_clamp_min_rt_default'
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text('1024\n')
    files['rt_uclamp_min'] = p

    for policy in ('policy0', 'policy1'):
        p = root / f'sys/devices/system/cpu/cpufreq/{policy}/schedutil/rate_limit_us'
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('2000\n')
        files[f'cpu_{policy}'] = p

    gpu = root / 'sys/class/devfreq/201000000.gpu'
    gpu.mkdir(parents=True, exist_ok=True)
    (gpu / 'polling_interval').write_text('50\n')
    files['gpu_poll'] = gpu / 'polling_interval'
    if include_thresholds:
        (gpu / 'upthreshold').write_text('90\n')
        (gpu / 'downdifferential').write_text('5\n')
        files['gpu_upthreshold'] = gpu / 'upthreshold'
        files['gpu_downdifferential'] = gpu / 'downdifferential'

    if gpu_autosuspend_ms is not None:
        gpu_dev = root / 'sys/devices/platform/201000000.gpu'
        (gpu_dev / 'power').mkdir(parents=True, exist_ok=True)
        (gpu_dev / 'power/autosuspend_delay_ms').write_text(f'{gpu_autosuspend_ms}\n')
        (gpu / 'device').symlink_to(gpu_dev)
        render = root / 'sys/class/drm/renderD128'
        render.mkdir(parents=True, exist_ok=True)
        (render / 'device').symlink_to(gpu_dev)
        files['gpu_autosuspend'] = gpu_dev / 'power/autosuspend_delay_ms'

    # Display-only DRM card (even with a devfreq parent) must remain untouched.
    disp_dev = root / 'sys/devices/platform/disp0'
    (disp_dev / 'power').mkdir(parents=True, exist_ok=True)
    (disp_dev / 'power/autosuspend_delay_ms').write_text('5000\n')
    (disp_dev / 'drm/card0').mkdir(parents=True, exist_ok=True)
    disp_card = root / 'sys/class/drm/card0'
    disp_card.mkdir(parents=True, exist_ok=True)
    (disp_card / 'device').symlink_to(disp_dev)
    disp_df = root / 'sys/class/devfreq/disp0'
    disp_df.mkdir(parents=True, exist_ok=True)
    (disp_df / 'polling_interval').write_text('50\n')
    (disp_df / 'device').symlink_to(disp_dev)
    files['disp_autosuspend'] = disp_dev / 'power/autosuspend_delay_ms'

    # Non-GPU devfreq device (e.g. UFS / memory controller) must remain untouched.
    dmc = root / 'sys/class/devfreq/dmc'
    dmc.mkdir(parents=True, exist_ok=True)
    (dmc / 'polling_interval').write_text('10\n')
    (dmc / 'upthreshold').write_text('90\n')
    (dmc / 'downdifferential').write_text('5\n')
    files['dmc_poll'] = dmc / 'polling_interval'

    if include_iio:
        for dev, name, hz in (
            ('iio:device0', 'apple-aop-accel', '10.000000'),
            ('iio:device1', 'apple-aop-gyro', '100.000000'),
            ('iio:device2', 'apple-aop-pressure', '1.000000'),
        ):
            d = root / 'sys/bus/iio/devices' / dev
            d.mkdir(parents=True, exist_ok=True)
            (d / 'name').write_text(name + '\n')
            (d / 'sampling_frequency').write_text(hz + '\n')
            files[name] = d / 'sampling_frequency'

    return files


class Packaging(unittest.TestCase):
    @unittest.skipUnless(shutil.which('bash'), 'bash runs desktop/install-tree')
    def test_unit_policy_activation_and_binaries_are_packaged(self):
        files = system_files()
        self.assertEqual(files['usr/libexec/omarchy-powerprofilesd'][1], 0o755)
        self.assertEqual(files['usr/bin/powerprofilesctl'][1], 0o755)
        self.assertEqual(files['usr/lib/systemd/system/omarchy-powerprofilesd.service'][1], 0o644)

        unit = files['usr/lib/systemd/system/omarchy-powerprofilesd.service'][0].decode()
        self.assertIn('Type=dbus', unit)
        self.assertIn('BusName=org.freedesktop.UPower.PowerProfiles', unit)
        self.assertIn('StateDirectory=omarchy-powerprofilesd', unit)
        self.assertIn('RuntimeDirectory=omarchy-powerprofilesd', unit)
        self.assertIn('RuntimeDirectoryPreserve=yes', unit)
        self.assertIn('ExecStart=/usr/libexec/omarchy-powerprofilesd', unit)

        policy = files['usr/share/dbus-1/system.d/org.freedesktop.UPower.PowerProfiles.conf'][0].decode()
        self.assertIn('own="org.freedesktop.UPower.PowerProfiles"', policy)
        self.assertIn('own="net.hadess.PowerProfiles"', policy)

        for bus_name in ('org.freedesktop.UPower.PowerProfiles', 'net.hadess.PowerProfiles'):
            svc_path = f'usr/share/dbus-1/system-services/{bus_name}.service'
            self.assertIn(svc_path, files)
            svc = files[svc_path][0].decode()
            self.assertIn(f'Name={bus_name}', svc)
            self.assertIn('SystemdService=omarchy-powerprofilesd.service', svc)

        self.assertIn("'omarchy-powerprofilesd.service'", (PROJECT / 'release/public_root.py').read_text())
        self.assertIn('multi-user.target.wants/omarchy-powerprofilesd.service',
                      (PROJECT / 'release/audit.py').read_text())

        shell_cfg = json.loads((PROJECT / 'desktop/shell/config/omarchy/shell.json').read_text())
        self.assertNotIn('omarchy.battery', shell_cfg.get('disabledPlugins', []))

        cc_qml = (PROJECT / 'desktop/shell/shell/controlcenter/ControlCenter.qml').read_text()
        self.assertIn('function cyclePowerProfile()', cc_qml)
        self.assertIn('readonly property string defaultPowerProfile: UPower.onBattery ? "balanced" : "performance"', cc_qml)
        self.assertIn('root.activePowerProfile !== root.defaultPowerProfile', cc_qml)
        self.assertIn('omarchy("omarchy-powerprofiles-set")', cc_qml)

        migration = PROJECT / 'desktop/shell/migrations/1796783055.sh'
        self.assertTrue(migration.is_file())
        with tempfile.TemporaryDirectory(prefix='omarchy-ppd-mig-') as tmp:
            cfg = Path(tmp) / '.config/omarchy-ipad/shell.json'
            cfg.parent.mkdir(parents=True)
            cfg.write_text(json.dumps({'disabledPlugins': ['omarchy.dock', 'omarchy.battery', 'omarchy.media']}))
            subprocess.run(['bash', str(migration)], env={**os.environ, 'HOME': tmp}, check=True)
            after = json.loads(cfg.read_text())
            self.assertEqual(after['disabledPlugins'], ['omarchy.dock', 'omarchy.media'])


@unittest.skipUnless(sys.platform.startswith('linux'), 'needs Linux libsystemd')
@unittest.skipUnless(shutil.which('dbus-run-session') and shutil.which('busctl'),
                     'needs dbus-run-session and busctl')
class DaemonIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bins = compiled_binaries()
        if bins is None:
            raise unittest.SkipTest('libsystemd development headers not installed')
        cls.daemon, cls.ctl = bins

    def run_in_session_bus(self, script, *, sysroot_kwargs=None):
        """Launch dbus-run-session with omarchy-powerprofilesd and run a Python snippet inside it."""
        with tempfile.TemporaryDirectory(prefix='omarchy-ppd-sysroot-') as tmp:
            root = Path(tmp) / 'sysroot'
            root.mkdir()
            make_sysroot(root, **(sysroot_kwargs or {}))
            state_dir = Path(tmp) / 'state'
            bin_dir = Path(tmp) / 'bin'
            bin_dir.mkdir()
            shutil.copy2(self.ctl, bin_dir / 'powerprofilesctl')
            shutil.copy2(LIST_SCRIPT, bin_dir / 'omarchy-powerprofiles-list')
            shutil.copy2(SET_SCRIPT, bin_dir / 'omarchy-powerprofiles-set')

            driver = f"""
import json, os, subprocess, sys, time
from pathlib import Path

daemon_bin = {str(self.daemon)!r}
ctl_bin = {str(self.ctl)!r}
sysroot = Path({str(root)!r})
state_dir = Path({str(state_dir)!r})

proc = subprocess.Popen([daemon_bin, '--session', '--sysroot', str(sysroot)],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
try:
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        r = subprocess.run([ctl_bin, '--session', 'get'], capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip():
            break
        if proc.poll() is not None:
            raise RuntimeError(f'daemon exited early: {{proc.returncode}} {{proc.stderr.read()}}')
        time.sleep(0.05)
    else:
        raise RuntimeError('daemon never appeared on session bus')
{script}
finally:
    proc.terminate()
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=3)
"""
            env = {
                **os.environ,
                'PATH': f'{bin_dir}:{os.environ["PATH"]}',
                'OMARCHY_POWERPROFILES_BUS': 'session',
                'OMARCHY_POWERPROFILES_STATE_DIR': str(state_dir),
            }
            res = subprocess.run(
                ['dbus-run-session', '--', sys.executable, '-c', driver],
                env=env, capture_output=True, text=True, timeout=20,
            )
            if res.returncode != 0:
                self.fail(f'session bus test failed (rc={res.returncode}):\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}')
            return res.stdout

    def test_profiles_update_all_knobs_and_both_dbus_interfaces(self):
        script = """
    def read(rel):
        return (sysroot / rel).read_text().strip()

    def bus_get(dest, path, iface, prop):
        out = subprocess.check_output(
            ['busctl', '--user', '--json=short', 'get-property', dest, path, iface, prop],
            text=True,
        )
        return json.loads(out)['data']

    def boot_values():
        assert read('sys/module/pcie_aspm/parameters/policy') == 'default'
        assert read('proc/sys/kernel/sched_util_clamp_min_rt_default') == '1024'
        assert read('sys/devices/system/cpu/cpufreq/policy0/schedutil/rate_limit_us') == '2000'
        assert read('sys/devices/system/cpu/cpufreq/policy1/schedutil/rate_limit_us') == '2000'
        assert read('sys/class/devfreq/201000000.gpu/polling_interval') == '50'
        assert read('sys/class/devfreq/201000000.gpu/upthreshold') == '90'
        assert read('sys/class/devfreq/201000000.gpu/downdifferential') == '5'
        assert read('sys/bus/iio/devices/iio:device0/sampling_frequency') == '10.000000'

    def untouched():
        # Non-GPU devfreq, gyro and pressure, and the global ASPM policy: never written.
        assert read('sys/module/pcie_aspm/parameters/policy') == 'default'
        assert read('sys/class/devfreq/dmc/polling_interval') == '10'
        assert read('sys/class/devfreq/dmc/upthreshold') == '90'
        assert read('sys/class/devfreq/dmc/downdifferential') == '5'
        assert read('sys/bus/iio/devices/iio:device1/sampling_frequency') == '100.000000'
        assert read('sys/bus/iio/devices/iio:device2/sampling_frequency') == '1.000000'

    # Startup default is balanced: the kernel's own values, nothing written.
    assert subprocess.check_output([ctl_bin, '--session', 'get'], text=True).strip() == 'balanced'
    assert bus_get('org.freedesktop.UPower.PowerProfiles', '/org/freedesktop/UPower/PowerProfiles',
                   'org.freedesktop.UPower.PowerProfiles', 'ActiveProfile') == 'balanced'
    assert bus_get('net.hadess.PowerProfiles', '/net/hadess/PowerProfiles',
                   'net.hadess.PowerProfiles', 'ActiveProfile') == 'balanced'
    boot_values()
    untouched()

    # Switch to power-saver via powerprofilesctl.
    subprocess.run([ctl_bin, '--session', 'set', 'power-saver'], check=True)
    assert bus_get('net.hadess.PowerProfiles', '/net/hadess/PowerProfiles',
                   'net.hadess.PowerProfiles', 'ActiveProfile') == 'power-saver'
    assert read('proc/sys/kernel/sched_util_clamp_min_rt_default') == '0'
    assert read('sys/devices/system/cpu/cpufreq/policy0/schedutil/rate_limit_us') == '10000'
    assert read('sys/devices/system/cpu/cpufreq/policy1/schedutil/rate_limit_us') == '10000'
    assert read('sys/class/devfreq/201000000.gpu/polling_interval') == '100'
    assert read('sys/class/devfreq/201000000.gpu/upthreshold') == '85'
    assert read('sys/class/devfreq/201000000.gpu/downdifferential') == '20'
    assert read('sys/bus/iio/devices/iio:device0/sampling_frequency') == '2'
    untouched()

    # Back to balanced: every value power-saver changed is the boot value again.
    subprocess.run([ctl_bin, '--session', 'set', 'balanced'], check=True)
    boot_values()
    untouched()

    # Switch to performance via legacy net.hadess.PowerProfiles interface, from power-saver:
    # what performance leaves alone (RT uclamp, accelerometer) goes back to its boot value.
    subprocess.run([ctl_bin, '--session', 'set', 'power-saver'], check=True)
    subprocess.run(
        ['busctl', '--user', 'set-property', 'net.hadess.PowerProfiles',
         '/net/hadess/PowerProfiles', 'net.hadess.PowerProfiles', 'ActiveProfile', 's', 'performance'],
        check=True,
    )
    assert subprocess.check_output([ctl_bin, '--session', 'get'], text=True).strip() == 'performance'
    assert read('proc/sys/kernel/sched_util_clamp_min_rt_default') == '1024'
    assert read('sys/devices/system/cpu/cpufreq/policy0/schedutil/rate_limit_us') == '500'
    assert read('sys/devices/system/cpu/cpufreq/policy1/schedutil/rate_limit_us') == '500'
    assert read('sys/class/devfreq/201000000.gpu/polling_interval') == '20'
    assert read('sys/class/devfreq/201000000.gpu/upthreshold') == '40'
    assert read('sys/class/devfreq/201000000.gpu/downdifferential') == '10'
    assert read('sys/bus/iio/devices/iio:device0/sampling_frequency') == '10.000000'
    untouched()

    subprocess.run([ctl_bin, '--session', 'set', 'balanced'], check=True)
    boot_values()
    subprocess.run([ctl_bin, '--session', 'set', 'performance'], check=True)

    # Unknown profile is rejected and leaves active profile unchanged.
    bad = subprocess.run([ctl_bin, '--session', 'set', 'turbo'], capture_output=True, text=True)
    assert bad.returncode != 0
    assert subprocess.check_output([ctl_bin, '--session', 'get'], text=True).strip() == 'performance'

    # Version property & CLI.
    ver = subprocess.check_output([ctl_bin, '--session', 'version'], text=True).strip()
    assert ver == bus_get('org.freedesktop.UPower.PowerProfiles', '/org/freedesktop/UPower/PowerProfiles',
                          'org.freedesktop.UPower.PowerProfiles', 'Version')
"""
        self.run_in_session_bus(script)

    def test_cli_list_and_omarchy_scripts_integration(self):
        script = """
    # omarchy-powerprofiles-list parses powerprofilesctl list and reverses order via tac.
    listed = subprocess.check_output(['omarchy-powerprofiles-list'], text=True).splitlines()
    assert listed == ['power-saver', 'balanced', 'performance'], listed

    with_state = subprocess.check_output(['omarchy-powerprofiles-list', '--active-state'], text=True).splitlines()
    assert with_state == ['power-saver\\t0', 'balanced\\t1', 'performance\\t0'], with_state

    # omarchy-powerprofiles-set defaults: ac -> performance, battery -> balanced.
    subprocess.run(['omarchy-powerprofiles-set', 'ac'], check=True)
    assert subprocess.check_output([ctl_bin, '--session', 'get'], text=True).strip() == 'performance'

    subprocess.run(['omarchy-powerprofiles-set', 'battery'], check=True)
    assert subprocess.check_output([ctl_bin, '--session', 'get'], text=True).strip() == 'balanced'

    # Explicit user choice persists per power source and restores on source switch.
    subprocess.run(['omarchy-powerprofiles-set', 'battery', 'power-saver'], check=True)
    assert (state_dir / 'battery').read_text().strip() == 'power-saver'
    assert subprocess.check_output([ctl_bin, '--session', 'get'], text=True).strip() == 'power-saver'

    with_state2 = subprocess.check_output(['omarchy-powerprofiles-list', '--active-state'], text=True).splitlines()
    assert with_state2 == ['power-saver\\t1', 'balanced\\t0', 'performance\\t0'], with_state2

    subprocess.run(['omarchy-powerprofiles-set', 'ac'], check=True)
    assert subprocess.check_output([ctl_bin, '--session', 'get'], text=True).strip() == 'performance'

    subprocess.run(['omarchy-powerprofiles-set', 'battery'], check=True)
    assert subprocess.check_output([ctl_bin, '--session', 'get'], text=True).strip() == 'power-saver'
"""
        self.run_in_session_bus(script)

    def test_holds_precedence_override_and_disconnect_cleanup(self):
        script = """
    def read(rel):
        return (sysroot / rel).read_text().strip()

    # Use a persistent helper process so holds belong to a live bus connection
    # and we can test automatic cleanup on disconnect.
    helper_code = '''
import json, subprocess, sys, time
from pathlib import Path
import ctypes

# Use busctl in a persistent connection via dbus-monitor? Instead use python socket or gdbus/busctl.
'''
    # Test HoldProfile + ReleaseProfile within one D-Bus connection using python + sd-bus via ctypes.
    import ctypes
    lib = ctypes.CDLL('libsystemd.so.0')

    class SdBusError(ctypes.Structure):
        _fields_ = [('name', ctypes.c_char_p), ('message', ctypes.c_char_p), ('_need_free', ctypes.c_int)]

    def open_conn():
        bus = ctypes.c_void_p()
        assert lib.sd_bus_open_user(ctypes.byref(bus)) >= 0
        return bus

    def hold(bus, profile, reason, app):
        err = SdBusError()
        reply = ctypes.c_void_p()
        r = lib.sd_bus_call_method(
            bus,
            b'org.freedesktop.UPower.PowerProfiles',
            b'/org/freedesktop/UPower/PowerProfiles',
            b'org.freedesktop.UPower.PowerProfiles',
            b'HoldProfile',
            ctypes.byref(err),
            ctypes.byref(reply),
            b'sss',
            profile.encode(), reason.encode(), app.encode(),
        )
        assert r >= 0, f'HoldProfile failed: {r} {err.name} {err.message}'
        cookie = ctypes.c_uint32()
        assert lib.sd_bus_message_read(reply, b'u', ctypes.byref(cookie)) >= 0
        lib.sd_bus_message_unref(reply)
        return cookie.value

    def release(bus, cookie):
        err = SdBusError()
        reply = ctypes.c_void_p()
        r = lib.sd_bus_call_method(
            bus,
            b'org.freedesktop.UPower.PowerProfiles',
            b'/org/freedesktop/UPower/PowerProfiles',
            b'org.freedesktop.UPower.PowerProfiles',
            b'ReleaseProfile',
            ctypes.byref(err),
            ctypes.byref(reply),
            b'u',
            ctypes.c_uint32(cookie),
        )
        assert r >= 0, f'ReleaseProfile failed: {r}'
        lib.sd_bus_message_unref(reply)

    c1 = open_conn()
    c2 = open_conn()
    try:
        # Hold performance -> effective becomes performance.
        k_perf = hold(c1, 'performance', 'compiling', 'builder')
        assert subprocess.check_output([ctl_bin, '--session', 'get'], text=True).strip() == 'performance'
        assert read('sys/devices/system/cpu/cpufreq/policy0/schedutil/rate_limit_us') == '500'

        # Simultaneous power-saver hold from another client wins over performance.
        k_saver = hold(c2, 'power-saver', 'thermal', 'monitor')
        assert subprocess.check_output([ctl_bin, '--session', 'get'], text=True).strip() == 'power-saver'
        assert read('proc/sys/kernel/sched_util_clamp_min_rt_default') == '0'

        # Disconnecting c2 automatically releases k_saver -> falls back to performance.
        lib.sd_bus_flush_close_unref(c2)
        c2 = None
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if subprocess.check_output([ctl_bin, '--session', 'get'], text=True).strip() == 'performance':
                break
            time.sleep(0.05)
        assert subprocess.check_output([ctl_bin, '--session', 'get'], text=True).strip() == 'performance'

        # Releasing k_perf restores user's balanced profile.
        release(c1, k_perf)
        assert subprocess.check_output([ctl_bin, '--session', 'get'], text=True).strip() == 'balanced'
        assert read('sys/devices/system/cpu/cpufreq/policy0/schedutil/rate_limit_us') == '2000'

        # Manual ActiveProfile set clears existing holds.
        hold(c1, 'power-saver', 'battery', 'app')
        assert subprocess.check_output([ctl_bin, '--session', 'get'], text=True).strip() == 'power-saver'
        subprocess.run([ctl_bin, '--session', 'set', 'performance'], check=True)
        assert subprocess.check_output([ctl_bin, '--session', 'get'], text=True).strip() == 'performance'
        holds_json = json.loads(subprocess.check_output(
            ['busctl', '--user', '--json=short', 'get-property',
             'org.freedesktop.UPower.PowerProfiles', '/org/freedesktop/UPower/PowerProfiles',
             'org.freedesktop.UPower.PowerProfiles', 'ActiveProfileHolds'],
            text=True,
        ))
        assert holds_json['data'] == [], holds_json

        # Oversized reason/app_id (>256 bytes) is rejected.
        err = SdBusError()
        reply = ctypes.c_void_p()
        r = lib.sd_bus_call_method(
            c1, b'org.freedesktop.UPower.PowerProfiles',
            b'/org/freedesktop/UPower/PowerProfiles',
            b'org.freedesktop.UPower.PowerProfiles',
            b'HoldProfile', ctypes.byref(err), ctypes.byref(reply),
            b'sss', b'power-saver', b'x' * 300, b'app',
        )
        assert r < 0

        # Per-sender cap (4 holds) rejects a 5th hold from the same connection.
        cookies = [hold(c1, 'power-saver', f'r{i}', 'app') for i in range(4)]
        err2 = SdBusError()
        reply2 = ctypes.c_void_p()
        r2 = lib.sd_bus_call_method(
            c1, b'org.freedesktop.UPower.PowerProfiles',
            b'/org/freedesktop/UPower/PowerProfiles',
            b'org.freedesktop.UPower.PowerProfiles',
            b'HoldProfile', ctypes.byref(err2), ctypes.byref(reply2),
            b'sss', b'power-saver', b'r5', b'app',
        )
        assert r2 < 0
        for c in cookies:
            release(c1, c)
    finally:
        if c1:
            lib.sd_bus_flush_close_unref(c1)
        if c2:
            lib.sd_bus_flush_close_unref(c2)
"""
        self.run_in_session_bus(script)

    def test_state_file_persists_profile_across_restart(self):
        script = """
    persist = state_dir / 'daemon-profile'
    state_dir.mkdir(parents=True, exist_ok=True)
    # Stop default daemon, launch one with --state-file, set power-saver, restart it.
    proc.terminate()
    proc.wait(timeout=3)

    def start_with_state():
        p = subprocess.Popen([daemon_bin, '--session', '--sysroot', str(sysroot),
                              '--state-file', str(persist)],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            r = subprocess.run([ctl_bin, '--session', 'get'], capture_output=True, text=True)
            if r.returncode == 0 and r.stdout.strip():
                return p
            if p.poll() is not None:
                raise RuntimeError(f'daemon exited early: {p.returncode} {p.stderr.read()}')
            time.sleep(0.05)
        p.kill()
        raise RuntimeError('daemon never appeared')

    p1 = start_with_state()
    try:
        assert subprocess.check_output([ctl_bin, '--session', 'get'], text=True).strip() == 'balanced'
        subprocess.run([ctl_bin, '--session', 'set', 'power-saver'], check=True)
        assert persist.read_text().strip() == 'power-saver'
    finally:
        p1.terminate()
        p1.wait(timeout=3)

    p2 = start_with_state()
    try:
        assert subprocess.check_output([ctl_bin, '--session', 'get'], text=True).strip() == 'power-saver'
        assert (sysroot / 'proc/sys/kernel/sched_util_clamp_min_rt_default').read_text().strip() == '0'
    finally:
        p2.terminate()
        p2.wait(timeout=3)
"""
        self.run_in_session_bus(script)

    def test_missing_board_knobs_are_skipped_gracefully(self):
        script = """
    def read(rel):
        return (sysroot / rel).read_text().strip()

    subprocess.run([ctl_bin, '--session', 'set', 'power-saver'], check=True)
    assert subprocess.check_output([ctl_bin, '--session', 'get'], text=True).strip() == 'power-saver'
    assert read('proc/sys/kernel/sched_util_clamp_min_rt_default') == '0'
    assert read('sys/devices/system/cpu/cpufreq/policy0/schedutil/rate_limit_us') == '10000'
    assert read('sys/class/devfreq/201000000.gpu/polling_interval') == '100'
"""
        self.run_in_session_bus(
            script,
            sysroot_kwargs={'include_aspm': False, 'include_thresholds': False, 'include_iio': False,
                            'gpu_autosuspend_ms': None},
        )

    def test_gpu_autosuspend_scales_a7_a8_and_preserves_ceiling_across_restart(self):
        script = """
    def read(rel):
        return (sysroot / rel).read_text().strip()

    # Boot default is 10000 ms (A7/A8): balanced keeps it, power-saver caps at 2000,
    # performance restores 10000, display-only card0 stays untouched at 5000.
    assert read('sys/devices/platform/201000000.gpu/power/autosuspend_delay_ms') == '10000'
    assert read('sys/class/drm/card0/device/power/autosuspend_delay_ms') == '5000'

    subprocess.run([ctl_bin, '--session', 'set', 'power-saver'], check=True)
    assert read('sys/devices/platform/201000000.gpu/power/autosuspend_delay_ms') == '2000'

    subprocess.run([ctl_bin, '--session', 'set', 'performance'], check=True)
    assert read('sys/devices/platform/201000000.gpu/power/autosuspend_delay_ms') == '10000'
    subprocess.run([ctl_bin, '--session', 'set', 'power-saver'], check=True)
    subprocess.run([ctl_bin, '--session', 'set', 'balanced'], check=True)
    assert read('sys/devices/platform/201000000.gpu/power/autosuspend_delay_ms') == '10000'

    # Restart daemon with --runtime-file while sysfs holds 2000: must remember 10000 ceiling.
    proc.terminate()
    proc.wait(timeout=3)
    (sysroot / 'sys/devices/platform/201000000.gpu/power/autosuspend_delay_ms').write_text('10000\\n')
    runtime_file = state_dir / 'boot-values'
    persist = state_dir / 'profile'
    state_dir.mkdir(parents=True, exist_ok=True)

    def start_daemon():
        p = subprocess.Popen([daemon_bin, '--session', '--sysroot', str(sysroot),
                              '--state-file', str(persist), '--runtime-file', str(runtime_file)],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            r = subprocess.run([ctl_bin, '--session', 'get'], capture_output=True, text=True)
            if r.returncode == 0 and r.stdout.strip():
                return p
            if p.poll() is not None:
                raise RuntimeError(f'daemon exited early: {p.returncode} {p.stderr.read()}')
            time.sleep(0.05)
        p.kill()
        raise RuntimeError('daemon never appeared')

    p1 = start_daemon()
    try:
        # Balanced records nothing; the first change records the boot values first.
        assert not runtime_file.exists()
        subprocess.run([ctl_bin, '--session', 'set', 'power-saver'], check=True)
        assert '/autosuspend_delay_ms=10000' in runtime_file.read_text()
        assert '/rate_limit_us=2000' in runtime_file.read_text()
        assert read('sys/devices/platform/201000000.gpu/power/autosuspend_delay_ms') == '2000'
    finally:
        p1.terminate()
        p1.wait(timeout=3)

    # Sysfs is still 2000 on restart; runtime_file preserves the 10000 boot ceiling
    # and every other boot value, so balanced still finds today's settings.
    p2 = start_daemon()
    try:
        assert read('sys/devices/platform/201000000.gpu/power/autosuspend_delay_ms') == '2000'
        assert read('sys/devices/system/cpu/cpufreq/policy0/schedutil/rate_limit_us') == '10000'
        subprocess.run([ctl_bin, '--session', 'set', 'performance'], check=True)
        assert read('sys/devices/platform/201000000.gpu/power/autosuspend_delay_ms') == '10000'
        subprocess.run([ctl_bin, '--session', 'set', 'balanced'], check=True)
        assert read('sys/devices/platform/201000000.gpu/power/autosuspend_delay_ms') == '10000'
        assert read('sys/devices/system/cpu/cpufreq/policy0/schedutil/rate_limit_us') == '2000'
        assert read('proc/sys/kernel/sched_util_clamp_min_rt_default') == '1024'
    finally:
        p2.terminate()
        p2.wait(timeout=3)

    # Unwritable runtime_file: no knob changes, so no boot value is ever lost.
    (sysroot / 'sys/devices/platform/201000000.gpu/power/autosuspend_delay_ms').write_text('10000\\n')
    bad_rt = state_dir / 'missing-rt-dir' / 'boot-values'
    p3 = subprocess.Popen([daemon_bin, '--session', '--sysroot', str(sysroot),
                           '--runtime-file', str(bad_rt)],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if subprocess.run([ctl_bin, '--session', 'get'], capture_output=True).returncode == 0:
                break
            time.sleep(0.05)
        subprocess.run([ctl_bin, '--session', 'set', 'power-saver'], check=True)
        assert read('sys/devices/platform/201000000.gpu/power/autosuspend_delay_ms') == '10000'
        assert read('sys/devices/system/cpu/cpufreq/policy0/schedutil/rate_limit_us') == '2000'
        assert read('proc/sys/kernel/sched_util_clamp_min_rt_default') == '1024'
    finally:
        p3.terminate()
        p3.wait(timeout=3)

    # Second distinct GPU (1000 ms) keeps its own ceiling and is never raised.
    gpu2 = sysroot / 'sys/devices/platform/202000000.gpu'
    (gpu2 / 'power').mkdir(parents=True, exist_ok=True)
    (gpu2 / 'power/autosuspend_delay_ms').write_text('1000\\n')
    r2 = sysroot / 'sys/class/drm/renderD129'
    r2.mkdir(parents=True, exist_ok=True)
    (r2 / 'device').symlink_to(gpu2)
    p4 = start_daemon()
    try:
        subprocess.run([ctl_bin, '--session', 'set', 'power-saver'], check=True)
        assert read('sys/devices/platform/201000000.gpu/power/autosuspend_delay_ms') == '2000'
        assert read('sys/devices/platform/202000000.gpu/power/autosuspend_delay_ms') == '1000'
        assert read('sys/devices/platform/disp0/power/autosuspend_delay_ms') == '5000'
        subprocess.run([ctl_bin, '--session', 'set', 'balanced'], check=True)
        assert read('sys/devices/platform/201000000.gpu/power/autosuspend_delay_ms') == '10000'
        assert read('sys/devices/platform/202000000.gpu/power/autosuspend_delay_ms') == '1000'
        subprocess.run([ctl_bin, '--session', 'set', 'performance'], check=True)
        assert read('sys/devices/platform/201000000.gpu/power/autosuspend_delay_ms') == '10000'
        assert read('sys/devices/platform/202000000.gpu/power/autosuspend_delay_ms') == '1000'
    finally:
        p4.terminate()
        p4.wait(timeout=3)
"""
        self.run_in_session_bus(script, sysroot_kwargs={'gpu_autosuspend_ms': 10000})

    def test_gpu_autosuspend_never_raises_a9_a10_zero_or_enables_disabled(self):
        script_a9 = """
    def read(rel):
        return (sysroot / rel).read_text().strip()

    for prof in ('balanced', 'power-saver', 'performance'):
        subprocess.run([ctl_bin, '--session', 'set', prof], check=True)
        assert read('sys/devices/platform/201000000.gpu/power/autosuspend_delay_ms') == '1000'
"""
        self.run_in_session_bus(script_a9, sysroot_kwargs={'gpu_autosuspend_ms': 1000})

        script_zero = """
    def read(rel):
        return (sysroot / rel).read_text().strip()

    for prof in ('balanced', 'power-saver', 'performance'):
        subprocess.run([ctl_bin, '--session', 'set', prof], check=True)
        assert read('sys/devices/platform/201000000.gpu/power/autosuspend_delay_ms') == '0'
"""
        self.run_in_session_bus(script_zero, sysroot_kwargs={'gpu_autosuspend_ms': 0})

        script_disabled = """
    def read(rel):
        return (sysroot / rel).read_text().strip()

    for prof in ('balanced', 'power-saver', 'performance'):
        subprocess.run([ctl_bin, '--session', 'set', prof], check=True)
        assert read('sys/devices/platform/201000000.gpu/power/autosuspend_delay_ms') == '-1'
"""
        self.run_in_session_bus(script_disabled, sysroot_kwargs={'gpu_autosuspend_ms': -1})


if __name__ == '__main__':
    unittest.main()
