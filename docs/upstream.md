# Following upstream Omarchy

Omarchy A is upstream Omarchy's desktop running on labwc instead of Hyprland,
on a touchscreen. It follows one upstream commit, written in
`desktop/upstream.lock` (and `desktop/shell/UPSTREAM_COMMIT`), and the
OrchardLinux/packages recipe fetches the same commit. Moving to a newer upstream
means moving both pins together.

## What comes from upstream, and how

- **At build time, unchanged:** `themes/` (Tokyo Night is the tablet's first
  theme, where upstream starts in Jade Horse), `icons/` (the app icon sets) and
  `applications/foot.desktop`, taken from the pinned tarball by
  `desktop/install-tree`. `desktop/icons/` goes over upstream's sets:
  upstream's newer drawings from quattro (dfd243718edf: Firefox and the apps
  drawn since the pin, with the sets' previews; drop them when the pin moves
  past it) and our own (Camera, Settings). Omactivity takes upstream's
  Activity drawing.
- **Copied into this repository:** `desktop/shell/` holds upstream's whole
  `shell/` tree and the parts of `bin/`, `default/` and `config/` the tablet
  uses, at the same paths as upstream. Most files are upstream's unchanged; the
  rest are listed below.

## Files that differ from upstream

Every change carries a comment at the place it differs (`// Orchard:`,
`# Labwc port`, or a comment that says what the tablet needs). In short:

