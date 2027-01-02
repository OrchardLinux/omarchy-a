"""ci/supported-devices: the README's device lists come from orchard's compatibility table."""
import contextlib
import io
import json
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
loader = SourceFileLoader('ci_supported_devices', str(ROOT / 'ci/supported-devices'))
supported = module_from_spec(spec_from_loader('ci_supported_devices', loader))
loader.exec_module(supported)

TABLE = """# Device compatibility

## Does my device work?

| Device | Chip | Installs | GPU | Touch | Tested by |
| --- | --- | --- | --- | --- | --- |
| iPad Air (Cellular) | A7 | ✅ | ❌ | ✅ | – |
| iPad Air (Wi-Fi) | A7 | ✅ | ❌ | ✅ | – |
| iPad mini 3 (Wi-Fi) | A7 | 🤔 | ❌ | 🤔 | – |
| iPad 5 (Wi-Fi) | A9, TSMC | ✅ | ✅ | ✅ | – |
| iPhone 6s Plus | A9, Samsung | ✅ | ✅ | ✅ | – |
| iPad Pro 2 (12.9-inch, Wi-Fi) | A10X | ✅ | ❌ | ✅ | – |
| Galaxy S5 (SM-G900F) | MSM8974 Pro | ✅ | ✅ | ✅ | – |
| Fire HD 8 / HD 8 Plus (2020) | MT8168 | 🤔 | ❌ | ✅ | – |

Not working on any device yet: cameras.

## Chips

| Chip | SoC |
| --- | --- |
| A5 | S5L8940X |
| A13 | T8030 |
| MT8168 | MT8168 |
"""


class SupportedDevices(unittest.TestCase):
    def test_linked_device_names_are_named_plainly(self):
        table = TABLE.replace('| iPad Air (Wi-Fi) |', '| [iPad Air (Wi-Fi)](devices/j71.md) |')
        self.assertIn(('iPad Air (Wi-Fi)', 'A7', '✅', '❌'), list(supported.rows(table)))

    def test_model_drops_the_variant_only(self):
        self.assertEqual(supported.model('iPad Air (Wi-Fi)'), 'iPad Air')
        self.assertEqual(supported.model('iPad Pro 2 (12.9-inch, Wi-Fi)'), 'iPad Pro 2 (12.9-inch)')
        self.assertEqual(supported.model('iPhone XR'), 'iPhone XR')

    def test_block_lists_confirmed_chips_models_and_gpu(self):
        block = supported.block(TABLE)
        self.assertIn('**For the whole Apple A-series platform, A5 to A13.** Installs confirmed on A7, A9 and A10X.', block)
        self.assertIn('**Installed and running on** the iPad Air, iPad 5, iPhone 6s Plus and iPad Pro 2 (12.9-inch).', block)
        self.assertIn('**Also installs on** the Galaxy S5 (SM-G900F).', block)
        self.assertIn('**Fully GPU-accelerated desktop on** the iPad 5, iPhone 6s Plus and Galaxy S5 (SM-G900F).', block)
        self.assertNotIn('mini 3', block)
        self.assertNotIn('Fire HD 8', block)
        self.assertNotIn('MT8168', block)

    def test_check_fails_until_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            table, readme = Path(tmp) / 'compatibility.md', Path(tmp) / 'README.md'
            table.write_text(TABLE, encoding='utf-8')
            readme.write_text(f'# A\n\n{supported.START}\nold\n{supported.END}\n\nRest.\n', encoding='utf-8')
            argv = ['--table', str(table), '--readme', str(readme)]
            self.assertEqual(supported.main(['check', *argv]), 1)
            self.assertEqual(supported.main(['write', *argv]), 0)
            self.assertEqual(supported.main(['check', *argv]), 0)
            self.assertTrue(readme.read_text(encoding='utf-8').endswith(f'{supported.END}\n\nRest.\n'))

    def test_descriptions_name_the_range_and_set_only_what_differs(self):
        calls = []

        def gh(argv, **_):
            calls.append(argv)
            current = supported.DESCRIPTIONS['tools'].format(lowest='A5', highest='A13') if argv[-1].endswith('/tools') else 'old'
            return type('Done', (), {'stdout': json.dumps({'description': current})})()

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(supported.descriptions(TABLE, True, gh=gh), 0)
        patched = [argv for argv in calls if 'PATCH' in argv]
        self.assertEqual([argv[4] for argv in patched], ['orgs/OrchardLinux', 'repos/OrchardLinux/omarchy-a', 'repos/OrchardLinux/orchard'])
        self.assertIn('from A5 to A13.', patched[0][-1])

    def test_a_platform_block_gets_the_range(self):
        readme = f'# Tools\n\n{supported.PLATFORM_START}\n{supported.PLATFORM_END}\n'
        self.assertIn('from A5 to A13.', supported.replaced(readme, TABLE))
        self.assertNotIn(supported.START, supported.replaced(readme, TABLE))

    def test_non_apple_installs_do_not_join_the_apple_chip_range(self):
        block = supported.block(TABLE)
        self.assertNotIn('MSM8974', block)
        self.assertNotIn('MT8168', block)
        without_galaxy = supported.block(TABLE.replace(
            '| Galaxy S5 (SM-G900F) | MSM8974 Pro | ✅ |',
            '| Galaxy S5 (SM-G900F) | MSM8974 Pro | 🤔 |'))
        self.assertNotIn('**Also installs on**', without_galaxy)

    def test_builds_only_warn_and_an_hourly_workflow_proposes_the_block(self):
        build = (ROOT / '.github/workflows/build.yml').read_text()
        self.assertIn('python3 ci/supported-devices check ||\n            echo "::warning ', build)
        bot = (ROOT / '.github/workflows/supported-devices.yml').read_text()
        self.assertIn("cron: '41 * * * *'", bot)
        self.assertIn('workflow_dispatch:', bot)
        self.assertIn('python3 ci/supported-devices write', bot)
        self.assertIn('BRANCH: bot/supported-devices', bot)
        self.assertIn('pull-requests: write', bot)
        # Auto-merge is asked for, and its absence is no failure.
        self.assertIn('gh pr merge "$BRANCH" --auto --merge ||', bot)

    def test_the_readme_matches_its_block_format(self):
        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        self.assertEqual(readme.count(supported.START), 1)
        self.assertEqual(readme.count(supported.END), 1)


if __name__ == '__main__':
    unittest.main()
