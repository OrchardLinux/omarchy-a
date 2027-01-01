# Power, lock and sleep: the state model

`omarchy-powerd` (`system/overlay/usr/libexec/omarchy-powerd`) is the one owner
of the screen, the lock request and sleep. Its state machine, the `Machine`
class, has no I/O and no clocks; `tests/test_powerd.py` walks every reachable
state with every input and checks the invariants below. Whether a board may
suspend at all is not decided here or by device data: every board may (see
orchard `docs/bring-up/suspend.md`); this model decides when.

## Requirements

1. Power, released after a short press on its own, requests lock and eases the
   backlight to dark over 240 ms. Home and Power pressed together on a lit
   screen take a screenshot (`omarchy-capture-screenshot fullscreen`) when the
   first of them comes up within 1.5 s; Home then does not open the dock.
   Volume Down and Power do the same, for a phone without Home.
   Held longer (the DFU
   and restart combination), they do nothing. Sleep follows
   only after the screen stayed dark for a short while. Idle
   screen-off has an eight-second grace period before requesting lock, or,
   with an earlier screen-off time (`idle.blank`), until the lock's time.
2. **The first press always wakes.** No press is lost or replayed.
3. **Press to lit well under 1 s** (target ≤ 0.5 s), measured and logged per wake.
4. Every input has one defined effect in every state, and a press causes exactly
   one transition.
5. Home is not Power: Home never darkens or sleeps.
6. Any suspend, whatever started it, is preceded by lock and dark.
7. Playback keeps playing: dark and running instead of asleep, volume keys
   working.
8. A board without suspend behaves the same, minus sleep.
9. Being plugged in lights the screen, as on any tablet, asleep or awake,
   unless a Smart Cover is closed (the cover keeps the screen dark until it
   opens). Being unplugged wakes the kernel (orchard) but stays dark and sleeps
   again.
10. **A lock takes effect at once and never depends on the shell.** In the same
    step as the dark, before the shell is asked for anything, the daemon takes
    every input device (`EVIOCGRAB`): no touch or key reaches any app. It lets
    them go only when the session lock holds (the compositor then gives input
    only to the lock screen). Until then the screen stays dark and a press
    lights nothing; it is kept, and the lock screen lights once the lock holds.
    A hung or starting shell means a dark tablet that takes no input, never an
    unlocked one; a broken one gets a new desktop session, which starts
    locked (below). The idle lock is the daemon's own timer too.
11. An empty battery puts the tablet to sleep and keeps it there: never a
    power-off, which would start iOS on the next boot. UPower suspends at
    its 2 % level (`/etc/UPower/UPower.conf.d/60-omarchy-a.conf`); while the
    battery is at that level and discharging, Power and Home leave a dark
    tablet dark, so it does not light only to sleep again 25 s later. A
    charger that charges wakes it.

## Login: the session starts locked

There is no login screen. At boot greetd starts the tablet's session without a
prompt (its `initial_session`), and the session starts locked: the shell takes
the lock as soon as its PIN check (`/etc/pam.d/omarchy-lock-password`) is
known, and Labwc's startup cover lifts only once the lock is drawn, so nothing
of the desktop is seen before the PIN. Without a PIN check the lock cannot be
taken and the desktop stays hidden. Labwc lifts its cover after a bounded wait
(6 s, 60 s over the boot splash), and a shell started again in a running
session has none: so the shell itself maps none of the desktop's windows
(Home, the dock, the bar, notifications, overlays) until the compositor
confirms the lock (`secure`), or the session starts without one
(`Startup.desktopHeld`, `Commons/Startup.qml`). Only the wallpaper, the
lock's own, is drawn before. The lock's drawn first frame is also the installer's
"ready" (`/run/omarchy-session/ready.json`).

