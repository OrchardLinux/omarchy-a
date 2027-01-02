# Changelog

Notable changes to Omarchy A: what someone using the tablet or installing it
would notice. Kernel, driver, device and installer changes come from orchard;
each release names the orchard release it is built on, and
[orchard's changelog](https://github.com/OrchardLinux/orchard/blob/main/CHANGELOG.md)
covers them.

Add an entry under **Unreleased** in the same pull request as the change. To
release, rename that section to the version (`## [0.3.0] - YYYY-MM-DD`): once
merged, the build of main publishes it, with that section as the release notes
([docs/releasing.md](docs/releasing.md)). Nothing else releases: a new orchard
release is checked here and released on by hand.

## Unreleased

- Booting no longer waits for `dev-zram0.swap` before reaching `sysinit.target`:
  zram0 swap initializes in parallel while `dbus-broker`, `seatd`,
  `systemd-logind`, and the graphical session start, cutting about 5.6 seconds
  from cold boot on an iPad 3 while keeping clean swapoff on shutdown.
- When memory runs out, an app left in the background is closed, with a
  notification that says which, and the app in front is the last to go. Before,
  the app in front could be the one that closed, without a word. On devices with
  2 GB or more it also happens within seconds; a 2 GB one could stall for as
  long as the apps were open. The closed app loses what was not saved.
- iPhones: the Control Center has a torch tile that turns the rear camera's
  light on and off (ykaito).
- Plugging in a charger while a Smart Cover is closed keeps the screen dark
  instead of lighting the display inside the closed cover; opening the cover
  still wakes it as usual.
- Apple A7 boards whose only USB host controller is the internal `apple-a7-wlan` HSIC Wi-Fi bus no longer start `udiskie` at session launch, saving ~46 MiB of RAM on 1 GB devices.
- Logging out no longer leaves a blank screen when the old shell is slow to
  end or hangs: the new session waits for it, ends it after 5 seconds and
  starts its own.
- A tapped Home icon stays dimmed and slightly smaller until its app's window
  shows, so a slow start does not look like a missed tap. A start that takes
  over two seconds also says "Launching …".
- The Home button closes the home screen's search, the Omarchy menu and the
  speed tests, as it does the Control Center and the Notification Center.
- 32-bit iPhones and iPads: H.264 video encoding (x264, and FFmpeg with
  libx264) works on the iPad 4 instead of crashing at start; the image takes
  Orchard's x264 in place of Arch Linux ARM's.
- Home screen: a page you let go of keeps the finger's speed and slows onto its
  place. It used to stop for a moment and then set off again.
- Rootless Podman works on an installed tablet: the root keeps the file
  capabilities its packages set, so `newuidmap` and `newgidmap` can map a
  user namespace. A tablet installed before gets the two back with this
  update; other packages' capabilities return with their next update
  (peterbollen).
- The Control Center opens at once on the iPad 3 instead of after 3 s or
  more, and it and the Notification Center slide in without a jump on their
  first open. Home's icon labels get a crisp drop shadow in place of the
  blurred one, which took a GPU layer per icon (alistairreay).
- The iPhone 6s vibrates for key presses, notifications, calls and alarms,
  with patterns tuned for its Taptic Engine.
- The lock-screen PIN can be changed: Settings › Lock & PIN › Change PIN asks
  on the lock screen's PIN pad for the current PIN, then the new one twice.
  A wrong current PIN or two new ones that differ change nothing and say so;
  Cancel keeps the old PIN.
- The lock screen's PIN keys count a digit as soon as a finger touches them,
  as on iOS: a tap that slides off a key is no longer lost (danlovaj).
- 32-bit iPhones and iPads: the Omarchy splash also shows while the installer
  starts and runs, as on the other devices.
- Wi-Fi is back sooner after sleep where the tablet has been before: it looks
  on the channels it last used before it searches all of them (about 3 s
  sooner on an iPad Air).
- Diagnostic bundle helper (`omarchy-diag`): collects a 0600-permission
  diagnostic archive from allowlisted system/hardware logs and prints a
  Markdown summary for bug reports, redacting secrets, tokens, serials,
  SSIDs, IPv4/IPv6 addresses, MACs, emails, hostnames, and usernames.
- With the screen dark, the touchscreen stays off until the screen lights
  again: a touch in a pocket no longer reaches the PIN keypad of the hidden
  lock screen (ryzensnyper).
- Restart goes back to Linux without DFU on the A8 and A8X tablets when the
  running kernel has the shutdown handlers of OrchardLinux/linux#617:
  `orchard-warm-load` loads the newest installed kernel for kexec when the
  tablet shuts down (`orchard-warm-load.service`, so no kernel image is held
  in memory while it is in use) and the bookmark, the menu's Restart and
  `systemctl reboot` then start the next kernel in place. The load also takes
  kernels installed as loader entries in `/boot/loader/entries` (a dev kernel
  that exists only there), and `orchard-warm-load --default` or `--entry
  NAME` load the entry `/boot/loader/loader.conf` names or a named one.
- Closing an app when memory runs out keeps working after an update. Until
  now systemd-oomd stopped watching the apps, without a word, as soon as the
  user's systemd reloaded its units, which updates of some packages make it do
  (adamcooper).
- The home screen stays on its page of apps when the screen turns: after a
  swipe, turning between portrait and landscape dropped it onto Today
  (ryzensnyper).
- Switching to Edge now selects `cellular-intel-dev` when the Intel cellular
  service is installed and the Edge package is available. Switching back to
  stable restores `cellular-intel`.
- Stereo and mono sound plays on all four speakers of the iPad Pro 12.9-inch,
  not only the two at the Home button end: a stream with fewer channels than
  the speakers is spread over all of them (theappartment).
- iPad Pro 11-inch and 12.9-inch (2018): stereo keeps its left and right as
  the screen turns. Their panel is driven landscape, so the four speakers'
  routing was a quarter turn off: held upright, or with the connector on the
  left, left and right were crossed. Heard on an iPad Pro 11-inch (J317) in
  the four positions; needs the kernel that names their speaker card for the
  routing (OrchardLinux/linux#589).
- The desktop no longer keeps a hidden full-screen copy of the wallpaper in
  graphics memory: about 48 MB more free on an iPad 3 (alistairreay).
- The shell and Qt Quick apps draw through Mesa's PowerVR Vulkan on the A8
  to A10 rather than Zink's OpenGL on top of it: the shell's PSS fell from
  206-209 MB to 169 MB on the iPad mini 4, and a photo grid swipe holds
  60 fps. A window hidden behind the lock no longer stops the shell: with a
  PIN set, the PIN pad shows instead of the boot logo staying (adamcooper).
- An idle desktop starts about a tenth as many programs: the check for a lost
  GPU waits for the shell's log to grow instead of reading it every two
  seconds, and notices a loss at once
  (adamcooper).
- On iPhones with a CS42L75, apps can select the bottom left, bottom right,
  rear and front microphones. All four inputs have 35 dB of gain and peak
  protection. One filter per microphone keeps the processing cost down.
  The bottom left input keeps the default source name for calls.
- The update's "what's new" link opens the notes of what the update
  installs: the newest release on the stable channel, the newest dev build on
  edge. It opened the changelog of work not released yet. Every dev build's
  release page now lists what is new in it.
- Right after the control center or the notification center is swiped away,
  the screen below takes touches again. It ignored them for about half a
  second (vincentvega478).
- iPhone 8, 8 Plus and X: everything on the screen no longer turns tiny after
  sleep in the first session after an install.
- Home screen: a slightly diagonal or upward swipe between pages of apps is
  no longer stopped by the pull-down search (twentyonemore1).
- The battery percentage is right as soon as the battery is read after waking
  the tablet. After a long sleep it could take more than ten minutes to catch
  up. Whenever it is more than 5 points off for 2 minutes, it now goes straight
  to the real value.
- Touch ID: on a tablet whose fingerprint sensor Linux can use, Setup ›
  Security › Fingerprint appears and enrolls a finger that unlocks the lock
  screen, and the 6-digit PIN keeps working beside it. Before, the setup did
  not find the sensor, stopped at its last step for two missing files, and
  replaced the lock screen's PIN check with a check of the account password
  (alexx-avdeev).
- Auto-brightness on the iPhone 8 Plus follows iOS's curve for its screen:
  clearly brighter in a dim room, where it turned the screen down too far,
  and less bright in ordinary indoor light (BLTs-Ice).
- Auto-brightness on the iPhone XR follows iOS's curve for its screen, no
  longer pumps the screen up and down as the phone tilts indoors, and dims
  all the way in a dark room instead of stopping at 15-30 % (danlovaj).
- The Agents panel's Theme, Plugin and App starters, and the menu's Agent ›
  Make something, show only where `omarchy-agent-make` is installed (it is
  still held back). Without it a tap closed the panel and did nothing.

## [0.6.4] - 2026-12-28

### Desktop

- The PIN screen comes first: it appears sooner after the tablet starts
  (about 1.5 seconds sooner on an iPhone 8), nothing of the desktop shows
  before the lock holds (also after a shell crash or restart), and after the
  first unlock the home screen opens on its home page, not on Today.
- Pressing Home on the Today page, or on a later page of apps, goes to the
  first page of apps. Coming from an app, Home still returns to the page the
  app was opened from.
- Swiping between home screen pages runs at 60 frames a second on the iPad
  mini 2 instead of 30.
- The desktop uses less memory: the shell about 8 MB less RAM on the iPad
  mini 2, and the home screen and wallpaper share one window, 24 MiB less GPU
  memory there.
- The Today page stops drawing while the screen is locked, so the GPU and
  display stay idle and save battery (measured on an iPhone 8 Plus).
- The desktop no longer looks every 15 minutes for the usage of AI agents that
  were never used on the device (23 small programs and 17 seconds of processor
  time each time on an iPad mini 2), and swiping to Today no longer keeps
  both cores busy for 10 seconds.
- On 64-bit tablets, Agents → Add account can install Claude, Codex and Grok
  instead of stopping at "installing the CLI failed". A CLI installed another
  way in `~/.local/bin` is visible to the panel too. Existing tablets get this
  at their next login.
- Passwordless sudo, as in Omarchy: `omarchy sudo passwordless` (or Settings >
  Security > Passwordless Sudo) lets sudo run without the password for 15
  minutes, an hour, a day or for good, and turns it off again.
- On a touch screen the password dialog no longer covers the on-screen
  keyboard: the keyboard stays above the dialog, so a tap types instead of
  closing the dialog.
- Settings › Privacy & Security › Lock & PIN: turning *Require PIN on wake*
  off works.
- The battery panel shows the time left on battery and the time to full
  while charging, where the battery reports an estimate, instead of a dash.
- The battery percentage in the top bar no longer stays stuck far from the
  real charge when the battery status and the gauge disagree.
- Locking works while a second desktop or compositor runs inside the session.
  Before, the lock waited 10 seconds and then restarted the whole desktop,
  closing every open app.

### Sound and vibration

- The lower half of the volume slider is audible on small speakers: half the
  slider is now 12 dB below full (was 18 dB) and a quarter 24 dB (was 36 dB,
  almost silent on an iPad 7). The sliders, the volume keys and the volume
  display use the same curve; the percentage shown for the same loudness is
  lower (first boot shows 35%, not 50%).
- On 64-bit devices, holding a volume button keeps changing the volume until
  it is let go.
- Short vibrations, such as a key press or a window closing, are felt on
  devices that vibrate through the sound card, and on the iPhone XR and XS a
  repeated vibration for a message, call or alarm no longer runs on for a
  minute. Sound no longer has short pauses when the tablet vibrates while it
  plays.
- The iPhone 7 Plus vibrates for notifications, calls and alarms, and the
  iPhone 6s Plus vibrates strongly enough to feel, with patterns tuned for its
  Taptic Engine.
- iPad Air 2: sound moves to wired headphones when they are plugged in, and
  back to the speakers when they are pulled out.
- The iPad 8's two built-in microphones are one "Internal Microphone" input,
  and the Internal Microphone of the iPad 8 and the iPad Pros (A12X, A12Z) no
  longer goes missing now and then after login.

### Devices

- Samsung Galaxy S6: the desktop runs on its Mali GPU, it vibrates at full
  strength, its Recents key opens the overview and Back goes to the app.
  Programs no longer crash at random on Cortex-A53 cores like the S6's.
- Samsung Galaxy S5: the desktop draws on its GPU (Adreno 330), where it drew
  in software before. The Fire TV Stick (Mali-450) takes the same path once
  its GPU passes the start-up check (untested).
- Fire TV Stick: with no button that could wake it, it no longer goes to
  sleep: its screen goes dark and locks, and it stays reachable.
- iPad Pro 12.9-inch (2020): the desktop opens on the built-in screen instead
  of the empty USB-C port.
- The desktop checks GPU compatibility again when the display changes how it
  reads GPU buffers or a different Vulkan driver is chosen at login.

### System

- An SSH session, a serial console login or a `pacman` update is no longer
  cut off by idle sleep: while the session was used in the last 10 minutes or
  `pacman` runs, the tablet stays awake with its screen dimmed and locked as
  usual. Under 10 % battery and not charging it sleeps anyway.
- A device plugged into a computer no longer wakes again and again from the
  computer's network traffic over USB, which kept an iPhone 6 Plus from ever
  coming back from a suspend. The buttons still wake it.
- An SSH connection the computer gave up on while the tablet slept ends by
  itself within about half a minute of waking, and frees its forwarded ports.
- When a program runs the tablet out of memory, only that program ends, not
  the terminal and everything else opened with it.

## [0.6.3] - 2026-12-21

- The Rotation lock switch in Settings › Display works again.
- The home screen no longer keeps drawing while the tablet is locked, so it
  drains less battery while locked.
- The Agents panel's fields for adding a subscription keep Tab, Return and
  the arrow keys again, and the Wi-Fi password field gets the focus back when
  the on-screen keyboard comes up.
- The desktop starts again after the systemd 262.3 update. That update made
  /run read-only for seatd, so it could not open its socket and the tablet
  stayed on the boot logo; Omarchy A now lets seatd write there.
- Settings has the screen and lock times. Display: *Always on display* (the
  menu's Stay Awake: never dims, turns off or sleeps by itself) and *Screen
  off after*, which turns the screen off before the lock, unlocked: a tap
  lights the desktop again, without the PIN. Privacy & Security › Lock &
  PIN: *Lock after* (Never to 30 minutes) and *Require PIN on wake*. Turning
  it off asks for the current PIN on the lock screen. Off, the tablet starts
  and wakes straight to the desktop; it still turns off and
  sleeps on Power and after *Lock after*. The defaults are as before: lock
  and screen off after 5 minutes, PIN required.
- Settings › Sound has a microphone test: the default input's live level, the
  same meter as in the control center's audio page, with whether it hears
  sound and how loud (dBFS). It runs only while shown and records nothing.
- On boards with less than 1.5 GiB of RAM, omarchy-a-lru-min-ttl no longer
  shows as a failed unit after some boots: it ran again for every early boot
  job until systemd refused the fifth start, although each run had worked.
- System updates and package installs are protected from OOM kills and
  low-headroom commits on 512 MB to 2 GB devices. `omarchy-update` (through
  `omarchy-update-pacman`) runs in a `systemd-oomd`-exempt system scope at OOM
  priority `-500` and inhibits sleep and shutdown while running; and a
  `PreTransaction` hook (`00-omarchy-a-pacman-memory.hook`) lowers `pacman`'s
  OOM priority to `-500` and stops before changing files if free memory or swap
  is too tight (keeping cached downloads so retrying after closing apps does
  not download them again; override with `OMARCHY_PACMAN_MEMORY_CHECK=0`).
- On-screen keyboard keys no longer get stuck repeating after a finger lifts,
  rolls onto another key, cancels into an edge swipe, or when the keyboard
  hides or rotates while a key is held. Quick pointer taps on the keyboard and
  shifted symbol keys on the phone layout now release cleanly too, while
  intentionally holding a key such as Backspace keeps repeating until release.
- Swiping up on the home screen no longer prepares the search in the
  background. Every upward drag opened the search's fullscreen window,
  invisibly, and closed it again, with the memory and graphics work of a
  window the size of the screen. Pulling down opens the search as before.

- A keyboard's brightness keys (a Bluetooth Magic Keyboard, say) show the
  new brightness on screen, in the same bar the volume keys show. Before,
  the brightness changed without anything shown. Existing tablets get it
  with their next update and login.

- iPad mini 1: Wi-Fi no longer disappears after the tablet's first sleep.
  Its Wi-Fi chip sits on an internal USB port and comes back from sleep as
  a new device, which the locked screen refused like a device plugged in;
  it then stayed off until a restart. While locked, the tablet now still
  takes up devices on ports the kernel knows as hard-wired, and refuses
  plugged ones as before.
- iPad mini 1: touch works from login. Before, taps went nowhere when the
  GPU's screen was not yet detected at login, which happened on every start
  of the iPad mini 1 Global. Existing tablets get it with their next update
  and login.
- iPad mini 1: about 24 MB more memory for apps, and the same on any
  other tablet whose kernel cannot use a USB disk. The session started the
  program that mounts USB disks (udiskie) and its disk service on every
  board with a USB host controller. The iPad mini 1's kernel has no driver
  for a USB disk, so they could mount nothing there. They now start only
  where the kernel has the driver.
- The home screen's search works from a keyboard again, as the launcher's
  did: arrows move through the results and recents (the apps as a grid),
  Tab and Shift+Tab walk the field, the results and Cancel, Enter or Space
  runs the focused one, and the Menu key (Shift+F10, Ctrl+Enter) opens a
  focused app's menu. Typing with nothing focused goes into the field.

- The on-screen keyboard stays as each window left it. Swiped away in an
  app, it no longer comes back by itself when that app returns to the front
  after the control center, the notification center, a dialog, the lock
  screen or Exposé; a tap on a text field, another field or the keyboard
  tile brings it back. One that was up when the app went to the back is up
  again when it returns, and it no longer hides and comes back while the
  notification center, a bar panel or another shell overlay is open over
  the app (the control center already kept it). Needs labwc 1:0.20.2-28,
  which tells which window a field is in; with an older labwc the keyboard
  works as before.

- A fresh install on the edge channel gets the edge packages (the newest
  Mesa, Omarchy A, Ladybird and the rest) with its first `pacman -Syu` or
  update, whenever the tablet has a network. Before, the switch to them was a
  step of the first boot, which never has Wi-Fi yet: it failed, and the
  tablet kept the stable packages, so on iPads Ladybird drew on the CPU. That
  first-boot step is gone; nothing at the first boot needs the network. A
  stable package installed later on edge (`pacman -S ladybird`) is swapped
  for its edge version by the next update.

- A Bluetooth mouse or keyboard (a Magic Mouse or Magic Keyboard, say) works
  as soon as it is paired again. Since 0.6.2, pairing ended once the
  accessory's link was up, without connecting it as an input device: a
  mouse needed a second tap in the control center, and a Magic Keyboard
  dropped the pairing and then refused every connection. Each pairing step
  is now also written to the system log (`journalctl -t
  omarchy-bluetooth-pair`).

- Updates and package installs right after a fresh install no longer fail
  with `signature from "OrchardLinux packages" is unknown trust`. The
  first-boot setup of the package keyring could still be running when the
  automatic move to the edge channel, Update, Update Firmware or an install
  from the menu started pacman. Each now waits for that setup to finish
  first, and the setup no longer runs only when the processor is otherwise
  idle, so a busy desktop cannot hold it back. Should the Orchard package
  key be left untrusted all the same, the next update or install trusts it
  again before pacman runs.

- iPad Pro 2 (10.5- and 12.9-inch): stereo on the four speakers follows the
  screen again. With current PipeWire the speaker routing was skipped: sound
  came from two speakers only, unturned. The speakers now appear as one
  output, "Speakers", whose volume starts at 50% once after the update.
  Settings' Sound page also leaves out the outputs and inputs a platform's
  audio hints replace, as the control center already did.

- The side switch on silent no longer keeps the processor busy. The switch
  holds its Mute key down for as long as it is on silent, and the compositor
  repeated the key's binding, starting a program about 20 times a second for
  all that time. On an iPad mini 1 that took about 15% of the processor
  from an idle desktop; existing tablets get the fix with their next update
  and login.

- The battery's charge limit can be set: with Charge limit on in Settings →
  Power → Battery, a slider under it chooses where charging stops, from
  10 % to 100 % in steps of 5 % (80 % stays the default, and the choice is
  kept across restarts). Below 30 % a line under it warns that a low limit
  leaves little charge if the power goes out. `omarchy-battery-limit set 60`
  does the same from a terminal. On every device that shows Charge limit.

- A pen on the screen (an Apple Pencil or a Logitech Crayon, where the
  kernel reports it as a pen device) now follows the screen when it
  rotates, like touch: in landscape its taps and strokes land under the
  tip instead of off to the side.

- About (fastfetch) names the system "Omarchy A" with its version, and
  shows the update channel (stable or edge) below it, as upstream Omarchy
  shows its version and channel. It no longer says "Omarchy for iPad ·
  Community Preview" or "iPad hardware demo", which it showed on every
  device, iPhones included; existing systems get the new lines with their
  next update.

- The agents panel checks usage two providers at a time and uses the
  efficiency cores where available. This keeps its periodic refresh from
  occupying all the fast cores while the desktop is idle.

- When memory runs out, the system now closes the app using it instead of
  sound, the portals and D-Bus. On a 512 MB iPad 2 a heavy Firefox page
  made it end those small services 39 times over while systemd restarted
  them, freezing the tablet for over a minute until the session fell apart.
  Takes effect after the next restart.

- The Night tile in the control center works: night light warms the screen
  through the display's gamma table, so nothing is drawn over it and
  screenshots keep their colours. It needs a display driver with a gamma
  table, such as the A7 iPads' new one; elsewhere the tile is greyed out and
  Settings has no Night Light row.

- The Focus switch in Settings follows Focus turned on or off in the control
  center; it kept showing the old state.

- New arm64 installations include the Intel cellular service. It stays
  disabled until the owner configures and enables it.

## [0.6.2] - 2026-12-14

- The touch keyboard that Orchard's kernel package now starts on the console
  of every system (orchard 0.4.3) never runs under Omarchy A: the desktop
  keeps the screen and its own keyboard, as before.

## [0.6.1] - 2026-12-14

- Packages from the Orchard repositories are checked against their
  signatures now. The update that brings this version installs the
  repositories' key (`orchard-keyring`) and moves `[orchard]` and
  `[orchard-edge]` in `/etc/pacman.conf` to their signed copies; nothing to
  do by hand. A tablet that skipped updates moves on the update it runs
  next.

- Swiping in from the left screen edge goes back, from the right edge
  forward, in browsers and other apps (packages#88).

- The screen scale is orchard's as it gives it, whole or not: the iPhone
  Plus models start at the 2.5 that orchard's screen data now carries for
  them, instead of a rounding of their own in Omarchy A.

- Every iPad, iPhone and iPod touch that orchard's screen data describes
  starts at the scale iOS gives its screen, including models that Omarchy A's
  own list of panels missed. The scale now comes from Apple's data in
  orchard (`/usr/lib/orchard/screens.json`); the list is gone. The iPhone
  Plus models stay at 2.5, the nearest clean scale under their real 2.61.

- A shell that lost its GPU (after another app hung the GPU and its reset
  took the shell's work with it) is started again within seconds, instead
  of leaving the tablet without bar, Home and lock screen.

## [0.6.0] - 2026-12-14

- On the 2020 iPad Pros (A12Z), video plays with hardware decoding
  (H.264, HEVC and VP9, so YouTube in Firefox can send VP9 there too), and
  the five built-in microphones are one "Internal Microphone" input. Based
  on Paul Praschl's A12Z port (linux#446, packages#102).

- A tablet whose shell broke (hung, or its graphics lost after another app
  hung the GPU) no longer stays black and unwakeable after locking: when
  the shell has not taken the lock within 10 seconds, the desktop session
  starts again by itself, locked, and the screen lights as usual.

- Settings → Power has a Battery section: stop charging at 80 %, top up to
  100 % once, or run from the power adapter without charging (orchard#830).

- Settings → Wi-Fi can join hidden networks (Other…), and marks WPA3-only
  networks the Wi-Fi chip can't join (olekkut, omarchy-a#468).

- Pairing a Bluetooth phone with many profiles (an iPhone, say) no longer
  ends with "Bond saved, but the connection did not finish" when it did
  connect: the pairing waits long enough for the phone's services (tlconde,
  omarchy-a#456).

- Every release and dev build carries a 32-bit Omarchy A system for the
  A5 and A6 iPads and iPhones beside the 64-bit one, so the installer no
  longer stops on them with "this release has no system for the 32-bit
  boards" (omarchy-a#461).

- The on-screen keyboard shows and hides at once again on slower boards
  such as the iPad 2, instead of hanging until the next screen event
  (tlconde, omarchy-a#462).

- Video plays with hardware HEVC decoding on the iPhone 8, 8 Plus and X
  (BLTs-Ice, linux#430).

- Auto-brightness on the iPad 2 (Wi-Fi, K93) never turns the screen
  darker than the panel's 3 % floor from Apple's device tree (tlconde,
  omarchy-a#463).

- Installed systems trim their storage weekly, so A7/A8 iPads no longer
  stall for minutes on the first write after boot (cDurham, linux#437).

- The text fields on Today (an agent's name, a sign-in code) take the
  keyboard, and a double Home press opens the overview also when the
  second press reaches the shell late (tlconde, omarchy-a#464).

- Moving the kernel's work to the big cores, and keeping the shell in RAM
  on boards under 1.5 GiB, now actually run: their programs were installed
  without the execute bit (omarchy-a#452).

- SSH answers right after boot, and the USB network comes back after the
  cable is unplugged and plugged in again (olekkut, omarchy-a#469).

- Settings has a Power page: pick Power saver, Balanced or Performance
  with a preview, and change a profile's settings one by one (CPU and GPU
  responsiveness, 30 Hz during hands-off video, accelerometer polling),
  with exact values behind a switch (grierj, omarchy-a#390).

- Auto-brightness uses less power: it stays completely idle when turned off,
  stops reading the light sensor when off or when the screen is dark, and
  wakes less often when enabled.

- The battery percentage goes down smoothly instead of in jumps, as on
  iOS; it follows the battery's real charge (li0nic found why it jumped,
  orchard#482).

- Locking no longer leaves the screen dark with touch blocked until a
  restart: the power service misread a harmless Qt locale warning in the
  shell's answer as a refusal and kept asking (ricktav found and diagnosed
  it, omarchy-a#444).

- Power profiles work: the Control Center tile, the menu and the Power
  panel switch between Power saver, Balanced and Performance. As upstream
  Omarchy does, the tablet uses Performance on a charger and Balanced on
  battery, and remembers a profile you pick for each. Balanced keeps
  today's settings; Performance makes the CPU and GPU speed up sooner;
  Power saver lets them speed up later, turns the screen-rotation sensor
  down and, on screens that can change their refresh rate, plays video
  at 30 Hz while you don't touch the screen (Jeremy Grier).

- Firefox starts without telemetry, studies, Pocket, sponsored tiles and
  suggestions or its first-run and what's-new pages, on every board, and
  opens blank home and new-tab pages; it also keeps no spare process and
  smaller caches. This also holds if Firefox is installed or reinstalled
  later (Berkay Kösebay).

- Themes you install yourself in ~/.config/omarchy/themes can be picked in
  Settings; as upstream, a theme installed from git can't bring files that
  start programs.
- Settings: the Wi-Fi and Bluetooth pages no longer freeze touch or fold
  up while they scan, and their lists stretch past their ends and spring
  back.

- Home: a diagonal drag no longer opens search and turns the page at the
  same time.

- Omaweb: when the keyboard opens or closes, the page no longer shows a
  stretched picture of itself while it resizes.

- Scrolling is smoother on devices with big and small CPU cores: the screen
  updates are now done on the fast cores. On an iPhone 8 Plus the screen
  updates about 33 times a second while scrolling, up from about 26 (Dugs).

- iPhone XR, XS and XS Max: the Taptic Engine buzzes when a program asks for
  a vibration (feedbackd, or any program using Linux's standard vibrator
  interface). It is set up only where the motor exists, and does nothing and
  wakes nothing while idle (andrew-terekhov).

- Omaweb: sites that try to open their app (x.com, store links) no longer
  break; the page stays where it is. A tapped mail, phone or app link opens
  in the app the system has for it, and nothing happens if there is none
  (Tom Ballard).

- The Papercraft and Arcade icon sets draw 94 more apps in the theme's
  colours, from upstream Omarchy's newer icons (among them Steam, VS Code,
  Zed, Zen, Ladybird, Sublime Text and AI apps).

- The on-screen keyboard no longer puts itself away when a key is pressed
  with more of the finger: putting it away takes a clear swipe down. Keys
  show no bubble when touched; the key itself lights up.

- Omarchy A fits on smaller devices: each release says the least space it
  installs and starts in (the system as built plus 512 MiB for its first
  boot, about 6.5 GB today with the boot partition, so 16 GB iPads and
  iPhones fit beside iOS) and recommends 16 GB, which leaves room for
  updates; the installer no longer asks for a fixed 10 GB. Between the two
  it installs after asking.

- A tap on a dimmed screen (just before it turns off) now only brings the
  brightness back; it no longer also presses whatever is under your finger.

- With a keyboard, Command (Super) with X, C, V and A cuts, copies, pastes
  and selects all, in the terminal too, as in upstream Omarchy.

- Releases state their architecture, so a locally built 32-bit Omarchy A
  can be installed (with Orchard 0.4.10 or newer).

- Images build again: Omaweb's WebKit engine and its WebGPU library come
  from the Orchard repository, which the image's package list now allows.

### Desktop

- The desktop starts on a device with no touchscreen or keyboard connected
  at boot, such as the Apple TV, instead of stopping at the logo; a keyboard
  or mouse connected later works as usual.
- `omarchy-capture-region` works on the tablet: plugins and commands that
  ask it for a screen area get the whole screen, as screenshots do, instead
  of an error.
- On the iPhone 8, 8 Plus and X, the desktop no longer turns black after
  login. The A11's GPU goes to Mesa's own drivers instead of Zink, which hung
  it, and the tablet stays on the software desktop until those drivers pass
  the GPU check. At boot, the GPU check also waits for the GPU's device files
  instead of failing when it runs before them.
- When the desktop session is ended or restarted (for example by greetd), its
  compositor now ends with it. Before, the old compositor kept the screen and
  the next session could not start, leaving the tablet without a desktop.
- The volume and Mute keys now change the sound the moment they are pressed,
  even while the desktop is busy, frozen or still starting. This works on
  every device: the side buttons, the Apple SMC's buttons on newer iPhones,
  and a USB or Bluetooth keyboard. The volume overlay follows when the desktop
  can draw it. Volume Down pressed while Power is held now only takes the
  screenshot and leaves the volume as it was.
- The iPhones' headphone card ("iPhone Headphones") is no longer forced to
  32-bit audio, which its codecs cannot play (they take 16-bit only), nor
  ranked above the loudspeaker. This lets the iPhone 6 and 6 Plus
  headphones play once their kernel support lands. The iPad Pros' headphone
  cards keep their 32-bit setting.
- Locking is instant and no longer depends on the desktop. The moment Power
  is pressed, the Smart Cover closes or the idle time runs out, the screen
  goes dark and no touch or key reaches any app, until the lock screen holds
  (before, apps behind the dark screen still took input for about a second,
  longer on a busy tablet). A press in that moment lights the lock screen as
  soon as it is ready. If the desktop is frozen or still starting, the tablet
  now stays dark and ignores input until it can show the lock screen; before,
  it stayed unlocked behind the dark screen for about a minute and then lit up
  unlocked with "Unable to lock". The idle lock works even while the desktop
  is frozen, and the service behind the buttons is kept in memory and ahead of
  everything else when the tablet is busy.
- A keyboard put away while a Wi-Fi network signs in stays away: it no
  longer comes back when the connection completes, nor after a weather
  location is saved. It shows again when a text field is tapped.
- The keyboard no longer pops up on its own from a swipe up from the bottom
  edge in the overview, or as a pull down opens the home screen search; a
  tap on the search field brings it up. Super+Space still opens the search
  ready to type.
- The control center's keyboard button no longer stutters the control
  center going out as the keyboard comes or goes, and swiping between home
  screen pages no longer stalls at the start of each swipe.
- On the iPad, the home screen's Today cards are half width, two side by
  side; phones keep them full width.
- A tap beside or below the home screen search's results closes the search.
- The overview goes on to the home screen when its last window is closed,
  and 2 seconds after it opens with no windows.
- A wrong PIN on the lock screen counts as one failed attempt; before, each
  wrong PIN counted twice (brkosebay).
- The bar's Wi-Fi icon no longer flips back and forth when the signal hovers
  at the edge between two strengths. Each flip redrew the bar and woke the
  GPU (cDurham).
- The control center and the notification center show their content from
  their first frame, about twice as fast: on an iPad 5, 72 ms instead of
  140 ms and 51 ms instead of 131 ms. Apps start a little sooner too: they
  no longer wait for systemd to set up their scope (brkosebay).
- Omaweb plays H.264 video on the hardware decoder on boards with Apple's
  video decoder. There, sites that offer VP9 or AV1 send H.264 instead of
  making the processor decode them (brkosebay).
- On the 32-bit boards, web pages in Omaweb work again: their JavaScript
  sees `setTimeout`, `fetch` and the rest of the window, which Arch Linux
  ARM's WebKit build lost there. Video in Omaweb also runs smoother: on an
  iPad 5 a 1080p YouTube video went from 40 to 60 frames a second
  (brkosebay).
- A fast swipe up from the bottom edge plays the overview with the finger,
  as a slow one does: the window shrinks and the other windows come in.
  Before, nothing showed until the finger lifted, and then the overview
  jumped open. Flicking a window up to close it in the overview closes it
  instead of bouncing back.
- Camera uses less memory: it reads the cameras straight from the kernel
  and no longer loads Qt Multimedia and FFmpeg, which took about 25-30 MiB
  of the app's 78 MiB on an iPhone 6 (tcballard).

### System

- On the edge channel, Mesa comes from its main branch (`mesa-dev`) like
  Omarchy A and the apps, so merged GPU fixes arrive within minutes; tablets
  already on edge swap it in at their next update. Stable keeps Mesa's
  releases.
- The first boot reaches the login sooner: the package keyring is set up
  alongside it, at idle priority, instead of before it (brkosebay).
- 32-bit boards with less than 1.5 GB of memory (iPhone 5, iPad 3 class):
  the shell stays in memory when an app such as Firefox fills it, so its
  panels open without first being read back from storage. On the boards
  with the SGX543 GPU (A5, A5X, A6), GPU-drawn windows keep two buffers,
  which saves memory (brkosebay).

## [0.5.0] - 2026-12-09

### Desktop

- On the iPad 2 and iPad mini 1, taps land where the finger is: touch is
  mapped to the GPU's screen output, no longer to the boot framebuffer's when
  the session sees both.

- Tapping the screen wakes the display on devices with touchscreen wake
  support.

- Screen rotation no longer wakes the tablet while the rotation lock is on or
  the tablet is still, and turning the lock off turns the screen at once.

- The home screen's app names are readable on light themes: they take the
  theme's text colour with a light shadow there, and stay white on dark ones.

- The wallpaper uses far less memory: the shell shows a screen-sized copy,
  made once when the wallpaper or theme is set and kept in the cache, instead
  of decoding the full image (about 100 MB for a stock wallpaper) every time.
  Tablets also keep one decoded wallpaper instead of two for the desktop and
  the lock. It stays as sharp as before (cDurham).

- Without a GPU (the software desktop) the shell no longer animates: menus,
  the search, panels and the home screen change at once, as with animations
  switched off, so the processor does not draw every moving frame. What
  follows a finger still follows it.

- New installs start in Tokyo Night again, with its wallpaper. Jade Horse,
  upstream Omarchy's default, stays one switch away in the theme picker, and
  a tablet already set up keeps the theme it has.

### System

- `omarchy-refresh-pacman`, `omarchy-apply-pacman` and `omarchy-reinstall-pkgs`
  work instead of failing with a missing `pacman.sh`: they restore the
  tablet's own package repositories for its channel (stable or edge), and
  refresh then brings every package to its repository's version, while
  reinstall also reinstalls Omarchy A and anything it needs that is missing.

- Channels follow upstream Omarchy: edge takes every merged change of
  Omarchy A, Omaweb, Camera and Activity as it lands, on 64-bit and 32-bit
  tablets alike, and `omarchy-channel-current` says which channel a tablet is
  on. Every tablet moves to the edge channel and orchard's dev kernel with its
  next update, and new installs start there; `omarchy-channel-set stable` (or
  Update > Channel > Stable) stays a choice, which the tablet keeps.

- The newest build of main is a dev build, `dev-YYYYMMDD.HHMM`, and installs
  with `curl -fsSL https://github.com/OrchardLinux/omarchy-a/releases/download/dev/install.sh | sh`
  (it was `nightly`).

- Tablets whose installer copied the kernel in as loose files get orchard's
  dev kernel package with the move to edge, so their kernel updates with the
  system again.

- Suspend keeps working after a sleep that couldn't happen: on a board
  without suspend, or when it was refused or blocked, the power daemon no
  longer leaves the kernel's wakeup check on, which made every later suspend
  of that boot fail after the next key press (ricktav).

- The shell no longer fills the runtime folder on 1 GB phones: it keeps
  only warnings and errors in its log, and the folders of earlier shells are
  removed when it starts again. Restarting a hung shell now always works
  (tcballard).

- Less battery drain with the screen off on every board: the power daemon
  learns from PipeWire when sound starts or stops, through one process that
  stays open, instead of starting a new check every second the screen is
  dark. Music playing with the screen off still keeps the tablet awake, and
  it sleeps as before once the music stops (idea from brkosebay).

- Compressed swap and the boot partition are there after a slow boot: the
  system waits up to 3 minutes instead of 90 s for storage that is late to
  answer. On an iPad mini 2 whose storage paused about 100 s at boot, both
  were missing until the next boot (theChristopher16).

- 32-bit boards with their root on the internal NAND (iPhone 5 and the
  others with Apple's raw NAND): writes go out in small bursts instead of
  stalling the desktop, reads stream with a larger read-ahead, and a device
  whose NAND stops answering restarts by itself instead of hanging
  (brkosebay).

- When memory runs out, the tablet closes the heaviest app instead of
  freezing: systemd-oomd is on, and it passes over the desktop itself
  (compositor, shell, keyboard) as long as an app is left to close. On a
  1 GB iPad Air, Firefox or a large terminal program used to lock the whole
  device until a hard reboot (ozz1ee-dev).

- Less CPU goes to swapping when memory is tight: pages are compressed
  quickly with lz4 as they go to swap, and pages left untouched for 10
  minutes are recompressed with zstd at idle priority, which makes them
  about 40% smaller (brkosebay).

- New installs are named `omarchy-a` instead of `omarchy-ipad`, which iPhones
  and every other device got as well. Installed devices keep their name (li0nic).

- Fewer stalls and less idle memory on 1 GB devices: transparent huge pages
  are off (they caused tens of thousands of compaction stalls), the first
  boot's gpg-agent ends after the keyring setup, and session programs keep
  fewer malloc arenas (tcballard).

- Boards whose kernel has no suspend (iPhone 5): with the screen off the
  tablet stays dark and locked, instead of trying to sleep every 10 s for
  as long as the screen is off (brkosebay).

- The ring/silent switch's helper is a small C program instead of Python:
  about 9 MiB more free memory, and it waits longer between retries while no
  audio output is there (tcballard).

### Desktop

- Firefox's icon is upstream Omarchy's own drawing, in Papercraft and Arcade.

- A home screen on every touch screen, phone and tablet, behind every
  window: the apps in pages from the first one, a Today page with widgets
  to the left, and a dock that holds five apps on a phone and as many as
  fit across a tablet. Holding an app opens its menu (its actions, defaults, Add to
  Dock or Remove from Dock, Uninstall); held in the dock, it can be moved to
  another place. It replaces the launcher (from Tom Ballard's home screen).

- Pulling the home screen down opens the search for apps, settings, menu
  entries and actions, with the recently used apps; Cancel goes back. Super+
  Space opens it too.

- Swiping up from the bottom opens the overview, and swiping on goes to
  the home screen: the windows shrink, gather and fly away. Home does the
  same in one movement, and so does a tap beside the windows in the
  overview. On a phone the overview has the latest window on the right.

- Holding Power opens a power menu (Lock, Log out, Restart, Power off, and
  the Omarchy menu); the logo in the bar opens the Omarchy menu.

- The lock screen no longer opens the on-screen keyboard behind it: after
  logging in, the keyboard no longer appeared for a moment and went away.
  Its number pad types the PIN, and a physical keyboard still can.

- The on-screen keyboard opens only for a text field you tap or one that
  takes the focus by itself, never because a window comes back, is moved or
  an app asks without a touch. It belongs to its window: it shows in that
  window's card in the overview, goes away with it and comes back with it,
  and no other window changes size for it.

- Omaweb, a very light browser for the low-spec devices, the boards where
  Firefox is too heavy to be usable: one page per window, ads and trackers
  blocked, videos only after a tap, search through DuckDuckGo. Its page
  options button picks the phone or desktop version of each site (phone by
  default), turns JavaScript on or off per site, and clears the data of one
  site or of all of them. Sites stay logged in across launches. Videos play
  full screen with an Exit full screen button, and a video that needs
  missing codecs offers to install them. It is on every board, among the
  apps beside Firefox with Omarchy's browser icon, and Firefox stays the
  default browser.
  Omaweb grew out of brkosebay's prototype, Omarchy Web.

- Camera, the camera app, is on every board: the live picture of the
  device's cameras full screen, a shutter that saves full-size photos to
  Pictures, the switch between the front and back cameras and a 1×/2×
  button for the telephoto, with its own icon in every theme. It is a Qt
  rewrite of johnbeatty's camera app.

- Tapping Sign in for a Wi-Fi network in the control center closes it, so
  the sign-in window is no longer hidden behind it (tcballard).

- The shell starts faster and holds less memory on every board: the
  launcher, control center, notification center, menus and pickers are built
  the first time they open, wallpapers are decoded at the screen's size, and
  background checks wait until the desktop is up (brkosebay).

- The launcher opens faster: its app list and icons stay ready between
  opens, SVG icons are rendered once at the sizes the screen uses, and the
  menu's checks and the frosted background follow changes instead of being
  redone at every open. Home and the bottom swipe no longer start a process
  to see whether a center is open (brkosebay).

- Settings opens in a fraction of a second instead of seconds on slow
  boards (about 0.12 s instead of 4 s on the iPhone 5): its pages are built
  when first shown and what they read is kept between opens. Panels that
  sit idle give their memory back, and Home reaches the shell through a
  small native client instead of several commands (brkosebay).

- Firefox draws pages and WebGL on the GPU and offers WebGPU on the GPU
  desktop of the iPads and iPhones whose GPU has a Vulkan driver (A7 to A10,
  A12): WebGPU sites and samples run there, and Aquarium with 500 fish runs
  at 60 fps instead of 12 on an iPad 5. Each can be turned off in
  about:config (brkosebay).

- On 1 and 2 GB tablets and phones Firefox keeps less memory idle: one
  spare content process instead of three, no preloaded new-tab page, and at
  most two cached back/forward pages. It counts memory as low only when it
  really is short (under 4% of RAM, at least 64 MiB); before, it did so
  almost all the time on a 2 GB iPad. When memory is low it may unload a tab
  left alone for one minute (brkosebay).

- The shell starts with less work and memory on a stock install: no watcher
  runs for third-party plugins when none are installed (about 2 MiB), no
  failing Hyprland queries run at each start, and the image picker and the
  screenshot flash load only when they are used (tcballard).

- Menu entries that need gum or yay work as in upstream Omarchy, on every
  board, 32-bit ones included: gum and yay are installed everywhere. Install >
  AUR and the entries that build from the AUR (Install > Browser > Brave and
  others) install, Install > Style > Icons and Remove > Icons ask in the
  terminal as upstream's do, and Update > Omarchy shows upstream's prompt and
  its Done/Failed screen, then also updates packages installed from the AUR.
  Thanks to jannyg, whose reports and pull requests (#277, #290) showed which
  entries were missing them.

- iPhone 5: Auto Brightness follows the shape of iOS's own curve for its
  screen: much dimmer in the dark, full brightness only in direct sunlight,
  once its backlight driver is in. A panel can now bring its own curve this
  way, chosen by its device tree (brkosebay).

- iPads Pro with a ProMotion screen (10.5 and 12.9 inch, 2017), and any
  screen with several refresh rates: after 5 s without a touch the desktop
  drops to the lowest rate (24 Hz) and returns to full speed at the next
  touch. About 0.5 W less than at 60 Hz, enough for an idle iPad Pro 10.5
  to charge on a 500 mA port. Video, games and Stay Awake keep the full
  rate (grierj).

- YouTube and other web video players in Firefox send H.264 on every board,
  which is far cheaper to play than the AV1 or VP9 the CPU had to decode on
  boards without a hardware video decoder. It holds for a Firefox installed
  later with pacman too (brkosebay).

- iPhone X, XS, XS Max and XR: setting the ring/silent switch to silent
  mutes once instead of toggling the mute on and off again and again
  (17xande).

- The power button turns OLED iPhone screens fully black instead of only
  dim, and wake brings back the previous brightness (17xande).

- Setup > Defaults > Browser can install a browser that isn't there yet,
  and upstream Omarchy commands also work in SSH and console logins
  (17xande).

- Menu: Update > Channel offers Stable and Edge, Omarchy A's own channels,
  instead of upstream's that could not work here. Update > Password > Drive
  Encryption shows only where the drive is encrypted, and browsers that cannot
  install on the device are no longer offered (17xande).

- The power, lock and sleep daemon is a small C program instead of Python:
  about 18 MiB more free memory on every board, with the same behaviour
  (tcballard).

- Lock, idle and brightness commands answer faster: the power control
  command is a small C program instead of Python (tcballard).

- The control center's brightness slider follows the finger smoothly instead
  of in steps (abc2cb).

- The on-screen keyboard shows and hides without a start-up delay, and
  about 11 MiB more memory is free: its controller is a small C program
  instead of Python (tcballard).

- Screen rotation follows the device with less memory in use: the rotation
  daemon is a small C program instead of Python (tcballard).

- Automatic brightness uses less memory: its daemon is a small C program
  instead of Python (tcballard).

- Upstream's commands show their texts instead of raw keys like
  `webapp.intro`, in every language upstream has, and Install > Browser
  gets past its browser policy step (jannyg).

- Coding agents on the device get Omarchy A's skills, among them one for
  building apps for it as lightweight QML rather than web apps (tcballard).

- iPhones: the control center's battery page shows the battery size in mAh (AryaVora621).

- The theme and background pickers browse their previews with a horizontal
  swipe; a swipe never applies the card it started on (MasadaIV).

- Apps that run in a terminal, and the menu's Install or Remove Package
  entries, open in foot. They did nothing before: xdg-terminal-exec was
  called but not installed, and no default terminal was named (ozz1ee-dev).

- The menu's floating terminal windows (Install > Web App, Update > Firmware
  and the like) are named Terminal, with foot's icon, in the overview and the
  dock instead of `org.omarchy.terminal` (jannyg).

- A shell that crashes comes back by itself within seconds, with its bar,
  lock screen and Home gesture, and Restart shell works, from a terminal or
  over SSH too; before, both left the tablet with no shell. The idle shell
  also uses 22-33 MB less memory (brkosebay).

- The shell starts without the GTK3 Qt platform theme (apps keep it), saving
  about 20 MiB of RAM; its icons stay the same (tcballard).

- The on-screen keyboard releases its shared-memory drawing buffers while
  hidden, freeing about 9 MiB of RAM at idle (tcballard).

- The shell stops waking the tablet several times a second to check the
  battery and the rotation lock: both now update when they change (grierj).

- The on-screen keyboard can be put away again after an update installed
  while the desktop was running, and it no longer opens a second copy of
  itself (nyg).

- Notched iPhones (X, XS, XS Max, XR, 11, 11 Pro, 11 Pro Max): the clock and
  status icons sit beside the notch instead of under it, on the bar and on
  the lock screen; widgets that don't fit move to further bar pages, and the
  clock and battery take compact forms. On every phone and iPad with rounded
  screen corners the bar's ends stay clear of the corners. The shape is
  Apple's own, from orchard's screen data for the board (17xande).

- On-screen keyboard on phones and iPads with rounded screen corners: the
  bottom row stays inside the corners, with a thin strip below it, so its
  outer keys are no longer cut off. The corner size is Apple's own, from
  orchard's screen data for the board (17xande).

- Notched iPhones turned sideways: maximized windows stop at the notch
  instead of running under it, on whichever side the notch is (17xande).

- Notched iPhones turned sideways: the on-screen keyboard keeps its keys
  out of the notch, and lays itself out again when the phone turns
  (17xande).

- On the 32-bit iPads and iPhones with the SGX543 GPU (A5, A5X, A6), the
  desktop composites on the GPU once the board's GPU firmware is installed
  and the GPU check at login passes; otherwise it keeps drawing on the CPU.
  The 32-bit images take Orchard's Mesa, which brings the GPU's OpenGL ES
  driver. There the shell (lock screen, bar, panels) and the apps draw with
  Qt Quick on the GPU too, instead of Qt's software renderer (brkosebay).

- The Agents panel signs in to Claude, Codex and Grok, and its terminal
  buttons open each agent in foot. Terminal apps opened through
  omarchy-launch-tui start again, and agent usage refreshes two collectors
  at a time on devices with under 2 GB (tcballard).

- Updates no longer break the lock screen. An update that arrives while the
  tablet is locked waits until you unlock it; before, it could leave the
  screen locked with no way to enter the PIN. An update while the tablet is in
  use no longer locks it.

- Update Firmware ends on Done when there is nothing to update, instead of
  showing "Failed (2)".

- Netflix, Disney+, Prime Video, Max and Hulu play in Firefox on 64-bit
  boards once Google's Widevine module is installed (brkosebay).

- The Disk Speed Test panel works: its command is installed (jannyg).

- On the slim 32-bit image, the browser key, About and image thumbnails
  work without Firefox, fastfetch or libvips (17xande).

- Settings > Wi-Fi keeps a half-typed password while the network list
  updates (jannyg).

- Windows scroll and draw faster: the empty notification banner no longer
  covers the screen, about 50% more frames per second on an iPad mini 2
  (cDurham).

- Home brings up the launcher in about 0.65 s instead of 1.5 s on an iPad
  mini 2: it no longer rebuilds itself at each open, and its menu checks run
  at low priority (cDurham).

- Theme changes, the launcher's recent files, the rotation lock and the
  desktop-ready check start faster and use less memory: they are small C
  programs instead of Python (tcballard).

- Bluetooth pairing starts faster and uses about 25 MB less memory: its
  helper is a small C program instead of Python (tcballard).

## [0.4.10] - 2026-12-05

Built on orchard 0.3.24.

### Install

- iPads and iPhones on iOS 12.0 to 13.7 can make room for Omarchy A without
  DFU mode: the installer offers the Amethyst route, from iOS 12.0 on.

## [0.4.9] - 2026-12-05

### Desktop

- Mesa 27.0.0.6: Firefox renders long pages and scrolls faster on the A9 devices, many more OpenGL and Vulkan features work on the A10 GPU, and apps draw up to nine times faster on the A7 iPads.

- Actions that need the password ask for it: choosing Cloudflare or Google
  as DNS provider or setting up Tailscale did nothing before. Tapping the
  password field brings the on-screen keyboard back after it was put away,
  tapping beside the window cancels, and the keyboard goes with the window.

- After typing a Wi-Fi password in the control center and pressing Enter,
  the on-screen keyboard stays above the control center until it is put
  away, instead of being covered by it where it couldn't be dismissed.

## [0.4.8] - 2026-12-03

### Desktop

- iPhone XR: the desktop draws on the GPU, with Mesa's own OpenGL driver for
  the A12 (Mesa 27.0.0.5).

- Mesa 27.0.0.5 also brings many fixes for the A8, A9 and A10 GPUs: fewer
  hangs, and more of OpenGL and Vulkan working.

## [0.4.7] - 2026-12-03

### Desktop

- The shell no longer keeps an idle wallpaper transition mask texture
  allocated, skips rescanning `/usr/share/icons` on every launcher and menu
  open once icons are indexed, and stops retrying the absent
  `omarchy-agent-local` command.
- iPad 8: stereo plays from both speakers, named Speakers in the audio menu.

- iPhone X: the desktop starts at the size it has under iOS, instead of
  everything drawn at a third of it.

## [0.4.6] - 2026-12-02

Built on orchard 0.3.20.

### Devices

- From orchard 0.3.20: Wi-Fi on the iPhone 8 Plus (GSM) and the other A11
  iPhones that lacked their Wi-Fi module's name, and the power coprocessor's
  firmware for every A11 iPhone; storage starts reliably on the iPhone 8
  Plus; the iPad 8's touchscreen, Wi-Fi, Bluetooth and motion sensors, and
  the iPad 8, iPad mini 5 and iPad Air 3 start; the iPad mini 3's touch
  firmware.

## [0.4.5] - 2026-12-01

Built on orchard 0.3.19.

### Desktop

- 32-bit tablets: the Power and Home buttons work again (the power daemon
  crashed on every press).

## [0.4.4] - 2026-12-01

### Install

- One install command: the graphical installer by default, the terminal
  installer with `-s -- --cli`. It also installs `orchard`, the command line.

## [0.4.3] - 2026-12-01

### Desktop

- The desktop starts again on a fresh install (since 0.4.2 the session could
  end at login).
- Bluetooth uses a private address that changes over time, so the device
  can't be tracked by its fixed Bluetooth address. Paired accessories keep
  working.

### Releases

- Release notes and the README describe Omarchy A as the full desktop it
  is, without the old "experimental" footer.

## [0.4.2] - 2026-11-30

Built on orchard 0.3.16.

### Desktop

- Rebooting, powering off or logging out shows its notice before the
  desktop goes.
- About and fastfetch show the installed Omarchy A version, instead of
  upstream's 4.0.0.alpha and "development".

### Install

- A new install tells the installer when it has started for the first time,
  so the installer can say it is ready (orchard 0.3.16).

## [0.4.1] - 2026-11-30

Built on orchard 0.3.14.

### Install

- Installs finish again: with 0.4.0 every install stopped at its finishing
  step (orchard 0.3.14).

### Desktop

- An empty battery puts the tablet to sleep and keeps it asleep until a
  charger charges it, instead of waking on every press only to sleep again
  25 seconds later, which made the screen go dark long before the
  auto-lock. It never powers off, which would start iOS on the next boot.

## [0.4.0] - 2026-11-29

Built on orchard 0.3.13.

### Install

- The graphical installer is the way to install now. One command on a Mac or
  a Linux computer installs "Install Omarchy A" and opens it; connect the
  device while it runs iOS or iPadOS, and the installer makes room for Linux,
  guides you into DFU mode and installs. No separate palera1n or Resize APFS
  steps. The command-line installer stays available with `--cli`.

### Devices

- From orchard 0.3.13: the iPhone XR installs (the boot loader no longer
  resets it into iOS); the iPad Air's microphones record; Wi-Fi on the iPad
  Air and iPad mini 2 and 3 starts again after a restart without a reboot;
  the iPod touch 6 wakes from sleep on an alarm; rotation on the iPad Air
  (Cellular); faster startup; and installing on a device whose iOS was
  removed by hand.

### Desktop

- Faster and lighter on 2 GB devices: a passing GPU check is remembered across
  restarts, the rotation, light-sensor and USB-disk helpers don't stay running
  on devices without that hardware, memory settings and Firefox defaults suit
  2 GB, and the lock screen's clock wakes once a minute instead of every
  second. By tcballard.

## [0.3.9] - 2026-11-29

Built on orchard 0.3.12.

### Devices

- From orchard 0.3.12: Bluetooth on the iPhone 8 Plus and on the iPad mini 2
  and 3; charging, battery, Wi-Fi and storage on the iPhone 6; the iPad Air's
  touch keeps working, its gyroscope and microphones work; the microphones of
  the iPhone 6s Plus; sleep on the iPod touch 6; and Linux in RAM on the
  iPhone XR.

### Desktop

- On tall phones held upright (the iPhone XR and the other notched iPhones)
  the lock screen's PIN keys are slightly larger and sit lower, within the
  thumb's reach, with more room between the PIN dots and the keys. The clock
  stays where it was.
- Power and Volume Down pressed together take a screenshot, for phones
  without a Home button. Home and Power still do too.
- The rotation lock is greyed out in the control center and in Settings >
  Display on a device without a rotation sensor, where it has nothing to do.
- The launcher closes with a tap on an empty place, and with a swipe up from
  the bottom edge, which over the launcher no longer opens the overview.
- Wi-Fi: tap a network while it says "Connecting…" to stop, in the
  control center and in Settings; turning Wi-Fi off stops it too.
  Settings now says "Wrong password" and asks again.
- Phones: the control center's Wi-Fi page lists networks down the whole
  screen instead of in a small box at the top.
- Without the GPU desktop, the control center and the notification center
  fade the screen behind them as they are pulled in, instead of darkening
  it all at once.
- Settings > Theme shows each theme on its default wallpaper.
- A swipe up from the bottom edge opens the overview of open windows,
  following the finger; swiped on past half the screen the launcher fades
  in with the finger instead. It works over the on-screen keyboard too.
  Phones without a Home button can reach both now. The keyboard still
  opens on its own for a text field.
- The control center shows the battery: how full, whether it is charging
  and at how many watts. Holding it opens the battery's page, which also
  opens (and says so) on a device whose battery is not found yet.
- Control center: holding the brightness or sound slider opens its page
  even when the device has no backlight driver or sound device yet.
- The brightness slider on the display page changes the screen while you
  drag, as the control center's does.
- Pairing a Bluetooth device from the control center: the control center
  closes so the pairing dialog shows, instead of opening behind it.
- Launcher search: an app named exactly what you typed stays the marked
  match, and Up and Down go on from the marked match.
- Firefox fits a phone's screen: its window no longer opens wider than
  the screen with the right side out of reach.

### System

- `omarchy-channel nightly` puts a 64-bit tablet on the nightly channel:
  `pacman -Syu` (and Update > Omarchy) then brings every change merged into
  Omarchy A a few minutes after the merge, instead of waiting for the next
  release. A 64-bit nightly install is on the nightly channel from the start.
  `omarchy-channel stable` goes back to the releases.

## [0.3.8] - 2026-11-28

Built on orchard 0.3.11.

### Devices

- From orchard 0.3.11: the screen turns with the iPad on the A7 iPads (iPad
  Air, iPad mini 2 and 3) through their motion coprocessor, Bluetooth audio
  on the iPad Air, and touch, charging and the desktop on the iPad mini 4.

### Install

- The install line now installs the `orchard` command (one program, from
  OrchardLinux/tools) and runs `orchard install` for the release. Until now
  it downloaded a Python and an installer written in it. `orchard launch`
  starts the system afterwards, and `orchard update` keeps the command
  current. Options go through: `… | sh -s -- --ibss`.
- The install line is the one orchard writes for every distribution.

### System

- The power button and brightness service accepts connections as soon as
  its socket appears; before, a request right at its start (the shell's at
  login) could be refused.

## [0.3.7] - 2026-11-27

Built on orchard 0.3.9.

### Desktop

- Qt is Arch's 6.12.1 again, which has the on-screen keyboard fix Orchard
  carried. On an installed tablet, `omarchy-update` no longer leaves a black
  screen; one that already has it gets the desktop back with the next
  `omarchy-update`. Reported by ricktav (thanks!).
- After a slow start, the boot picture stays up to 60 seconds until the PIN
  screen appears, instead of going black after 20 seconds.
- The brightness sliders in the control center and Settings change the
  screen while you drag, not when you let go.
- Typing a Wi-Fi password, the on-screen keyboard stays open: the network list
  no longer refreshes under the password field while it is being typed, and
  catches up when the prompt closes. Reported by perryraskin (thanks!).

## [0.3.6] - 2026-11-25

Built on orchard 0.3.8.

### Desktop

- The status bar clock is right as soon as the tablet wakes, instead of
  showing the time it went to sleep for up to a minute or more.

## [0.3.5] - 2026-11-25

Built on orchard 0.3.7.

### Install

- An installed system starts in the computer's time zone instead of UTC.

### Desktop

- iPad Pro 12.9-inch (2017) and 10.5-inch: plugged-in headphones become
  the sound output, and the microphones no longer clip at full volume.
- iPad Pro 12.9-inch (2017) and 10.5-inch: sound plays from all four
  speakers, and left and right follow the screen as the tablet turns.
- All iPads: a Smart Cover that closes or opens while the system is busy
  is no longer missed, and a cover whose driver comes up late is followed
  too.
- iPhones and iPads with a ring/silent switch: the switch mutes the sound
  while it is on silent and unmutes it on ring, with the volume indicator.
  Before, it toggled the mute on and off for several seconds, and again
  after every wake. A keyboard's Mute key still toggles the mute.

### System

- After an update, Power and idle turn the screen off again without a
  restart of the tablet. Before, the power service kept running the old
  version until the next restart, and Power only dimmed the screen for a
  moment.

## [0.3.4] - 2026-11-24

Built on orchard 0.3.6.

### Desktop

- At boot the splash stays on screen until the PIN screen is ready, then fades
  into it, instead of going black for a few seconds first.

## [0.3.3] - 2026-11-24

Built on orchard 0.3.3.

### Desktop

- On the GPU desktop, the shell and Qt apps draw without depth and stencil
  buffers, as iOS draws its interface. On the iPod touch 6 the shell uses
  about 50 MB less memory, and every Qt app about 18 MB less.
- On the GPU desktop, the shell no longer stays invisible on a device whose
  screen is driven by simpledrm. Labwc used to try to show it straight from
  the GPU's buffer, which simpledrm cannot take, and now composites it there.
  A display driver that takes the GPU's buffers keeps showing them directly.
- Every iPad, iPhone and iPod touch screen now starts at the size it has
  under iOS. Before, only the iPad 6, iPad 7 and iPhone 7 did; on the others,
  such as the iPod touch 6, everything was drawn at half size.
- On a phone held upright, the on-screen keyboard has ten keys across as on
  iOS, under a short row of Esc, Tab, Ctrl, Alt and the arrows. 123 holds the
  digits and common symbols, and #+= the rest, plus Home, End, Page Up/Down
  and Delete.
- A new launcher replaces the app grid: Home, Super and the bar's logo open
  apps, actions and (on a phone) the system controls in swipeable tabs, with
  search, recent apps and files, long-press app menus and full keyboard
  control.
- The lock and login screen have a new look: a large clock over the
  wallpaper, six PIN slots and the shell's own keypad, and a wrong PIN shown
  in red without anything moving.
- After a new install, the first lock screen stays lit for ten minutes
  instead of going dark after 30 seconds; later locks dim as before.
- Before the screen locks after five idle minutes, it dims to half brightness
  only for the last ten seconds, instead of to 10 % for the last two
  minutes, and any touch brings the brightness back.
- The Home button responds to every press: it no longer depends on what the
  keyboard is doing.
- No more separate login screen: the tablet boots straight to the lock, the
  same screen as after Power, and the desktop is ready the moment you enter
  the PIN. Logout starts a fresh desktop behind the lock.
- The lock screen shows the status icons in its corner: Wi-Fi, battery, and
  Bluetooth, a muted microphone, rotation lock and Stay Awake when they're on.
- The lock screen's keypad is cleaner: digits only, without key backgrounds.
- A control center: pull down from the top right, click its icon or press
  Super+Ctrl+1 for Wi-Fi, Bluetooth, brightness, volume and quick toggles.
  Long-press for the full settings pages.
- The status bar is back to Omarchy's compact size. Stay Awake sits with the
  icons on the right, and the keyboard button is gone: swipe up from the
  bottom, or use the control center.
- The launcher opens with a gentle zoom on the theme's plain background; the
  blurred wallpaper is a choice in Trigger > Toggle.
- On a phone, About and Omacalc open full screen like every other window.
- A touch no longer leaves hover highlights, tooltips or close marks behind,
  in the shell and in apps.
- Notifications appear as banners at the top of the screen: one at a time,
  with a reply field where the app offers one, or stacked (Trigger > Toggle >
  Stack Notifications). Swipe a banner away, or tap it to open the app.
- The control center opens over the on-screen keyboard and leaves it open.
- A notification center: pull down from the top left or click the clock to
  see the weather and all recent notifications, grouped by app. Tap one to
  open it, reply where the app offers it, swipe it away, or clear them all.
  A swipe up from the bottom puts it, or the control center, away.
- The control center's Focus tile switches Do Not Disturb, as the
  notification center does.
- Settings, as an app: Wi-Fi, Bluetooth, display, sound, appearance with
  themes, backgrounds and icon sets to pick from, behaviour, keyboard,
  privacy, apps, updates and this device's details, searchable, in the
  launcher and in Exposé like any app (`omarchy-settings` opens any page).
- Much more of the Omarchy menu works on the tablet: fonts, language,
  default apps, kernels, installing and removing software, security
  setup and more. Docker's entries show once Docker is installed.
- Focus shows as a bell in the status bar and on the lock screen while on.
- Maximized windows have no title bar, as on a tablet; Settings >
  Behaviour brings them back. Floating windows keep theirs.
- The control center's pages slide in smoothly: Wi-Fi no longer pauses
  halfway while it looks for networks.
- The notification center slides down from the top when the clock is
  clicked, as when it is pulled.
- About shows an icon on its renderer line, as on every other.
- The control center and the notification center can be used fully from
  the keyboard (Super+Ctrl+1 and Super+Ctrl+2).
- Settings has Date & Time: the time zone, automatic time and a 24-hour
  switch for every clock.
- Settings lists every keyboard shortcut (Settings > Keyboard).
- The bar's background and clock format can be changed in Settings, and
  rows that do nothing on this device are dimmed.

## [0.3.2] - 2026-11-19

Built on orchard 0.3.2.

### Desktop

- Updates without reinstalling: Omarchy A's desktop and system settings are
  now a package, so `omarchy-update` (or Update > Omarchy) brings each release
  to an installed tablet; your own settings stay yours.
- Desktop follows upstream Omarchy's latest: app icons drawn in your theme's
  colors (Papercraft, Arcade or the apps' own, under Appearance > Icons), a
  Display panel showing the screen's resolution and density with a text size
  slider, and the captive-portal Sign in button and Learn links open Firefox.
- On-screen keyboard: it opens when you tap a text field and closes when you
  tap outside, in every app. It steps aside while you type on a physical
  keyboard.
- Windows open maximized.
- The Power and Home keys of physical keyboards work like the iPad's.
- If going to sleep fails, the iPad retries later instead of staying awake in
  the dark.
- GNOME Web starts on the GPU desktop, and Omactivity's panel no longer slides
  across the screen at start.

## [0.3.1] - 2026-11-15

Built on orchard 0.3.1.

### Desktop

- Mesa, Labwc, wlroots, Omactivity and Files come from the Orchard package
  repository and update with `pacman -Syu`.
- Files replaces Dolphin on ARMv7.
- At large display scales the bar keeps every icon behind a "…" button, and
  panels scroll.
- Holding a key on the on-screen keyboard repeats it.
- The lock screen rotates with the same crossfade as the desktop.
- The built-in microphone is listed as "Internal Microphone".

## [0.3.0] - 2026-11-12

### Highlights

Full GPU acceleration on the iPad 6 and 7: the desktop and apps run on the
GPU, and Firefox plays YouTube with hardware video. A proper tablet experience,
with an app switcher that shows every open window, Omactivity for what's
running, and Files with a touch mode. Installing takes under two minutes
instead of four. More supported devices, the screen rotates with the iPad, and
login and the lock screen flow smoothly.

### Desktop

- On the iPad 6 and 7 the desktop and apps run on the GPU, and Firefox plays
  YouTube with hardware video decoding.
- Files: Omarchy's file manager, now with a touch mode, replaces Dolphin on
  64-bit boards.
- Qt apps (Files, Omactivity, Omacalc) draw on the GPU on the GPU desktop.
- App switcher: four fingers up, Home pressed twice or Super+Tab show every
  open window side by side, minimised ones included. Tap one to bring it back,
  flick it up to close it.
- The iPad 7 panel gets scale 2 at login in both orientations. The scale script only matched the iPad 6 modes, so 1620×2160 stayed at scale 1.
- A five-row on-screen keyboard with punctuation on the main layer, double-tap
  Shift for Caps Lock, immediate key highlight, and a slide in and out.
- Swipe up from the bottom edge to open the keyboard.
- Rotation lock in the Display menu; rotation no longer makes the bar and
  wallpaper flicker, crossfades, and a quick half turn rotates once.
- Idle screen-off waits eight seconds before locking, so a quick wake needs no
  PIN; screen off and on fade.
- Stay Awake in the Display menu, with an icon in the bar while it is on.
- Login and logout go from one picture to the next without a black screen.
- Fix the System menu’s Shutdown and Reboot actions.
- Automatic rotation on the iPad 6 through iio-sensor-proxy, using orchard's
  in-kernel accelerometer driver; rotation waits for the device to settle, and
  touch follows the panel. Based on Dalton Alexandre's rotation work.
- Landscape without lag: wlroots ships as a patched package.
- Volume starts quiet; the volume keys step in 5% steps and show the shell's
  on-screen display; the mixer is in the bar.
- No leftover boot splash between the greeter and the desktop.
- Power locks and darkens the screen when released; held, alone or with Home
  (DFU, restart), it does nothing. The iPad sleeps 10 s later. One press wakes
  it, in well under a second, and Home wakes it too.
- Home and Power together take a screenshot, with a flash; it goes to
  ~/Pictures/Screenshots.
- Omactivity, a touch task manager: in the menu and with Super+Shift+T.
- A long press on a saved Wi-Fi network offers Forget and Change passphrase.
- Wi-Fi connects to 5 GHz networks right after a boot.
- The speakers are called "Speakers"; tapping a bar icon no longer flashes the
  Stay Awake mug; the first boot starts at full brightness.
- Omacalc comes from Omarchy's package repository and updates with the system.
- The installer shows Omarchy's mark at the size it boots with.
- Plugging in lights the screen.
- The greeter and the lock screen go dark after 30 s without input, the desktop
  after 5 minutes.

### Build

- Package downloads survive a stalling mirror: bounded download attempts move
  on to the next mirror and keep what was already downloaded.

## [0.2.0] - 2026-10-31

Built on orchard 0.2.0.

### Highlights

One image for every device: the root carries no board or kernel of its own,
and orchard supplies the kernel, devicetrees and initrd for each platform. It
installs with the release's own installer, and the desktop gained a greeter, a
PIN sign-in and a files app.

### Install

- Install with the release's `install.sh`; the installer asks for the account
  password and a PIN and imports this computer's SSH key.
- The installed system offers SSH and a USB serial login as normal system
  services.
- The root is compressed with zstd, which makes the download smaller.

### Desktop

- Greeter with sign-in by PIN at boot, at the desktop's scale, without a
  cursor.
- Tablet power policy; the lock screen keeps a dark panel dark on taps and
  volume keys, and so do the brightness keys with the screen off. (Dalton
  Alexandre)
- Dolphin as the files app, and upstream Omarchy themes.
- The top bar can be hidden and shown, the menu's toggles work, Maximize
  Windows is a toggle that survives updates, and Bluetooth keyboards get
  keyboard shortcuts. (Dalton Alexandre)
- Boot splash while the system starts.
- The panel backlight is found on every device, not only the iPad 6.
  (Berkay Kösebay)

### System

- pacman works on a fresh install, `iw` is installed, compressed RAM swap
  through zram, and a static hostname. (Dalton Alexandre)
- The battery gauge is polled every 10 seconds. (Berkay Kösebay)
- sudo asks for the account password; the system names itself Omarchy.
- The `hardware-check` example tests any device, with a quick Wi-Fi mode at
  boot.

### Contributors

Dalton Alexandre and Berkay Kösebay.
