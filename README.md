# Omarchy A

An experimental, [Omarchy](https://omarchy.org/)-inspired desktop for Apple A-series devices. Built on Arch Linux ARM, with Omarchy's look and feel reworked for touch.

## Install

You need a Mac or Linux computer, a USB cable, and a [compatible device](https://github.com/OrchardLinux/orchard/blob/main/docs/compatibility.md) (iPad Air 2, iPad 5–7, iPhone 7–X) on iOS or iPadOS 15 or later.

1. **Back up your device.**
2. **Get the installer.** On your computer, run:
   ```sh
   curl -fsSL https://github.com/OrchardLinux/omarchy-a/releases/download/installer/install.sh | sh
   ```
   It installs and opens **Install Omarchy A**.
3. **Connect your device** while it runs iOS or iPadOS. Unlock it and tap **Trust**. The installer takes it from there: it makes room for Linux (at least 9 GB; your apps and data stay), guides the few seconds of buttons that put the device in DFU mode, and installs.
4. **After a restart**, start it again from your computer: open **Orchard** and connect the device.

Prefer the terminal, or no display on that computer? `curl -fsSL https://github.com/OrchardLinux/omarchy-a/releases/download/installer/install.sh | sh -s -- --cli` runs the same steps there, and `orchard launch` starts the system again.

Update from the device with **Update > Omarchy** in the menu. To get every merged change as it lands instead of waiting for a release, run `omarchy-channel nightly` in a terminal on the device; `omarchy-channel stable` goes back. The Linux storage is not encrypted. For problems, see [Troubleshooting](docs/troubleshooting.md).

## How it works

An iPad cannot boot a Linux installer like a PC boots an ISO. [How Omarchy A gets from DFU to desktop](docs/how-it-works.md) explains the boot path, release format, device runtime, and installation lifecycle.

## Contribute or bring up a device

- **Desktop:** improve touch interaction, the shell, applications, and Omarchy integration here.
- **Hardware and host tooling:** contribute kernel patches, device trees, firmware recipes, runtime support, device adapters, boot transports and installation workflows to [orchard](https://github.com/OrchardLinux/orchard).
- **Create your own remix:** customize the desktop, root filesystem, and image policy using the same release format; [minimal-linux](https://github.com/OrchardLinux/minimal-linux) provides a smaller, Alpine-based example.

See [CONTRIBUTING.md](CONTRIBUTING.md) for bring-up guidance and [BUILD.md](BUILD.md) for image assembly and validation.

## Development

This repository is the distribution: desktop, root filesystem and release. The
hardware support lives in [orchard](https://github.com/OrchardLinux/orchard) and
the `orchard` command in [tools](https://github.com/OrchardLinux/tools); install
the command once:

```sh
curl -fsSL https://raw.githubusercontent.com/OrchardLinux/tools/main/install.sh | sh
```

Here, `orchard` builds from orchard's newest nightly, whose kernels, m1n1, Pongo
and tools this build then takes as they are. To work against your own orchard
checkout, e.g. a branch with a driver you need, run that checkout's launcher
instead (`../orchard-installer/bin/orchard build`): it is the same command on
that checkout. To test package changes (Labwc,
wlroots, Mesa, …) before they are published, keep a checkout of
[OrchardLinux/packages](https://github.com/OrchardLinux/packages) beside this one
(`../packages`): `orchard build` then builds every package of the image whose
recipe there differs from the published one, caches it by recipe, installs it in
place of `[orchard]`'s, and prints which packages it built. A checkout elsewhere
is `--packages DIR`. A gitignored `orchard.local.toml` may hold your board and
that choice:

```toml
device = "j71b"
# packages = "../somewhere/packages"   # another checkout; false: published packages only
```

`orchard.toml` (its `[release]` table) makes this checkout an orchard distribution:

```sh
orchard build        # every component that changed, then a release in out/releases/dev-DATE-TIME
orchard run          # build, then start that release's recovery on the attached iPad, from RAM
orchard install      # install the last build
../orchard/bin/orchard python -m unittest discover -s tests   # in an orchard checkout's Python environment
```

`orchard build` runs `tools/build.py`, which keeps each component (desktop,
base, artwork, …) in `out/components/` and rebuilds it only when its files
change; orchard brings Pongo, the recovery tools and the kernels.
[BUILD.md](BUILD.md) describes the steps one by one.

RAM experiments and device bring-up happen in orchard itself, with its
[examples](https://github.com/OrchardLinux/orchard/tree/main/examples) and
[bring-up guide](https://github.com/OrchardLinux/orchard/blob/main/docs/device-bring-up.md).

## More than an installer

Hardware work before and after installation (recovery boot, device-tree capture, firmware preparation, RAM experiments, bringing up a new device) happens with [orchard](https://github.com/OrchardLinux/orchard) from a checkout; see its [device bring-up guide](https://github.com/OrchardLinux/orchard/blob/main/docs/device-bring-up.md).

## Troubleshooting

See [Troubleshooting](docs/troubleshooting.md) for USB connectivity, diagnostics, and failed installations.