**Without a PIN.** Settings › Privacy & Security › Lock & PIN › *Require PIN
on wake* (`security.requirePin` in the user's `shell.json`, true unless set to
`false`) turned off means no session lock is taken: the session starts on the
desktop (the shell decides once it has read `shell.json`, behind the startup
cover), and a lock request (Power, the idle lock, the Smart Cover, the menu's
Lock, a suspend from elsewhere) is answered `ok` with `status` reporting
`secure`, the state the user chose. Nothing changes here: the daemon darkens,
holds input until that answer, sleeps after the settle time, and a press lights
the desktop. A lock already held when the setting is turned off stays until it
is unlocked. The PIN itself is kept (Sign-in), and SSH and the serial console
never used it. Turning the setting off takes the current PIN: the session
locks, and only an unlock by PIN on the lock screen (not a fingerprint)
turns it off; a wrong PIN changes nothing and counts as on any lock. Turning
it on takes effect at once.

**Changing the PIN.** The PIN is the installer's: a SHA-512 crypt hash per
user in `/etc/orchard/pin` (`user:hash`, root's, the user's group, mode
0640), which `/usr/lib/orchard/pin-check` checks for the
`omarchy-lock-password` and `greetd` PAM services. Settings › Lock & PIN ›
*Change PIN* locks the session (with or without *Require PIN on wake*) and
asks on the lock screen's PIN entry for the current PIN, through the lock's
own PAM check (its failed attempts and pam_faillock count as on any lock; a
fingerprint does not count), then for a new PIN and for the new PIN again.
`/usr/lib/omarchy-a/pin-change`, run through pkexec (polkit lets the tablet's
own active session without a password: rule `60-omarchy-tablet-pin.rules`),
takes both PINs on stdin, checks the current one again with `pin-check`
(a wrong one costs 2 s, and requests run one at a time), and renames a new
file with the new hash, the same owner and mode, over the old one; then the
session unlocks and a notification says the PIN changed. *Cancel* in the
keypad's empty cell keeps the PIN: before the current PIN is in, the lock
stays as any lock; after it, the desktop comes back. A dark screen or any
lock request ends the change, so a checked PIN never waits for someone
else's new one. No PIN is logged.

Logout ends Labwc, and `arch-ipad-login-session` starts it again behind the
lock, in the same login session; so does a crash. A desktop that ends within
10 s three times in a row is not restarted: greetd's default session
(`omarchy-session-failed`) says so in the journal, and serial and SSH are there.

## One owner

A system service, because it serves the session from its first frame on, and
because system services thaw with the kernel while `user.slice` stays frozen a
little longer. No user-space code runs before the kernel's device resume
finishes, so that time is the floor for press to lit: a driver that blocks its
resume (`apple_z2`, ~3.4 s in round 5) has to be fixed in the driver. Kernel log
times inside resume cannot measure this (printk showed 133 ms for what ktime
measured as 3.36 s); the key timestamps can. It:

- reads the `gpio-keys` input device itself (Power, Home, the volume keys), with kernel
  timestamps on `CLOCK_MONOTONIC`. labwc binds neither Power nor Home (Home
  only so that the focused app does not get it). Home let go after a press
  alone on a lit screen starts `omarchy-home-button` in the session at once:
  the action comes from the button, so no keyboard state, held modifier or
  compositor binding can swallow it. A press that woke a dark screen (also in
  the grace before the lock) or was half of Home + Power starts nothing, and
  the script leaves a locked session alone;
