"""Low-RAM boards (< 1.5 GiB MemTotal) run qs on Qt software backend."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
AUTOSTART = ROOT / 'desktop/shell/default/labwc/autostart'


class QsSoftwareLowRamTests(unittest.TestCase):
    def eval_qs_env(self, memtotal_kb: int) -> dict[str, str]:
        text = AUTOSTART.read_text(encoding='utf-8')
        lines = text.splitlines()
        start = next(i for i, l in enumerate(lines) if l.startswith('qs_env=('))
        end = next(i for i, l in enumerate(lines[start:], start) if 'qs -p ' in l)
        snippet = '\n'.join(lines[start:end]) + '\nenv "${qs_env[@]}" env\n'
        with tempfile.TemporaryDirectory() as tmp:
            meminfo = Path(tmp) / 'meminfo'
            meminfo.write_text(f'MemTotal:       {memtotal_kb} kB\n', encoding='utf-8')
            env = {
                'PATH': os.environ['PATH'],
                'OMARCHY_MEMINFO_PATH': str(meminfo),
                'MESA_LOADER_DRIVER_OVERRIDE': 'zink',
                'QSG_NO_DEPTH_BUFFER': '1',
                'QSG_NO_STENCIL_BUFFER': '1',
            }
            out = subprocess.run(['bash', '-c', snippet], env=env, capture_output=True, text=True, check=True).stdout
        return dict(line.split('=', 1) for line in out.splitlines() if '=' in line)

    def test_1gb_board_uses_software_backend_without_zink(self):
        env = self.eval_qs_env(971140)
        self.assertEqual(env.get('QT_QUICK_BACKEND'), 'software')
        self.assertNotIn('MESA_LOADER_DRIVER_OVERRIDE', env)
        self.assertNotIn('QSG_NO_DEPTH_BUFFER', env)
        self.assertNotIn('QSG_NO_STENCIL_BUFFER', env)

    def test_2gb_board_keeps_gpu_backend(self):
        env = self.eval_qs_env(1990000)
        self.assertNotIn('QT_QUICK_BACKEND', env)
        self.assertEqual(env.get('MESA_LOADER_DRIVER_OVERRIDE'), 'zink')
        self.assertEqual(env.get('QSG_NO_DEPTH_BUFFER'), '1')


if __name__ == '__main__':
    unittest.main()
