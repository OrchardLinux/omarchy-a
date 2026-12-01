# Proposal for one native sensor and keyboard daemon

On the iPhone 5, auto-brightness, rotation and the keyboard policy listener occupy about 15, 12 and 12 MB RSS respectively. Replace those three resident Python processes with one unprivileged C process per labwc session. Budget 3–6 MB RSS for the daemon, including its loaded libraries. That would save roughly **33–36 MB of summed RSS** against the measured 39 MB. Shared Python pages count in more than one process, so the actual RAM recovered will be smaller. Measure summed PSS from `/proc/PID/smaps_rollup` before and after. The estimate excludes powerd, iio-sensor-proxy, the light/acceleration monitor clients and the visible keyboard program.

## Build and lifetime

Add one target to the existing Makefile alongside the C Wayland helpers. Use the existing compiler and pkg-config path for armv7h and aarch64. Use libsystemd's sd-event and sd-bus for the event loop, the system bus, fd watches and timers. Install the binary and compatibility entry points through `desktop/install-tree`.

Start the daemon from the packaged labwc autostart. Keep labwc's existing `omarchy-keyboard listen` command. It can pass its stdin pipe to the daemon over a private Unix socket using `SCM_RIGHTS` and exit immediately. Allow either entry point to start the owner under a runtime lock, since labwc may send facts before autostart runs. On EOF detach the keyboard policy. On compositor exit release sensor claims, close all descriptors and remove the session socket. A sensor arriving late, disappearing or losing its D-Bus owner must allow the other policies to continue.

## Interfaces to preserve

| Policy | Compatibility contract |
| --- | --- |
| Light | Keep both helper names, CLI switches, probe/list and dry-run modes, config keys, the `display` preference file and existing status JSON. Claim/release light on `net.hadess.SensorProxy`, consume `LightLevel` in lux, and retain slow IIO fallback. Port the median, asymmetric smoothing, hysteresis, perceptual fade and manual override. Keep the `als-state` and `brightness PANEL NEW EXPECTED` exchanges on powerd's socket. |
| Rotation | Consume the proxy's accelerometer orientation, retain the mount-matrix and bounded motion check, debounce, cooldown and lock/unlock semantics. Keep the rotation-lock file, internal-output selection, transform mapping and optional speaker-transform publication. Issue the Wayland output request only for a settled change. |
| Keyboard | Accept the same newline-delimited labwc facts, manual actions on `$XDG_RUNTIME_DIR/omarchy-keyboard.sock`, and the CLI's hold/release and show/hide behavior. Retain the tap, drag, hardware-key and delayed-hide policy, the visibility and PID files, and wvkbd's SIGUSR1/SIGUSR2 contract. The themed keyboard still runs as its own Wayland client. |

## Acceptance

Replay the inputs in the existing policy tests. On the iPhone 5, compare RSS, PSS and 60 s of idle CPU with the same shell and sensor claims. Exercise a dark/wake cycle, manual brightness, a locked half-turn and unlock, keyboard hold/release, and a sensor-proxy restart. The first target is a single resident policy PID at or below 6 MB RSS, zero light reads while dark and no recurring keyboard or rotation wakeups while settled. Powerd continues to own lock, screen power and suspend.
