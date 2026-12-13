"""Tests for adaptive idle refresh-rate selection and teardown safety."""

import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
MODEL = PROJECT / 'desktop/shell/shell/plugins/services/idle/IdleModel.js'
SERVICE = PROJECT / 'desktop/shell/shell/plugins/services/idle/Service.qml'


def eval_js(expr, *args):
    script = f'const m = require(process.argv[1]); console.log(JSON.stringify({expr}));'
    res = subprocess.run(
        ['node', '-e', script, str(MODEL), *(json.dumps(a) for a in args)],
        capture_output=True, text=True, check=True,
    )
    return json.loads(res.stdout)


def extract_teardown_script():
    text = SERVICE.read_text()
    m = re.search(r'var script =\n((?:\s+"[^"]*"(?:\s*\+)?\n)+)', text)
    assert m, 'teardown script not found in Service.qml'
    parts = re.findall(r'"((?:[^"\\]|\\.)*)"', m.group(1))
    return ''.join(bytes(p, 'utf-8').decode('unicode_escape') for p in parts)


@unittest.skipUnless(shutil.which('node'), 'node not installed')
class IdleRefreshModelTests(unittest.TestCase):
    def test_promotion_panel_lowers_from_60_or_120_to_24(self):
        for current_hz in (60.0, 120.0):
            outputs = [{
                'name': 'Unknown-1',
                'enabled': True,
                'modes': [
                    {'width': 1668, 'height': 2224, 'refresh': 60.0, 'current': current_hz == 60.0},
                    {'width': 1668, 'height': 2224, 'refresh': 120.0, 'current': current_hz == 120.0},
                    {'width': 1668, 'height': 2224, 'refresh': 48.0, 'current': False},
                    {'width': 1668, 'height': 2224, 'refresh': 30.0, 'current': False},
                    {'width': 1668, 'height': 2224, 'refresh': 24.0, 'current': False},
                ],
            }]
            plan = eval_js('m.selectIdleRefreshPlan(JSON.parse(process.argv[2]))', outputs)
            self.assertTrue(plan['valid'])
            self.assertTrue(plan['supported'])
            self.assertTrue(plan['mediaSupported'])
            self.assertEqual(plan['output'], 'Unknown-1')
            self.assertEqual(plan['activeMode'], f'1668x2224@{int(current_hz)}Hz')
            self.assertEqual(plan['idleMode'], '1668x2224@24Hz')
            self.assertEqual(plan['mediaMode'], '1668x2224@30Hz')

    def test_media_tier_requires_30hz_or_higher_and_switches_tiers_cleanly(self):
        # 60 / 24 Hz panel has no >= 30 Hz lower mode -> mediaMode is empty so video stays at 60 Hz.
        two_mode = [{
            'name': 'Unknown-1',
            'enabled': True,
            'modes': [
                {'width': 1668, 'height': 2224, 'refresh': 60.0, 'current': True},
                {'width': 1668, 'height': 2224, 'refresh': 24.0, 'current': False},
            ],
        }]
        plan = eval_js('m.selectIdleRefreshPlan(JSON.parse(process.argv[2]))', two_mode)
        self.assertTrue(plan['supported'])
        self.assertFalse(plan['mediaSupported'])
        self.assertEqual(plan['idleMode'], '1668x2224@24Hz')
        self.assertEqual(plan['mediaMode'], '')

        # ProMotion panel lowered to 24 Hz transitioning to media tier switches to 30 Hz against saved 60 Hz.
        promo_at_24 = [{
            'name': 'Unknown-1',
            'enabled': True,
            'modes': [
                {'width': 1668, 'height': 2224, 'refresh': 60.0, 'current': False},
                {'width': 1668, 'height': 2224, 'refresh': 30.0, 'current': False},
                {'width': 1668, 'height': 2224, 'refresh': 24.0, 'current': True},
            ],
        }]
        self.assertEqual(
            eval_js('m.selectRefreshTierMode(JSON.parse(process.argv[2]), "Unknown-1", 60, "media")', promo_at_24),
            '1668x2224@30Hz',
        )
        self.assertEqual(
            eval_js('m.selectRefreshTierMode(JSON.parse(process.argv[2]), "Unknown-1", 60, "idle")', promo_at_24),
            '1668x2224@24Hz',
        )
        # 60 / 24 Hz panel lowered to 24 Hz transitioning to media tier returns "" so caller restores 60 Hz.
        two_at_24 = [{
            'name': 'Unknown-1',
            'enabled': True,
            'modes': [
                {'width': 1668, 'height': 2224, 'refresh': 60.0, 'current': False},
                {'width': 1668, 'height': 2224, 'refresh': 24.0, 'current': True},
            ],
        }]
        self.assertEqual(
            eval_js('m.selectRefreshTierMode(JSON.parse(process.argv[2]), "Unknown-1", 60, "media")', two_at_24),
            '',
        )

    def test_already_at_lowest_mode_stays_supported_but_does_not_switch(self):
        outputs = [{
            'name': 'DSI-1',
            'enabled': True,
            'modes': [
                {'width': 1668, 'height': 2224, 'refresh': 60.0, 'current': False},
                {'width': 1668, 'height': 2224, 'refresh': 24.0, 'current': True},
            ],
        }]
        plan = eval_js('m.selectIdleRefreshPlan(JSON.parse(process.argv[2]))', outputs)
        self.assertTrue(plan['valid'])
        self.assertTrue(plan['supported'])
        self.assertEqual(plan['idleMode'], '')

    def test_single_mode_panel_is_unsupported(self):
        outputs = [{
            'name': 'Unknown-1',
            'enabled': True,
            'modes': [
                {'width': 1536, 'height': 2048, 'refresh': 60.0, 'current': True},
            ],
        }]
        plan = eval_js('m.selectIdleRefreshPlan(JSON.parse(process.argv[2]))', outputs)
        self.assertTrue(plan['valid'])
        self.assertFalse(plan['supported'])
        self.assertEqual(plan['idleMode'], '')

    def test_scans_past_single_mode_internal_connector_to_find_multi_rate_panel(self):
        outputs = [
            {
                'name': 'DSI-1',
                'enabled': True,
                'modes': [{'width': 800, 'height': 600, 'refresh': 60.0, 'current': True}],
            },
            {
                'name': 'eDP-1',
                'enabled': True,
                'modes': [
                    {'width': 2560, 'height': 1600, 'refresh': 120.0, 'current': True},
                    {'width': 2560, 'height': 1600, 'refresh': 24.0, 'current': False},
                ],
            },
        ]
        plan = eval_js('m.selectIdleRefreshPlan(JSON.parse(process.argv[2]))', outputs)
        self.assertTrue(plan['valid'])
        self.assertTrue(plan['supported'])
        self.assertEqual(plan['output'], 'eDP-1')
        self.assertEqual(plan['idleMode'], '2560x1600@24Hz')

    def test_ignores_external_outputs_and_sub_24hz_or_other_resolutions(self):
        outputs = [
            {
                'name': 'HDMI-A-1',
                'enabled': True,
                'modes': [
                    {'width': 1920, 'height': 1080, 'refresh': 60.0, 'current': True},
                    {'width': 1920, 'height': 1080, 'refresh': 24.0, 'current': False},
                ],
            },
            {
                'name': 'eDP-1',
                'enabled': True,
                'modes': [
                    {'width': 2560, 'height': 1600, 'refresh': 59.998, 'current': True},
                    {'width': 2560, 'height': 1600, 'refresh': 47.952, 'current': False},
                    {'width': 2560, 'height': 1600, 'refresh': 10.0, 'current': False},
                    {'width': 1280, 'height': 800, 'refresh': 24.0, 'current': False},
                ],
            },
        ]
        plan = eval_js('m.selectIdleRefreshPlan(JSON.parse(process.argv[2]))', outputs)
        self.assertTrue(plan['valid'])
        self.assertTrue(plan['supported'])
        self.assertEqual(plan['output'], 'eDP-1')
        self.assertEqual(plan['activeMode'], '2560x1600@59.998Hz')
        self.assertEqual(plan['idleMode'], '2560x1600@47.952Hz')

    def test_invalid_or_empty_json_distinguishes_transient_absence(self):
        plan = eval_js('m.selectIdleRefreshPlan(JSON.parse(process.argv[2]))', 'not valid json')
        self.assertFalse(plan['valid'])
        self.assertFalse(plan['hasEnabledInternal'])
        self.assertFalse(plan['supported'])

        empty = eval_js('m.selectIdleRefreshPlan(JSON.parse(process.argv[2]))', [])
        self.assertTrue(empty['valid'])
        self.assertFalse(empty['hasEnabledInternal'])
        self.assertFalse(empty['supported'])

    def test_should_restore_only_when_output_still_holds_applied_idle_mode(self):
        at_24 = [{
            'name': 'Unknown-1',
            'enabled': True,
            'modes': [
                {'width': 1668, 'height': 2224, 'refresh': 120.0, 'current': False},
                {'width': 1668, 'height': 2224, 'refresh': 24.0, 'current': True},
            ],
        }]
        res = eval_js(
            'm.shouldRestoreIdleRefresh(JSON.parse(process.argv[2]), "Unknown-1", "1668x2224@24Hz")',
            at_24,
        )
        self.assertEqual(res, {'valid': True, 'outputPresent': True, 'restore': True, 'currentMode': '1668x2224@24Hz'})

        # User manually selected 48 Hz while idle -> output is present, preserve choice.
        at_48 = [{
            'name': 'Unknown-1',
            'enabled': True,
            'modes': [{'width': 1668, 'height': 2224, 'refresh': 48.0, 'current': True}],
        }]
        res2 = eval_js(
            'm.shouldRestoreIdleRefresh(JSON.parse(process.argv[2]), "Unknown-1", "1668x2224@24Hz")',
            at_48,
        )
        self.assertEqual(res2, {'valid': True, 'outputPresent': True, 'restore': False, 'currentMode': '1668x2224@48Hz'})

        # Temporarily absent or disabled output -> outputPresent=False so caller retains saved mode.
        disabled = [{'name': 'Unknown-1', 'enabled': False, 'modes': []}]
        self.assertEqual(
            eval_js('m.shouldRestoreIdleRefresh(JSON.parse(process.argv[2]), "Unknown-1", "1668x2224@24Hz")', disabled),
            {'valid': True, 'outputPresent': False, 'restore': False, 'currentMode': ''},
        )
        self.assertEqual(
            eval_js('m.shouldRestoreIdleRefresh(JSON.parse(process.argv[2]), "Unknown-1", "1668x2224@24Hz")', []),
            {'valid': True, 'outputPresent': False, 'restore': False, 'currentMode': ''},
        )
        self.assertEqual(
            eval_js('m.shouldRestoreIdleRefresh(JSON.parse(process.argv[2]), "Unknown-1", "1668x2224@24Hz")', 'bad'),
            {'valid': False, 'outputPresent': False, 'restore': False, 'currentMode': ''},
        )


