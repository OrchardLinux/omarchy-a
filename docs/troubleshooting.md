# Troubleshooting

## The device restarts into iOS after "Checkmate"

Apple's USB-C to Lightning cable isn't supported: with it, the device often
doesn't come back in download mode after checkm8, and iOS starts about 20
seconds later. Use any other USB-C to Lightning cable, or a USB-A to Lightning
cable; with those the start goes through without touching the cable.

If it still happens, send the run log: `~/Library/Caches/orchard/logs/` on a
Mac, `~/.cache/orchard/logs/` on Linux.

## The device stays in recovery mode (cable and computer on screen)

Run `orchard recovery auto-boot on`: it switches auto-boot back on, saves it
and restarts the device into iOS.

## Installing from Windows (WSL)

In WSL the installer reaches the device through
[usbipd-win](https://github.com/dorssel/usbipd-win), and the device takes on
a new USB identity at each step (iOS, recovery, DFU, Pongo, Linux). The
installer sets this up by itself: the first time it looks for the device,
Windows asks once for administrator permission, and from then on the
device's port stays attached to WSL until WSL restarts. Without usbipd-win,
run `orchard setup usbipd`, which installs it with winget and does the same.

If Windows programs can't be started from WSL, or you declined the prompt,
run this once in PowerShell as administrator:

```powershell
foreach ($id in @(0x1227,0x1281,0x1014,0x4141,0x4142,0x4144,0x4145,0x4146) + (0x1290..0x12af)) { usbipd policy add --effect Allow --operation AutoBind --hardware-id ('05ac:{0:x4}' -f $id) }
usbipd policy add --effect Allow --operation AutoBind --hardware-id 1209:316d
```

Then, with the device plugged in, find its BUSID with `usbipd list` and keep
it attached:

```powershell
usbipd attach --wsl --auto-attach --busid BUSID
```

If a step waits for more than a minute, the installer says that the device
has a new USB identity WSL doesn't see yet; `orchard setup usbipd` in another
terminal fixes that.

## `Expected dfu at the selected port; found pongo`

Something other than this Orchard command already exploited the device, usually a palera1n or checkra1n process left over from an earlier attempt. Stop it (`pkill -f checkra1n; pkill palera1n`), force-restart the iPad and enter DFU again. Orchard releases newer than cli 0.1.10 stop the leftover process themselves.

## `No free space or Linux partition of at least 9 GiB`

The installer needs free space next to iPadOS, or an earlier Linux install to replace; it never resizes iPadOS. Repeat [Make room for Linux](../README.md#3-make-room-for-linux) and reserve more space.

Too little storage to keep iPadOS at all? [Removing iOS](https://github.com/OrchardLinux/orchard/blob/main/docs/remove-ios.md) gives Linux the whole disk.

## Recovery is visible, but SSH cannot connect

Enable DHCP on the host's USB Ethernet interface. The current port uses `172.16.42.2` for the host and `172.16.42.1` for the device.

If every SSH request fails with `Invalid device response`, check what `ssh` resolves to (`type -a ssh`). Orchard reads device replies from `ssh`'s standard output, so a wrapper script or alias that prints anything breaks the protocol. Put the real `ssh` first in `PATH` while running Orchard.

## The host loses its internet connection during recovery

Recovery images up to hardware 0.1.10 advertise `172.16.42.1` as a default gateway. NetworkManager's automatic wired profile accepts it with a lower metric than Wi-Fi, so traffic goes to the iPad, which doesn't forward it. Give the USB link a profile that never becomes the default route:

```sh
nmcli connection add type ethernet con-name orchard-usb ifname '*' match.driver cdc_ncm \
  connection.autoconnect-priority 300 ipv4.method auto ipv4.never-default yes \
  ipv4.ignore-auto-routes yes ipv4.ignore-auto-dns yes ipv6.method link-local ipv6.never-default yes
```

## Inspect the running system

Omarchy A is reachable over USB in every boot. With SSH logins allowed during
the install (the default), sign in from that computer:

```sh
ssh tablet@172.16.42.1
```

Without SSH, log in as `tablet` on the USB serial console, e.g. on macOS
`screen /dev/cu.usbmodem* 115200`, on Linux `screen /dev/ttyACM0 115200`.

## Installation failed or stopped responding

Run `orchard install` again. It reads the disk afresh, and a partition an interrupted run created shows up as a target to replace. The install log is `/run/orchard/install.log` on the recovery until it restarts.

- The installer checks the partition table against its plan before the first write and refuses a stale plan; nothing is changed then.
- Replacing an existing installation deletes it.
- If Omarchy A doesn't start after the install, put the iPad in DFU mode and run `orchard launch`.

See [How it works](how-it-works.md) for the installation lifecycle and failure handling.
