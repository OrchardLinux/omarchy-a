---
name: omarchy-a-app
description: Build an app, game, or tool that runs on this Omarchy A device (an iPhone, iPad or other Apple device running OrchardLinux's omarchy-a), or on one from a laptop. Use whenever the target is the phone or tablet ("make me a game for this phone", "build a tool on here", "something that runs well on this device"). Prefer pure QML run by qml6 over web apps. Covers the device's limits, the Omarchy theme and font, the launcher entry, testing without node, and checking it on the screen.
---

# Building an app for an Omarchy A device

Omarchy A is Omarchy on Apple phones and tablets: labwc as the compositor, a
Quickshell desktop, Arch Linux ARM. Many of these devices have little memory
and no GPU driver, so build for them on purpose. `example/` beside this file
is a complete app made this way, a Snake game, to read and copy from: the
window and touch handling in `src/Main.qml`, its rules in `src/Rules.js`, its
tests, and `bin/install`.

**Where are you?** Check for `/usr/share/omarchy` and run `uname -m`.
- **On the device:** build, install and test right here, with the paths below.
- **On a laptop with orchard:** build there, then copy files with
  `orchard push <file> <device path>` and run commands with
  `orchard exec -- sh -c '...' </dev/null`. Create directories first with
  `orchard exec -- mkdir -p`. Copy large files one at a time, and check sizes
  or checksums afterwards.

## Default: pure QML under qml6, not a web app

- **No web apps by default.** Firefox is the only browser on the device and
  the heaviest thing it runs: on a phone it takes about 30 s to start cold
  with little memory free. A second tap while it starts opens another
  Firefox, and both can hang on a blank white window. Build a web app only
  when you're asked for one.
- **There's no compiler** (no gcc, g++ or make), and usually no node or git.
  python3 is installed. `qml6` (qt6-declarative) is there, with QtQuick,
  QtQuick.Controls (Material), QtCore and Qt Multimedia. One `Main.qml`, plus a
  `.pragma library` JS file for the logic, needs no build step.
- **Keep the logic in its own JS file** so it can be tested without a display.
  Test it under qml6 offscreen: a `tests/*_test.qml` that imports the JS file,
  prints `ok` or `FAIL` for each check with `console.warn`, and calls
  `Qt.exit(0)` or `Qt.exit(1)`. Run it with
  `QT_QPA_PLATFORM=offscreen QT_FORCE_STDERR_LOGGING=1 qml6 tests/rules_test.qml`.
  Each line arrives prefixed with `qml: `. The example's `bin/test` uses node
  where there is one and qml6 otherwise.
- **Ask before installing packages,** git included (`sudo pacman -S git`).

## Device facts that change the code

- **Memory:** an iPhone 6 has 1 GB, often with only 100 to 250 MB free. Check
  the app's memory on the device with `ps -o rss= -C qml6` (in KB).
- **Rendering:** where Mesa can't drive the GPU (`MESA: error: ZINK` in the
  app's output), OpenGL runs on the CPU. Run with `QT_QUICK_BACKEND=software`:
  Qt Quick's own software renderer cut the example from about 140 MB to about
  75 MB on an iPhone 6.
- **Screen:** a phone is 375x667 logical and a tablet much larger. Windows
  open maximised below the bar. Size the layout from the window, and measure
  it again when it resizes.
- **Touch first:**
  - Make targets at least 44 px.
  - Use gestures anywhere on the screen: a full-window MouseArea beneath the
    controls, with a swipe threshold of about 18 px.
  - Nothing should depend on hover.
  - Keep keyboard shortcuts too: Space for the main action, Q to quit, the
    arrow keys, and ? for help.
- **Give the first input time.** A game that starts moving on its own can be
  lost before a hand is ready, so wait for the first touch.

## Omarchy look

- **Theme colours:** read `~/.local/state/omarchy/current/theme/colors.toml`
  with XMLHttpRequest. Reading a file that way needs
  `QML_XHR_ALLOW_FILE_READ=1`, which the launcher sets.
  - The keys are named, not numbered: `accent`, `background`, `foreground`,
    `red`, `green`, `yellow`, `blue`, `magenta`, `cyan`, `muted`, and so on.
  - Read the file again when the app becomes active (`Qt.application.state`),
    so a theme switch shows up.
  - Fall back to `#FFD60A` for the accent.
- **Font:** `JetBrainsMono Nerd Font`. Plain `Text` doesn't inherit the
  window's font, so set `font.family` on every Text. The generic name
  `"monospace"` doesn't resolve.
- **Style:** Material dark, sharp corners (labwc doesn't round windows), and
  `qsTr()` for every string.
- **Saved state:** use QtCore `Settings`, with `location:` set to a file under
  `StandardPaths.GenericConfigLocation`.

## Install and launcher entry

- **Where it goes:** install the app to `~/.local/share/<name>/`. Write
  `~/.local/share/applications/<name>.desktop` from an install script, because
  Exec and Icon need absolute paths:
  `Exec=env QML_XHR_ALLOW_FILE_READ=1 QT_QUICK_BACKEND=software qml6 /home/<user>/.local/share/<name>/Main.qml`
- **StartupWMClass is required.** Without it, tapping the icon again opens a
  second copy instead of bringing the running one back.
  - qml6 can't set its own app id. Qt names the window
    `org.qt-project.<real program name>`.
  - On Arch Linux ARM `qml6` links to `qml`, so the id is
    `org.qt-project.qml`.
  - Work it out in the install script (the example's `bin/install` does):
    `wm_class="org.qt-project.$(basename "$(readlink -f "$(command -v qml6)")")"`
- **The shell caches launcher entries.** If you change an existing entry's
  StartupWMClass, the shell has to restart before tapping the icon brings the
  window back. Ask the person to do that.

## Check it on the screen

These commands need the session environment, which a terminal on the device
already has. Over ssh or orchard, set
`export XDG_RUNTIME_DIR=/run/user/1000 WAYLAND_DISPLAY=wayland-0` first.

- **Screenshot:** `grim -c /tmp/shot.png`, then look at the picture.
- **Launch it the way a person does,** from its icon. A copy started with
  `setsid` from a remote shell can stay hidden behind the home screen, so
  don't trust that path for visual checks.
- **Keys:** `/usr/libexec/omarchy-wtype` sends key presses to the focused
  window (`-k Escape`). There's no tool for simulated touches; ask the person
  to tap or swipe.
- **Is the window there?** `omarchy-shell shell focusWindow <pattern>` prints
  true or false, matching app ids and titles.
- **Stopping test copies:** don't use `pkill -f` with a pattern that also
  appears in your own command line, or it kills your shell. Check
  `/proc/<pid>/cmdline` for each `pgrep -x qml6` result instead.
- **The person may be holding the device.** If the app shows activity you
  didn't cause, stop sending input.

## An app for yourself, or one for Omarchy A

Everything above is for an app a person builds and keeps on their own
device: plain QML, Python, a web app when asked, whatever works for them.

An app meant to ship in Omarchy A itself, on every user's device, has a
higher bar. If that's the goal, say so to the person and follow this instead
of shipping the quick version:

- **Design first.** Its screens are designed and approved by the Omarchy A
  maintainer before code, built only from the design file's existing
  components (OrchardLinux's `expose.pen`).
- **Qt 6 and QML, built natively.** No Python, no GTK, no GNOME or KDE
  libraries, no web view as the UI. Omarchy A is a Qt/Quickshell system.
- **One platform.** It runs on every board, 64-bit and 32-bit, including
  1 GB phones without a GPU driver.
- **Its own repository under OrchardLinux,** MIT-licensed, with CI that
  builds the package for aarch64 and armv7h and starts the app once
  headless. The app id is `org.orchardlinux.<name>`.
- **Packaged in OrchardLinux/packages,** following the app's releases, and
  installed by Omarchy A's image.
- **The icon** comes from Omarchy's icon sets where one fits (a browser uses
  `omarchy-browser`); the package also ships its own hicolor icon so it never
  falls back to a generic one.
- **It behaves like the rest of the shell:** theme colours and font as above,
  text fields that work like the shell's (blinking caret, word deletion,
  selection, the on-screen keyboard), and it comes to the front when launched.
- **Tested in the simulator before any release.**

Examples built this way: OrchardLinux/omaweb (a browser) and
OrchardLinux/omactivity.

## Before calling it done

- The tests pass (`bin/test`).
- Memory measured on the device.
- Looked at in the current theme.
- Launched from the icon, then the icon tapped again: still one process.
- Used or played all the way through.
- A README with the controls, plus `bin/install` and `bin/test`.
- Test copies and scratch files cleaned up.