class IdleRefreshTeardownTests(unittest.TestCase):
    def run_teardown(self, responses, output, idle_modes, saved_mode, inflight, apply_codes=(0,)):
        if isinstance(idle_modes, str):
            idle_modes = [idle_modes]
        script = extract_teardown_script()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            state_file = tmp_path / 'responses.json'
            codes_file = tmp_path / 'codes.json'
            calls_file = tmp_path / 'calls.log'
            state_file.write_text(json.dumps(responses))
            codes_file.write_text(json.dumps(list(apply_codes)))
            fake = tmp_path / 'wlr-randr'
            fake.write_text(
                '#!/usr/bin/env python3\n'
                'import json, sys\n'
                f'state = {str(state_file)!r}\n'
                f'codes = {str(codes_file)!r}\n'
                f'log = {str(calls_file)!r}\n'
                'if sys.argv[1:] == ["--json"]:\n'
                '  items = json.loads(open(state).read())\n'
                '  cur = items.pop(0) if len(items) > 1 else items[0]\n'
                '  open(state, "w").write(json.dumps(items))\n'
                '  print(json.dumps(cur))\n'
                'else:\n'
                '  with open(log, "a") as f: f.write(" ".join(sys.argv[1:]) + "\\n")\n'
                '  rc_list = json.loads(open(codes).read())\n'
                '  rc = rc_list.pop(0) if len(rc_list) > 1 else rc_list[0]\n'
                '  open(codes, "w").write(json.dumps(rc_list))\n'
                '  sys.exit(rc)\n'
            )
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
            env = dict(os.environ, PATH=f'{tmp}:{os.environ.get("PATH", "")}')
            subprocess.run(
                ['python3', '-c', script, output, saved_mode, '1' if inflight else '0', *idle_modes],
                env=env, check=True,
            )
            return calls_file.read_text().splitlines() if calls_file.exists() else []

    def test_teardown_restores_retries_failures_and_preserves_manual_mode(self):
        at_24 = [{'name': 'Unknown-1', 'enabled': True, 'modes': [{'width': 1668, 'height': 2224, 'refresh': 24.0, 'current': True}]}]
        at_48 = [{'name': 'Unknown-1', 'enabled': True, 'modes': [{'width': 1668, 'height': 2224, 'refresh': 48.0, 'current': True}]}]
        at_120 = [{'name': 'Unknown-1', 'enabled': True, 'modes': [{'width': 1668, 'height': 2224, 'refresh': 120.0, 'current': True}]}]

        # Normal lowered teardown -> restores saved 120 Hz.
        self.assertEqual(
            self.run_teardown([at_24], 'Unknown-1', '1668x2224@24Hz', '1668x2224@120Hz', False),
            ['--output Unknown-1 --mode 1668x2224@120Hz'],
        )
        # User manually switched to 48 Hz -> teardown preserves 48 Hz.
        self.assertEqual(
            self.run_teardown([at_48], 'Unknown-1', '1668x2224@24Hz', '1668x2224@120Hz', False),
            [],
        )
        # Teardown during an in-flight lower that lands on the second poll -> restores 120 Hz.
        self.assertEqual(
            self.run_teardown([at_120, at_24], 'Unknown-1', '1668x2224@24Hz', '1668x2224@120Hz', True),
            ['--output Unknown-1 --mode 1668x2224@120Hz'],
        )
        # Rejected restore retries and succeeds on the second attempt.
        self.assertEqual(
            self.run_teardown([at_24, at_24], 'Unknown-1', '1668x2224@24Hz', '1668x2224@120Hz', False, apply_codes=(1, 0)),
            [
                '--output Unknown-1 --mode 1668x2224@120Hz',
                '--output Unknown-1 --mode 1668x2224@120Hz',
            ],
        )
        # Rejected restore stops retrying if a manual 48 Hz switch happens before the retry.
        self.assertEqual(
            self.run_teardown([at_24, at_48], 'Unknown-1', '1668x2224@24Hz', '1668x2224@120Hz', False, apply_codes=(1, 0)),
            ['--output Unknown-1 --mode 1668x2224@120Hz'],
        )
        # Teardown during a 24 -> 30 Hz tier switch restores 120 Hz whether the
        # switch landed at 30 Hz, stayed at 24 Hz, or landed at 30 Hz right
        # after restoring from 24 Hz.
        at_30 = [{'name': 'Unknown-1', 'enabled': True, 'modes': [{'width': 1668, 'height': 2224, 'refresh': 30.0, 'current': True}]}]
        self.assertEqual(
            self.run_teardown([at_24, at_120], 'Unknown-1', ['1668x2224@24Hz', '1668x2224@30Hz'], '1668x2224@120Hz', True),
            ['--output Unknown-1 --mode 1668x2224@120Hz'],
        )
        self.assertEqual(
            self.run_teardown([at_24, at_30, at_120], 'Unknown-1', ['1668x2224@24Hz', '1668x2224@30Hz'], '1668x2224@120Hz', True),
            [
                '--output Unknown-1 --mode 1668x2224@120Hz',
                '--output Unknown-1 --mode 1668x2224@120Hz',
            ],
        )
        self.assertEqual(
            self.run_teardown([at_30, at_120], 'Unknown-1', ['1668x2224@24Hz', '1668x2224@30Hz'], '1668x2224@120Hz', True),
            ['--output Unknown-1 --mode 1668x2224@120Hz'],
        )
        self.assertEqual(
            self.run_teardown([at_48], 'Unknown-1', ['1668x2224@24Hz', '1668x2224@30Hz'], '1668x2224@120Hz', True),
            [],
        )

    def test_service_guards_rejected_lowers_and_screen_changes(self):
        text = SERVICE.read_text()
        self.assertIn('readonly property bool idleRefreshEnabled: idleEnabled && idleRefreshSupported && idleRefreshTimeoutSeconds > 0', text)
        self.assertIn('readonly property bool mediaRefreshAllowed:', text)
        self.assertIn('readonly property bool mediaRefreshEnabled: stayAwakeStateLoaded && idleRefreshSupported && idleRefreshTimeoutSeconds > 0 && mediaRefreshAllowed', text)
        self.assertIn('function retimeRefreshIdleMonitor()', text)
        self.assertIn('refreshIdleMonitorRearmTimer', text)
        self.assertIn('mediaRefreshIdleMonitorRearmTimer', text)
        self.assertIn('refreshLowerFailedThisIdle', text)
        self.assertIn('refreshManualOverrideThisIdle', text)
        self.assertIn('function onScreensChanged()', text)
        self.assertIn('respectInhibitors: true', text)
        self.assertIn('respectInhibitors: false', text)
        self.assertIn('shouldRestoreIdleRefresh', text)
        self.assertIn('selectRefreshTierMode', text)


if __name__ == '__main__':
    unittest.main()
