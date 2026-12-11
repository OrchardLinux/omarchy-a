from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


PROJECT = Path(__file__).resolve().parents[1]
SOURCE = PROJECT / 'desktop/configuration/nightlight-overlay.c'
PROTO_DIR = PROJECT / 'desktop/configuration/protocols'

HARNESS = r'''
#include "nightlight-overlay.c"

#include <assert.h>

int main(void)
{
	uint32_t px = 0;

	/* Premultiplied ARGB8888: rgba(255, 133, 26, 41) */
	assert(premul_argb8888(255, 133, 26, 41) == 0x29291504U);
	assert(premul_argb8888(255, 255, 255, 0) == 0x00000000U);
	assert(premul_argb8888(255, 128, 0, 255) == 0xffFF8000U);

	assert(parse_rgba_arg("255,133,26,41", &px));
	assert(px == 0x29291504U);
	assert(!parse_rgba_arg("256,0,0,41", &px));
	assert(!parse_rgba_arg("255,133,26", &px));
	assert(!parse_rgba_arg("255,133,26,41,extra", &px));
	assert(!parse_rgba_arg("", &px));
	assert(!parse_rgba_arg(NULL, &px));
	return 0;
}
'''


@unittest.skipUnless(shutil.which('cc') and shutil.which('wayland-scanner'),
                     'cc and wayland-scanner are required')
class NightLightOverlayTests(unittest.TestCase):
    def test_c_color_parsing_and_premul(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            for name in ('viewporter', 'wlr-layer-shell-unstable-v1'):
                subprocess.run(
                    ['wayland-scanner', 'client-header',
                     str(PROTO_DIR / f'{name}.xml'),
                     str(t / f'{name}-client-protocol.h')],
                    check=True,
                )
            harness = t / 'test_nightlight.c'
            binary = t / 'test_nightlight'
            harness.write_text(HARNESS)
            subprocess.run(
                ['cc', '-O2', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-std=c99',
                 '-DNIGHTLIGHT_TEST', '-I', str(SOURCE.parent), '-I', str(t),
                 str(harness), '-o', str(binary)],
                check=True,
            )
            subprocess.run([str(binary)], check=True)

    def test_makefile_builds_nightlight_overlay(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(
                ['make', '-C', str(PROJECT), f'BUILD={tmp}', f'{tmp}/omarchy-nightlight-overlay'],
                check=True,
            )
            self.assertTrue((Path(tmp) / 'omarchy-nightlight-overlay').is_file())

    def test_package_installs_helper_and_shell_owns_state(self):
        from package_tree import system_files
        files = system_files()
        self.assertEqual(files['usr/libexec/omarchy-nightlight-overlay'][1], 0o755)
        shell_qml = (PROJECT / 'desktop/shell/shell/shell.qml').read_text()
        self.assertIn('property bool nightLightOn', shell_qml)
        self.assertIn('/usr/libexec/omarchy-nightlight-overlay', shell_qml)
        cc_qml = (PROJECT / 'desktop/shell/shell/controlcenter/ControlCenter.qml').read_text()
        self.assertIn('shell.nightLightOn', cc_qml)
        self.assertNotIn('omarchy-nightlight', cc_qml)
