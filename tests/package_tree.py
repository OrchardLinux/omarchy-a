"""The omarchy-a package's files as `make install` lays them out (desktop/install-tree), with stand-ins
for the compiled helpers and the fetched sources: what tests read instead of the recipe's build."""
import functools
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

# Tests run helpers out of the shared tree; they must not leave __pycache__ in it.
sys.dont_write_bytecode = True
os.environ['PYTHONDONTWRITEBYTECODE'] = '1'

PROJECT = Path(__file__).resolve().parents[1]
INSTALL = PROJECT / 'desktop/install-tree'
UPSTREAM_DIR = 'omarchy'
# Upstream's (at desktop/upstream.lock's pin) with the tablet's package names.
PASSWORDLESS_HOOK = """[Trigger]
Operation = Upgrade
Operation = Remove
Type = Package
Target = omarchy-a
Target = omarchy-a-dev

[Action]
Description = Revoking temporary Omarchy sudo grants before settings changes...
When = PreTransaction
Exec = /usr/bin/omarchy-sudo-passwordless __package-removing
AbortOnFail
"""
PASSWORDLESS_TMPFILES = 'r! /etc/sudoers.d/99-omarchy-nopasswd-*\n'


# The pinned upstream bootstrap, as a test input: profile tests execute the
# installed copy rather than only checking that a file exists.
ENV_BOOTSTRAP = """# Single source of truth for OMARCHY_PATH + PATH adjustments. Sourced by:
#   /etc/profile.d/omarchy.sh                 (system login shells)
#   /etc/skel/.bashrc                         (interactive shells)
#   /usr/share/uwsm/env.d/10-omarchy          (Hyprland session via uwsm)
#   /usr/share/omarchy/default/bash/envs      (bash rc chain; SSH/non-login)

# /etc/omarchy.conf is written by omarchy-dev-link and reset by
# omarchy-dev-unlink. When absent, force the packaged default instead of
# preserving a stale inherited value.
if [ -f /etc/omarchy.conf ]; then
  . /etc/omarchy.conf
  : "${OMARCHY_PATH:=/usr/share/omarchy}"
else
  OMARCHY_PATH=/usr/share/omarchy
fi
export OMARCHY_PATH

# Only prepend in dev-link mode. On a production install, the binaries are
# already on PATH as /usr/bin/omarchy-* via the omarchy package — prepending
# /usr/share/omarchy/bin would just be noise.
if [ "$OMARCHY_PATH" != /usr/share/omarchy ]; then
  case ":$PATH:" in
    *":${OMARCHY_PATH%/}/bin:"*) ;;
    *) PATH="${OMARCHY_PATH%/}/bin${PATH:+:$PATH}" ;;
  esac
fi

# mise's command wrappers must precede real tool directories inherited from a
# parent shell, so scripts follow account switches without Bash functions.
# mise activate also keeps this directory ahead of its managed tool binaries.
omarchy_wrapper_dir="${MISE_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/mise}/command-wrappers/bin"
omarchy_wrapper_path=$omarchy_wrapper_dir
if [ -n "${PATH:-}" ]; then
  omarchy_remaining_path=$PATH
  while :; do
    omarchy_path_entry=${omarchy_remaining_path%%:*}
    if [ "$omarchy_path_entry" != "$omarchy_wrapper_dir" ]; then
      omarchy_wrapper_path="$omarchy_wrapper_path:$omarchy_path_entry"
    fi
    case "$omarchy_remaining_path" in
      *:*) omarchy_remaining_path=${omarchy_remaining_path#*:} ;;
      *) break ;;
    esac
  done
fi
PATH=$omarchy_wrapper_path
unset omarchy_wrapper_dir omarchy_wrapper_path omarchy_remaining_path omarchy_path_entry

# User-level tool paths, appended so system binaries keep precedence. This is
# what lets login shells (ssh, bash -lc) and the uwsm session find mise-managed
# tools without an interactive rc. Keep these directories in sync with the PAM
# PATH line from install/config/ssh-command-path.sh, which covers SSH commands
# that run no shell setup at all.
case ":$PATH:" in
  *":$HOME/.local/share/mise/shims:"*) ;;
  *) PATH="${PATH:+$PATH:}$HOME/.local/share/mise/shims" ;;
esac
case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *) PATH="${PATH:+$PATH:}$HOME/.local/bin" ;;
esac
export PATH
"""


def elf(architecture='aarch64'):
    arm = architecture == 'armv7h'
    data = bytearray(52 if arm else 64)
    data[:7] = b'\x7fELF' + bytes((1 if arm else 2, 1, 1))
    struct.pack_into('<HHI', data, 16, 3, 40 if arm else 183, 1)
    struct.pack_into('<H', data, 40 if arm else 52, len(data))
    if arm:
        struct.pack_into('<I', data, 36, 0x05000400)
    return bytes(data)


