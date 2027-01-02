"""The login session picks the GPU and the video decoder from what the board has and a probe shows to work; software stays the default."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import unittest.mock

import sealed  # noqa: F401: keeps the intentional SIGSEGV from filing a crash report

PROJECT = Path(__file__).resolve().parents[1]
SESSION = PROJECT / 'desktop/configuration/login-session'
START, END = '# A board with a GPU', 'export PATH=/usr/local/bin:/usr/bin'


PROBE = '/usr/lib/omarchy-a/gpu-probe'
PASS = 'echo "GPU-PROBE PASS renderer=zink"'


def detection():
    """The hardware block of the session, reading a fake /sys, running a fake probe and printing what it exported."""
    text = SESSION.read_text()
    block = text[text.index(START):text.index(END)]
    assert PROBE in block and 'tick < 100' in block and '[[ -r /dev/dri/${gpu##*/} && -w /dev/dri/${gpu##*/} && -r $display && -w $display ]]' in block
    return block.replace('/sys/', '"$FAKE"/sys/').replace(PROBE, '"$FAKE"/gpu-probe').replace(
        '-e $gpu_icd', '-n ${ICD:-}').replace('tick < 100', 'tick < ${TICKS:-100}').replace(
        # udev's access to the device files: there unless a test names it late ($NODES_LATE ticks)
        '[[ -r /dev/dri/${gpu##*/} && -w /dev/dri/${gpu##*/} && -r $display && -w $display ]]', '{ (( dri_tick >= ${NODES_LATE:-0} )) && : > "$FAKE/dev-dri"; }')


class Session(unittest.TestCase):
    def run_session(self, devices, icd=True, probe=PASS, ticks=None, nodes_late=None, connectors=None,
                    **overrides):
        """devices: {sysfs class path: (device path, driver name[, devicetree compatible])}; probe: the probe's
        shell text, None for no probe; nodes_late: 0.1 s ticks before udev's device files appear;
        connectors: {DRM connector: its status}."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, (device, driver, *compatible) in devices.items():
                node = root / 'sys/class' / name
                node.mkdir(parents=True)
                target = root / 'sys/devices' / device
                (target / 'driver-dir' / driver).mkdir(parents=True, exist_ok=True)
                if compatible:
                    (target / 'of_node').mkdir(exist_ok=True)
                    (target / 'of_node/compatible').write_bytes(b''.join(c.encode() + b'\0' for c in compatible))
                if not (target / 'driver').exists():
                    (target / 'driver').symlink_to(target / 'driver-dir' / driver)
                (node / 'device').symlink_to(target)
            for name, status in (connectors or {}).items():
                connector = root / 'sys/class/drm' / name
                connector.mkdir()
                (connector / 'status').write_text(status + '\n')
            if probe is not None:
                (root / 'gpu-probe').write_text('#!/bin/sh\necho "$@" > "$FAKE/probe-args"\n'
                                                'env > "$FAKE/probe-env"\n' + probe + '\n')
                (root / 'gpu-probe').chmod(0o755)
            # The journal is a file here: the session's logger call lands in it.
            script = ('set -euo pipefail\nlogger() { shift 3; echo "$*" >> "$FAKE/journal"; }\n'
                      'export WLR_RENDERER=pixman LIBGL_ALWAYS_SOFTWARE=1\n' + detection() +
                      '\nenv | grep -E "^(WLR_|MESA_|PVR_|LIBGL_|LIBVA_|MOZ_|GSK_|GST_|QSG_RHI_|QSG_NO_VSYNC|OMARCHY_HW_)" | sort')
            env = {'PATH': os.environ['PATH'], 'FAKE': str(root), 'XDG_RUNTIME_DIR': str(root),
                   **({'ICD': '1'} if icd else {}), **({'TICKS': str(ticks)} if ticks else {}),
                   **({'NODES_LATE': str(nodes_late)} if nodes_late else {}), **overrides}
            result = subprocess.run(['bash', '-c', script], env=env, text=True, capture_output=True, check=True,
                                    timeout=30)
            read = lambda name: (root / name).read_text() if (root / name).exists() else None
            self.journal, self.probe_args, self.probe_env = read('journal'), read('probe-args'), read('probe-env')
            return dict(line.split('=', 1) for line in result.stdout.splitlines())

    GPU = {'drm/renderD128': ('soc/gpu', 'powervr'), 'drm/card0': ('soc/gpu', 'powervr'),
           'drm/card1': ('soc/display', 'apple-adbe'), 'drm/card1-eDP-1': ('soc/display/drm/card1', 'none')}
    DECODER = {'video4linux/video0': ('soc/video-codec', 'apple-vxd')}

    SOFTWARE = {'WLR_RENDERER': 'pixman', 'LIBGL_ALWAYS_SOFTWARE': '1'}

    def test_software_desktop_without_the_hardware(self):
        self.assertEqual(self.run_session({}), self.SOFTWARE)
        # A display controller alone, or another driver's render node, is no reason to leave pixman.
        self.assertEqual(self.run_session({'drm/card0': ('soc/display', 'apple-adbe'),
                                           'drm/renderD128': ('soc/other', 'other-gpu')}), self.SOFTWARE)
        # Such a board runs no probe and gets no journal line: nothing changes for it.
        self.assertEqual((self.probe_args, self.journal), (None, None))

    def test_software_desktop_when_the_image_cannot_test_the_gpu(self):
        # The kernel driver without this image's Vulkan driver cannot draw.
        self.assertEqual(self.run_session(self.GPU, icd=False), self.SOFTWARE)
        self.assertEqual(self.probe_args, None)
        self.assertIn('software desktop: this image has no Vulkan driver', self.journal)
        # Without the probe, or without a display card, nothing vouches for the GPU.
        self.assertEqual(self.run_session(self.GPU, probe=None), self.SOFTWARE)
        self.assertIn('software desktop: no display card or no gpu-probe', self.journal)
        gpu_only = {name: device for name, device in self.GPU.items() if not name.startswith('drm/card1')}
        self.assertEqual(self.run_session(gpu_only), self.SOFTWARE)
        self.assertEqual(self.probe_args, None)

    def test_probe_runs_as_the_desktop_would(self):
        env = self.run_session(self.GPU)
        self.assertEqual(self.probe_args.split(), ['/dev/dri/renderD128', '/dev/dri/card1'])
        probe_env = dict(line.split('=', 1) for line in self.probe_env.splitlines() if '=' in line)
        for name in ('WLR_RENDERER', 'WLR_RENDER_DRM_DEVICE', 'WLR_DRM_DEVICES', 'MESA_LOADER_DRIVER_OVERRIDE',
                     'PVR_I_WANT_A_BROKEN_VULKAN_DRIVER'):
            self.assertEqual(probe_env[name], env[name])
        self.assertNotIn('LIBGL_ALWAYS_SOFTWARE', probe_env)
        self.assertRegex(self.journal, r'^GPU desktop after \d+\.\d s: GPU-PROBE PASS renderer=zink\n$')

    def test_failed_probe_keeps_the_software_desktop(self):
        # Any board: the kernel driver is there, but drawing through it does not work in this boot.
        env = self.run_session(self.GPU, probe='echo "mesa: some warning"\n'
                                               'echo "GPU-PROBE FAIL: the display controller cannot import" >&2\nexit 1')
        self.assertEqual(env, self.SOFTWARE)
        self.assertEqual(self.journal, 'software desktop: GPU-PROBE FAIL: the display controller cannot import\n')
        # A probe that dies without a word (a crash in a driver) is a failure too.
        self.assertEqual(self.run_session(self.GPU, probe='kill -SEGV $$'), self.SOFTWARE)
        self.assertEqual(self.journal, 'software desktop: the GPU probe failed\n')

    def test_probe_that_never_ends_does_not_hold_the_login(self):
        # It ignores TERM and would run for a minute; the session moves on after its wait (0.3 s here).
        env = self.run_session(self.GPU, probe="trap '' TERM\nexec sleep 60", ticks=3)
        self.assertEqual(env, self.SOFTWARE)
        self.assertEqual(self.journal, 'software desktop: the GPU probe did not finish within 10 s\n')

    def test_gpu_desktop_opens_only_the_display_card(self):
        env = self.run_session(self.GPU)
        self.assertEqual(env['WLR_RENDERER'], 'gles2')
        self.assertEqual(env['WLR_RENDER_DRM_DEVICE'], '/dev/dri/renderD128')
        self.assertEqual(env['WLR_DRM_DEVICES'], '/dev/dri/card1')
        self.assertEqual(env['MESA_LOADER_DRIVER_OVERRIDE'], 'zink')
        self.assertEqual(env['MESA_DISK_CACHE_SINGLE_FILE'], '1')
        # Qt Quick draws on Mesa's PowerVR Vulkan directly, not on Zink's OpenGL,
        # and without Mesa's FIFO wait, which never ends for a window the compositor
        # hides (#643): Qt paces it by its frame callbacks.
        self.assertEqual(env['QSG_RHI_BACKEND'], 'vulkan')
        self.assertEqual(env['QSG_NO_VSYNC'], '1')
        self.assertNotIn('LIBGL_ALWAYS_SOFTWARE', env)
        self.assertNotIn('LIBVA_DRIVER_NAME', env)
        self.assertNotIn('MOZ_DISABLE_RDD_SANDBOX', env)

    def test_gpu_desktop_opens_the_card_with_a_connected_screen(self):
        # The iPad Pro 12.9" (4th generation): the panel and the external port are a card each.
        a12z = {'drm/renderD128': ('soc/gpu', 'agx'), 'drm/card0': ('soc/gpu', 'agx'),
                'drm/card1': ('soc/panel', 'apple-h11p'), 'drm/card2': ('soc/external', 'apple-dispext')}
        for panel, external, card in (
                ('connected', 'disconnected', 'card1'),
                ('connected', 'connected', 'card1'),
                ('disconnected', 'connected', 'card2'),
                # No screen known to be connected: the last display card, as with no status at all.
                ('disconnected', 'disconnected', 'card2'),
                ('unknown', 'unknown', 'card2')):
            with self.subTest(panel=panel, external=external):
                env = self.run_session(a12z, connectors={'card1-eDP-1': panel, 'card2-DP-1': external})
                self.assertEqual(self.probe_args.split(), ['/dev/dri/renderD128', f'/dev/dri/{card}'])
                self.assertEqual(env['WLR_DRM_DEVICES'], f'/dev/dri/{card}')

    def test_a12_desktop_draws_on_mesas_own_driver(self):
        # The iPhone XR: agx has a render node and a card without outputs; the screen is simpledrm's.
        a12 = {'drm/renderD128': ('soc/gpu', 'agx'), 'drm/card1': ('soc/gpu', 'agx'),
               'drm/card0': ('soc/framebuffer', 'simple-framebuffer')}
        env = self.run_session(a12, probe='echo "GPU-PROBE PASS renderer=Apple A12 (G11P 11)"')
        self.assertEqual(self.probe_args.split(), ['/dev/dri/renderD128', '/dev/dri/card0'])
        self.assertEqual(env['WLR_RENDERER'], 'gles2')
        self.assertEqual(env['WLR_RENDER_DRM_DEVICE'], '/dev/dri/renderD128')
        self.assertEqual(env['WLR_DRM_DEVICES'], '/dev/dri/card0')
        self.assertEqual(env['WLR_SCENE_DISABLE_DIRECT_SCANOUT'], '1')
        # asahi draws OpenGL itself: no Zink and none of the PowerVR driver's switches.
        for name in ('MESA_LOADER_DRIVER_OVERRIDE', 'PVR_I_WANT_A_BROKEN_VULKAN_DRIVER', 'GSK_RENDERER',
                     'LIBGL_ALWAYS_SOFTWARE'):
            self.assertNotIn(name, env)
        self.assertRegex(self.journal, r'^GPU desktop after \d+\.\d s: GPU-PROBE PASS renderer=Apple A12')

    def test_a11_desktop_draws_on_mesas_own_driver(self):
        # The iPhone 8, 8 Plus and X: a powervr device, but Mesa's asahi and Honeykrisp drive it, not Zink.
        a11 = {'drm/renderD128': ('soc/gpu', 'powervr', 'apple,t8015-gpu'), 'drm/card1': ('soc/gpu', 'powervr'),
               'drm/card0': ('soc/framebuffer', 'simple-framebuffer')}
        env = self.run_session(a11, probe='echo "GPU-PROBE PASS renderer=Apple A11 (G10P 10)"')
        self.assertEqual(self.probe_args.split(), ['/dev/dri/renderD128', '/dev/dri/card0'])
        probe_env = dict(line.split('=', 1) for line in self.probe_env.splitlines() if '=' in line)
        self.assertEqual((env['WLR_RENDERER'], env['WLR_DRM_DEVICES']), ('gles2', '/dev/dri/card0'))
        for name in ('MESA_LOADER_DRIVER_OVERRIDE', 'PVR_I_WANT_A_BROKEN_VULKAN_DRIVER', 'GSK_RENDERER',
                     'LIBGL_ALWAYS_SOFTWARE'):
            self.assertNotIn(name, env)
            self.assertNotIn(name, probe_env)
        # Mesa's own OpenGL here: not Qt's PowerVR Vulkan backend, and Qt's own OpenGL pacing.
        self.assertNotIn('QSG_RHI_BACKEND', env)
        self.assertNotIn('QSG_NO_VSYNC', env)
        # The A10 and older (another compatible, or none) keep Zink on powervr's Vulkan,
        # and Qt Quick draws on that Vulkan directly.
        a10 = {**a11, 'drm/renderD128': ('soc/gpu', 'powervr', 'apple,t8010-gpu')}
        self.assertEqual(self.run_session(a10)['MESA_LOADER_DRIVER_OVERRIDE'], 'zink')
        a10_env = self.run_session(a10)
        self.assertEqual((a10_env['QSG_RHI_BACKEND'], a10_env['QSG_NO_VSYNC']), ('vulkan', '1'))
        # A failing probe (the A11's read-back still black) keeps the software desktop, with the reason.
        env = self.run_session(a11, probe='echo "GPU-PROBE FAIL: drew green, read back 0,0,0" >&2\nexit 1')
        self.assertEqual(env, self.SOFTWARE)
        self.assertEqual(self.journal, 'software desktop: GPU-PROBE FAIL: drew green, read back 0,0,0\n')

    def test_probe_waits_for_udevs_device_files(self):
        # /dev/dri's files exist before udev lets the user open them: the probe runs once it can.
        probe = 'test -e "$FAKE/dev-dri" || { echo "GPU-PROBE FAIL: render >= 0 && kms >= 0" >&2; exit 1; }\n' + PASS
        self.run_session(self.GPU, probe=probe, nodes_late=5)
        self.assertEqual(self.probe_args.split(), ['/dev/dri/renderD128', '/dev/dri/card1'])
        self.assertRegex(self.journal, r'^GPU desktop after')

    SGX = {'drm/card0': ('soc/framebuffer', 'simple-framebuffer'),
           'drm/card1': ('soc/gpu', 'apple-sgx'), 'drm/renderD128': ('soc/gpu', 'apple-sgx'),
           'drm/card1-Unknown-1': ('soc/gpu/drm/card1', 'none')}

    def test_a5_desktop_opens_the_gpu_card_not_simpledrm(self):
        # simpledrm and apple-sgx are two cards on one screen; the software desktop opens apple-sgx's only.
        env = self.run_session(self.SGX, icd=False)
        self.assertEqual(env, {**self.SOFTWARE, 'WLR_DRM_DEVICES': '/dev/dri/card1'})
        self.assertIsNone(self.probe_args)
        self.assertIn('software desktop: this image has no OpenGL ES driver', self.journal)
        # A board with simpledrm alone leaves wlroots its own choice.
        self.assertEqual(self.run_session({'drm/card0': ('soc/framebuffer', 'simple-framebuffer')}), self.SOFTWARE)

    def test_sgx_draws_on_its_own_card(self):
        # The SGX543's card is its display and its GPU: the probe and Labwc use that card, Mesa's sgx draws
        # OpenGL ES itself (no Zink), and a failing probe keeps the software desktop on the same card.
        env = self.run_session(self.SGX, probe='echo "GPU-PROBE PASS renderer=PowerVR SGX543MP2"')
        self.assertEqual(self.probe_args.split(), ['/dev/dri/renderD128', '/dev/dri/card1'])
        self.assertEqual(env['WLR_RENDERER'], 'gles2')
        self.assertEqual(env['WLR_RENDER_DRM_DEVICE'], '/dev/dri/renderD128')
        self.assertEqual(env['WLR_DRM_DEVICES'], '/dev/dri/card1')
        # Qt Quick draws with OpenGL ES there: the SGX has no Vulkan.
        self.assertEqual(env['QSG_RHI_BACKEND'], 'opengl')
        self.assertNotIn('QSG_NO_VSYNC', env)
        for name in ('MESA_LOADER_DRIVER_OVERRIDE', 'PVR_I_WANT_A_BROKEN_VULKAN_DRIVER', 'GSK_RENDERER',
                     'LIBGL_ALWAYS_SOFTWARE'):
            self.assertNotIn(name, env)
        self.assertEqual(self.run_session(self.SGX, probe='exit 1'),
                         {**self.SOFTWARE, 'WLR_DRM_DEVICES': '/dev/dri/card1'})

    # The Galaxy S5: msm makes one card of the MDP5 display controller and the Adreno 330.
    MSM = {'drm/card0': ('soc/display-controller', 'msm_mdp'),
           'drm/renderD128': ('soc/display-controller', 'msm_mdp'),
           'drm/card0-DSI-1': ('soc/display-controller/drm/card0', 'none')}

    def test_adreno_draws_on_its_own_card(self):
        # freedreno draws OpenGL ES on msm's render node; the same card is the display, as on the SGX.
        env = self.run_session(self.MSM, probe='echo "GPU-PROBE PASS renderer=FD330"')
        self.assertEqual(self.probe_args.split(), ['/dev/dri/renderD128', '/dev/dri/card0'])
        self.assertEqual(env['WLR_RENDERER'], 'gles2')
        self.assertEqual(env['WLR_RENDER_DRM_DEVICE'], '/dev/dri/renderD128')
        self.assertEqual(env['WLR_DRM_DEVICES'], '/dev/dri/card0')
        self.assertEqual(env['QSG_RHI_BACKEND'], 'opengl')
        for name in ('MESA_LOADER_DRIVER_OVERRIDE', 'PVR_I_WANT_A_BROKEN_VULKAN_DRIVER', 'GSK_RENDERER',
                     'LIBGL_ALWAYS_SOFTWARE', 'WLR_SCENE_DISABLE_DIRECT_SCANOUT'):
            self.assertNotIn(name, env)
        self.assertRegex(self.journal, r'^GPU desktop after \d+\.\d s: GPU-PROBE PASS renderer=FD330')
        # The other Snapdragon display controllers (DPU, MDP4) are the same kind of card.
        dpu = {name: (device, 'msm_dpu' if driver == 'msm_mdp' else driver)
               for name, (device, driver) in self.MSM.items()}
        self.assertEqual(self.run_session(dpu)['WLR_DRM_DEVICES'], '/dev/dri/card0')
        # Without freedreno in the image, or with a failing probe: the software desktop.
        self.assertEqual(self.run_session(self.MSM, icd=False), self.SOFTWARE)
        self.assertIn('software desktop: this image has no OpenGL ES driver', self.journal)
        self.assertEqual(self.run_session(self.MSM, probe='exit 1'), self.SOFTWARE)

    # The Fire TV Stick (MT8127): lima's render node beside mediatek-drm's display card.
    LIMA = {'drm/renderD128': ('soc/gpu', 'lima'), 'drm/card0': ('soc/mmsys', 'mediatek-drm'),
            'drm/card0-HDMI-A-1': ('soc/mmsys/drm/card0', 'none')}

    def test_mali_draws_through_the_display_card(self):
        # Mesa's kmsro pairs lima with the display: Labwc and the probe render on the display's card, which
        # wlroots does when WLR_RENDER_DRM_DEVICE is not set (it takes render nodes only).
        env = self.run_session(self.LIMA, probe='echo "GPU-PROBE PASS renderer=Mali450"')
        self.assertEqual(self.probe_args.split(), ['/dev/dri/card0', '/dev/dri/card0'])
        self.assertEqual(env['WLR_RENDERER'], 'gles2')
        self.assertEqual(env['WLR_DRM_DEVICES'], '/dev/dri/card0')
        self.assertEqual(env['QSG_RHI_BACKEND'], 'opengl')
        for name in ('WLR_RENDER_DRM_DEVICE', 'MESA_LOADER_DRIVER_OVERRIDE', 'PVR_I_WANT_A_BROKEN_VULKAN_DRIVER',
                     'GSK_RENDERER', 'LIBGL_ALWAYS_SOFTWARE'):
            self.assertNotIn(name, env)
        probe_env = dict(line.split('=', 1) for line in self.probe_env.splitlines() if '=' in line)
        self.assertNotIn('WLR_RENDER_DRM_DEVICE', probe_env)
        self.assertEqual(probe_env['WLR_DRM_DEVICES'], '/dev/dri/card0')
        self.assertRegex(self.journal, r'^GPU desktop after \d+\.\d s: GPU-PROBE PASS renderer=Mali450')
        self.assertEqual(self.run_session(self.LIMA, icd=False), self.SOFTWARE)
        self.assertIn('software desktop: this image has no OpenGL ES driver', self.journal)

    # The Galaxy S6 (Exynos 7420): panfrost's render node beside the framebuffer the bootloader set up.
    PANFROST = {'drm/renderD128': ('soc/gpu', 'panfrost'), 'drm/card1': ('soc/gpu', 'panfrost'),
                'drm/card0': ('soc/framebuffer', 'simple-framebuffer')}

    def test_panfrost_draws_on_its_render_node(self):
        env = self.run_session(self.PANFROST, probe='echo "GPU-PROBE PASS renderer=Mali-T760"')
        self.assertEqual(self.probe_args.split(), ['/dev/dri/renderD128', '/dev/dri/card0'])
        self.assertEqual(env['WLR_RENDERER'], 'gles2')
        self.assertEqual(env['WLR_RENDER_DRM_DEVICE'], '/dev/dri/renderD128')
        self.assertEqual(env['WLR_DRM_DEVICES'], '/dev/dri/card0')
        self.assertEqual(env['WLR_SCENE_DISABLE_DIRECT_SCANOUT'], '1')
        self.assertEqual(env['QSG_RHI_BACKEND'], 'opengl')
        for name in ('MESA_LOADER_DRIVER_OVERRIDE', 'PVR_I_WANT_A_BROKEN_VULKAN_DRIVER', 'GSK_RENDERER',
                     'LIBGL_ALWAYS_SOFTWARE'):
            self.assertNotIn(name, env)
        self.assertEqual(self.run_session(self.PANFROST, icd=False), self.SOFTWARE)
        self.assertIn('software desktop: this image has no OpenGL ES driver', self.journal)

    def test_shell_animates_on_the_gui_thread_only(self):
        # Without vsync (QSG_NO_VSYNC on Vulkan) Qt paces what the GUI thread animates by the
        # window's frame callbacks; a render-thread Animator would redraw as fast as the GPU goes.
        import re
        shell = PROJECT / 'desktop/shell/shell'
        found = [f'{path.relative_to(shell)}: {match[0]}' for path in sorted(shell.rglob('*.qml'))
                 for match in re.finditer(r'\b(?:Opacity|Rotation|Scale|X|Y|Uniform)Animator\b', path.read_text())]
        self.assertEqual(found, [])

    def test_gtk_draws_with_vulkan_on_the_gpu_desktop(self):
        # A driver that offers LINEAR dma-bufs only would get GTK's GL renderer, which drew WebKit pages blank
        # on the A7: the GPU desktop names GTK's Vulkan renderer, and the software desktop leaves GTK's choice.
        self.assertEqual(self.run_session(self.GPU)['GSK_RENDERER'], 'vulkan')
        self.assertNotIn('GSK_RENDERER', self.run_session(self.GPU, probe='exit 1'))

    def test_passing_gpu_probe_is_cached_and_invalidates_on_driver_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / 'cache'
            with unittest.mock.patch.dict(os.environ, {'XDG_CACHE_HOME': str(cache_dir)}):
                # Re-run using a custom run_session env with XDG_CACHE_HOME passed through
                pass
            root = Path(tmp) / 'run1'
            dart = root / 'sys/module/apple_adbe_drm/parameters/dart_scanout'
            dart.parent.mkdir(parents=True)
            dart.write_text('Y\n')
            for name, (device, driver) in self.GPU.items():
                node = root / 'sys/class' / name
                node.mkdir(parents=True)
                target = root / 'sys/devices' / device
                (target / 'driver-dir' / driver).mkdir(parents=True, exist_ok=True)
                if not (target / 'driver').exists():
                    (target / 'driver').symlink_to(target / 'driver-dir' / driver)
                (node / 'device').symlink_to(target)
            (root / 'gpu-probe').write_text('#!/bin/sh\necho "$@" >> "$FAKE/probe-runs"\n' + PASS + '\n')
            (root / 'gpu-probe').chmod(0o755)
            script = ('set -euo pipefail\nlogger() { shift 3; echo "$*" >> "$FAKE/journal"; }\n'
                      'export WLR_RENDERER=pixman LIBGL_ALWAYS_SOFTWARE=1\n' + detection() +
                      '\nenv | grep -E "^(WLR_|MESA_|PVR_|LIBGL_|QSG_RHI_|QSG_NO_VSYNC)" | sort')
            env = {'PATH': os.environ['PATH'], 'FAKE': str(root), 'XDG_RUNTIME_DIR': str(root),
                   'XDG_CACHE_HOME': str(cache_dir), 'ICD': '1'}
            fresh = subprocess.run(['bash', '-c', script], env=env, text=True, capture_output=True, check=True,
                                   timeout=30).stdout
            self.assertEqual(len((root / 'probe-runs').read_text().splitlines()), 1)
            # Second boot with same drivers hits cache without re-running gpu-probe
            cached = subprocess.run(['bash', '-c', script], env=env, text=True, capture_output=True, check=True,
                                    timeout=30).stdout
            self.assertEqual(len((root / 'probe-runs').read_text().splitlines()), 1)
            self.assertIn('GPU desktop (cached):', (root / 'journal').read_text())
            # The cached desktop is the probed one, Qt's Vulkan pacing included.
            self.assertEqual(cached, fresh)
            self.assertIn('QSG_NO_VSYNC=1\n', cached)
            def login(**extra):
                subprocess.run(['bash', '-c', script], env={**env, **extra}, text=True,
                               capture_output=True, check=True, timeout=30)
                return len((root / 'probe-runs').read_text().splitlines())

            for count, name in enumerate(('VK_DRIVER_FILES', 'VK_ICD_FILENAMES', 'VK_ADD_DRIVER_FILES'), 2):
                self.assertEqual(login(**{name: '/tmp/test.json'}), count)
            self.assertEqual(login(), 4)
            dart.write_text('N\n')
            self.assertEqual(login(), 5)
            self.assertEqual(login(), 5)
            dart.unlink()
            self.assertEqual(login(), 6)
            self.assertEqual(login(), 7)
            # Changing the display driver invalidates the cache and re-runs gpu-probe
            disp_target = root / 'sys/devices/soc/display'
            (disp_target / 'driver').unlink()
            (disp_target / 'driver-dir/simple-framebuffer').mkdir(parents=True, exist_ok=True)
            (disp_target / 'driver').symlink_to(disp_target / 'driver-dir/simple-framebuffer')
            subprocess.run(['bash', '-c', script], env=env, text=True, capture_output=True, check=True, timeout=30)
            self.assertEqual(len((root / 'probe-runs').read_text().splitlines()), 8)

    def test_decoder_without_gpu_keeps_firefox_sandboxed(self):
        # A software desktop: VA-API applications get the decoder, Firefox (software-drawn) keeps its sandbox.
        env = self.run_session(self.DECODER)
        self.assertIn('v4l2slh264dec:MAX', env['GST_PLUGIN_FEATURE_RANK'])
        self.assertEqual(env['LIBVA_DRIVER_NAME'], 'v4l2_request')
        self.assertEqual(env['WLR_RENDERER'], 'pixman')
        self.assertNotIn('MOZ_DISABLE_RDD_SANDBOX', env)
        # The same holds on a board whose GPU fails the probe.
        env = self.run_session({**self.GPU, **self.DECODER}, probe='exit 1')
        self.assertEqual((env['LIBVA_DRIVER_NAME'], env['WLR_RENDERER']), ('v4l2_request', 'pixman'))
        self.assertNotIn('MOZ_DISABLE_RDD_SANDBOX', env)

    def test_decoder_on_the_gpu_desktop(self):
        env = self.run_session({**self.GPU, **self.DECODER})
        self.assertEqual((env['LIBVA_DRIVER_NAME'], env['MOZ_DISABLE_RDD_SANDBOX']), ('v4l2_request', '1'))

        self.assertEqual(env['GST_PLUGIN_FEATURE_RANK'],
                         'v4l2slh264dec:MAX,vp9dec:NONE,avdec_vp9:NONE,dav1ddec:NONE,av1dec:NONE')
        self.assertEqual(self.run_session(self.DECODER, OMARCHY_ALLOW_SW_VP9_AV1='1')['GST_PLUGIN_FEATURE_RANK'],
                         'v4l2slh264dec:MAX')
        for rank in ('', 'v4l2slh264dec:NONE'):
            self.assertEqual(self.run_session(self.DECODER, GST_PLUGIN_FEATURE_RANK=rank)['GST_PLUGIN_FEATURE_RANK'], rank)

    def test_a11_hevc_decoder(self):
        # The A11's decoder (apple-avd) decodes HEVC only: VA-API on, GStreamer prefers its HEVC element and
        # keeps the software decoders for everything else.
        a11_decoder = {'video4linux/video0': ('soc/video-codec', 'apple-avd')}
        env = self.run_session(a11_decoder)
        self.assertEqual(env['LIBVA_DRIVER_NAME'], 'v4l2_request')
        self.assertEqual(env['GST_PLUGIN_FEATURE_RANK'], 'v4l2slh265dec:MAX')
        self.assertNotIn('MOZ_DISABLE_RDD_SANDBOX', env)
        env = self.run_session({**self.GPU, **a11_decoder})
        self.assertEqual((env['LIBVA_DRIVER_NAME'], env['MOZ_DISABLE_RDD_SANDBOX']), ('v4l2_request', '1'))
        self.assertEqual(self.run_session(a11_decoder, GST_PLUGIN_FEATURE_RANK='')['GST_PLUGIN_FEATURE_RANK'], '')
        # Another V4L2 device (a camera) turns nothing on.
        env = self.run_session({'video4linux/video0': ('soc/camera', 'uvcvideo')})
        for name in ('LIBVA_DRIVER_NAME', 'GST_PLUGIN_FEATURE_RANK', 'MOZ_DISABLE_RDD_SANDBOX'):
            self.assertNotIn(name, env)

    def test_avd_decoder_takes_vp9_too(self):
        # Asahi's AVD (the A12X and A12Z; driver avd) decodes H.264, HEVC and VP9: GStreamer prefers all three
        # elements and keeps AV1 off the CPU, and Firefox is told VP9 is in hardware.
        avd = {'video4linux/video0': ('soc/video-codec', 'avd')}
        env = self.run_session(avd)
        self.assertEqual((env['LIBVA_DRIVER_NAME'], env['OMARCHY_HW_VP9']), ('v4l2_request', '1'))
        self.assertEqual(env['GST_PLUGIN_FEATURE_RANK'],
                         'v4l2slh264dec:MAX,v4l2slh265dec:MAX,v4l2slvp9dec:MAX,dav1ddec:NONE,av1dec:NONE')
        self.assertNotIn('MOZ_DISABLE_RDD_SANDBOX', env)
        env = self.run_session({**self.GPU, **avd})
        self.assertEqual((env['MOZ_DISABLE_RDD_SANDBOX'], env['OMARCHY_HW_VP9']), ('1', '1'))
        self.assertEqual(self.run_session(avd, OMARCHY_ALLOW_SW_VP9_AV1='1')['GST_PLUGIN_FEATURE_RANK'],
                         'v4l2slh264dec:MAX,v4l2slh265dec:MAX,v4l2slvp9dec:MAX')
        self.assertEqual(self.run_session(avd, GST_PLUGIN_FEATURE_RANK='')['GST_PLUGIN_FEATURE_RANK'], '')
        # The other decoders take no VP9.
        for driver in ('apple-vxd', 'apple-avd'):
            self.assertNotIn('OMARCHY_HW_VP9', self.run_session({**self.GPU, 'video4linux/video0': ('soc/video-codec', driver)}))

    def test_firefox_defaults_follow_the_session(self):
        config = (PROJECT / 'desktop/configuration/firefox.cfg').read_text()
        self.assertTrue(config.startswith('//'))  # AutoConfig skips the first line
        condition = 'if (getenv("MOZ_DISABLE_RDD_SANDBOX") == "1" && getenv("LIBVA_DRIVER_NAME") == "v4l2_request") {'
        self.assertIn(condition, config)
        # Every preference is a default the user can change.
        self.assertEqual(config.count('Pref('), config.count('defaultPref('))
        # VA-API decoding is on only inside that condition.
        block = config[config.index(condition):config.index('\n}\n', config.index(condition))]
        self.assertIn('defaultPref("media.ffmpeg.vaapi.enabled", true);', block)
        self.assertIn('defaultPref("media.hardware-video-decoding.force-enabled", true);', block)

    def test_firefox_offers_vp9_only_with_a_vp9_decoder(self):
        # AV1 is never offered (no board decodes it in hardware); VP9 only where the session found a VP9
        # decoder and Firefox decodes through VA-API. Elsewhere adaptive players get H.264.
        config = (PROJECT / 'desktop/configuration/firefox.cfg').read_text()
        self.assertIn('\ndefaultPref("media.av1.enabled", false);\n', config)
        condition = ('if (!(getenv("MOZ_DISABLE_RDD_SANDBOX") == "1" && getenv("LIBVA_DRIVER_NAME") == "v4l2_request"\n'
                     '      && getenv("OMARCHY_HW_VP9") == "1")) {\n'
                     '  defaultPref("media.mediasource.vp9.enabled", false);\n}\n')
        self.assertIn(condition, config)
        self.assertEqual(config.count('media.mediasource.vp9.enabled'), 1)
        session = (PROJECT / 'desktop/configuration/login-session').read_text()
        self.assertNotIn('OMARCHY_HW_VIDEO', session)

    def test_firefox_offers_webgpu_and_gpu_webrender_on_a_gpu_desktop_with_a_vulkan_driver_only(self):
        # Firefox keeps WebGPU off on drivers it does not know. firefox.cfg turns it on where the
        # session draws on the GPU (WLR_RENDERER=gles2) and the image has the GPU's Vulkan manifest,
        # the same manifests the session checks for; the SGX desktop (OpenGL ES only) has none.
        config = (PROJECT / 'desktop/configuration/firefox.cfg').read_text()
        session = (PROJECT / 'desktop/configuration/login-session').read_text()
        self.assertEqual(self.run_session(self.GPU)['WLR_RENDERER'], 'gles2')
        self.assertNotEqual(self.run_session({}).get('WLR_RENDERER'), 'gles2')
        block = config[config.index('hasVulkanDriver ='):config.index('Cu.reportError', config.index('hasVulkanDriver ='))]
        self.assertIn('getenv("WLR_RENDERER") == "gles2" && hasVulkanDriver', block)
        self.assertIn('"/usr/share/vulkan/icd.d/" + name', block)
        for icd in ('powervr_mesa_icd.json', 'asahi_icd.json'):
            self.assertIn(f'"{icd}"', block)
            self.assertIn(f'/usr/share/vulkan/icd.d/{icd}', session)
        # Hardware WebRender and WebGL under the same condition: never forced on the SGX or software desktop.
        for pref in ('defaultPref("dom.webgpu.enabled", true);', 'defaultPref("gfx.webgpu.ignore-blocklist", true);',
                     'defaultPref("gfx.webrender.all", true);', 'defaultPref("webgl.force-enabled", true);'):
            self.assertIn(pref, block)
        self.assertNotIn('webgpu', session.lower())

if __name__ == '__main__':
    unittest.main()