**Ported to labwc, upstream's name and arguments, own implementation.**
`bin/omarchy` (only `version`, `update`, `migrate`, `hook install`,
`sudo passwordless`),
`omarchy-theme-set` (theme switch backend), `omarchy-launch-about`,
`omarchy-capture-screenshot` (grim), `omarchy-brightness-display`,
`omarchy-monitor-state`, `omarchy-hyprland-monitor-scaling` and `-persist`
(wlr-randr),
`omarchy-hyprland-window-close-all` and `omarchy-launch-or-focus` (the shell
over wlr-foreign-toplevel), `omarchy-system` (logout ends labwc),
`omarchy-system-lock` and `-wake` (omarchy-powerd owns the screen),
`omarchy-battery-status` (measured iPad battery data), the update chain
(`omarchy-update`, `-restart`, `-system-pkgs`, `omarchy-migrate`:
one pacman upgrade of the omarchy-a package, then upstream's AUR update; no
snapshots, mise or boot verification), the pacman commands
(`omarchy-refresh-pacman`, `omarchy-apply-pacman`, `omarchy-reinstall-pkgs`:
the channel's repositories as `omarchy-channel-set` sets them, never
upstream's templates), `omarchy-dev-add-migration`, `omarchy-toggle-bar`,
`omarchy-toggle-enabled`, `omarchy-menu-images`, `omarchy-bluetooth-device`,
`omarchy-launch-browser` and `omarchy-launch-webapp` (Firefox; upstream's web
apps need Chromium),
`omarchy-setup-keyboard` (labwc's `environment.d`; upstream's Python program
sets Hyprland and fcitx5).

**Upstream's with one change:** `omarchy-update-firmware` ends well when
fwupd has nothing to update (its exit status 2); `omarchy-update-confirm`
links Omarchy A's changelog as what's new; `omarchy-sudo-keepalive` asks with
`sudo true`, not `sudo -v` (which asks for the password even with passwordless
sudo on, as upstream's `omarchy-update` notes); `omarchy-sudo-passwordless`
and its pacman hook name the tablet's package (omarchy-a, omarchy-a-dev)
where upstream's name omarchy-settings (`desktop/install-tree`), and
`package-install` clears the hook's marker after an update, as upstream's
omarchy-settings.install does.

**Taken unchanged** for the launcher's Uninstall: `omarchy-remove-launcher-entry`.

**Changed for touch and the tablet in the shell.**
The Display panel is upstream's with one more row (auto-brightness;
rotation lock and Stay Awake are the control center's); its commands run on labwc (`omarchy-monitor-state`
reads wlr-randr, `omarchy-brightness-display` takes upstream's `--monitor`),
the iPad's `Unknown-1` connector counts as the built-in display, and the
rotate menu stays shut (the screen turns with the iPad), as do the resolution
and refresh rows (no labwc command; an iPad's panel has one mode). Upstream's text size
slider ships unchanged. The Power panel is upstream's reading the iPad's
battery as it is: charging from the battery's own state, the charger from
sysfs, the percentage smoothed as on iOS (a phone's gauge jumps under load;
the empty-battery sleep reads the raw value), no rotating phrases, scrolling on short screens. Smaller
changes: the bar (narrow-bar pages, notch and rounded-corner insets from
orchard's screen data for the board, `/usr/lib/orchard/screens.json`, at the
physical mode reported by wlr-randr on labwc, ear paging beside a wide notch with
compact forms of the clock and battery, a hidden bar unmaps because labwc
never brings back a parked layer surface, no drag-reorder by finger, and its surface
is only the strip: upstream spans the screen so Hyprland cannot pull a dragged
pointer off the bar, which costs a full-screen layer on every frame), indicators
(no hover reveal on touch), the lock (clock above or beside six PIN slots and the
shell's keypad, the wallpaper sharp under a `lock.scrim`, a wrong PIN in the theme's red; a 30 s lit lock, wake
only by Home and Power), the idle service (omarchy-powerd's idle), the keyboard
panel, menu and overlays (below the on-screen keyboard), the app grid (a text
field for the on-screen keyboard, and no version under the selected app; the
shell itself opens the launcher instead), the menu's bar logo (opens the
launcher), the image picker (fits a phone's width), `Commons/Color.qml` (cyan, blue and yellow from the theme, `lock.scrim`), the network, power and Bluetooth panels (the
state behind their bar icon in each one's `Status.qml`, shared with the status
cluster), network rows (long press for Forget and
Change passphrase), Bluetooth pairing feedback, the background (no Hyprland
boot cover or theme intro videos, software decode at panel size, no startup
signal of its own when the session starts locked), the lock (taken at session
start, lifting Labwc's startup cover; `plugins/lock/Service.qml`), wallpaper
readiness (`LockView.qml`),
`config/omarchy/shell.json` (the tablet's bar
and the plugins it turns off).

**Menu.** `default/omarchy/omarchy-menu.jsonc`: Activity opens Omactivity, Setup > Monitors opens the Display panel, Maximize
Windows toggles, the Agent section shows only once the agent commands are
installed, Agent > Make something only once omarchy-agent-make is,
Screensaver only where a screensaver is, and each Setup > Defaults list only where its
command is. `desktop/install-tree` also points Suspend at the kernel's
charger PM readiness.

**Translations.** `desktop/install-tree` ships upstream's `cli.json` in every
language at the pin, for the upstream commands it ships; English is upstream's
with our `default/i18n/en/cli.json` over it. `shell.json` is ours: it adds the
auto-brightness and captive-portal keys.

**Upstream files besides `bin/`.** `desktop/install-tree` also takes the
browser policy helper (`install/helpers/as-root.sh`, `browser-policy.sh`) and
what it installs (`default/chromium/`, `default/firefox/policies.json`,
`config/chromium-flags.conf`), for Install > Browser. Upstream's other
`install/helpers` serve its installer and pacman channels and stay out.
The package sets `OMARCHY_PATH` for login shells in `/etc/profile.d/omarchy.sh`
through upstream's `env-bootstrap`, which also gives the desktop and login
shells mise's account-dispatch wrappers, its shims and `~/.local/bin`. The
pinned `/etc/mise/conf.d` files ship with it: the Agents panel installs and
runs Claude, Codex and Grok as upstream does. Omarchy A still has no
`/etc/omarchy.conf` or dev checkout link of its own.

**QtQuick's version.** `desktop/install-tree` writes `import QtQuick 6.11` for
`import QtQuick` in the installed shell, so Quickshell has nothing to rewrite
when it loads it (`OmarchyLoadPatch`), which costs memory. The files in this
repository keep upstream's line.

**Power profiles.** Upstream installs power-profiles-daemon. Its drivers
work through ACPI platform profiles, amd-pstate, intel_pstate or the CPU's
energy preference, none of which an Apple A-chip has, so on a tablet it
would switch profiles and change nothing. Omarchy A ships
`omarchy-powerprofilesd` and `powerprofilesctl` instead
(`configuration/powerprofilesd.c`, `powerprofilesctl.c`): the same D-Bus API
under both names, so upstream's `omarchy-powerprofiles-*` commands, menu and
Power panel work unchanged, in about 1-2 MB of memory where a GLib daemon
takes 5-8 MB. Balanced keeps the kernel's settings; Power saver and
Performance tune the CPU and GPU frequency response (its profile table
lists the knobs). The omarchy-a package conflicts with
power-profiles-daemon.

**Our own files** (no upstream counterpart): the control center
(`shell/controlcenter/`, its bar button `shell/plugins/control-center/`), the status cluster (`shell/plugins/status/`, fitted to the notch's ear on the lock screen's row), the launcher
(`shell/launcher/`, `configuration/launcher-recent-files.c`,
`bin/omarchy-launcher-backdrop`), the labwc config, theme renderer
and window buttons (`labwc-*`, `configuration/render-labwc-*.c`), the on-screen keyboard
(`bin/omarchy-keyboard`, `shell/plugins/keyboard/`), the bar's Overflow widget,
the screen flash, the Home button and overview, rotation lock, auto-brightness,
volume keys, the background picker process, Bluetooth pairing window,
`uwsm-app` (apps in their own systemd scope), KDE colours, fastfetch/starship/foot/fontconfig defaults, the pinned Tokyo Night
palette in `theme/` and our migrations.

## Moving the pin

1. Take the old pin (base), our `desktop/shell/` (ours) and the new upstream
   (theirs) as three trees. For every file of ours that exists upstream:
   unchanged from base → take theirs; changed → `git merge-file ours base theirs`
   and resolve by hand. Files we rewrote outright (see above) stay ours; read
   upstream's diff for fixes worth porting. Copy files upstream added to
   `shell/`; drop the ones it deleted.
2. Find commands the new files call that the tablet lacks
   (`omarchy-*` in `shell/`, `bin/`, the menu). Add an upstream command
   unchanged when it is small and has no Hyprland dependency, port it under its
   upstream name when the tablet needs it, or leave it out when only a hidden or
   Hyprland-only path calls it.
3. Check `omarchy-i18n` keys of shipped commands against `cli.json`.
4. Bump `desktop/upstream.lock`, `desktop/shell/UPSTREAM_COMMIT` and the
   recipe's `_omarchy` and checksum in OrchardLinux/packages together.
5. Run the tests, then boot the tablet: login, bar and every panel, lock and
   wake, theme switch, the menu, the app grid, rotation, the on-screen keyboard.