- reads the volume and Mute keys of every input device that has them (gpio-keys,
  the Apple SMC's, a USB or Bluetooth keyboard, also one that connects later)
  and changes the volume itself, at once, in every state, locked or not: Volume
  Up and Down step the default output by 5 % (on multiples of 5, at most
  100 %), also while the key is held: on the kernel's repeats, or, for a device
  that sends none (the side buttons of 64-bit boards), every 0.11 s after
  0.4 s, at most 20 times; Mute toggles its mute. The percent is the slider's:
  PipeWire's volume is position^(2/3) (`Commons/VolumeCurve.js`; `powerd.c`
  and `omarchy-volume` have the same curve, and the tests compare them). Volume Down
  pressed while Power is held is the screenshot instead. A volume key never
  touches the panel or the state. The keys are counted in the key loop and
  applied by a worker thread of their own, through `wpctl` as the session's
  user (the active user comes from logind's `/run/systemd` files, no process):
  presses during a change add up and go out together, and neither PipeWire nor
  the lock jobs hold up the other. Then it asks the shell for its volume OSD,
  with one request on the shell's socket that never waits: a busy, hung or
  starting shell shows no OSD but cannot delay the change. labwc binds the
  keys to nothing (`/usr/bin/true`, `allowWhenLocked`), so the focused app and
  the lock screen do not get them. The side ring/silent switch, also
  `KEY_MUTE`, is `omarchy-mute-switch`'s (`docs/tablet-sensors.md`): it holds
  the key down while on silent, so the Mute binding is `onRelease` (labwc
  repeats a held binding, and would start `/usr/bin/true` at the repeat rate);
- reads every input device that reports `SW_MACHINE_COVER` (the iPad
  Smart Cover; the kernel names two hall sensors, each its own device). The
  cover is closed while any sensor says so: closing it is a `lock`, opening
  it a `wake`, and plugging in a charger while closed keeps the screen dark.
  The kernel wakes the iPad from sleep when the cover opens;
  the sensors are polled and report the opening right after resume;
- owns the backlight: it fades to brightness 0, then blanks through `bl_power`
  where available so panels that clamp brightness to a lit minimum also go
  dark. It clears any brightness set while blanked before unblanking and
  raising brightness. The display pipeline stays on, so lighting it again
  needs no modeset and shows the lock screen it last showed;
- remembers the last lit level in `/var/lib/omarchy-powerd/brightness` each
  time the screen goes dark and at shutdown, and restores it once per boot (half
  brightness if nothing is remembered, never below 5%). `systemd-backlight` is
  disabled: it would save the dark 0 and start every later boot at its minimum;
- blocks input on every lock: it holds (`EVIOCGRAB`) every input device that
  gives the session input, which is every device with keys or buttons
  (keyboards, touchscreens, gpio-keys, the Apple SMC's, mice; not an
  accelerometer, not a cover sensor alone), in the same step as the dark and
  before the shell is asked. A device in the key list is held through the fd
  the daemon reads its keys from, so Power, Home and the volume keys keep
  working. A device that appears while input is blocked (a keyboard
  connecting) is held as it appears. It lets them go when the lock holds,
  then reads the cover sensors again (one that shares a device with the keys
  heard nothing while held);
- asks the session's shell to lock (as the session's user, the user from
  logind's `/run/systemd` files: `omarchy-shell lock lock`, then `status`
  until `secure`), and asks again until the lock holds: every 0.5 s for the
  first minute (a shell's first start after boot takes tens of seconds on the
  slowest boards), then every 5 s, and at once after a press. Once the shell
  answers `ok`, the compositor has 8 s to confirm before it is asked again.
  There is no failed lock and no "Unable to lock": a shell that is hung,
  gone, or refuses (`missing-pam`) leaves the tablet dark with input blocked.
  A dark tablet that never lights again looks dead, so a shell that has run
  for a minute (its display socket's age) and has not taken the lock in 10 s,
  or no shell after a minute, gets the desktop session started again as after
  boot (`/run/greetd.run` removed, greetd restarted), at most once per 90 s:
  the new session starts locked, its lock holds and the screen lights.
  The on-screen keyboard is hidden after the lock, not before it. No session
  (or greetd's fallback) has nothing to lock;
- runs the idle timer: no input on any input device for the user's timeout
  while lit (`idle.lock`, 5 min; 0 or Stay Awake, Settings › Display › *Always on display*: never) is `idle`, and ten
  seconds before it the panel dims to half its range (never brighter than it
  is), which any input takes back. A screen-off time before it (`idle.blank`,
  Settings › Display › *Screen off after*; 0, the default, or not before
  `idle.lock`: with the lock) makes `idle` come that much sooner: the screen
  goes off unlocked, and the idle grace then lasts until `idle.lock` is due
  (at least its eight seconds), or until input when `idle.lock` is 0, so the
  tablet stays awake with the screen off. Any input in that grace lights the
  desktop; the daemon holds the input devices as in the dim (also when the
  panel was too low to dim), so that tap reaches no app. During the dim the daemon holds every
  input device except its own keys, so the tap that takes the dim back only
  lights the screen and reaches no app; each device goes back to the session
  once its touch ends (a device with a finger already resting on it stays
  with the session). The devices are drained once a second, and watched event
  by event during the dim, the idle grace and until those held devices are
  let go. The shell tells
  it the times (`idle-config SECONDS [SCREEN-OFF]`) and, while an idle
  inhibitor holds the screen up (a video, a game: only the compositor knows),
  says `active` every 30 s or less. A shell that stops sending changes nothing but that:
  the timer runs out as usual. Until the shell has said otherwise, the
  timeout is 5 min;
- requests sleep through logind, and holds a logind delay inhibitor so that a
  suspend from anywhere else comes through here first (`PrepareForSleep`);
- takes the session's inputs over `/run/omarchy-powerd.sock` (group `video`):
  `/usr/libexec/omarchy-powerctl idle` (the lock screen's blank timeout),
  `wake`, `lock`, `input` (lit or dark, for lock-screen taps), `idle-config`,
  `active`, `status`. Upstream's `omarchy-system-lock` and
  `omarchy-system-wake` send `lock` and `wake`.

The service runs with `OOMScoreAdjust=-1000` (the OOM killer never picks it),
`Nice=-10` (ahead of the session under load; a nice value, not a realtime
policy, which could starve the system if a thread spun; what it starts runs
at the normal priority) and its memory locked as it is used (`mlockall` with
`MCL_ONFAULT`, `LimitMEMLOCK=infinity`), so no press waits for it to be paged
back in.

No state is inferred from brightness or files. After a restart the state is
`ON` and the panel is lit: it fails towards a visible, locked-or-not screen.
An update of the package restarts the daemon (`package-install`). When stopped
normally with the screen lit, the old daemon leaves it at the user's level
(not dimmed, not halfway through a fade). When stopped with the screen dark,
it finishes any dark fade and leaves OLED and LCD panels black until the
daemon restarts or the system boots. A brightness write while dark no longer
replaces the saved level at shutdown, even on an LCD; the next start restores
the last lit level.

## States and their invariants

| State | Panel | System | Invariants |
|---|---|---|---|
| `ON` | lit or fading in | running | `inflight` may still be true right after a wake. |
| `GRACE` | fading out, then dark | running | Idle only; no lock or suspend requested until the grace expires: eight seconds, or until the lock's time after an earlier screen-off (`idle.blank`), or never when `idle.lock` is 0. |
| `SETTLING` | dark | running | Lock requested; settle timer armed or expired. Nothing suspended yet. Input blocked until the lock holds. |
| `DARK` | dark | running | Dark and awake with no timer, **only** for playback, a sleep inhibitor (SSH, serial console, `pacman`, or `logind`), or a board that cannot suspend. |
| `SUSPENDING` | dark | entering, asleep, or leaving sleep | Entered only from `SETTLING` with the lock confirmed, or from a logind signal. `inflight` is true. |

**Can screen-off and sleep conflict? No.** Every non-`ON` state targets dark;
backlight animation is visual state, not authorization to sleep. A pending
fade-to-dark is completed before any suspend/inhibitor release. The only way
to request sleep is
`SETTLING` → `SUSPENDING`, which requires dark and a confirmed lock. The panel
is lit only by the transition to `ON`. The tests assert this for every reachable
state: panel dark exactly when state ≠ `ON`, and `suspend` only ever dark and
locked. A sleep can still be finishing behind a lit screen for a moment (`ON`
with `inflight`), because the press lights the panel without waiting for it.

**A dark screen never silently means running indefinitely.** Power enters
`SETTLING` immediately. Idle first enters `GRACE`, then `SETTLING` if no input
arrives within eight seconds (or by the lock's time after an earlier
screen-off). Only the reasons listed for `DARK` hold it there, and a
screen-off the user chose with no idle lock (`idle.blank` set, `idle.lock` 0)
holds it in `GRACE`. A
suspend that did not happen is tried again after the settle time. After three
attempts in a row that the kernel aborted with nothing pressed, it backs off:
dark and locked in `SETTLING`, it asks again only after ten minutes
(`BACKOFF_SECONDS`), because every aborted attempt freezes the tablet for seconds
and drops USB. A press lights as usual; a press or a sleep that happened starts
the count again.

`ASLEEP` is not a state of the daemon: frozen, it cannot be in one. It is the
part of `SUSPENDING` it does not run in; the log tells them apart (below).

## Inputs

| Input | Source |
|---|---|
| `power`, `home` | gpio-keys, with the kernel timestamp: Home and a Power on a dark screen on key **down**; Power on a lit screen on key **up** after a short lone press. Home + Power and Volume Down + Power are no machine event: they run the screenshot in the session |
| `idle` | the daemon's idle timer; the lock screen's blank timeout |
| `idle-config SECONDS [SCREEN-OFF]`, `active [SECONDS [SCREEN-OFF]]` | shell: the user's idle lock (0: never) and screen-off time (0 or absent: with the lock), and an idle inhibitor holding the screen up. Not machine events |
| `dim`, `undim` | the daemon's idle timer, ten seconds before `idle` (also still a request); any input restores the level from before. Not machine events: the state stays `ON` |
| `brightness PANEL LEVEL EXPECTED`, `als-state` | automatic brightness (`docs/tablet-sensors.md`): a write is accepted only while lit, not dimmed or fading, and only if the panel still holds `EXPECTED`, so a manual change or a dark screen stops it |
| `lock` | the menu's Lock (`omarchy-system-lock`): lock at once, no grace; closing the Smart Cover |
| `wake` | lock screen: input while lit; opening the Smart Cover |
| `settle` | settle timer |
| `grace-ended` | eight-second idle grace timer |
| `lock-ok` | the session lock holds (`secure`); asked for until it does, so there is no failed answer |
| `playing`, `not-playing` | playback watch while dark: PipeWire's changes as they come, local and `logind` sleep inhibitors every 10 s |
| `sleep-signal` | logind `PrepareForSleep(true)`, someone else's suspend |
| `sleep-ended` | logind's `PrepareForSleep(false)`, or `systemd-suspend.service` finished; the kernel's `suspend_stats` say how it went |
| `sleep-aborted` | as `sleep-ended`, but `suspend_stats` counted only failed kernel attempts |
| `suspend-refused` | `CanSuspend` is not yes, `na` or `no`: not now, asked again after `RETRY_SECONDS` (60 s) |
| `suspend-unavailable` | `CanSuspend` is `na` or `no`: this board cannot sleep |
| `suspend-blocked` | a sleep inhibitor appeared just before asking |
| `suspend-busy` | a wakeup event was in progress at the `wakeup_count` handshake, or the request failed |
| `timeout` | the suspend never began: no `PrepareForSleep(true)`, no kernel attempt, in 30 s awake |

**Playing** means any of:

- an SSH session in use: a live process under a forked `dropbear` child whose
  parent is `dropbear`, or an active remote `systemd-logind` `user` or
  `user-early` session with `REMOTE=1`,
- a serial console login in use: an active `systemd-logind` `user` or
  `user-early` session with a non-empty `TTY` and no `SEAT`, such as `ttyGS0`
  or a hardware UART,
- a `pacman` transaction: `/var/lib/pacman/db.lck` exists and a non-zombie
  `pacman` process is running, however long it stays quiet,
- a `logind` **block** inhibitor for `sleep` (`BlockInhibited`), or
- a PipeWire `Stream/Output/*` node in state `running`.

**In use** means something was typed in the session or shown in it within the
last 10 minutes (`SESSION_IDLE_SECONDS`). powerd reads it from the newest
access or change time of the session's terminal (`/dev/pts/N`, `/dev/ttyGS0`:
the kernel stamps it on each read and write, to 8 s, which is also what `w`
shows as idle) or, for a command run without a terminal (`ssh HOST CMD`,
`scp`, `sftp`), of its pipes. A connection left open and unused, keepalives
and all, lets the tablet sleep 10 minutes after its last use, as if nobody
were connected.

These three holds are powerd's own (`dropbear`, `session`, `pacman`), and
they let go whenever a battery is discharging under 10 % (`HOLD_MIN_PERCENT`):
then the tablet sleeps as usual, whatever runs. They also do not override an
empty-battery or external (`PrepareForSleep`) sleep, including its retries
after a kernel wake, until the screen lights again.

While the screen is dark, powerd keeps one `pw-dump --monitor` open as the
session's user, which prints the whole graph and then each change as it
happens; it rechecks local blockers and `logind` every 10 s and logs
`sleep inhibited: <reason>` (`dropbear`, `pacman`, `session`, or `logind`)
when the active reason changes. If `pw-dump` ends (no session, PipeWire
restarting), it starts again 10 s later, and only the sleep inhibitors count
meanwhile. Test without audio: `systemd-inhibit --what=sleep sleep 60`.

A suspend that powerd asks for while a **USB host** has configured the
gadget (a computer the tablet is plugged into: a `/sys/class/udc/NAME/state`
reads `configured` and `gadget/suspended` does not read `1`) turns the
gadget's wake off for that one sleep: `/sys/class/udc/NAME/device/power/wakeup`
goes from `enabled` to `disabled` just before `systemctl suspend`, and back to
`enabled` when the sleep ends, is not entered, fails to start, or powerd
stops. Every A7 to A12 board describes its USB device controller as a wake
source, so that a host can wake a retained USB session; with idle suspend that
made a loop, each packet from the host (IPv6 multicast, mDNS) ending the sleep
within seconds: an iPhone 6 Plus slept and woke every ~13 s for four hours,
and never came back from its 163rd suspend. The buttons and every other wake
source still wake it. A wake the kernel left off is not touched, and nothing
is turned off without an active host (`state` can stay `configured` after a
move to a charger, with `gadget/suspended` reading `1`). A host does not keep
the tablet awake: it suspends as it would unplugged. Logged as
`usb-host: NAME: the host's wake is off for this sleep` and
`usb-host: the host's wake is on again`.

During `GRACE`, activity (input on any input device, read by the daemon
itself, or `omarchy-powerctl input`) wakes without requesting a lock; the grace
blocks no input. After grace expires, dark-screen taps are ignored (`input` answers
`dark`). Volume works in every state without lighting anything and does not
restart the settle timer. Explicit locking is never undone by grace.

## Transitions

| From | Input | To | Actions |
|---|---|---|---|
| `ON` | `power`, `lock` | `SETTLING` | block input; dark; lock; arm settle |
| `ON` | `idle` | `GRACE` | dark; arm grace |
| `GRACE` | `power`, `home`, `wake` | `ON` | cancel grace; light; no lock request |
| `GRACE` | `grace-ended`, `lock` | `SETTLING` | block input; lock; arm settle |
| `GRACE` | `sleep-signal` | `SUSPENDING` | cancel grace; block input; lock; finish dark fade before releasing inhibitor |
| `ON` | `home`, `wake` | `ON` | nothing (the session's Home does its home action) |
| `ON` | `sleep-signal` | `SUSPENDING` | block input; dark; lock; let logind go once locked |
| any | `lock-ok` | same | unblock input; let logind go if it waits |
| `SETTLING`, `DARK`, `SUSPENDING` | `power`, `home`, `wake` while the lock waits | same | nothing yet: kept, and the lock asked again at once |
| `SETTLING`, `DARK`, `SUSPENDING` | `lock-ok` with a press kept | `ON` | unblock input; light on the lock screen (cancel settle or suspend) |
| `SETTLING` | `power`, `home`, `wake` | `ON` | cancel settle; light; tell the lock screen |
| `SETTLING` | `settle` | `SUSPENDING` | ask for sleep, if the lock is confirmed; else on `lock-ok` |
| `SETTLING` | `playing` | `DARK` | cancel settle |
| `DARK` | `power`, `home`, `wake` | `ON` | light; tell the lock screen |
| `DARK` | `not-playing` | `SETTLING` | arm settle (not on a board that cannot suspend) |
| `SUSPENDING` | `power`, `home`, `wake` | `ON` | light at once; the sleep ends or aborts by itself |
| `SUSPENDING` | `sleep-ended` | `SETTLING` | stay dark, arm settle: no button woke it (charger, alarm, abort) |
| `SUSPENDING` | `sleep-aborted` | `SETTLING` | as `sleep-ended`; from the third in a row, arm the 10 min backoff instead of settle |
| `SUSPENDING` | `suspend-refused` | `SETTLING` | retry in 60 s, dark and locked |
| `SUSPENDING` | `suspend-unavailable` | `DARK` | until a press; no retry |
| `SUSPENDING` | `suspend-blocked` | `DARK` | as playing; `not-playing` settles again |
| `SUSPENDING` | `suspend-busy` | `SETTLING` | try again after the settle time |
| `SUSPENDING` | `timeout` | `SETTLING` | try again after the settle time |

Every other pair does nothing. Three rules make presses exact:

- **A press is never lost.** Just before asking for sleep the daemon does the
  kernel's `wakeup_count` handshake. From then on any key press makes the kernel
  abort the sleep or end it, at whatever stage, so a press while entering sleep
  cannot leave the tablet asleep.
- **Keys are read before anything else** in each turn of the loop, so a wake
  press is seen before the end of the sleep and decides that a button woke it.
- **Presses from before the panel lit belong to that wake.** They queue while
  tasks are frozen, and the kernel timestamp tells them apart: consumed and logged.
  A press after it lit is a new command, even while the sleep is still finishing
  (the next sleep then waits for it).

**A sleep ends when `systemd-suspend` ends, not when a kernel attempt does.** A
wakeup event just before the kernel starts (`power_supply_changed` counts as one)
makes that attempt fail; systemd-sleep then tries again, and the kernel no longer
checks. The daemon re-arms the handshake when it sees the failure, which narrows
the gap but cannot fully close it: a press in those few milliseconds needs a
second press. `suspend_stats` give only the log's `result=slept|aborted`.

Rapid presses on an awake tablet: the first darkens and locks, a second one
before the lock holds is kept and lights the lock screen as soon as it does
(well under a second with a working shell). After that they toggle `ON` ↔
`SETTLING`, each one instant, and sleep only follows 10 s after the last one
left it dark.

## Values

| | Value | Why |
|---|---|---|
| Idle lock grace | 8 s | Quick wake does not require a new PIN; explicit lock is unchanged |
| Lock: asking the shell again | 0.5 s for 60 s, then 5 s; at once after a press | never given up; `OMARCHY_POWERD_LOCK_FAST_RETRY_SECONDS`; a shell's first start after boot takes tens of seconds on the slowest boards |
| Lock: wait for `secure` | 8 s | after the shell answered `ok`, then asked again; the shell itself keeps asking the compositor until the lock holds |
| Screen fade | 240 ms | Smoothstep easing, reversible immediately; event loop never sleeps for animation |
| Settle (lock requested → sleep) | 10 s | After Power immediately, or after the idle grace expires |
| Desktop idle → lower refresh rate | 5 s | the shell's `idle.refreshRate` (`0` disables); multi-rate internal panels only, respects idle inhibitors and Stay Awake; in the `power-saver` profile also ≥ 30 Hz during hands-off media playback / Stay Awake |
| Desktop idle → dim | 10 s before dark | the daemon's idle timer |
| Desktop idle → dark | 5 min | the daemon's idle timer, set from the shell's `idle.lock` (`idle-config`) |
| Desktop idle → screen off, unlocked | with the lock | `idle.blank` when it is before `idle.lock` (`idle-config`'s second number); the lock follows at `idle.lock` |
| Lock screen idle → dark | 30 s | the lock's blank timer, sent as `idle` |
| Playback check | 1 s, only while dark | `SETTLING` is longer, so it is seen first |
| Suspend never began | 30 s awake | time the loop ran: a gap between two turns counts at most 1 s; once logind or the kernel began the sleep, only its end ends it (last resort: 120 s awake) |
| Retry of a refused sleep | 60 s | `RETRY_SECONDS`; not when `CanSuspend` says the board cannot sleep |
| Backoff after aborted sleeps | 10 min | from the third kernel abort in a row with nothing pressed |

`CLOCK_MONOTONIC` stops in a sleep, and so do kernel and journal times; the log's
`seconds=` comes from `CLOCK_BOOTTIME`. Key timestamps and the time the panel lit
are both taken after the clock runs again, so `press_to_lit_ms` holds.

If logind starts again it may have forgotten the delay inhibitor, so the daemon
takes a new one when it sees logind take its name. The end of a sleep is logind's
`PrepareForSleep(false)` or the end of `systemd-suspend`, whichever is seen first
(the unit's inactive state counts only once it ran or the kernel attempted the
sleep). logind refuses a delay inhibitor until its `PrepareForSleep(false)`
("The operation inhibition has been requested for is already running"), so the
inhibitor is taken after that, or 5 s after the end of `systemd-suspend` if logind's
end is never seen.

Every write to the backlight is a kernel uevent (`backlight_generate_event`) on the
socket the daemon watches for chargers, so a fade writes once a frame; writing on
every turn of the loop made each write wake the loop for the next one.

Later: long press for a power menu. Until then a long press is a press.

## Reading a run from the journal

`journalctl -u omarchy-powerd -o short-monotonic`. Every transition, with the
event's own time (the kernel's for keys):

```
t=245.310114 power: SUSPENDING -> ON cancel-suspend light woke
wake from=ASLEEP-or-entering press=245.310114 lit=245.318402 press_to_lit_ms=8.3
sleep-ended result=slept seconds=46.012 wakeup_irq=78 end=logind awake=2.4
```

`wake from=SETTLING` (or `DARK`) means it never slept: instant by design.
`from=ASLEEP-or-entering` followed by `result=slept` was a real sleep of that
length; `result=aborted` means the press came while it was entering sleep.
`end=` names what ended it (`logind`, `unit`, or `none` for the 120 s last resort)
and `awake=` the time the daemon ran since the sleep began. `suspend did not happen`
means it never began. `press_to_lit_ms` runs from the wake press, so it includes the kernel's resume,
and ends at the start of the brightness transition. Full target brightness is
reached over 240 ms; the loop continues to service wake inputs throughout.
What the panel shows is the last frame; the lock screen's own update follows
when `user.slice` thaws.

## What this replaced

`omarchy-tablet-power` (one process per press, state in brightness and files, a
fixed window after resume), `omarchy-screen-toggle` and `omarchy-greeter-wake`
(a second and third writer of the backlight).
