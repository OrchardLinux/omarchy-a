"""Stale center-open notes must not survive a new compositor session or shell.

Home and the bottom swipe treat a nonempty file in $XDG_RUNTIME_DIR as the
control center or the notification center being open. A crash used to leave
that file (an empty one counts too: the old writer truncated instead of
removing it), and a double-press of Home then only "closed" a center that
was not there. A new session and a new shell remove the notes. The overview,
the keyboard, the mute switch and lock files belong to something that may
still be running, and stay.
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
NOTE = ROOT / 'desktop/shell/bin/omarchy-center-note'
LAUNCHER = ROOT / 'desktop/shell/bin/omarchy-launch-shell'
AUTOSTART = ROOT / 'desktop/shell/default/labwc/autostart'
SWIPE = ROOT / 'desktop/shell/bin/omarchy-bottom-swipe'
SHELL = ROOT / 'desktop/shell/shell/shell.qml'

NOTES = ('omarchy-control-center-open', 'omarchy-notification-center-open')
# Present across a shell restart, or not a center note at all.
KEEPERS = {
    'omarchy-overview-open': 'open\n',
    'omarchy-keyboard-visible': '0\n',
    'omarchy-mute-switch': '4321\n',
    'omarchy-theme-set.lock': '',
    'omarchy-shell.log': 'log\n',
    'omarchy-home-press': '100\n',
    'omarchy-desktop-ready.json': '{}\n',
    'omarchy-launch-shell.pid': '9\n',
    'omarchy-control-center-open.bak': '1',
}


def run(args, runtime, path=None):
    env = dict(os.environ, XDG_RUNTIME_DIR=str(runtime))
    if path is not None:
        env['PATH'] = path
    return subprocess.run(args, env=env, capture_output=True, text=True, timeout=10)


@unittest.skipUnless(shutil.which('bash'), 'the notes are bash')
class CenterNotes(unittest.TestCase):
    def setUp(self):
        self.runtime = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.runtime)

    def note(self, *args):
        result = run(['bash', str(NOTE), *args], self.runtime)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def plant(self):
        for name, text in KEEPERS.items():
            (self.runtime / name).write_text(text)
        (self.runtime / 'omarchy-control-center-open').write_text('')
        (self.runtime / 'omarchy-notification-center-open').write_text('1')
        (self.runtime / 'omarchy-not-a-note').mkdir()

    def assert_keepers(self):
        for name, text in KEEPERS.items():
            path = self.runtime / name
            self.assertTrue(path.is_file(), name)
            self.assertEqual(path.read_text(), text, name)
        self.assertTrue((self.runtime / 'omarchy-not-a-note').is_dir())

    def test_a_new_shell_drops_stale_notes_and_leaves_other_runtime_files(self):
        # The crash case: one note empty (a truncated "closed"), one still "1".
        self.plant()
        self.note('clear')
        for name in NOTES:
            self.assertFalse((self.runtime / name).exists(), name)
        self.assert_keepers()
        # Idempotent, including when the directory holds nothing of ours.
        self.note('clear')
        self.assert_keepers()

    def test_open_writes_a_nonempty_note_and_close_removes_it(self):
        self.plant()
        self.note('clear')
        self.note('opened', 'omarchy-control-center-open')
        path = self.runtime / 'omarchy-control-center-open'
        self.assertEqual(path.read_text(), '1')
        self.assertGreater(path.stat().st_size, 0)
        self.note('closed', 'omarchy-control-center-open')
        self.assertFalse(path.exists())
        # An empty leftover is closed state too, not a note to keep.
        path.write_text('')
        self.note('closed', 'omarchy-control-center-open')
        self.assertFalse(path.exists())
        self.assert_keepers()

    def test_open_does_not_follow_a_symlink_and_clear_does_not_remove_a_directory(self):
        keeper = self.runtime / 'omarchy-theme-set.lock'
        keeper.write_text('locked')
        link = self.runtime / 'omarchy-notification-center-open'
        link.symlink_to(keeper)
        self.note('opened', 'omarchy-notification-center-open')
        self.assertFalse(link.is_symlink())
        self.assertEqual(link.read_text(), '1')
        self.assertEqual(keeper.read_text(), 'locked')

        directory = self.runtime / 'omarchy-control-center-open'
        directory.mkdir()
        (directory / 'kept').write_text('x')
        result = run(['bash', str(NOTE), 'opened', 'omarchy-control-center-open'], self.runtime)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((directory / 'kept').is_file())
        self.note('clear')
        self.assertTrue((directory / 'kept').is_file())
        self.assertFalse(link.exists())

    def test_a_note_name_cannot_name_another_runtime_file(self):
        overview = self.runtime / 'omarchy-overview-open'
        overview.write_text('open\n')
        for args in (
            ['opened', 'omarchy-overview-open'],
            ['closed', 'omarchy-theme-set.lock'],
            ['opened', '../omarchy-overview-open'],
            ['opened'],
            ['clear', 'omarchy-control-center-open'],
            ['nope'],
        ):
            result = run(['bash', str(NOTE), *args], self.runtime)
            self.assertNotEqual(result.returncode, 0, args)
        self.assertEqual(overview.read_text(), 'open\n')
        self.assertFalse((self.runtime / 'omarchy-control-center-open').exists())


class SessionStart(unittest.TestCase):
    def test_autostart_drops_the_overview_and_both_center_notes(self):
        text = AUTOSTART.read_text(encoding='utf-8')
        start = text.index('rm -f -- "$XDG_RUNTIME_DIR/omarchy-overview-open"')
        end = text.index('\n', text.index('omarchy-notification-center-open', start))
        snippet = text[start:end]
        for name in ('omarchy-overview-open', *NOTES):
            self.assertIn(name, snippet)
        # Before the shell, and before the rest of session start.
        self.assertLess(start, text.index('omarchy-launch-shell'))

        runtime = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, runtime)
        (runtime / 'omarchy-overview-open').write_text('open\n')
        (runtime / 'omarchy-control-center-open').write_text('')
        (runtime / 'omarchy-notification-center-open').write_text('1')
        (runtime / 'omarchy-keyboard-visible').write_text('0\n')
        (runtime / 'omarchy-mute-switch').write_text('1\n')
        result = run(['bash', '-c', snippet], runtime)
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in ('omarchy-overview-open', *NOTES):
            self.assertFalse((runtime / name).exists(), name)
        self.assertEqual((runtime / 'omarchy-keyboard-visible').read_text(), '0\n')
        self.assertEqual((runtime / 'omarchy-mute-switch').read_text(), '1\n')

    def test_the_shell_clears_notes_before_every_start_including_a_restart(self):
        text = LAUNCHER.read_text(encoding='utf-8')
        loop = text.index('while true; do')
        clear = text.index('"$OMARCHY_PATH/bin/omarchy-center-note" clear', loop)
        quick = text.index('quickshell -n', loop)
        restart = text.index('if (( restarting )); then', loop)
        self.assertLess(clear, quick)
        self.assertLess(quick, restart)
        self.assertEqual(text.count('omarchy-center-note" clear'), 1)
        # A shell restart continues the loop, so it clears again. It does not
        # clear the overview: labwc may still be showing it.
        self.assertNotIn('omarchy-overview-open', text[loop:quick])


class BottomSwipeReadsTheNote(unittest.TestCase):
    def swipe(self, runtime):
        bin_dir = runtime / 'bin'
        bin_dir.mkdir(exist_ok=True)
        stub = bin_dir / 'omarchy-shell'
        stub.write_text('#!/bin/bash\nprintf "%s\\n" "$*" >> "$XDG_RUNTIME_DIR/called"\n')
        stub.chmod(0o755)
        return run(['bash', str(SWIPE)], runtime, path=f'{bin_dir}:/usr/bin:/bin')

    def test_only_a_nonempty_note_closes_a_center(self):
        runtime = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, runtime)
        called = runtime / 'called'
        for name in NOTES:
            (runtime / name).write_text('')
        result = self.swipe(runtime)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(called.exists())

        (runtime / 'omarchy-control-center-open').write_text('1')
        result = self.swipe(runtime)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(called.read_text().splitlines(),
                         ['omarchy.controlcenter close'])


class ShellWritesTheNote(unittest.TestCase):
    def test_the_shell_removes_a_note_at_startup_instead_of_truncating_it(self):
        shell = SHELL.read_text(encoding='utf-8')
        loader = shell.split('component CenterLoader:', 1)[1].split(
            'readonly property CenterLoader controlCenter:', 1)[0]
        self.assertIn('property bool noteReady: false', loader)
        self.assertIn('Component.onCompleted: writeOpenNote()', loader)
        self.assertIn('onOpenedChanged: writeOpenNote()', loader)
        self.assertIn('"/bin/omarchy-center-note", want, noteName', loader)
        self.assertIn('Qt.callLater(center.writeOpenNote)', loader)
        # The regression: setText("") leaves the file, and is skipped when the
        # cache is already empty, so a crashed session's "1" stayed.
        self.assertNotIn('setText', loader)
        self.assertNotIn('FileView', loader)
        names = []
        for line in shell.splitlines():
            line = line.strip()
            if line.startswith('noteName: "'):
                names.append(line[len('noteName: "'):-1])
        self.assertEqual(names, list(NOTES))


if __name__ == '__main__':
    unittest.main()
