"""Stay Awake persistence across omarchy-powerd restarts and AC Wi-Fi power save policy."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
SYNC_IDLE = PROJECT / 'system/overlay/usr/libexec/omarchy-powerd-sync-idle'
WIFI_PM = PROJECT / 'system/overlay/usr/libexec/omarchy-wifi-pm'
WIFI_PM_UNIT = PROJECT / 'system/overlay/usr/lib/systemd/system/omarchy-wifi-pm.service'
WIFI_PM_UDEV = PROJECT / 'system/overlay/usr/lib/udev/rules.d/82-omarchy-wifi-pm.rules'
WIFI_PM_DISPATCH = PROJECT / 'system/overlay/etc/NetworkManager/dispatcher.d/80-omarchy-wifi-pm'
POWERD_UNIT = PROJECT / 'system/overlay/usr/lib/systemd/system/omarchy-powerd.service'
TOGGLE_IDLE = PROJECT / 'desktop/shell/bin/omarchy-toggle-idle'


class PowerdSyncIdleTests(unittest.TestCase):
    def run_sync(self, home, *args, fail_attempts=0):
        with tempfile.TemporaryDirectory() as bin_tmp:
            bin_dir = Path(bin_tmp)
            calls = bin_dir / 'calls.log'
            counter = bin_dir / 'attempts'
            counter.write_text('0\n')
            powerctl = bin_dir / 'omarchy-powerctl'
            powerctl.write_text(
                '#!/bin/sh\n'
                f'n=$(cat "{counter}")\n'
                'n=$((n + 1))\n'
                f'printf "%d\\n" "$n" > "{counter}"\n'
                f'printf "%s\\n" "$*" >> "{calls}"\n'
                f'if [ "$n" -le {fail_attempts} ]; then exit 1; fi\n'
                'echo ok\n'
            )
            powerctl.chmod(0o755)
            env = {
                **os.environ,
                'OMARCHY_HOME': str(home),
                'OMARCHY_STATE_HOME': str(home / '.local/state'),
                'OMARCHY_CONFIG_HOME': str(home / '.config'),
                'OMARCHY_POWERCTL': str(powerctl),
                'OMARCHY_POWERD_SOCK': str(bin_dir / 'powerd.sock'),
                'OMARCHY_WIFI_PM': str(bin_dir / 'no-wifi-pm'),
            }
            env.pop('XDG_STATE_HOME', None)
            env.pop('XDG_CONFIG_HOME', None)
            res = subprocess.run(['sh', str(SYNC_IDLE), *args], env=env, capture_output=True, text=True)
            logged = calls.read_text().splitlines() if calls.exists() else []
            return res, logged

    def test_stay_awake_marker_sends_active_zero_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            marker = home / '.local/state/omarchy/indicators/stay-awake'
            marker.parent.mkdir(parents=True)
            marker.touch()
            res, calls = self.run_sync(home, '--print')
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(calls, ['active 0 0'])
            self.assertEqual(res.stdout.strip(), 'active 0 0 -> ok')

    @unittest.skipUnless(shutil.which('jq'), 'jq is required for JSON config parsing')
    def test_lowpower_aggressive_sleep_and_shell_json_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            lp = home / '.config/omarchy/lowpower.json'
            lp.parent.mkdir(parents=True)
            lp.write_text(json.dumps({'enabled': True, 'aggressive_sleep': True}))
            res, calls = self.run_sync(home)
            self.assertEqual((res.returncode, calls), (0, ['idle-config 90 90']))

            # Disabling aggressive_sleep falls through to shell.json.
            lp.write_text(json.dumps({'enabled': True, 'aggressive_sleep': False}))
            shell_cfg = home / '.config/omarchy-ipad/shell.json'
            shell_cfg.parent.mkdir(parents=True)
            shell_cfg.write_text(json.dumps({'idle': {'lock': 120, 'blank': 60}}))
            res, calls = self.run_sync(home)
            self.assertEqual((res.returncode, calls), (0, ['idle-config 120 60']))

            # Blank >= lock clamps blank to 0.
            shell_cfg.write_text(json.dumps({'idle': {'lock': 120, 'blank': 180}}))
            res, calls = self.run_sync(home)
            self.assertEqual((res.returncode, calls), (0, ['idle-config 120 0']))

    def test_defaults_and_wait_retries_until_socket_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            res, calls = self.run_sync(home, '--wait', fail_attempts=2)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(calls, ['idle-config 300 0'] * 3)


class ToggleIdleTests(unittest.TestCase):
    def test_toggle_idle_notifies_sync_helper_and_shell(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root / 'bin'
            bin_dir.mkdir()
            events = root / 'events.log'
            sync_stub = bin_dir / 'sync-idle'
            sync_stub.write_text(f'#!/bin/sh\necho sync >> "{events}"\n')
            sync_stub.chmod(0o755)
            shell_stub = bin_dir / 'omarchy-shell'
            shell_stub.write_text(f'#!/bin/sh\necho "shell $*" >> "{events}"\n')
            shell_stub.chmod(0o755)

            env = {
                **os.environ,
                'HOME': str(root),
                'XDG_STATE_HOME': str(root / 'state'),
                'OMARCHY_POWERD_SYNC_IDLE': str(sync_stub),
                'PATH': f'{bin_dir}:{os.environ["PATH"]}',
            }
            marker = root / 'state/omarchy/indicators/stay-awake'

            r1 = subprocess.run(['bash', str(TOGGLE_IDLE), 'stay-awake'], env=env, capture_output=True, text=True)
            self.assertEqual((r1.returncode, r1.stdout.strip()), (0, 'disabled'))
            self.assertTrue(marker.exists())

            r2 = subprocess.run(['bash', str(TOGGLE_IDLE), 'allow-idle'], env=env, capture_output=True, text=True)
            self.assertEqual((r2.returncode, r2.stdout.strip()), (0, 'enabled'))
            self.assertFalse(marker.exists())

            self.assertEqual(
                events.read_text().splitlines(),
                ['sync', 'shell -q idle sync', 'sync', 'shell -q idle sync'],
            )


class WifiPmTests(unittest.TestCase):
    def run_wifi_pm(self, *, online='1', profile='power-saver', stay_awake=False,
                    usb_topology=False, current_ps='on', nm_pref='0 (default)', paused=False):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ps_dir = root / 'power_supply/apple-pmu-usb'
            ps_dir.mkdir(parents=True)
            (ps_dir / 'type').write_text('USB\n')
            (ps_dir / 'online').write_text(f'{online}\n')

            drivers = root / 'drivers'
            (drivers / 'brcmfmac').mkdir(parents=True)
            (drivers / 'usb').mkdir(parents=True)
            net_dev = root / 'net/wlan0'
            (net_dev / 'phy80211').mkdir(parents=True)
            dev_node = root / 'devices/wifi'
            dev_node.mkdir(parents=True)
            if usb_topology:
                (dev_node / 'driver').symlink_to(drivers / 'usb')
                intf = dev_node / '1-2:1.0'
                intf.mkdir()
                (intf / 'driver').symlink_to(drivers / 'brcmfmac')
            else:
                (dev_node / 'driver').symlink_to(drivers / 'brcmfmac')
            (net_dev / 'device').symlink_to(dev_node)

            stay_file = root / 'stay-awake'
            if stay_awake:
                stay_file.touch()
            pause_file = root / 'wifi-pm.pause'
            if paused:
                pause_file.touch()

            bin_dir = root / 'bin'
            bin_dir.mkdir()
            state_file = root / 'ps_state'
            state_file.write_text(current_ps + '\n')
            iw_log = root / 'iw.log'

            (bin_dir / 'busctl').write_text(f'#!/bin/sh\nprintf \'s "%s"\\n\' "{profile}"\n')
            (bin_dir / 'nmcli').write_text(
                '#!/bin/sh\n'
                'case "$*" in\n'
                '  *GENERAL.CON-UUID*) echo "11111111-2222-3333-4444-555555555555" ;;\n'
                f'  *802-11-wireless.powersave*) echo "{nm_pref}" ;;\n'
                'esac\n'
            )
            (bin_dir / 'iw').write_text(
                '#!/bin/sh\n'
                'case "$*" in\n'
                '  *" info") printf "\\ttype managed\\n" ;;\n'
                f'  *" get power_save") printf "Power save: %s\\n" "$(cat "{state_file}")" ;;\n'
                f'  *" set power_save "*) val=$5; printf "%s\\n" "$val" > "{state_file}"; echo "$*" >> "{iw_log}" ;;\n'
                'esac\n'
            )
            for name in ('busctl', 'nmcli', 'iw'):
                (bin_dir / name).chmod(0o755)

            env = {
                **os.environ,
                'PATH': f'{bin_dir}:/usr/bin:/bin',
                'OMARCHY_POWER_SUPPLY_DIR': str(root / 'power_supply'),
                'OMARCHY_NET_DIR': str(root / 'net'),
                'OMARCHY_STAY_AWAKE_FILE': str(stay_file),
                'OMARCHY_WIFI_PM_PAUSE': str(pause_file),
            }
            res = subprocess.run(['sh', str(WIFI_PM)], env=env, capture_output=True, text=True)
            calls = iw_log.read_text().splitlines() if iw_log.exists() else []
            return res, calls

    def test_stay_awake_on_ac_forces_power_save_off_for_direct_and_usb_brcmfmac(self):
        for usb in (False, True):
            with self.subTest(usb=usb):
                res, calls = self.run_wifi_pm(online='1', profile='power-saver', stay_awake=True,
                                              usb_topology=usb, current_ps='on')
                self.assertEqual((res.returncode, calls), (0, ['dev wlan0 set power_save off']))

    def test_battery_or_no_stay_awake_keeps_power_save_on(self):
        res, calls = self.run_wifi_pm(online='0', profile='balanced', stay_awake=True, current_ps='off')
        self.assertEqual((res.returncode, calls), (0, ['dev wlan0 set power_save on']))
        res, calls = self.run_wifi_pm(online='1', profile='power-saver', stay_awake=False, current_ps='off')
        self.assertEqual((res.returncode, calls), (0, ['dev wlan0 set power_save on']))

    def test_explicit_connection_pref_and_pause_file_are_respected(self):
        res, calls = self.run_wifi_pm(online='1', profile='balanced', current_ps='on', nm_pref='3 (enable)')
        self.assertEqual((res.returncode, calls), (0, []))
        res, calls = self.run_wifi_pm(online='1', profile='balanced', current_ps='on', paused=True)
        self.assertEqual((res.returncode, calls), (0, []))


class PackagingTests(unittest.TestCase):
    def test_units_rules_and_executable_modes(self):
        self.assertTrue(os.access(SYNC_IDLE, os.X_OK))
        self.assertTrue(os.access(WIFI_PM, os.X_OK))
        self.assertTrue(os.access(WIFI_PM_DISPATCH, os.X_OK))
        self.assertIn('ExecStartPost=-/usr/libexec/omarchy-powerd-sync-idle --wait', POWERD_UNIT.read_text())
        self.assertIn('Type=oneshot', WIFI_PM_UNIT.read_text())
        self.assertIn('ExecStart=/usr/libexec/omarchy-wifi-pm', WIFI_PM_UNIT.read_text())
        self.assertIn('omarchy-wifi-pm.service', WIFI_PM_UDEV.read_text())
        self.assertIn('omarchy-wifi-pm.service', WIFI_PM_DISPATCH.read_text())


if __name__ == '__main__':
    unittest.main()
