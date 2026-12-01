# Tablet light and orientation

Orientation already comes from iio-sensor-proxy and the kernel's accelerometer mount matrix. Labwc maps touch to the panel, so display and touch rotate together. This remains the native orientation path; no extra board matrix or second sensor reader is installed.

The Display panel's Rotation Lock and `omarchy-rotation-lock on|off|status` use the same lock as the orientation helper. While locked the helper keeps watching; after unlock it applies the last settled pose even without a new sensor event. Undefined/flat poses stay ignored and the default settling time is 0.4 s. The helper exits with labwc.

Auto Brightness selects the ambient-light policy for the panel. It is **off by default** because panel/light calibration still needs device validation. Enable it with the Auto Brightness switch in the Display panel, or:

```sh
omarchy-auto-brightness on
omarchy-auto-brightness status
omarchy-auto-brightness off
```

It reads generic IIO lux or iio-sensor-proxy. Missing sensors are harmless; the switch appears when an IIO light sensor and panel exist. Its process follows the compositor lifetime. Logs are in `$XDG_RUNTIME_DIR/arch-ipad-auto-brightness.log`; `--list` shows discovery and `--probe 20` computes a dry run without backlight writes.

User preferences live in `~/.config/omarchy/als-brightness.conf` and the switch is saved in `~/.local/state/omarchy/display`. Optional configuration keys are `enabled`, `backlight`, `curve`, `min_pct`, `max_pct`, `lux_scale`, `smooth_secs`, `hysteresis`, `min_pct_step`, `min_interval`, `ramp_pct_per_s`, `override_secs`, and `poll_hz`. The generic default curve is `0:15, 5:25, 20:38, 80:58, 250:78, 700:94, 1500:100` (lux:percent). The generic policy uses a three-sample median and log-lux smoothing. Manual changes pause automatic adjustment for 30 seconds.

Automatic writes use omarchy-powerd's control socket, serialized with its existing screen/sleep/wake state machine. The request names the panel and supplies the expected old raw value. Powerd accepts only positive, in-range levels for that panel while lit and rejects stale values. A dark panel, unavailable power daemon or manual edit therefore stops a ramp. Wake still restores the level through powerd before automatic adjustment resumes. No brightnessctl helper, root user daemon or passwordless brightness sudo rule is added.

Both fresh desktop staging and the public-root builder include the helper and its CLI command. A running install needs those files plus the updated power daemon; restart omarchy-powerd and log into a fresh labwc session. Preserve local autostart/menu edits when applying by hand. The power daemon remains the sole owner of screen-off and sleep.

Host checks cover the retained light policy, switch state, missing power daemon, stale-value/dark-panel refusal, manual pause, actual socket writes, rotation debounce/lock/unlock and compositor exit, plus staging and public-root inclusion. Physical lux response, all four orientation directions, touch mapping and power-button/idle/sleep coexistence still need a device run.


## Native session helper

The packaged labwc session runs one unprivileged `omarchy-session-helper`. It claims sensors directly on the system bus; old autostarts can still launch either sensor helper. Labwc hands its facts pipe to the same process via `omarchy-keyboard listen`. The user commands, status JSON, rotation lock and themed wvkbd process keep their existing interfaces.

Powerd updates its socket timestamp when its ALS hold changes. The session helper watches that event, rechecks `als-state` before reading light, and supplies the expected old value on automatic writes. With stable proxy readings the helper arms no periodic policy timer. Direct IIO fallback samples at most once every two seconds with generic timing. The calibrated iPhone policy uses the intervals below. The background cost measurements below describe the earlier Python implementation. For the native comparison see [the N42 trial instructions](native-session-trial.md).

## iPhone 5 (N42) auto-brightness

The reference is the N42AP iPhone5,2 on iOS 8.4.1 build 12H321. The helper selects its profile on `apple,n42ap` with the 2047-level `apple-lm3534` backlight. Both inputs already supply lux. In the N42 Linux kernel, `drivers/iio/light/tsl2583.c` returns `tsl2583_get_lux()` for `IIO_CHAN_INFO_PROCESSED`. The proxy path checks `LightLevelUnit=lux`. The two operating systems have different sensor calibration code. For a comparison, use the lux the helper actually reports.

