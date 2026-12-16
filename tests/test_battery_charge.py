"""Settings > Power > Battery: the charge limit, a top-up to 100 % once and
power adapter only, on the kernel's charge controls (orchard#830)."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
OVERLAY = PROJECT / 'system/overlay'
HELPER = OVERLAY / 'usr/lib/omarchy-a/battery-charge'
COMMAND = PROJECT / 'desktop/shell/bin/omarchy-battery-limit'
UNIT = OVERLAY / 'usr/lib/systemd/system/omarchy-battery-charge.service'
RULE = OVERLAY / 'usr/lib/udev/rules.d/71-omarchy-battery-charge.rules'
POLICY = OVERLAY / 'usr/share/polkit-1/actions/org.omarchy.battery-charge.policy'
GRANT = OVERLAY / 'etc/polkit-1/rules.d/60-omarchy-tablet-battery.rules'
POWER_MODEL = PROJECT / 'desktop/shell/shell/settings/PowerPageModel.js'
BATTERY_MODEL = PROJECT / 'desktop/shell/shell/plugins/services/battery/BatteryModel.js'
SETTINGS = PROJECT / 'desktop/shell/shell/settings'


class Sysfs:
    """A power_supply class with a battery and a charger."""

    def __init__(self, root, limit=True, adapter=True, online=1, capacity=81, status='Not charging'):
        self.root = Path(root)
        self.battery = self.supply('battery', type='Battery', capacity=capacity, status=status)
        if limit:
            (self.battery / 'charge_control_end_threshold').write_text('100\n')
            (self.battery / 'charge_control_start_threshold').write_text('95\n')
        if adapter:
            (self.battery / 'charge_behaviour').write_text('[auto] inhibit-charge\n')
        self.supply('tristar-charger', type='USB', online=online)

    def supply(self, name, **fields):
        path = self.root / 'class/power_supply' / name
        path.mkdir(parents=True)
        for key, value in fields.items():
            (path / key).write_text(f'{value}\n')
        return path

    def read(self, name):
        return (self.battery / name).read_text().strip()


class Helper(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.sys = Sysfs(Path(self.tmp) / 'sys')
        self.state = Path(self.tmp) / 'var/battery-charge'

    def run_helper(self, *args, check=True):
        return subprocess.run(['sh', str(HELPER), *args], capture_output=True, text=True, timeout=10, check=check,
                              env={**os.environ, 'SYS': str(self.sys.root), 'STATE': str(self.state)})

    def status(self):
        return dict(line.split('\t', 1) for line in self.run_helper('status').stdout.splitlines())

    def test_nothing_is_written_before_a_choice(self):
        st = self.status()
        self.assertEqual((st['limit-supported'], st['adapter-only-supported'], st['limit'], st['plugged']),
                         ('1', '1', 'off', '1'))
        self.run_helper('apply')
        self.assertEqual(self.sys.read('charge_control_end_threshold'), '100')
        self.assertFalse(self.state.exists())

    def test_the_limit_stops_at_80_and_holds(self):
        self.run_helper('set', 'limit', 'on')
        self.assertEqual(self.sys.read('charge_control_end_threshold'), '80')
        self.assertIn('limit=on', self.state.read_text())
        self.sys.battery.joinpath('charge_control_start_threshold').write_text('75\n')
        self.assertEqual(self.status()['holding'], '1')
        # Not on the charger, or still charging below the band: not holding.
        self.sys.battery.joinpath('status').write_text('Charging\n')
        self.assertEqual(self.status()['holding'], '0')

    def test_a_top_up_charges_to_100_until_the_limit_is_set_again(self):
        self.run_helper('set', 'limit', 'on')
        self.run_helper('set', 'top-up', 'on')
        self.assertEqual(self.sys.read('charge_control_end_threshold'), '100')
        self.assertEqual(self.status()['holding'], '0')
        self.run_helper('set', 'limit', 'on')
        self.assertEqual(self.sys.read('charge_control_end_threshold'), '80')
        self.assertIn('top-up=off', self.state.read_text())
        self.run_helper('set', 'limit', 'off')
        self.assertEqual(self.sys.read('charge_control_end_threshold'), '100')

    def test_the_limit_stops_where_it_is_set(self):
        # Settings' slider (orchard#830): any percentage from 10 to 100, kept
        # across turning the limit off and on, a top-up and a restart.
        self.run_helper('set', 'end', '55')
        self.assertEqual(self.sys.read('charge_control_end_threshold'), '55')
        self.assertIn('limit=on', self.state.read_text())
        self.assertIn('end=55', self.state.read_text())
        self.assertEqual((self.status()['end'], self.status()['limit']), ('55', 'on'))
        self.run_helper('set', 'limit', 'off')
        self.assertEqual(self.sys.read('charge_control_end_threshold'), '100')
        self.run_helper('set', 'limit', 'on')
        self.assertEqual(self.sys.read('charge_control_end_threshold'), '55')
        self.run_helper('set', 'top-up', 'on')
        self.assertEqual(self.sys.read('charge_control_end_threshold'), '100')
        # Setting a percentage ends a top-up, as turning the limit on does.
        self.run_helper('set', 'end', '10')
        self.assertEqual(self.sys.read('charge_control_end_threshold'), '10')
        self.assertIn('top-up=off', self.state.read_text())
        self.sys.battery.joinpath('charge_control_end_threshold').write_text('100\n')
        self.run_helper('apply')
        self.assertEqual(self.sys.read('charge_control_end_threshold'), '10')
        self.run_helper('set', 'end', '100')
        self.assertEqual(self.sys.read('charge_control_end_threshold'), '100')

    def test_holding_follows_the_chosen_limit(self):
        self.run_helper('set', 'end', '60')
        # A driver without a start threshold: holding from 5 % below the end.
        self.sys.battery.joinpath('charge_control_start_threshold').unlink()
        self.sys.battery.joinpath('capacity').write_text('56\n')
        self.assertEqual((self.status()['start'], self.status()['holding']), ('55', '1'))
        self.sys.battery.joinpath('capacity').write_text('54\n')
        self.assertEqual(self.status()['holding'], '0')

    def test_a_state_file_from_before_keeps_80(self):
        self.state.parent.mkdir(parents=True)
        self.state.write_text('limit=on\ntop-up=off\nadapter-only=off\n')
        self.run_helper('apply')
        self.assertEqual(self.sys.read('charge_control_end_threshold'), '80')
        self.run_helper('set', 'adapter-only', 'on')
        self.assertIn('end=80', self.state.read_text())

    def test_adapter_only_inhibits_charging(self):
        self.run_helper('set', 'adapter-only', 'on')
        self.assertEqual(self.sys.read('charge_behaviour'), 'inhibit-charge')
        self.sys.battery.joinpath('charge_behaviour').write_text('auto [inhibit-charge]\n')
        self.run_helper('set', 'adapter-only', 'off')
        self.assertEqual(self.sys.read('charge_behaviour'), 'auto')

    def test_apply_sets_the_saved_choice_again(self):
        self.run_helper('set', 'limit', 'on')
        self.run_helper('set', 'adapter-only', 'on')
        # A restart: the driver starts at its defaults.
        self.sys.battery.joinpath('charge_control_end_threshold').write_text('100\n')
        self.sys.battery.joinpath('charge_behaviour').write_text('[auto] inhibit-charge\n')
        self.run_helper('apply')
        self.assertEqual(self.sys.read('charge_control_end_threshold'), '80')
        self.assertEqual(self.sys.read('charge_behaviour'), 'inhibit-charge')

    def test_a_battery_without_controls_is_left_alone(self):
        shutil.rmtree(self.sys.root)
        self.sys = Sysfs(Path(self.tmp) / 'sys', limit=False, adapter=False)
        st = self.status()
        self.assertEqual((st['limit-supported'], st['adapter-only-supported']), ('0', '0'))
        self.run_helper('set', 'limit', 'on')
        self.assertEqual(sorted(p.name for p in self.sys.battery.iterdir()), ['capacity', 'status', 'type'])

    def test_only_its_own_commands_run(self):
        for args in (('set', 'limit', '70'), ('set', 'end', 'on'), ('set', 'end', '9'), ('set', 'end', '101'),
                     ('set', 'end', '060'), ('set', 'end', '-5'), ('set', 'end', '1000'), ('set', 'end', ''),
                     ('rm',), ('status', 'x')):
            with self.subTest(args=args):
                self.assertEqual(self.run_helper(*args, check=False).returncode, 2)
        self.assertFalse(self.state.exists())


@unittest.skipUnless(shutil.which('bash') and subprocess.run(['bash', '-c', 'declare -A x'],
                     capture_output=True).returncode == 0, 'needs bash 4')
class Command(unittest.TestCase):
    """Upstream Omarchy's omarchy-battery-limit, on the helper through pkexec."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.sys = Sysfs(self.tmp / 'sys')
        fake = self.tmp / 'bin'
        fake.mkdir()
        (fake / 'pkexec').write_text(f'#!/bin/sh\necho "$@" >>{self.tmp}/pkexec.log\nexec sh "$@"\n')
        (fake / 'omarchy-shell').write_text(f'#!/bin/sh\necho "$@" >>{self.tmp}/shell.log\n')
        for f in fake.iterdir():
            f.chmod(0o755)
        self.env = {**os.environ, 'PATH': f'{fake}:{os.environ["PATH"]}', 'SYS': str(self.sys.root),
                    'STATE': str(self.tmp / 'state'), 'OMARCHY_BATTERY_CHARGE': str(HELPER)}

    def run_cmd(self, *args):
        return subprocess.run(['bash', str(COMMAND), *args], capture_output=True, text=True, timeout=10,
                              env=self.env, check=True).stdout

    def test_upstreams_states_and_the_shells_refresh(self):
        self.assertEqual(self.run_cmd('status'), 'off\n')
        self.run_cmd('on')
        self.assertEqual(self.run_cmd('status'), 'on\n')
        self.run_cmd('once')
        self.assertEqual(self.run_cmd('status'), 'once\n')
        self.run_cmd('toggle')
        self.assertEqual(self.run_cmd('status'), 'off\n')
        self.assertIn('set limit on', (self.tmp / 'pkexec.log').read_text())
        self.assertIn('battery refreshChargeLimit', (self.tmp / 'shell.log').read_text())

    def test_the_shell_status_settings_reads(self):
        self.run_cmd('on')
        self.run_cmd('adapter-only', 'on')
        out = dict(line.split('\t', 1) for line in self.run_cmd('status', '--shell').splitlines())
        self.assertEqual((out['state'], out['supported'], out['end'], out['adapter_supported'], out['adapter_only'],
                          out['plugged']), ('on', '1', '80', '1', 'on', '1'))

    def test_set_chooses_the_percentage(self):
        self.run_cmd('set', '45')
        self.assertIn('set end 45', (self.tmp / 'pkexec.log').read_text())
        out = dict(line.split('\t', 1) for line in self.run_cmd('status', '--shell').splitlines())
        self.assertEqual((out['state'], out['end']), ('on', '45'))
        self.assertEqual(self.sys.read('charge_control_end_threshold'), '45')
        for bad in (('set',), ('set', '5'), ('set', '105'), ('set', '50%'), ('set', '50', 'x')):
            with self.subTest(args=bad):
                result = subprocess.run(['bash', str(COMMAND), *bad], capture_output=True, text=True, timeout=10,
                                        env=self.env)
                self.assertEqual(result.returncode, 2)


