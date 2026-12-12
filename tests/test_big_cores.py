"""The kernel's unbound work, the display's frame copy among it, runs on the fastest cores."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / 'system/overlay/usr/lib/omarchy-a/big-cores-workqueue'
UNIT = PROJECT / 'system/overlay/usr/lib/systemd/system/omarchy-big-cores.service'


class BigCores(unittest.TestCase):
    def run_script(self, capacities, offline=()):
        """The mask written for CPUs with these capacities, or None if none was."""
        with tempfile.TemporaryDirectory() as root:
            sys = Path(root)
            mask = sys / 'devices/virtual/workqueue/cpumask'
            mask.parent.mkdir(parents=True)
            mask.write_text('unchanged')
            for n, capacity in enumerate(capacities):
                cpu = sys / f'devices/system/cpu/cpu{n}'
                cpu.mkdir(parents=True)
                if capacity is not None:
                    (cpu / 'cpu_capacity').write_text(f'{capacity}\n')
                (cpu / 'online').write_text('0\n' if n in offline else '1\n')
            subprocess.run([str(SCRIPT)], check=True, env={**os.environ, 'SYS': str(sys)})
            written = mask.read_text().strip()
            return None if written == 'unchanged' else written

    def test_an_a11_runs_it_on_its_two_big_cores(self):
        self.assertEqual(self.run_script([431] * 4 + [1024] * 2), '00000030')

    def test_equal_cores_are_left_alone(self):
        self.assertIsNone(self.run_script([1024] * 4))
        self.assertIsNone(self.run_script([None] * 2))

    def test_more_than_32_cpus_are_written_in_32_bit_groups(self):
        self.assertEqual(self.run_script([512] * 32 + [1024] * 4), '0000000f,00000000')

    def test_an_offline_big_core_is_chosen_for_when_it_comes_online(self):
        self.assertEqual(self.run_script([431, 431, 1024, 1024], offline=(3,)), '0000000c')

    def test_the_unit_is_enabled_on_images_and_on_installed_tablets(self):
        self.assertTrue(os.access(SCRIPT, os.X_OK))
        self.assertIn('ExecStart=/usr/lib/omarchy-a/big-cores-workqueue', UNIT.read_text())
        self.assertIn("'omarchy-big-cores.service'", (PROJECT / 'release/public_root.py').read_text())
        install = (PROJECT / 'system/overlay/usr/lib/omarchy-a/package-install').read_text()
        self.assertIn('systemctl enable --now omarchy-big-cores.service', install)


if __name__ == '__main__':
    unittest.main()
