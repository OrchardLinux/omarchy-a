# Settings and Home on N42

The measured baseline is `3de0a60`. On the phone, Settings first changed the screen at 18–20 s, the shell used 6.7–7.8 CPU seconds, and a 22 s system-wide recording saw 395 executions. That included 191 instances of grep. The profile's strcmp samples do not identify their callers.

## Open paths

| Surface | Work and invalidation |
| --- | --- |
| Settings | The IPC handler requests a small asynchronous FloatingWindow. It draws its title before starting the body loader. The body compiles just the active native page. The persistent Settings controller indexes menu children once per model change. Closing releases the window, delegates and images. |
| Menu data shared by Settings and launcher | After startup, one Python process checks command presence and classifies scripts that use Hyprland. Package transactions and menu-definition changes invalidate those answers. The first run also records hardware predicates and the backlight path. The menu keeps its guard results and the existing pacman transaction-stamped package/provides cache. Flag checks run inside the guard batch. A labwc session skips Hyprland predicates and readers. Settings opening runs neither the guard batch nor an X11/default-app probe. |
| Settings pages | Wi-Fi scanning and Bluetooth discovery use the session buses. Wi-Fi profile details query nmcli for the selected profile and interface. Appearance reads theme and icon names through FileView and asks for the font and background only while visiting Appearance. Each picker lists its own files in one process. About reads procfs, os-release and filesystem usage on demand and asks omarchy-version for the installed version. Date & Time queries timedated on visit. Timezone lists are loaded only in the picker. Sound uses PipeWire. Display reads the shared backlight, auto-brightness and rotation state. Commands that write settings still run on activation. |
| Launcher and Home | Opening the grid runs no menu guard or file search. Search invokes omarchy-launcher-recent-files on first use and after its 30 s cache expires. App removal checks run on the app's context menu. Desktop entry, icon raster and version scans belong to session initialization and package or icon changes. Home sends one IPC call. The shell checks the lock, dismisses any open centers and resolves single versus double press with its 300 ms timer. A double press or a press in the overview invokes labwc. |
| Control Center | Opening reads brightness and its configured automatic mode through shared FileViews. Rotation discovery uses one session busctl probe with a retry if sensor-proxy was late. Wi-Fi status is shared with the bar and lock. When the connected profile lacks strength, it uses procfs RSSI with a shared nmcli fallback on drivers without RSSI. Graph updates for an untyped audio source may use wpctl and pactl. |
| Control Center detail pages | Live network details/latency use omarchy-network-status while open (1.5 s), band details use omarchy-network-band while showing Wi-Fi (4 s), and DNS uses omarchy-dns. Display modes use omarchy-monitor-state while visible (5 s). Audio uses the optional sink/source availability helper while visible (5 s) and the optional DSP sink resolver on graph changes. The stock package withholds both. Power profile enumeration uses powerprofilesctl via omarchy-powerprofiles-list and refreshes on profile changes. Bluetooth discovery uses BlueZ. These are detail-page workloads. |
| Notification Center | Weather fetches, retries and the 15 minute refresh use asynchronous Qt HTTP requests with timeouts. The weather controller retains the last report across sheet closes. Geocoding uses the same transport. Changing the saved location still invokes omarchy-weather-location. Opening the notification list reads existing daemon history. |
| Bar | UPower events and the minute timer read sysfs power-supply uevent files. FileView watches bar visibility. Keyboard devices, workspace layout and glass synchronization query Hyprland only in that session. Optional update (6 h or reconnect), recording, reminder, sudo and contrast readers are gated on installed commands. User-configured exec widgets retain their own commands and intervals. |
| Lock | A watched wallpaper directory and target refresh the resolved path/signature with readlink and stat. Video poster generation runs for video backgrounds. The fingerprint configuration file gates the fprintd enrollment check and retry. Input/wake/idle power operations preserve the daemon protocol. The Hyprland stranded-lock check is gated on Hyprland. The woke handler re-arms blanking and resumes fingerprint retries. |