class Privilege(unittest.TestCase):
    def test_the_tablets_session_may_without_a_password_and_only_the_helper(self):
        policy = POLICY.read_text()
        self.assertIn('<action id="org.omarchy.battery-charge">', policy)
        self.assertIn('"org.freedesktop.policykit.exec.path">/usr/lib/omarchy-a/battery-charge<', policy)
        self.assertIn('<allow_any>auth_admin</allow_any>', policy)
        grant = GRANT.read_text()
        self.assertIn('action.id === "org.omarchy.battery-charge"', grant)
        self.assertIn('subject.user === "tablet" && subject.local && subject.active', grant)
        # No new sudoers drop-in for it.
        self.assertFalse(list((OVERLAY / 'etc/sudoers.d').glob('*battery*')))

    def test_the_package_installs_them(self):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from package_tree import system_files
        files = system_files()
        self.assertEqual(files['usr/lib/omarchy-a/battery-charge'][1], 0o755)
        for name in ('usr/lib/systemd/system/omarchy-battery-charge.service',
                     'usr/lib/udev/rules.d/71-omarchy-battery-charge.rules',
                     'usr/share/polkit-1/actions/org.omarchy.battery-charge.policy',
                     'etc/polkit-1/rules.d/60-omarchy-tablet-battery.rules'):
            self.assertEqual(files[name][1], 0o644, name)