def inputs(base):
    """BUILD, OMARCHY and DBUS_NEXT for install-tree, under BASE."""
    build, upstream, wheel = base / 'build', base / UPSTREAM_DIR, base / 'wheel'
    build.mkdir()
    for name in ('cs42l75-microphone.so', 'xr-hapticsd', 'wvkbd-mobintl', 'wtype', 'omarchy-powerd', 'omarchy-powerprofilesd', 'powerprofilesctl', 'omarchy-bluetooth-pair', 'omarchy-wifi-wake', 'omarchy-mute-switch', 'omarchy-powerctl', 'omarchy-keyboard', 'arch-ipad-rotate-output', 'arch-ipad-auto-brightness', 'omarchy-nightlight', 'omarchy-desktop-ready', 'omarchy-rotation-lock', 'omarchy-launcher-recent-files', 'omarchy-render-labwc-theme', 'omarchy-render-labwc-buttons', 'omarchy-shell-ipc', 'uwsm-app-fast'):
        (build / name).write_bytes(elf())
    (build / 'wtype.LICENSE').write_text('MIT\n')
    (upstream / 'themes/jade-horse/backgrounds').mkdir(parents=True)
    (upstream / 'themes/jade-horse/backgrounds/01-mountain-horses.webp').write_bytes(b'RIFF\0\0\0\0WEBP')
    (upstream / 'themes/jade-horse/colors.toml').write_text('foreground = "#d4e0d0"\n')
    (upstream / 'themes/tokyo-night/backgrounds').mkdir(parents=True)
    (upstream / 'themes/tokyo-night/backgrounds/0-liftoff.webp').write_bytes(b'RIFF\0\0\0\0WEBP')
    (upstream / 'themes/tokyo-night/colors.toml').write_text('foreground = "#c0caf5"\n')
    (upstream / 'icons/papercraft').mkdir(parents=True)
    (upstream / 'icons/papercraft/folio.svg.tpl').write_text('<svg fill="{{ icon_main }}"/>\n')
    (upstream / 'icons/papercraft/btop.svg.tpl').write_text('<svg/>\n')
    outside = base / 'outside-theme'
    outside.mkdir(mode=0o711)
    outside.chmod(0o711)
    (upstream / 'themes/external-theme').symlink_to(outside, target_is_directory=True)
    # Upstream's commands: one the package ships, one it holds back, one of
    # its own replaces.
    (upstream / 'bin').mkdir()
    for name in ('omarchy-upstream-only', 'omarchy-battery-low', 'omarchy-theme-set', 'omarchy-apply-lock',
                 'omarchy-launch-floating-terminal-with-presentation'):
        (upstream / 'bin' / name).write_text('#!/bin/bash\necho upstream\n')
    # Upstream's passwordless sudo: the command checks its package's hook word
    # for word (verify_boot_cleanup), as upstream's does, and the files it needs.
    hook = PASSWORDLESS_HOOK.replace('omarchy-a', 'omarchy-settings')
    (upstream / 'bin/omarchy-sudo-passwordless').write_text(
        "#!/bin/bash -p\nverify_boot_cleanup() {\n  [[ $hook == '" + hook.rstrip('\n') + "' ]]\n}\n")
    (upstream / 'default/libalpm/hooks').mkdir(parents=True)
    (upstream / 'default/libalpm/hooks/05-omarchy-passwordless-revoke.hook').write_text(hook)
    (upstream / 'etc/tmpfiles.d').mkdir(parents=True)
    (upstream / 'etc/tmpfiles.d/omarchy-nopasswd-sudo.conf').write_text(PASSWORDLESS_TMPFILES)
    # Mirror the source calls exercised by the package's install-helper guard.
    for command, helpers in (
        ('omarchy-install-browser', ('helpers/browser-policy.sh',)),
        ('omarchy-channel-set', ('helpers/pacman.sh',)),
        ('omarchy-apply-pacman', ('helpers/pacman.sh',)),
        ('omarchy-refresh-pacman', ('helpers/pacman.sh',)),
        ('omarchy-reinstall-pkgs', ('helpers/pacman.sh',)),
        ('omarchy-drive-password', ('provisioning/luks-rekey.sh',)),
        ('omarchy-provision-owner', (
            'provisioning/luks-rekey.sh',
            'provisioning/setup-form.sh',
            'provisioning/console-font.sh',
            'provisioning/oem.sh',
            'provisioning/progress-icon.sh',
        )),
    ):
        sources = ''.join(f'source "$OMARCHY_PATH/install/{helper}"\n' for helper in helpers)
        (upstream / 'bin' / command).write_text('#!/bin/bash\n' + sources)
    (upstream / 'default/hypr/toggles').mkdir(parents=True)
    (upstream / 'default/hypr/toggles/bar-glassy.lua').write_text('-- glassy\n')
    # Upstream's own version file is stale (4.0.0.alpha even at 4.6 RCs).
    (upstream / 'version').write_text('4.0.0.alpha\n')
    # Upstream's command texts: an English text ours words the same, one only
    # upstream has, and another language's catalog.
    (upstream / 'default/i18n/en').mkdir(parents=True)
    (upstream / 'default/i18n/en/cli.json').write_text(
        '{"system.rebooting": "Rebooting", "webapp.intro": "Let\'s create a new web app"}\n')
    (upstream / 'default/i18n/en/shell.json').write_text('{"upstream.only": "Upstream"}\n')
    (upstream / 'default/i18n/da').mkdir()
    (upstream / 'default/i18n/da/cli.json').write_text('{"webapp.intro": "Lad os lave en webapp"}\n')
    # The browser policy helper and what it installs, and one helper that stays out.
    (upstream / 'install/helpers').mkdir(parents=True)
    for name in ('as-root.sh', 'browser-policy.sh', 'pacman.sh'):
        (upstream / 'install/helpers' / name).write_text('# %s\n' % name)
    (upstream / 'default/chromium/policies').mkdir(parents=True)
    (upstream / 'default/chromium/policies/omarchy.json').write_text('{}\n')
    # An extension whose icon links to upstream's own icon.png.
    (upstream / 'icon.png').write_bytes(b'\x89PNG')
    (upstream / 'default/chromium/extensions/copy-url').mkdir(parents=True)
    (upstream / 'default/chromium/extensions/copy-url/manifest.json').write_text('{"icons": {"16": "icon.png"}}\n')
    (upstream / 'default/chromium/extensions/copy-url/icon.png').symlink_to('../../../../icon.png')
    (upstream / 'default/chromium/native-messaging-hosts').mkdir()
    (upstream / 'default/chromium/native-messaging-hosts/com.omarchy.copy_url.json').write_text('{}\n')
    (upstream / 'default/firefox').mkdir()
    (upstream / 'default/firefox/policies.json').write_text('{}\n')
    (upstream / 'config').mkdir()
    (upstream / 'config/chromium-flags.conf').write_text('--ozone-platform=wayland\n')
    (upstream / 'config/qtengine').mkdir()
    (upstream / 'config/qtengine/config.json').write_text('{"theme": {}}\n')
    (upstream / 'default/themed').mkdir()
    (upstream / 'default/themed/qtengine.colors.tpl').write_text('[Colors:Window]\n')
    # Upstream's session PATH bootstrap and mise configuration: the agents'
    # install path, account dispatch wrappers and lazy tool declarations.
    (upstream / 'default/bash').mkdir()
    (upstream / 'default/bash/env-bootstrap').write_text(ENV_BOOTSTRAP)
    (upstream / 'etc/mise/conf.d').mkdir(parents=True)
    for name, marker in (('omarchy-tools.toml', '[tools]\n'), ('omarchy-agent-accounts.toml', '[wrappers.claude]\n'),
                         ('omarchy.toml', '[settings]\n')):
        (upstream / 'etc/mise/conf.d' / name).write_text(marker)
    # Upstream's fingerprint recovery, which the lock setup installs once a finger is enrolled.
    (upstream / 'default/systemd/system-sleep').mkdir(parents=True)
    (upstream / 'default/systemd/system-sleep/fprintd-resume').write_text('#!/bin/bash\n# resume\n')
    (upstream / 'default/systemd/system/fprintd.service.d').mkdir(parents=True)
    (upstream / 'default/systemd/system/fprintd.service.d/10-stop-timeout.conf').write_text('[Service]\nTimeoutStopSec=3s\n')
    (upstream / 'applications').mkdir()
    (upstream / 'applications/foot.desktop').write_text('[Desktop Entry]\nName=Terminal\n')
    (wheel / 'dbus_next/aio').mkdir(parents=True)
    (wheel / 'dbus_next/__init__.py').write_text('# dbus\n')
    (wheel / 'dbus_next/aio/__init__.py').write_text('# aio\n')
    (wheel / 'dbus_next-0.2.3.dist-info').mkdir()
    (wheel / 'dbus_next-0.2.3.dist-info/LICENSE').write_text('MIT\n')
    return build, upstream, wheel


def install(root, base, umask=0o077):
    build, upstream, wheel = inputs(base)
    previous = os.umask(umask)
    try:
        return subprocess.run(['bash', str(INSTALL), str(root), str(build), str(upstream), str(wheel)],
                              capture_output=True, text=True, timeout=120)
    finally:
        os.umask(previous)


@functools.lru_cache(maxsize=None)
def tree():
    """One installed tree for every test that only reads it."""
    base = Path(tempfile.mkdtemp(prefix='omarchy-a-tree-'))
    result = install(base / 'root', base)
    if result.returncode:
        raise AssertionError('desktop/install-tree failed:\n' + result.stderr + result.stdout)
    import atexit
    atexit.register(shutil.rmtree, base, True)
    return base / 'root'


def upstream():
    """The stand-in upstream inputs used for the shared installed tree."""
    return tree().parent / UPSTREAM_DIR


def mode(path):
    return path.stat().st_mode & 0o777


def system_files():
    """{path in the package: (bytes, mode)} of every file the package installs."""
    root = tree()
    return {path.relative_to(root).as_posix(): (path.read_bytes(), mode(path))
            for path in root.rglob('*') if path.is_file() and not path.is_symlink()}
