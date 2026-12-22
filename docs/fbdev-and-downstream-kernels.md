# Downstream Android & fbdev-only Boards (e.g. `mt8168-onyx`)

This document describes the capability-keyed compatibility paths that allow
Omarchy A (`aarch64`) to be built and installed via Orchard on non-Apple ARM64
tablets running downstream Android kernels (paired with the hardware descriptors
in [OrchardLinux/orchard#993](https://github.com/OrchardLinux/orchard/pull/993)
for the Amazon Fire HD 8 / HD 8 Plus 2020, `amazon-onyx`, MediaTek MT8168).

## Compatibility Layers

All hooks are keyed on runtime kernel/device capabilities rather than board
names, so DRM/KMS and mainline boards are unaffected:

1. **fbdev-only displays (no `/dev/dri/card*`):**
   - `desktop/configuration/login-session` checks for `/dev/dri/card*`. When no
     DRM card exists, `/dev/fb0` is present, and `Xorg` is installed, it hosts
     `labwc -m` inside `Xorg :0` using `WLR_BACKENDS=x11`,
     `WLR_RENDERER=pixman`, and `WLR_NO_HARDWARE_CURSORS=1`.
   - MediaTek MT8168 `fbdev` additionally requires periodic `FBIOPAN_DISPLAY`
     flushes and explicit `wlr-randr --output X11-1 --custom-mode 800x1280`
     resizing from wlroots' default `1024x768` X11 window.

2. **Android paranoid networking (`CONFIG_ANDROID_PARANOID_NETWORK=y`):**
   - `system/assemble-rootfs` creates `inet` (`gid 3003`) and `net_raw`
     (`gid 3004`) and adds `tablet` to both groups so non-root applications can
     open `AF_INET` sockets on downstream Android kernels. This is a no-op on
     mainline kernels.

3. **Kernels older than 4.15 / 5.3 (e.g. MT8168 Android 4.14.87):**
   - Arch Linux ARM's `systemd` / `systemd-udevd` (v262) requires `openat2()`
     and `CONFIG_FHANDLE=y`, and Qt 6.11's `forkfd` requires Linux 5.3+
     `clone3(CLONE_PIDFD)`.
   - On 4.14.87, a companion OpenRC overlay (from `sasobhabha/onyx-linux`,
     `omarchy` branch) provides PID 1, static `xf86-input-evdev` touch config,
     static PipeWire ALSA routing (`mt-snd-card`), `bwrap-shim` for glycin
     loaders without `openat2()`, and `DisableSandbox` in `/etc/pacman.conf`
     (no Landlock).
   - Once a newer kernel (5.3+ with DRM/KMS and `CONFIG_FHANDLE=y`) is
     available for the platform, the standard `systemd` + Quickshell path runs
     without the OpenRC shim.

## Building with Orchard

With the paired Orchard branch (`OrchardLinux/orchard#993`) checked out beside
this repository:

```sh
../orchard/bin/orchard build --platform mt8168-onyx
```

## Physical Hardware Verification (`amazon-onyx`, 4.14.87)

Tested on an Amazon Fire HD 8 Plus (2020, MT8168 + MT6631, 3 GB RAM):

- **Boot:** Standalone eMMC rootfs (`/dev/mmcblk0p19`) + diskless RAM-boot
  rescue (`recovery` / `mmcblk0p15`, USB CDC-NCM `172.16.42.1`).
- **Display & Input:** `800x1280` via `Xorg` (`fbdev`) + `labwc` (`x11`/`pixman`),
  `goodix-ts` touch, BMA255 auto-rotation, power/volume keys, magnetic cover.
- **Networking & Audio:** MT6631 Wi-Fi (`wlan0`), non-root sockets (`gid 3003`),
  PipeWire + ALSA speakers/headphones/mic, accurate OCV battery gauge (`UI_SOC`).
- **Apps:** Full `omarchy-a` package suite (`folio-touch`, `omaweb`, `omacam`,
  `omacalc`, `omactivity`, `omafox`, `foot`, `firefox`, `yay`, `btop`, `nvim`).