class Persistence(unittest.TestCase):
    def test_a_oneshot_set_again_when_a_battery_with_controls_appears(self):
        unit = UNIT.read_text()
        self.assertIn('Type=oneshot', unit)
        self.assertNotIn('RemainAfterExit', unit)
        self.assertIn('ExecStart=/usr/lib/omarchy-a/battery-charge apply', unit)
        self.assertIn('ConditionPathExists=/var/lib/omarchy-a/battery-charge', unit)
        rule = RULE.read_text()
        self.assertIn('ACTION!="add|change"', rule)
        self.assertIn('ATTR{type}!="Battery"', rule)
        self.assertIn('TEST=="charge_control_end_threshold"', rule)
        self.assertIn('TEST=="charge_behaviour"', rule)
        self.assertIn('TAG+="systemd", ENV{SYSTEMD_WANTS}+="omarchy-battery-charge.service"', rule)


def node(script, *paths):
    result = subprocess.run(['node', '-e', script, *map(str, paths)], capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise AssertionError(result.stderr)
    return result.stdout.strip()


@unittest.skipUnless(shutil.which('node'), 'needs node')
class SettingsModel(unittest.TestCase):
    def test_the_status_becomes_the_rows(self):
        out = node('''const m = require(process.argv[1]);
console.log(JSON.stringify([
  m.parseBatteryStatus("state\\ton\\nsupported\\t1\\nend\\t80\\nadapter_supported\\t1\\nadapter_only\\toff\\nplugged\\t1\\nholding\\t1\\n"),
  m.parseBatteryStatus("state\\tonce\\nsupported\\t1\\nend\\t80\\n"),
  m.parseBatteryStatus("state\\tunsupported\\nsupported\\t0\\nadapter_supported\\t0\\n"),
  m.batteryCommand("limit", false), m.batteryCommand("topUp", true), m.batteryCommand("topUp", false),
  m.batteryCommand("adapterOnly", true), m.batteryCommand("end", 60)]))''', POWER_MODEL)
        import json
        on, once, none, off, topup, untop, adapter, end = json.loads(out)
        self.assertEqual(on, {'limitSupported': True, 'adapterSupported': True, 'limit': True, 'topUp': False,
                              'end': 80, 'adapterOnly': False, 'plugged': True, 'holding': True})
        self.assertEqual((once['limit'], once['topUp']), (True, True))
        self.assertEqual((none['limitSupported'], none['adapterSupported']), (False, False))
        self.assertEqual(off, ['omarchy-battery-limit', 'off'])
        self.assertEqual(topup, ['omarchy-battery-limit', 'once'])
        self.assertEqual(untop, ['omarchy-battery-limit', 'on'])
        self.assertEqual(adapter, ['omarchy-battery-limit', 'adapter-only', 'on'])
        self.assertEqual(end, ['omarchy-battery-limit', 'set', '60'])

    def test_the_slider_runs_from_10_to_100_in_steps_of_5(self):
        out = node('''const m = require(process.argv[1]);
console.log(JSON.stringify([m.chargeEndAt(0), m.chargeEndAt(1), m.chargeEndAt(0.44), m.chargeEndAt(0.5),
  m.chargeEndAt(-1), m.chargeEndAt(2), m.chargeEndLevel(10), m.chargeEndLevel(100), m.chargeEndLevel(55),
  m.chargeEndLow(25), m.chargeEndLow(30), m.chargeEndLow(80)]))''', POWER_MODEL)
        import json
        self.assertEqual(json.loads(out), [10, 100, 50, 55, 10, 100, 0, 1, 0.5, True, False, False])

    def test_the_page_has_the_slider_and_the_warning(self):
        page = (SETTINGS / 'PowerPage.qml').read_text()
        self.assertIn('SettingsSlider {\n        visible: page.battery.limitSupported && page.battery.limit', page)
        self.assertIn('Model.chargeEndLow(page.battery.end)', page)
        strings = (PROJECT / 'desktop/shell/default/i18n/en/shell.json').read_text()
        self.assertIn('"settings.powerChargeLimitLow": "A low limit leaves little charge if the power goes out."',
                      strings)

    def test_a_top_up_ends_when_full_or_unplugged(self):
        out = node('''const m = require(process.argv[1]);
const dev = (p, s) => ({isPresent: true, percentage: p, state: s});
console.log(JSON.stringify([
  m.topUpOn("limit=on\\ntop-up=on\\nadapter-only=off\\nend=60\\n"), m.topUpOn("limit=on\\ntop-up=off\\n"), m.topUpOn(""),
  m.shouldEndTopUp(true, dev(0.9, 1), false, 4), m.shouldEndTopUp(true, dev(0.9, 1), true, 4),
  m.shouldEndTopUp(true, dev(1, 1), false, 4), m.shouldEndTopUp(true, dev(0.99, 4), false, 4),
  m.shouldEndTopUp(false, dev(1, 4), true, 4)]))''', BATTERY_MODEL)
        self.assertEqual(out, '[true,false,false,false,true,true,true,false]')

    def test_no_design_draft_state_is_read(self):
        for page in ('PowerPage.qml', 'WifiPage.qml', 'WifiOtherPage.qml'):
            text = (SETTINGS / page).read_text()
            self.assertNotIn('omarchy-settings-draft', text, page)
            self.assertNotRegex(text, re.compile(r'\bDRAFT\b'), page)