The native client uses the shell's per-display Unix socket and passes empty arguments intact. The packaged config names its socket after the Wayland display. Other configs and older shells use the existing hashed address. Home runs the same CLI code inside the button's Bash process, including display discovery when launched by powerd. Set `OMARCHY_SHELL_IPC_TRACE=1` to print the transport to stderr. A partial reply or timeout after dispatch fails the call without repeating it.

The N42 flight of `569c08a` recorded 16–19 system-wide execs per Settings open, including the native IPC client each time. The shell still consumed 21.76–21.82 CPU seconds in each 22 s recording. With an already-compiled body and slow incubation, the frame handler could request the body again before the loader notified its source change. A Qt host reproduction made 260 requests in four seconds. The window now disarms that handler before it starts incubation. The same reproduction completed one request and loaded the body. The window requests 980 × 700 with a 320 × 420 minimum. The reported maximized 0 × 0 configure comes from the Wayland compositor and the loop also reproduces offscreen.

## Install and measure

Run in Bash from the linux-a9 checkout. For comparable cold sessions, restart each revision with the same shell A/B script, unlock to the same static desktop and keep orientation, wallpaper, network, CPU policy and power state fixed. The first command below uses the currently installed baseline. Neither measurement changes the installed shell.

```bash
trial=build/omarchy-a-qsmem/tools/n42-shell-trial
scripts/a6/n42-shell-ab.sh qs-responsive-before-idle-fix
# Unlock to the desktop.
"$trial" measure qs-responsive-before-idle-fix
"$trial" install qs-responsive-idle-fix
# Unlock to the same desktop.
"$trial" measure qs-responsive-idle-fix
```

Install copies the client and both CLI scripts before invoking n42-shell-ab.sh with the candidate checkout. It prints the device directory with the previous CLI files. The QML-only A/B installer by itself does not install these files. The staged measurement runs from a file with stdin closed. Raw perf data and decoded traces stay in the printed directory under /var/tmp. Each summary is saved under build/a6-n42-flights/open-TAG.txt on the Mac.

The trial reports a first-visible interval spanning the last unchanged capture and the first changed capture. Both bounds are relative to command start. Screen samples exclude the bar and require a change in more than 2% of sampled channels. Client time is recorded by a separate waiter. The earlier trial sampled client completion between screenshots, so its roughly 0.9 s readings were upper bounds. A separate ping and Home invocation with powerd's PATH and no WAYLAND_DISPLAY report elapsed time and the selected transport without concurrent screenshots. Home's first-visible interval includes the 300 ms double-press window.

Three 22 s captures with no screenshots record system-wide sched_process_exec and the change in the shell's own user plus system CPU ticks. A same-length idle control estimates unrelated work. After each capture the trial checks whether the Settings body has loaded and measures qs ticks over another 10 s with the window open. Compare these with the 10 s closed-window sample. A passing result has a ready body, idle CPU near the closed-window reading, and native IPC reported for Home. The latency target is under 1 s and the attributable launch target is fewer than ten.

The trial binaries are local build outputs. To rebuild both on the linux-a9 build host:

```bash
cd build/omarchy-a-qsmem
docker run --rm --entrypoint sh -v "$PWD:/src" -w /src linux-a9-n42-mesa \
  -ec 'mkdir -p out/armv7h && cc -static -Os -s desktop/ipc/client.c -o out/armv7h/omarchy-shell-ipc'
docker run --rm --entrypoint sh -v "$PWD:/src" -w /src linux-a9-kbuild \
  -ec 'mkdir -p out/aarch64 && cc -Os -s desktop/ipc/client.c -o out/aarch64/omarchy-shell-ipc'
```

The regular package builds the client with its target C compiler and installs it at /usr/libexec/omarchy-shell-ipc.