**Factory curve.** Backboardd initializes its curve level to 1 (data at `0x4c234`, getter at `0x2b028`). In the armv7s CoreBrightness image, `AABC::registerDisplay` at `0x27360780` reads the product and panel luminances. `CreateDefaultCurves` at `0x27360b60` selects curve 1 of 3. `AAB::DefaultCurve` at `0x27356bc8` and `IlluminanceToLuminance` at `0x27356dd8` give the following mapping. Each row is an independent target for this captured panel, with the factor at 1 and no learned slider preference.

| Lux | Target nits after clamping | Linux brightness (DWI) |
| ---: | ---: | ---: |
| 0 | 6.61 | 471 |
| 5 | 21.51 | 863 |
| 30 | 100.00 | 1378 |
| 450 | 140.00 | 1494 |
| 2000 | 287.62 | 1747 |
| 3606.45 and above | 518.64 | 1966 |

The dark segment joins the product minimum (5.812698 nits at 0 lux) to 100 nits at 30 lux. The middle segment adds 40 nits per 420 lux. Above 2000 lux the line continues through the origin with slope 287.619048 / 2000. `registerDisplay` computes the logical lux ceiling from the product minimum and maximum. `HandleALSEvent` at `0x2735e970` clamps the input to that ceiling and the output to the panel limits.

**Backlight calibration.** The captured `IODeviceTree.txt` (lines 2260–2287) enables `use-AAB-architecture` and `using-LM3534`. Its `/backlight/backlight-calibration` supplies 5500 and 20000 µA and 530 nits at 20 mA. The 17-entry `backlight-marketing-table` supplies slider luminance. In the N42 kernelcache, `0x804c10c0` loads those fields, coefficients and DAC tables. The current-to-luminance polynomial at `0x804c2884` yields panel limits of 6.60559 and 528.57666 nits. At `0x804c29c8`, normalized luminance is nits / 530. The current in mA is (1099259 × normalized + 218153 × normalized²) / 65536, evaluated in Q16. At `0x804c2c48`, the driver interpolates the 256-entry DAC table over 0–3 mA or the 128-entry table over 3–25 mA and rounds to the nearest DAC code. The native profile carries the calibration of the reference phone.

**Timing.** The captured `alsCalibration` and TSL2581 `handleStart` at kernelcache `0x806d6ac4` give 250 ms normal, 100 ms fast and 50 ms initial integration. CoreBrightness's default settings at `0x27369fd4` select a two-second spike window. The normal filter uses the upper median of the last eight samples. The first valid sample seeds the display immediately. In normal lit operation the perceptual coordinate is log(nits / panel minimum) / log(panel maximum / panel minimum). A target change must exceed +0.10 or −0.20 in that coordinate. Brightening to 0.97 or higher bypasses that deadband. While a fade is running, ordinary retargeting also requires lux to leave 85–115% of the last accepted lux. See `UpdateState` at `0x2735e710` and `UpdateDisplayBrightness_Block6` at `0x2735f810`.

Normal dimming takes 60 seconds. Brightening takes 5.0, 4.285, 2.8575 and 2.5 seconds at perceptual deltas 0.04, 0.10, 0.20 and 0.30 respectively, with linear interpolation and a 2.5-second plateau above 0.30. The fade is linear in log luminance. See `UpdateTimeConstantTable` at `0x2735e5dc`, `DurationFromPerceptualDelta` at `0x27364348` and the display fade callback at `0x2735d398`. Backboardd's unlock path at `0x20e04` defaults to five seconds of fast mode. After powerd's one-second wake settle, the helper bypasses the median during that window. Fast brightening uses a +0.001 threshold, a 0.2-second fade for deltas at least 0.15 and one fifth of the ordinary duration for smaller increases.

**Manual changes.** iOS interpolates the slider through the marketing table and applies the panel minimum/midpoint/maximum correction at `0x2735a5c8`. A slider commit at `0x273634b8` pairs those nits with the current trusted lux. `UpdateCurve_Block3` at `0x27356f80` refits the piecewise slopes around that pair. The initial threshold between updating the low and high anchors is 300 lux and moves with previously learned anchors. Omarchy retains its configured manual pause (30 seconds by default), then resumes the factory curve. An explicit `curve` selects the generic percentage policy. Explicit smoothing, cadence, hysteresis or ramp settings select generic timing.

