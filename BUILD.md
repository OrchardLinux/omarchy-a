# Build Omarchy A

## GitHub Actions

`.github/workflows/build.yml` runs unit tests on pull requests and `main`. Every push to `main` (a dev build), version tags (`v*`), manual dispatches and the hourly catch-up when it finds a change additionally generate the boot artwork on macOS and build the signed Arch Linux ARM userspace on a native ARM64 worker using the same pinned Arch job image and `install-toolchain` recipes as local builds. The one package built is `omarchy-a`, this commit's own files (below), with the Orchard package repository's recipe; the image installs it and Mesa, wlroots, Labwc, the video bridge, Omafox, Omactivity and Files from the Orchard package repository. CI publishes that package nowhere: tablets get `omarchy-a` from `[orchard]` and `omarchy-a-dev` from `[orchard-edge]`, both built by the Orchard package repository. What is compiled is only the keyboard and the cursor helper; rootfs package assembly runs as root in the disposable job. No nested Podman is used. Shared recipe path variables select actual CI paths instead of container mounts. Native execution is not a security or network sandbox.

The build jobs start beside the tests; every job that publishes (release, dev build) waits for them. The `userspace` job builds the package, the root from it and, in the same container, assembles, audits, attests and stages the hosted assets (`omarchy-release-assets`), so the root never travels between runners as an artifact; it takes only the small boot artwork from the artwork job. A dispatch's `reuse_run_id` reuses that run's boot artwork; the userspace is always built again. One result is kept between runs in GitHub's cache: the boot artwork, per content of `boot/` (`boot-artwork-v1-…`), drawn on a Mac only when that changed; a newer ImageMagick or librsvg alone does not redraw it. Raise `v1` in the key to start from nothing.

