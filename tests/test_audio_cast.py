"""AirPlay (RAOP) discovery, Chromecast audio bridge, and optional incoming receiver controls."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
OVERLAY = PROJECT / 'system/overlay'
RAOP_CONF = OVERLAY / 'etc/pipewire/pipewire.conf.d/85-omarchy-raop-discover.conf'
SHAIRPORT_CONF = OVERLAY / 'etc/shairport-sync.conf.omarchy'
BRIDGE = OVERLAY / 'usr/libexec/omarchy-cast-bridge.py'
BRIDGE_UNIT = OVERLAY / 'usr/lib/systemd/user/omarchy-cast-bridge.service'
AIRPLAY_UNIT = OVERLAY / 'usr/lib/systemd/user/omarchy-airplay-receiver.service'
CAST_RX_UNIT = OVERLAY / 'usr/lib/systemd/user/omarchy-cast-receiver.service'
RECEIVER_CTL = PROJECT / 'desktop/shell/bin/omarchy-audio-receiver-ctl'


class CastBridgeTests(unittest.TestCase):
    def test_cast_bridge_self_test_passes(self):
        result = subprocess.run([sys.executable, str(BRIDGE), '--self-test'],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('ALL 5 CHECKS PASSED', result.stdout + result.stderr)


class ReceiverCtlTests(unittest.TestCase):
    def test_receiver_ctl_syntax_and_status_json(self):
        syntax = subprocess.run(['bash', '-n', str(RECEIVER_CTL)], capture_output=True, text=True)
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            conf = root / 'shairport-sync.conf.omarchy'
            conf.write_text('general = {\n    name = "Living Room Tablet";\n};\n')
            env = {
                **os.environ,
                'OMARCHY_AUDIO_UID': str(os.getuid()),
                'OMARCHY_AUDIO_HOME': str(root),
                'XDG_RUNTIME_DIR': str(root / 'run'),
                'OMARCHY_AUDIO_SYS_STATE_FILE': str(root / 'sys.enabled'),
                'OMARCHY_AUDIO_USER_STATE_DIR': str(root / 'state'),
                'OMARCHY_SHAIRPORT_CONF': str(conf),
                'OMARCHY_SHAIRPORT_BIN': str(root / 'missing-shairport'),
                'OMARCHY_GMEDIARENDER_BIN': str(root / 'missing-gmediarender'),
            }
            res = subprocess.run(['bash', str(RECEIVER_CTL), 'status', '--json'],
                                 env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            payload = json.loads(res.stdout)
            self.assertEqual(payload, {
                'status': 'disabled',
                'enabled': False,
                'airplay': 'unavailable',
                'cast': 'unavailable',
                'name': 'Living Room Tablet',
            })


class ConfigAndPackagingTests(unittest.TestCase):
    def test_raop_discover_config_prevents_loopback_and_keeps_low_priority(self):
        conf = RAOP_CONF.read_text()
        self.assertIn('libpipewire-module-raop-discover', conf)
        self.assertIn('flags = [ ifexists nofail ]', conf)
        self.assertIn('raop.discover-local = false', conf)
        self.assertIn('priority.session = 500', conf)
        self.assertIn('node.pause-on-idle = true', conf)

    def test_units_and_permissions_match_package_layout(self):
        self.assertTrue(os.access(BRIDGE, os.X_OK))
        self.assertTrue(os.access(RECEIVER_CTL, os.X_OK))
        bridge_unit = BRIDGE_UNIT.read_text()
        self.assertIn('ExecStart=/usr/bin/python3 -u /usr/libexec/omarchy-cast-bridge.py', bridge_unit)
        self.assertNotIn('/usr/local/', bridge_unit)
        self.assertIn('ConditionPathExists=/usr/bin/shairport-sync', AIRPLAY_UNIT.read_text())
        self.assertIn('ConditionPathExists=/usr/bin/gmediarender', CAST_RX_UNIT.read_text())
        self.assertIn('output_backend = "pw";', SHAIRPORT_CONF.read_text())

        sys.path.insert(0, str(PROJECT / 'tests'))
        from package_tree import system_files
        files = system_files()
        self.assertEqual(files['usr/libexec/omarchy-cast-bridge.py'][1], 0o755)
        self.assertEqual(files['etc/pipewire/pipewire.conf.d/85-omarchy-raop-discover.conf'][1], 0o644)
        self.assertEqual(files['etc/shairport-sync.conf.omarchy'][1], 0o644)
        self.assertEqual(files['usr/lib/systemd/user/omarchy-cast-bridge.service'][1], 0o644)
        self.assertEqual(files['usr/lib/systemd/user/omarchy-airplay-receiver.service'][1], 0o644)
        self.assertEqual(files['usr/lib/systemd/user/omarchy-cast-receiver.service'][1], 0o644)


if __name__ == '__main__':
    unittest.main()