**Flight check.** With the panel lit, manual pause expired and the wake window past, hold 0 lux long enough to fill the median. Step to 450 reported lux. The fourth bright sample accepts the step, 0.75–1.0 seconds after the light changes at the normal sampling cadence. The fade from 471 to 1494 takes another 2.5 seconds. A real proxy can add its own reporting delay. Small successive light changes can stay inside the deadband.

## Background helper cost

On 2026-12-01, a 60-second shell profile on the iPhone 5 attributed 4.2% of samples to the battery helper and 3.4% to `awk`. At idle, auto-brightness used about 2% CPU and iio-sensor-proxy 1.4%. Process RSS was 15 MB for auto-brightness, 12 MB each for rotation and the keyboard listener, and 21 MB for the separate power daemon.

- Battery views now share one sysfs snapshot per shell process. UPower source, presence, percentage and state changes refresh it, as does opening the power panel. The fallback runs every 60 s. Previously each view launched a reader every 5 s. The reader formats the same tab-separated fields with Bash builtins.
- Auto-brightness follows light changes through `monitor-sensor`. Direct IIO reads are at least 2 s apart. Powerd exposes its light state by request, so the helper checks it at most 2 s apart while idle. Off, a dark or unreadable backlight, or a powerd hold releases the light claim and stops IIO reads. After a hold, wake gets its existing 1 s to settle. Filtering a light change and animating a fade still use shorter timers.
- Rotation blocks on the accelerometer monitor, compositor exit and removal of a pending rotation lock on Linux. It samples raw acceleration every 100 ms only while judging a turn. The keyboard listener already sleeps on labwc stdin and its control socket, with a 250 ms deadline for a pending hide.

For an on-device comparison, use the same shell layout, charge state and ambient light on both revisions. Collect an idle minute with the panel lit. Repeat with the screen dark, then check charger, orientation and keyboard transitions separately.

```sh
ps -eo pid,ppid,rss,pcpu,args | grep -E '[a]uto-brightness|[r]otate-output|[o]marchy-keyboard listen|[i]io-sensor-proxy|[o]marchy-powerd'
helpers=$(pgrep -d, -f '([a]rch-ipad-(auto-brightness|rotate-output)|[o]marchy-keyboard listen|[i]io-sensor-proxy)')
pidstat -u -w -p "$helpers" 1 60
shell_pid=$(pgrep -of '(^|/)qs -p /usr/share/omarchy/shell/shell[.]qml$')
perf record -o /var/tmp/omarchy-shell-idle.data -e cpu-clock -F 99 -p "$shell_pid" -- sleep 60
perf report -i /var/tmp/omarchy-shell-idle.data --stdio --no-children --sort comm,dso
```

With steady power, expect one scheduled battery invocation per minute per shell and zero `awk` children from it. After settling, the target for each Python helper is below 0.5% of one core over the minute. Rotation still claims the accelerometer, so darkening the screen need not take iio-sensor-proxy to zero. Check that the light monitor disappears while dark and that the first light change after wake adjusts the panel. RSS savings from replacing Python are a separate proposal.

## Side mute switch

The kernel reports the ring/silent switch (iPhone, older iPads) as `KEY_MUTE` of the `gpio-keys` input device, held down while the switch is on silent. `omarchy-mute-switch` (`/usr/libexec`, started by the session's autostart) mutes the default output while the switch is on silent and unmutes it on ring: quietly at login, with the volume OSD (`omarchy-volume mute-on|mute-off`) when the switch is moved. A suspend and resume, which the kernel reports as a release and a press, changes nothing. Without such a switch it exits at once; it ends with labwc. Logs are in `$XDG_RUNTIME_DIR/omarchy-mute-switch.log`.

Labwc's Mute key runs `omarchy-volume mute-key`, which toggles the mute only while no switch is followed (`$XDG_RUNTIME_DIR/omarchy-mute-switch` names the helper's pid). Labwc cannot tell the switch from a keyboard's Mute key, so on a device with the switch the helper follows the Mute keys of the other input devices too (a Bluetooth or USB keyboard, also one that connects later; it looks for new ones every 2 s): each press toggles the mute with the OSD (`omarchy-volume mute-toggle`), repeats change nothing.
