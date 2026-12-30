# Tablet light and orientation

Orientation already comes from iio-sensor-proxy and the kernel's accelerometer mount matrix. Labwc maps touch to the panel, so display and touch rotate together. This remains the native orientation path; no extra board matrix or second sensor reader is installed.

The Display panel's Rotation Lock and `omarchy-rotation-lock on|off|toggle|status` use the same lock as the orientation helper. While locked the helper keeps watching; after unlock it applies the last settled pose even without a new sensor event. Undefined/flat poses stay ignored and the existing half-second settling remains. The helper exits with labwc.

Auto Brightness uses the existing tablet ALS curve, smoothing, hysteresis, ramp and manual-change pause policy. It is **off by default** because panel/light calibration still needs device validation. Enable it with the Auto Brightness switch in the Display panel, or:

```sh
omarchy-auto-brightness on
omarchy-auto-brightness status
omarchy-auto-brightness off
```

It reads generic IIO lux or iio-sensor-proxy. Missing sensors are harmless; the switch appears when an IIO light sensor and panel exist. Its process follows the compositor lifetime. Logs are in `$XDG_RUNTIME_DIR/arch-ipad-auto-brightness.log`; `--list` shows discovery and `--probe 20` computes a dry run without backlight writes.

User preferences live in `~/.config/omarchy/als-brightness.conf` and the switch is saved in `~/.local/state/omarchy/display`. Optional configuration keys are `enabled`, `backlight`, `curve`, `min_pct`, `max_pct`, `lux_scale`, `smooth_secs`, `hysteresis`, `min_pct_step`, `min_interval`, `ramp_pct_per_s`, `override_secs`, and `poll_hz`. The default curve is `0:10, 5:18, 20:30, 80:50, 250:70, 700:90, 1500:100` (lux:percent). Readings pass through a five-sample median and log-lux smoothing. Manual changes pause automatic adjustment for 30 seconds.

A board whose panel has its own curve gets it from a **board profile**: a file in `/usr/share/omarchy/auto-brightness/` (`desktop/configuration/auto-brightness/` here) with the same keys plus `compatible`, a space-separated list of the device-tree compatibles it is for. The helper takes the profile that lists the most specific of the device's compatibles (`/sys/firmware/devicetree/base/compatible`); the user's file still overrides each key, and an unreadable user curve falls back to the profile's. `--list` names the profile in use. Profiles carry data from Apple only, never a single unit's calibration. Today there are three:

- `iphone-5.conf` (N41, N42): the shape of iOS 8.4.1's default curve (CoreBrightness, curve 1 of 3), from 5.81 nits at 0 lux through 100 nits at 30 lux and 287.6 nits at 2000 lux up to the 465-nit product maximum at about 3234 lux, written as a share of that maximum. It assumes the LM3534 driver's levels are even steps of light; iOS's per-unit current calibration and its timing (60 s fall, 2.5 to 5 s rises) are not carried over.
- `ipad-2.conf` (K93): the iPad 2's PMU WLED backlight, 12 to 400 nits in iOS 9.3.5's device tree, so a floor of 3.0 %. The generic curve applies unless the user overrides it; the 3.0 % floor takes effect whenever a curve requests less.
- `iphone-8-plus.conf` (D21, D211): iOS 14.5's default curve (CoreBrightness, curve 1 of 3), from 2.8 nits at 0 lux through 100 nits at 30 lux and 358 nits at 2000 lux up to the 650-nit product maximum at 5000 lux. That is 97.3 %, not 100 %: the last levels take about a fifth more current (25 instead of 21 mA), which in long bright light costs battery and warms the phone. The backlight's levels follow the logarithm of its current, so the nits go through the panel's nominal currents and the current-to-level table of Apple's device tree. iOS's per-unit calibration and its timing are not carried over.

Automatic writes use omarchy-powerd's control socket, serialized with its existing screen/sleep/wake state machine. The request names the panel and supplies the expected old raw value. Powerd accepts only positive, in-range levels for that panel while lit and rejects stale values. A dark panel, unavailable power daemon or manual edit therefore stops a ramp. Wake still restores the level through powerd before automatic adjustment resumes. No brightnessctl helper, root user daemon or passwordless brightness sudo rule is added.

Both fresh desktop staging and the public-root builder include the helper and its CLI command. A running install needs those files plus the updated power daemon; restart omarchy-powerd and log into a fresh labwc session. Preserve local autostart/menu edits when applying by hand. The power daemon remains the sole owner of screen-off and sleep.

Host checks cover the retained light policy, switch state, missing power daemon, stale-value/dark-panel refusal, manual pause, actual socket writes, rotation debounce/lock/unlock and compositor exit, plus staging and public-root inclusion. Physical lux response, all four orientation directions, touch mapping and power-button/idle/sleep coexistence still need a device run.


## Side mute switch

The kernel reports the ring/silent switch (iPhone, older iPads) as `KEY_MUTE` of the `gpio-keys` input device or of the Apple SMC input device (`macsmc-input`) on A11 and newer iPhones. The key is held down while the switch is on silent. `omarchy-mute-switch` (`/usr/libexec`, started by the session's autostart) mutes the default output while the switch is on silent and unmutes it on ring: quietly at login, with the volume OSD (`omarchy-volume mute-on|mute-off`) when the switch is moved. A suspend and resume, which the kernel reports as a release and a press, changes nothing. Without such a switch it exits at once; it ends with labwc. Logs are in `$XDG_RUNTIME_DIR/omarchy-mute-switch.log`.

The Mute keys of other input devices (a Bluetooth or USB keyboard) are `omarchy-powerd`'s, which reads every device that has volume or Mute keys, toggles the mute at once and leaves the switch's `KEY_MUTE` (the same `gpio-keys` and Apple SMC devices) to `omarchy-mute-switch` (`docs/power-and-lock.md`). Labwc binds the Mute key to nothing.
