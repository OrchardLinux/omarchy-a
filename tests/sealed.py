"""Keep the tests away from the session of the computer that runs them.

On an installed Omarchy, a test that starts a real script or service can reach
the running shell: it locked the screen and started the screenshot tool.
Importing this module seals the whole test process, and what it starts, for the
rest of the run: its own HOME, runtime directory and buses, no display, and a
tripwire for each command that acts on the session. A test that reaches one
fails; give it its own stub. Core dumps are off, so the crashes some tests
cause on purpose raise no crash report on the desktop.
"""
import atexit
import os
from pathlib import Path
import resource
import shutil
import tempfile
import unittest

COMMANDS = (
    'omarchy-shell', 'quickshell', 'qs', 'omarchy-osd', 'notify-send',
    'omarchy-system-lock', 'omarchy-lock-screen', 'hyprlock', 'loginctl',
    'omasnap', 'grim',
    'omarchy-system-suspend', 'omarchy-system-reboot', 'omarchy-system-shutdown',
    'systemctl', 'systemd-run', 'reboot', 'shutdown', 'poweroff', 'halt',
    'hyprctl', 'swaymsg', 'wlopm', 'wlr-randr', 'wtype', 'sudo', 'pkexec',
)

ROOT = Path(tempfile.mkdtemp(prefix='omarchy-sealed-'))
atexit.register(shutil.rmtree, ROOT, True)
GUARDS = ROOT / 'guards'
REACHED = ROOT / 'reached'


def reached():
    return REACHED.read_text(errors='replace').splitlines() if REACHED.exists() else []


def _seal():
    for name in ('guards', 'home', 'run'):
        (ROOT / name).mkdir(mode=0o700)
    for name in COMMANDS:
        guard = GUARDS / name
        guard.write_text(f'#!/bin/sh\necho "{name} $*" >> "{REACHED}"\nexit 127\n')
        guard.chmod(0o755)
    no_bus = f'unix:path={ROOT}/no-bus'
    os.environ.update(HOME=str(ROOT / 'home'), XDG_RUNTIME_DIR=str(ROOT / 'run'),
                      DBUS_SESSION_BUS_ADDRESS=no_bus, DBUS_SYSTEM_BUS_ADDRESS=no_bus,
                      PATH=f'{GUARDS}{os.pathsep}{os.environ.get("PATH", os.defpath)}')
    for name in ('WAYLAND_DISPLAY', 'DISPLAY', 'HYPRLAND_INSTANCE_SIGNATURE', 'SWAYSOCK',
                 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_CACHE_HOME'):
        os.environ.pop(name, None)
    # 1, not 0: Linux then skips a piped crash handler too. A hard limit of 0
    # already forbids the dumps.
    hard = resource.getrlimit(resource.RLIMIT_CORE)[1]
    if hard != 0:
        resource.setrlimit(resource.RLIMIT_CORE, (1, hard))

    run = unittest.TestCase.run

    def run_and_check(test, result=None):
        before = len(reached())
        result = run(test, result)
        new = reached()[before:]
        if new and result is not None:
            error = AssertionError('reached for the session, stub these: ' + '; '.join(new))
            result.addError(test, (AssertionError, error, None))
        return result

    unittest.TestCase.run = run_and_check


_seal()