`ci/dependencies` takes orchard from the published orchard build a run names (`dev`, the default, is orchard's newest dev build): its producers are that build's `orchard-source.tar.gz`, unpacked, and the root's static BusyBox and dropbear its `tool-components.tar.gz`, each checked against its `SHA256SUMS`. No kernel, loader or install tool is fetched: the release is the root alone, and the installer takes those from the Orchard build the user chooses. A build checks out and compiles nothing of orchard. Only the tests clone orchard's `main` (`ORCHARD_REF`), to notice early what changes there. Select another orchard tag during manual dispatch. The release receipt records the exact orchard commit.

### Dev builds

Every push to `main` builds as for a release and publishes the result as a dev build, so a merge reaches new installs (the Orchard app's dev channel reads `dev/latest.json`) about 12 minutes later. On `main` one build runs at a time and only the newest waits: a newer push replaces an older waiting one, and the running build always finishes. Every hour (minute 23) the schedule catches up with what changes outside this repository: it compares what a dev build is made of with what the last one was built from, this repository's `main` commit, the orchard dev build it would take, and the Orchard package repository (the checksum of its index, `orchard.db`, which changes with every package published there). If none changed, the run ends in its first job (well under a minute) and nothing is built; otherwise it builds a dev build. Hourly keeps a new orchard dev build or package at most an hour from ours at the cost of 24 short checks a day. A dev build publishes two pre-releases:

- `dev-YYYYMMDD.HHMM` (UTC): everything a release has (root image, manifests, `install.sh`), plus `dev.json`, the record of what it was built from. Kept 7 days; the newest always stays.
- `dev`: only a pointer to the newest: `latest.json` (the same record) and that build's `install.sh`. `nightly` is the same pointer for the Orchard apps released before tools read `dev`, until two weeks after that tools release.

```sh
curl -fsSL https://github.com/OrchardLinux/omarchy-a/releases/download/dev/install.sh | sh
```

installs the newest dev build; the same address under a dated name installs that one. Dev builds are untested on hardware and never GitHub's "latest" release, so the README's install command keeps installing the last version.

`ci/dev` holds the decision and the record. What a dev build is made of is a list of named inputs (`--input NAME=VALUE` in the workflow's first job and where the dev build is recorded, today `orchard` and `packages`); one more there adds an input. A push to `main` is a dev build whatever its inputs. A dispatch with `dev` ticked builds and publishes a dev build from `main` whether or not anything changed; from another branch it builds under the dev build's name and publishes nothing.

### Channels: stable and edge

Channels follow upstream Omarchy's (`omarchy-channel-set stable|edge`, `omarchy-channel-current`), as pacman repositories. Omarchy A has no rc and no dev channel: its desktop is built into the package from several sources, so there is no checkout to link, and `omarchy-channel-set` refuses both with a message.

- **edge** lists `[orchard-edge]` (`Server = https://github.com/OrchardLinux/packages/releases/download/orchard-edge-$arch`, OrchardLinux/packages, signed like `[orchard]`; `repo-edge-$arch` while `[orchard]` is still on its unsigned release) right after `[orchard]` (`system/overlay/usr/lib/omarchy-a/channel-repository`), runs `pacman -Sy`, then `pacman -S --needed --noconfirm --ask 4` with the `-dev` twin of every installed package that has one: `omarchy-a-dev` always, `omaweb-dev`, `omacam-dev`, `omactivity-dev` where the package is installed. A twin is built from its source's newest `main` commit; it provides and conflicts with its package (no `replaces`), and `--ask 4` answers the removal. Then `pacman -Syu`. Twins exist for aarch64 and armv7h. Then orchard's dev kernel, the one every channel runs: `linux-orchard-dev-$platform` (the platform from `/usr/lib/orchard/platform.json`; without one it notes that and leaves the kernel) with `--needed --noconfirm --ask 4`, which swaps out the release kernel `linux-orchard-$platform`; where an earlier installer copied the kernel in as loose files (no package owns `platform.json`) also with `--overwrite '/usr/*'`, so the package takes them over. Edge clears the stable choice below.
- **stable** takes `[orchard-edge]` out, runs `pacman -Sy`, installs the released package back for each installed twin (same `--ask 4`), then `pacman -Syuu`. It keeps the dev kernel. Run by the owner (not unattended, as `omarchy-refresh-pacman` runs it), it records the choice in `/var/lib/omarchy-a/channel-stable.chosen`, so the move below never runs on that tablet again.
- `omarchy-channel-current` prints `edge` when `omarchy-a-dev` is installed, else `stable`; Update > Channel uses it.

**Every tablet moves to edge.** Edge is every tablet's default. The package's root hook (`package-install`), on every install and upgrade of the package, starts the move on a tablet that has not moved yet (`/var/lib/omarchy-a/edge-move.done`) and whose owner has not chosen stable (`channel-stable.chosen`): it enables and starts (`--no-block`) `omarchy-channel-edge.service`. A scriptlet cannot run pacman (the transaction holds its lock), so the service waits for `/var/lib/pacman/db.lck` to go and runs `omarchy-channel-set edge` unattended (the swap and the dev kernel, no system update). It writes `edge-move.done` once it worked, and runs again at every boot until then, so a failed attempt (no network) is retried. Stable tablets get it with the next release of the package in `[orchard]`. The earlier move's stamp, `channel-edge.done`, is retired: where pacman.conf still lists `[orchard-edge]` the tablet moves again (for the dev kernel), where it no longer does its owner went back to stable, which the hook records as their choice.

Tablets set up before the edge channel may list `[omarchy-a-nightly]`, which takes `omarchy-a` from the release `pacman-nightly`. CI no longer publishes there: `pacman-nightly` is frozen at its last package, omarchy-a 0.4.10.r360.g9f216dd, and stays published untouched so a tablet that updates late still gets it; it will be deleted later. The hook replaces that section with `[orchard-edge]` before it starts the move.

**Images** start on edge too, dev and release builds alike: `system/assemble-rootfs` lists `[orchard-edge]` and enables `omarchy-channel-edge.service`, which swaps the image's `omarchy-a` (built from this checkout, as every image's is) for `omarchy-a-dev` and puts the dev kernel in place at the first boot with a network.

Assembly runs the same producers, artifact auditor, CLI resolution and publication staging as local builds. Version tags create **draft** releases; dev builds publish pre-releases (above); manual builds only retain workflow artifacts. Nothing automatically announces a release or operates a device. Follow the [release order](https://github.com/OrchardLinux/orchard/blob/main/docs/ci.md), then qualify fresh installation and cold-restart launch on hardware.

## With orchard

```sh
orchard build [--version VERSION]
```

builds a release into `out/releases/VERSION` (default `dev-DATE-TIME`) through
`tools/build.py`, the entry `orchard.toml` names: each component below is kept in
`out/components/NAME/KEY/`, keyed by its files, and rebuilt only when they
change; the release is assembled and audited every time. `orchard run` starts
the selected kernel on the attached device and `orchard install` installs the
release. `orchard build --platform apple-armv7` builds the 32-bit (armv7h)
release instead. With a checkout of the Orchard package repository
(`orchard build --packages DIR`, `packages` in `orchard.local.toml`, or
`ORCHARD_PACKAGES` / `tools/build.py --packages DIR` without orchard), the image's
packages from `system/orchard-packages.txt` whose recipe there is not the published one
are built with that checkout's own container build (`ci/build-package`, as its CI),
kept in `out/components/orchard-NAME/KEY/` by recipe, and installed ahead of
`[orchard]` during the build only; the image's `pacman.conf` is unchanged. The rest
of this page describes the producer steps.

## Local setup

Run commands from this repository. Requires uv, `zstd`, and a native ARM64 Podman
environment for image/component builds.

## Set up build tools

```sh
orchard --version
```

`orchard` is the command line of
[OrchardLinux/tools](https://github.com/OrchardLinux/tools) (its README has the
install line) and builds from orchard's newest dev build; an orchard checkout's own
`bin/orchard` is the same command on that checkout. This build imports none of orchard's Python: it runs orchard's
producers as commands from an orchard snapshot (orchard
[docs/distribution-contract.md](https://github.com/OrchardLinux/orchard/blob/main/docs/distribution-contract.md)),
which `orchard build` names in `ORCHARD_CHECKOUT`. Without orchard, set
`ORCHARD_CHECKOUT` (or pass `--orchard DIR`) to an orchard checkout or a
release's `orchard-source.tar.gz` unpacked, and run the steps below with any
Python 3.11.

## Produce components

- `make` / `make install DESTDIR=DIR` (with the pinned sources the recipe fetches): the files of the `omarchy-a` package; `python -m release.package --output DIR` makes the package of this checkout with the Orchard package repository's recipe; see [Packages](#packages).
- `system/build-rootfs --package DIR`: signed Arch Linux ARM base and package receipt; see [system/README.md](system/README.md). It installs `omarchy-a` and, as its dependencies, the platform's packages from the Orchard package repository.
- orchard supplies the static BusyBox and dropbear the root carries for SSH and the USB network (its `tools` part, `orchard.toml`'s only input); see [orchard's build instructions](https://github.com/OrchardLinux/orchard/blob/main/BUILD.md). Kernels, DTBs, modules and the platform layer are not part of a release: the installer takes them from the Orchard build the user chooses.
- `python boot/build-artwork --output DIR`: the Omarchy mark: `splash` (480 px, painted for an installed boot entry) and `logo.bin` (256 and 128 px).
- No loader is built or named here: Pongo, m1n1 and the 32-bit boards' loaders come from the chosen Orchard at install time.

Retain each component's receipt. Do not change hardware activation or timing as part of presentation changes.

## Packages

Everything this repository puts on a tablet is one package, `omarchy-a`, as
upstream Omarchy's files are its `omarchy` package. Its recipe is the Orchard
package repository's ([OrchardLinux/packages](https://github.com/OrchardLinux/packages),
`packages/omarchy-a/arch`), like every recipe; this repository holds the code and the
release tags.

- A release reaches tablets in `[orchard]`: the recipe is moved to the new tag
  (`tools/pkgrepo release omarchy-a VERSION`: its `pkgver` and checksum), and the package repository builds that tag and
  publishes it. A dev build publishes no package; `omarchy-a-dev` in `[orchard-edge]` follows `main`. A tablet
  updates with `pacman -Syu` (or `omarchy-update`).
- The recipe is a plain PKGBUILD, like upstream Omarchy's: makepkg fetches
  the release tarball and the pinned sources (wvkbd, wtype, the dbus-next
  wheel, upstream Omarchy at `desktop/upstream.lock`) with their checksums,
  `make` compiles the on-screen keyboard (wvkbd with
  `desktop/keyboard/wvkbd-0.20.patch` and `-layout.patch`) and the startup
  cursor helper (wtype), and `make install` (`desktop/install-tree`, shell)
  puts every file in place. Nothing in that path runs this repository's
  Python. Its `depends` are the desktop: a package the desktop newly needs
  goes into the recipe, unversioned, and reaches tablets with that release.
  The keyboard layout is generated: after changing
  `desktop/keyboard/friendly-layout.py`, regenerate the layout patch (its
  docstring says how).
- An image carries the package of its own commit: `release.package --output`
  runs the recipe's makepkg (from the package repository's `main`, or `--recipe` /
  `OMARCHY_A_RECIPE`: a checkout's `packages/omarchy-a/arch`) in the desktop's
  builder, with a tarball of this checkout as its first source. The version is the release tag
  of the commit, or between releases `<last release>.r<commits since>.g<commit>`
  (`OMARCHY_A_VERSION` overrides it), so a release image's package is the
  release's, and one built in between sorts after that release and before the next.
- The layout is upstream Omarchy's: the Omarchy tree in `/usr/share/omarchy`
  (`OMARCHY_PATH`) with its commands in `/usr/bin`, session helpers in
  `/usr/libexec`, the tablet
  user's defaults in `/etc/skel` (and in `/usr/share/omarchy/config`, where
  `omarchy-refresh-config` copies them from), `system/overlay` where it says.
  Files another package owns (filesystem's `/etc/os-release`, bluez's
  `main.conf`, greetd's config, bash's `/etc/skel/.bashrc`) are in
  `/usr/share/omarchy/etc-overrides`; the package's pacman hook copies them into
  place after every transaction that touches either side. `system/packages.txt`
  is only the base the image adds (`base`, `archlinuxarm-keyring`, `pacman`).

The image's pacman takes a package from the first repository that lists it, in
this order, during the build and on the installed tablet (`/etc/pacman.conf`):

1. `[orchard]`, the [Orchard package repository](https://github.com/OrchardLinux/packages), built once for every Orchard distribution: `mesa` (the OrchardLinux fork with the GPU driver; 64-bit), `wlroots0.20`, `labwc` (with the tablet patches), `libva-v4l2-request` (64-bit), `omafox`, `omactivity`, `folio-touch` (Files, the file manager of every board), `yay` (the AUR helper upstream Omarchy installs, for every board), `omacalc` and `omarchy-speedtest` (the Network Speed Test's client) on ARMv7, and `omarchy-a`'s releases. Their sources, patches and recipes are there.
2. `[omarchy]`, upstream Omarchy's repository (64-bit only; upstream publishes nothing for ARMv7): Omacalc.
3. Arch Linux ARM's repositories: everything else.

During an image build only, a repository of the build's own lists this checkout's `omarchy-a` before all of them. `system/assemble-rootfs` installs everything in one transaction and refuses an image in which one of the Orchard packages would come from elsewhere, or `omarchy-a` from anywhere but this checkout. `[orchard]` and `[orchard-edge]` are signed (`SigLevel = Required DatabaseOptional`, their signed copies `orchard-$arch` and `orchard-edge-$arch`; OrchardLinux/packages docs/signing.md): the build trusts the key from `system/orchard-packages.asc` (a copy of the package `orchard-keyring`'s), the image gets it from `orchard-keyring`, which `omarchy-a` depends on, and `omarchy-pacman-init` populates it at the first boot.

**Tablets move to the signed repositories.** Tablets installed before name the unsigned releases (`repo-$arch`, `repo-edge-$arch`, `SigLevel = Optional TrustAll`), which keep every package: pacman refuses a signature by a key it lacks even with that SigLevel, so those releases stay unsigned. The update that brings this package also brings `orchard-keyring`, whose install script adds the key to pacman's keyring first; then `package-install` (`signed-repositories`) points `[orchard]` and `[orchard-edge]` at the signed copies, once pacman trusts every key `orchard-trusted` lists. Without that it changes nothing and tries again with the next update.

### Changes on installed tablets

The package replaces its own files on every update, so a change to a file it
ships needs nothing more. Two kinds do:

- Root's part of a change (a service to enable, a file an older version left
  behind): `system/overlay/usr/lib/omarchy-a/package-install`, which the
  recipe's install script runs as root. A system service of the package that
  keeps running (omarchy-powerd) is restarted there after every update.
- The tablet user's own files (`~/.config`, copied from `/etc/skel` when the
  user was made, and the user's from then on): a migration, as upstream
  Omarchy does it. `desktop/shell/bin/omarchy-dev-add-migration` makes
  `desktop/shell/migrations/TIMESTAMP.sh`; `omarchy-migrate` runs each one once,
  in order, and records it in `~/.local/state/omarchy/migrations`.
  `omarchy-update` runs them after the packages, and the login runs any still
  pending before the desktop starts, so a plain `pacman -Syu` gets them too.
  (Upstream only notifies at login. Here the session start itself is a file a
  migration may change, the first one does, so it must run before the desktop
  starts; and the tablet's session has no graphical-session.target for
  upstream's notifier.)
  A migration replaces a user's file with `omarchy-refresh-config`, which keeps
  the old one as a backup. A new user starts with every shipped migration marked
  done (the package puts the record in `/etc/skel`).

## Assemble

The following example uses distro-owned components collected under `out/components/`.
A release has one root of one userspace architecture, and the same shape for
both: the root as a block image (`root.blocks.zst`, `root.map.json`) and, on
arm64, its logo. Nothing of orchard's is in it: platform layers, loaders,
install tools and board data come from the Orchard build the user chooses at
install time. Boot artwork, userspace and assembly are owned by this
repository. The root carries orchard's static BusyBox and dropbear, given
here as files:

```sh
python -m release.build \
  --release 0.1.0-orchard.3 \
  --base out/components/base/rootfs.tar.gz \
  --base-receipt out/components/base/rootfs.tar.gz.json \
  --splash out/components/artwork/splash \
  --logo out/components/artwork/logo.bin \
  --busybox out/components/boot/busybox \
  --dropbear out/components/boot/dropbear \
  --dropbearkey out/components/boot/dropbearkey \
  --output out/releases/0.1.0-orchard.3
```

`--inputs FILE` (the document `orchard build` hands over) names orchard's
revision when the snapshot itself (a git checkout, or a published
`orchard-source.tar.gz` with its `.source-commit`) does not. `--architecture armv7h` builds the 32-bit release,
with orchard's ARMv7 static tools and no logo.

Choose a new version and output directory for each build. Root builds first,
then the block image; `release.toml` and the index are written last. To
publish both roots under one tag, pass each release directory to
`python -m release.publish --tag TAG --release-dir out/aarch64 --release-dir out/armv7 --output DIR`:
the hosted index pins the 64-bit root as `[release]` and the 32-bit one as
`[releases.armv7]`. The cached base retains `base-<package-key>` in
`etc/ipadlinux/release`; `etc/orchard/release.json` identifies the final
release.

For the ARMv7 compiler and build, see
[ARMv7 desktop components](desktop/armv7/README.md). Building the armv7h
desktop and base runs ARMv7 code: the builder image needs a Podman connection
that executes ARM32 binaries (emulated on an arm64 host, 1 to 3 hours). The
release step itself runs only arm64 tools.

## Validate without a device

```sh
PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s tests -v
python -m release.audit out/releases/0.1.0-orchard.3/release.toml
```

The auditor checks the block image, map and logo against their receipts, every file of the `omarchy-a` package as pacman recorded it (and its hook's and `/etc/skel`'s work),
package privileges, that the desktop helpers are of the root's architecture,
and the absence of private session and firmware data.

Headless finished-artifact checks use Podman without network or device passthrough:

```sh
python -m release.smoke_desktop \
  --manifest out/releases/0.1.0-orchard.3/release.toml \
  --output out/validation/desktop \
  --pointer-helper out/components/validation/wlrctl
python desktop/test-input --artifact-only \
  --manifest out/releases/0.1.0-orchard.3/release.toml \
  --output out/validation/input \
  --pointer-helper out/components/validation/wlrctl \
  --dbus-next out/validation/dbus_next
```

Choose new evidence directories. The input test's fake BlueZ bus uses dbus-next, which the package does not carry: pass the `dbus_next` directory of the dbus-next wheel. `wlrctl` is a test-only native AArch64 helper, not installed in the image; both tests can run without it. They use `localhost/orchard-hardware-kernel-toolchain:bookworm`, built from the hardware package's kernel Containerfile. Native SSH/NSS regression uses the Arch builder image from this repository's base producer.

`tools/with-source-denied --deny PATH [--allow INPUT_DIRECTORY] -- COMMAND...` optionally verifies that a command does not read a source checkout.

## Publish

Follow [Publishing Omarchy A](docs/releasing.md). Build and audit success does not replace a device test: test a fresh installation and a cold-restart `orchard launch` on a device before announcing the release.
