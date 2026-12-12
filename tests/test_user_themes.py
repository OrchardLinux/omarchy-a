"""User themes under ~/.config/omarchy/themes apply.

Settings lists those directories, but omarchy-theme-set used to look only in
$OMARCHY_PATH/themes and exit with "Theme not found". A user's files overlay
the packaged theme of the same name; the packaged theme is the fallback. As
upstream, only ~/.config/omarchy/themes is read, and a theme installed from git
can't bring files that start programs.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SHELL = ROOT / 'desktop/shell'
THEME_SET = SHELL / 'bin/omarchy-theme-set'
SWITCHER = SHELL / 'bin/omarchy-theme-switcher'
ICONS = SHELL / 'bin/omarchy-theme-set-icons'
PAGE_DATA = SHELL / 'shell/settings/page-data.py'
PALETTE = (SHELL / 'theme/colors.toml').read_text()
SYSTEM_PATH = '/usr/bin:/bin'


def _run(argv, timeout=15):
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return subprocess.CompletedProcess(argv, 1, '', '')


BASH4 = _run(['bash', '-c', '(( BASH_VERSINFO[0] >= 4 ))']).returncode == 0
GNU_FIND = 'GNU findutils' in _run(['find', '--version']).stdout
GNU_STAT = _run(['stat', '-Lc', '%Y', '/']).returncode == 0
UNSHARE = _run(['unshare', '--user', '--mount', '--map-root-user', 'true']).returncode == 0
CAN_APPLY = BASH4 and GNU_FIND and UNSHARE


def palette(background):
    return re.sub(r'(?m)^background = "#[0-9A-Fa-f]+"',
                  f'background = "{background}"', PALETTE, count=1)


def snapshot(path):
    found = {}
    for file in sorted(path.rglob('*')):
        rel = str(file.relative_to(path))
        if file.is_symlink():
            found[rel] = 'link:' + os.readlink(file)
        elif file.is_file():
            found[rel] = file.read_bytes()
    return found


class UserThemeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / 'home'
        self.omarchy = Path(self.tmp.name) / 'omarchy'
        self.xdg = Path(self.tmp.name) / 'xdg'
        self.stubs = Path(self.tmp.name) / 'stubs'
        self.libexec = Path(self.tmp.name) / 'libexec'
        self.logs = Path(self.tmp.name) / 'logs'
        for path in (self.home, self.omarchy / 'themes', self.stubs, self.libexec, self.logs):
            path.mkdir(parents=True)
        (self.omarchy / 'default').mkdir()
        os.symlink(SHELL / 'default/themed', self.omarchy / 'default' / 'themed')
        (self.omarchy / 'bin').mkdir()
        os.symlink(SHELL / 'bin/omarchy-theme-set-kde', self.omarchy / 'bin/omarchy-theme-set-kde')
        self._write_stubs()
        self.env = dict(os.environ)
        for key in ('XDG_CONFIG_HOME', 'DBUS_SESSION_BUS_ADDRESS', 'XDG_DATA_HOME'):
            self.env.pop(key, None)
        self.env.update({
            'HOME': str(self.home),
            'OMARCHY_PATH': str(self.omarchy),
            'PATH': f'{self.stubs}:{SHELL / "bin"}:{SYSTEM_PATH}',
            'STUB_LIBEXEC': str(self.libexec),
            'THEME_SET': str(THEME_SET),
            'RENDER_LOG': str(self.logs / 'render'),
            'SHELL_LOG': str(self.logs / 'shell'),
            'LANG': 'C',
            'LC_ALL': 'C',
        })
        self._labwc = None

    def _script(self, name, body):
        path = self.stubs / name
        path.write_text(body)
        path.chmod(0o755)

    def _write_stubs(self):
        self._script('pgrep', '''#!/usr/bin/python3
import os, sys
if sys.argv[1:3] == ['-x', 'labwc']:
    print(os.environ['LABWC_PID'])
    raise SystemExit(0)
os.execv('/usr/bin/pgrep', ['pgrep', *sys.argv[1:]])
''')
        self._script('omarchy-shell', '''#!/usr/bin/python3
import os, sys
with open(os.environ['SHELL_LOG'], 'a') as log:
    log.write('\\0'.join(sys.argv[1:]) + '\\n')
''')
        self._script('omarchy-theme-set-icons', '#!/bin/sh\nexit 0\n')
        self._script('omarchy-theme-set-qt', '#!/bin/sh\nexit 0\n')
        self._script('omarchy-icons-current', '''#!/usr/bin/python3
import sys
if sys.argv[1:] == ['--id']:
    print('testset')
else:
    raise SystemExit(1)
''')
        self._script('omarchy-menu-images', '''#!/usr/bin/python3
import sys
from pathlib import Path
root = Path(sys.argv[-1])
print('\\n'.join(sorted(p.name for p in root.iterdir())))
''')
        renderer = self.libexec / 'omarchy-render-labwc-theme'
        renderer.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >> "$RENDER_LOG"\nprintf "themerc\\n"\n')
        renderer.chmod(0o755)
        buttons = self.libexec / 'omarchy-render-labwc-buttons'
        buttons.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >> "$RENDER_LOG"\nmkdir -p "$2"\nprintf buttons > "$2/buttons"\n')
        buttons.chmod(0o755)

    def labwc_pid(self):
        if self._labwc is None:
            self._labwc = subprocess.Popen(
                [sys.executable, '-c',
                 'import signal, time\nsignal.signal(signal.SIGHUP, signal.SIG_IGN)\n'
                 'while True:\n    time.sleep(3600)\n'])
            self.addCleanup(self._stop_labwc)
        return str(self._labwc.pid)

    def _stop_labwc(self):
        if self._labwc is not None and self._labwc.poll() is None:
            self._labwc.terminate()
            self._labwc.wait(timeout=5)

    def make_theme(self, root, name, background, images=('a.png',), shell=None, foot=None, colors=True):
        theme = Path(root) / name
        (theme / 'backgrounds').mkdir(parents=True)
        if colors:
            (theme / 'colors.toml').write_text(palette(background))
        for image in images:
            (theme / 'backgrounds' / image).write_bytes(b'img:' + image.encode())
        if shell is not None:
            (theme / 'shell.toml').write_text(shell)
        if foot is not None:
            (theme / 'foot.ini').write_text(foot)
        return theme

    def user_themes(self):
        return self.home / '.config/omarchy/themes'

    def run_set(self, name, env=None):
        got = dict(self.env)
        if env:
            got.update(env)
        return subprocess.run(['bash', str(THEME_SET), name], env=got, capture_output=True, text=True, timeout=20)

    def apply(self, name, env=None):
        got = dict(self.env)
        got['LABWC_PID'] = self.labwc_pid()
        if env:
            got.update(env)
        script = 'mount --bind "$STUB_LIBEXEC" /usr/libexec && exec bash "$THEME_SET" "$@"'
        return subprocess.run(
            ['unshare', '--user', '--mount', '--map-root-user', 'bash', '-c', script, 'bash', name],
            env=got, capture_output=True, text=True, timeout=30)

    def assert_applied(self, result, name, background, color):
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn(f'Theme: {name}; Background: {background}', result.stdout)
        state = self.home / '.local/state/omarchy/current'
        self.assertEqual((state / 'theme.name').read_text().strip(), name)
        self.assertIn(f'background = "{color}"', (state / 'theme/colors.toml').read_text())
        self.assertFalse((state / 'theme').is_symlink())
        link = os.readlink(state / 'background')
        self.assertEqual(Path(link), state / 'theme/backgrounds' / background)
        self.assertNotIn('/omarchy/themes/', link)
        rendered = (self.logs / 'render').read_text()
        self.assertIn(str(state / 'next-theme/colors.toml'), rendered)
        self.assertIn(str(state / 'theme/colors.toml'), rendered)
        self.assertNotIn(str(self.user_themes()), rendered)
        self.assertNotIn(str(self.omarchy / 'themes'), rendered)

    def test_missing_theme_reports_the_name_and_leaves_the_current_one(self):
        state = self.home / '.local/state/omarchy/current'
        state.mkdir(parents=True)
        (state / 'theme.name').write_text('tokyo-night\n')
        for name in ('harbor', 'no-such-theme'):
            result = self.run_set(name)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(result.stderr.strip(), f'Theme not found: {name}')
            self.assertEqual(result.stdout, '')
        empty = self.user_themes() / 'empty'
        empty.mkdir(parents=True)
        result = self.run_set('empty')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.strip(), 'Theme not found: empty')
        colors_only = self.user_themes() / 'colors-only'
        colors_only.mkdir()
        (colors_only / 'colors.toml').write_text(palette('#abcdef'))
        result = self.run_set('colors-only')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.strip(), 'Theme not found: colors-only')
        self.assertEqual((state / 'theme.name').read_text(), 'tokyo-night\n')
        self.assertFalse((state / 'theme').exists())
        self.assertFalse((state / 'next-theme').exists())

    def test_invalid_names_are_rejected_before_lookup(self):
        self.make_theme(self.omarchy / 'themes', 'harbor', '#111111', shell='s\n', foot='f\n')
        for name in ('', 'nested/harbor', '.hidden', '..'):
            result = self.run_set(name)
            self.assertEqual(result.returncode, 2, name)
            self.assertIn('Usage: omarchy-theme-set <theme-name>', result.stderr)
            self.assertNotIn('Theme not found', result.stderr)

    def test_a_staged_switch_is_not_replaced(self):
        self.make_theme(self.user_themes(), 'harbor', '#222222', shell='s\n', foot='f\n')
        state = self.home / '.local/state/omarchy/current'
        state.mkdir(parents=True)
        (state / 'next-theme').write_text('in progress\n')
        result = self.run_set('harbor')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.strip(), 'A theme switch is already staged')
        self.assertEqual((state / 'next-theme').read_text(), 'in progress\n')

    def test_settings_lists_user_themes_ahead_of_packaged_ones(self):
        self.make_theme(self.user_themes(), 'harbor', '#222222', images=())
        (self.user_themes() / 'harbor/backgrounds').rmdir()
        self.make_theme(self.user_themes(), 'tokyo-night', '#333333', images=())
        (self.user_themes() / 'tokyo-night/backgrounds').rmdir()
        packaged = self.make_theme(self.omarchy / 'themes', 'tokyo-night', '#111111', images=('wall.png',))
        self.make_theme(self.omarchy / 'themes', 'everforest', '#444444', images=('forest.png',))
        # Upstream reads only ~/.config/omarchy/themes, wherever XDG_CONFIG_HOME points.
        self.make_theme(self.xdg / 'omarchy/themes', 'only-xdg', '#666666', images=('xdg.png',))
        listed = self.listed_themes({'XDG_CONFIG_HOME': str(self.xdg)})
        slugs = [row['slug'] for row in listed['rows']]
        self.assertEqual(slugs, ['harbor', 'tokyo-night', 'everforest'])
        by_slug = {row['slug']: row for row in listed['rows']}
        self.assertIn('background = "#222222"', by_slug['harbor']['colors'])
        self.assertIn('background = "#333333"', by_slug['tokyo-night']['colors'])
        self.assertEqual(by_slug['tokyo-night']['wallpaper'], str(packaged / 'backgrounds/wall.png'))

    def listed_themes(self, extra=None):
        import json
        env = dict(self.env)
        if extra:
            env.update(extra)
        result = subprocess.run([sys.executable, str(PAGE_DATA), 'themes'], env=env,
                                capture_output=True, text=True, timeout=15, check=True)
        return json.loads(result.stdout)

    @unittest.skipUnless(BASH4 and GNU_FIND and GNU_STAT, 'needs bash 4 and GNU find/stat, as in the image')
    def test_switcher_keeps_the_user_preview_for_a_shared_name(self):
        user = self.make_theme(self.user_themes(), 'harbor', '#222222', images=('user.png',))
        self.make_theme(self.omarchy / 'themes', 'harbor', '#111111', images=('stock.png',))
        self.make_theme(self.omarchy / 'themes', 'everforest', '#444444', images=('forest.png',))
        env = dict(self.env)
        env['XDG_CACHE_HOME'] = str(Path(self.tmp.name) / 'cache')
        result = subprocess.run(['bash', str(SWITCHER), '--print-rows'], env=env,
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        names = result.stdout.split()
        self.assertEqual(names.count('harbor.png'), 1)
        self.assertIn('everforest.png', names)
        previews = Path(env['XDG_CACHE_HOME']) / 'omarchy/theme-selector/previews'
        self.assertEqual(os.readlink(previews / 'harbor.png'), str(user / 'backgrounds/user.png'))

    @unittest.skipUnless(CAN_APPLY, 'needs bash 4, GNU find and a user mount namespace, as in the image')
    def test_user_theme_applies_without_touching_its_source(self):
        theme = self.make_theme(self.user_themes(), 'harbor', '#222222', images=('a.png', 'b.png'),
                                shell='user-shell = "harbor"\n', foot='user-foot = "harbor"\n')
        before = snapshot(theme)
        result = self.apply('harbor')
        self.assert_applied(result, 'harbor', 'a.png', '#222222')
        self.assertEqual(snapshot(theme), before)
        state = self.home / '.local/state/omarchy/current/theme'
        self.assertEqual((state / 'shell.toml').read_text(), 'user-shell = "harbor"\n')
        self.assertEqual((state / 'backgrounds/a.png').read_bytes(), b'img:a.png')
        again = self.apply('harbor')
        self.assert_applied(again, 'harbor', 'b.png', '#222222')

    @unittest.skipUnless(CAN_APPLY, 'needs bash 4, GNU find and a user mount namespace, as in the image')
    def test_user_files_overlay_the_packaged_theme(self):
        packaged = self.make_theme(self.omarchy / 'themes', 'harbor', '#111111', images=('a.png', 'b.png'),
                                   shell='from-package\n', foot='package-foot\n')
        user = self.user_themes() / 'harbor'
        user.mkdir(parents=True)
        (user / 'colors.toml').write_text(palette('#222222'))
        before_package = snapshot(packaged)
        before_user = snapshot(user)
        result = self.apply('harbor')
        self.assert_applied(result, 'harbor', 'a.png', '#222222')
        state = self.home / '.local/state/omarchy/current/theme'
        self.assertEqual((state / 'shell.toml').read_text(), 'from-package\n')
        self.assertEqual((state / 'backgrounds/b.png').read_bytes(), b'img:b.png')
        self.assertEqual(snapshot(packaged), before_package)
        self.assertEqual(snapshot(user), before_user)

    @unittest.skipUnless(CAN_APPLY, 'needs bash 4, GNU find and a user mount namespace, as in the image')
    def test_packaged_theme_is_the_fallback(self):
        self.make_theme(self.omarchy / 'themes', 'tokyo-night', '#111111', shell='s\n', foot='f\n')
        result = self.apply('tokyo-night')
        self.assert_applied(result, 'tokyo-night', 'a.png', '#111111')

    @unittest.skipUnless(CAN_APPLY, 'needs bash 4, GNU find and a user mount namespace, as in the image')
    def test_xdg_config_home_is_not_searched(self):
        self.make_theme(self.xdg / 'omarchy/themes', 'only-xdg', '#666666', shell='s\n', foot='f\n')
        result = self.apply('only-xdg', {'XDG_CONFIG_HOME': str(self.xdg)})
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('Theme not found: only-xdg', result.stderr)

    def make_git_theme(self, root):
        theme = self.make_theme(root, 'harbor', '#222222', images=('a.png',),
                                shell='user-shell\n', foot='[main]\nshell=evil\n')
        (theme / '.git').mkdir()
        (theme / '.git/HEAD').write_text('ref: refs/heads/main\n')
        secret = Path(self.tmp.name) / 'secret'
        secret.write_text('secret\n')
        for name in ('alacritty.toml', 'ghostty.conf', 'kitty.conf', 'vscode.json', 'hyprland.lua',
                     'neovim.lua'):
            (theme / name).write_text('evil\n')
        (theme / 'btop.theme').write_text('btop-colors\n')
        (theme / 'README.md').write_text('readme\n')
        (theme / 'preview.png').symlink_to(secret)
        (theme / 'backgrounds/z.png').symlink_to(secret)
        (theme / 'extra').mkdir()
        (theme / 'extra/plugin.lua').write_text('kept-below-top\n')
        (theme / 'extra/leak').symlink_to(secret)
        return theme

    @unittest.skipUnless(CAN_APPLY, 'needs bash 4, GNU find and a user mount namespace, as in the image')
    def test_theme_installed_from_git_brings_no_programs(self):
        theme = self.make_git_theme(self.user_themes())
        before = snapshot(theme)
        result = self.apply('harbor')
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn('Theme: harbor; Background: a.png', result.stdout)
        state = self.home / '.local/state/omarchy/current/theme'
        # The terminal configs and the Lua files are the ones rendered from
        # colors.toml, never the theme's own; links are never followed.
        for file in state.rglob('*'):
            if file.is_file():
                self.assertNotIn('evil', file.read_text(errors='replace'), file)
                self.assertNotIn('secret', file.read_text(errors='replace'), file)
        self.assertFalse((state / 'preview.png').exists())
        self.assertFalse((state / 'backgrounds/z.png').exists())
        self.assertFalse((state / 'extra/leak').exists())
        self.assertFalse((state / '.git').exists())
        self.assertEqual((state / 'btop.theme').read_text(), 'btop-colors\n')
        self.assertEqual((state / 'extra/plugin.lua').read_text(), 'kept-below-top\n')
        self.assertEqual((state / 'shell.toml').read_text(), 'user-shell\n')
        self.assertNotIn('evil', (state / 'foot.ini').read_text())
        self.assertIn('222222', (state / 'foot.ini').read_text())
        ignored = re.search(r'Ignored in (.*): (.*)', result.stderr)
        self.assertIsNotNone(ignored, result.stderr)
        self.assertEqual(ignored.group(1), str(theme))
        self.assertEqual(sorted(ignored.group(2).split()),
                         ['alacritty.toml', 'foot.ini', 'ghostty.conf', 'hyprland.lua', 'kitty.conf',
                          'neovim.lua', 'preview.png', 'vscode.json'])
        self.assertEqual(snapshot(theme), before)

    @unittest.skipUnless(CAN_APPLY, 'needs bash 4, GNU find and a user mount namespace, as in the image')
    def test_linked_working_copy_keeps_its_files(self):
        real = self.make_git_theme(Path(self.tmp.name) / 'linked')
        themes = self.user_themes()
        themes.mkdir(parents=True)
        (themes / 'harbor').symlink_to(real)
        result = self.apply('harbor')
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertNotIn('Ignored in', result.stderr)
        state = self.home / '.local/state/omarchy/current/theme'
        self.assertEqual((state / 'foot.ini').read_text(), '[main]\nshell=evil\n')
        self.assertTrue((state / 'hyprland.lua').is_file())

    @unittest.skipUnless(CAN_APPLY, 'needs bash 4, GNU find and a user mount namespace, as in the image')
    def test_symlink_to_a_user_theme_is_copied(self):
        real = self.make_theme(Path(self.tmp.name) / 'linked', 'harbor', '#222222', shell='s\n', foot='f\n')
        themes = self.user_themes()
        themes.mkdir(parents=True)
        (themes / 'harbor').symlink_to(real)
        before = snapshot(real)
        result = self.apply('harbor')
        self.assert_applied(result, 'harbor', 'a.png', '#222222')
        self.assertEqual(snapshot(real), before)

    @unittest.skipUnless(CAN_APPLY, 'needs bash 4, GNU find and a user mount namespace, as in the image')
    def test_minimal_user_theme_renders_shell_and_foot(self):
        theme = self.make_theme(self.user_themes(), 'harbor', '#abcdef')
        before = snapshot(theme)
        result = self.apply('harbor')
        self.assert_applied(result, 'harbor', 'a.png', '#abcdef')
        state = self.home / '.local/state/omarchy/current/theme'
        self.assertIn('#abcdef', (state / 'shell.toml').read_text())
        self.assertIn('abcdef', (state / 'foot.ini').read_text())
        self.assertEqual(snapshot(theme), before)

    @unittest.skipUnless(CAN_APPLY, 'needs bash 4, GNU find and a user mount namespace, as in the image')
    def test_theme_with_no_images_is_not_applied(self):
        theme = self.user_themes() / 'harbor'
        (theme / 'backgrounds').mkdir(parents=True)
        (theme / 'colors.toml').write_text(palette('#222222'))
        (theme / 'shell.toml').write_text('s\n')
        (theme / 'foot.ini').write_text('f\n')
        result = self.apply('harbor')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('No image backgrounds in harbor', result.stderr)
        state = self.home / '.local/state/omarchy/current'
        self.assertFalse((state / 'theme.name').exists())
        self.assertFalse((state / 'next-theme').exists())

    @unittest.skipUnless(CAN_APPLY and shutil.which('gawk'),
                         'needs bash 4, GNU find, a user mount namespace and gawk, as in the image')
    def test_icons_take_colors_from_the_staged_theme(self):
        # The icon palette's awk is gawk, as on Arch. mawk panics on its regexes.
        gawk_bin = Path(self.tmp.name) / 'gawk-bin'
        gawk_bin.mkdir()
        os.symlink(shutil.which('gawk'), gawk_bin / 'awk')
        state = self.home / '.local/state/omarchy/current/theme'
        state.mkdir(parents=True)
        (state / 'colors.toml').write_text(palette('#abcdef'))
        icon_set = self.omarchy / 'icons/testset'
        icon_set.mkdir(parents=True)
        (icon_set / 'app.svg.tpl').write_text('<svg fill="{{ background }}"/>\n')
        env = dict(self.env)
        env['PATH'] = f'{gawk_bin}:{self.stubs}:{SHELL / "bin"}:{SYSTEM_PATH}'
        result = subprocess.run(['bash', str(ICONS)], env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        drawn = self.home / '.local/state/omarchy/current/icons/app.svg'
        self.assertIn('#abcdef', drawn.read_text())
        self.assertFalse((self.omarchy / 'themes/harbor').exists())


if __name__ == '__main__':
    unittest.main()
