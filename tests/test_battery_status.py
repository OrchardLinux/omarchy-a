"""Battery status script formatting and single shared shell poller."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'desktop/shell/bin/omarchy-battery-status'
COMMONS = ROOT / 'desktop/shell/shell/Commons'
POWER_STATUS = ROOT / 'desktop/shell/shell/plugins/panels/power/Status.qml'


def write_supply(base: Path, name: str, **attrs: str) -> None:
    d = base / name
    d.mkdir(parents=True, exist_ok=True)
    for k, v in attrs.items():
        (d / k).write_text(f'{v}\n', encoding='utf-8')


class BatteryStatusScript(unittest.TestCase):
    def run_script(self, base: Path, *, empty_path: bool = False) -> str:
        env = dict(os.environ, OMARCHY_POWER_SUPPLY_PATH=str(base))
        if empty_path:
            # Verify the script needs no external tools (like awk) at all.
            env['PATH'] = ''
        proc = subprocess.run(
            ['/bin/bash', str(SCRIPT), '--shell'],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        return proc.stdout

    def test_current_and_voltage_without_external_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_supply(
                base, 'battery',
                type='Battery', present='1', capacity='42',
                cycle_count='548', current_now='-203000', voltage_now='3882000',
                energy_full='6850000',
            )
            write_supply(base, 'usb', type='USB', online='1')
            out = self.run_script(base, empty_path=True)
        self.assertEqual(
            out,
            'percentage\t42%\n'
            'external_power\tconnected\n'
            'size\t6.9Wh\n'
            'cycles\t548\n'
            'rate\t0.8W\n',
        )

    def test_power_now_and_disconnected_charger(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_supply(
                base, 'battery',
                type='Battery', present='1', capacity='73',
                power_now='-13140000',
            )
            write_supply(base, 'usb', type='USB', online='0')
            out = self.run_script(base, empty_path=True)
        self.assertEqual(
            out,
            'percentage\t73%\n'
            'external_power\tdisconnected\n'
            'rate\t13.1W\n',
        )

    def test_leading_zeros_do_not_trigger_octal_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_supply(
                base, 'battery',
                type='Battery', present='1', capacity='50',
                current_now='-0080000', voltage_now='03800000',
            )
            out = self.run_script(base, empty_path=True)
        self.assertIn('rate\t0.3W\n', out)


class SharedBatteryPoller(unittest.TestCase):
    def test_status_delegates_to_commons_singleton(self):
        qmldir = (COMMONS / 'qmldir').read_text(encoding='utf-8')
        self.assertIn('singleton BatteryStatus 1.0 BatteryStatus.qml', qmldir)

        status_qml = POWER_STATUS.read_text(encoding='utf-8')
        self.assertIn('Commons.BatteryStatus', status_qml)
        self.assertNotIn('Process {', status_qml)
        self.assertNotIn('Timer {', status_qml)

        singleton_qml = (COMMONS / 'BatteryStatus.qml').read_text(encoding='utf-8')
        self.assertIn('pragma Singleton', singleton_qml)
        self.assertIn('udevadm', singleton_qml)
        self.assertIn('--subsystem-match=power_supply', singleton_qml)
        self.assertIn('onOnBatteryChanged', singleton_qml)
        self.assertIn('udevEvents.running ? 15000 : 2000', singleton_qml)
        self.assertIn('refreshPending', singleton_qml)


if __name__ == '__main__':
    unittest.main()
