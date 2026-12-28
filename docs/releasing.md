# Publishing Omarchy A

Build and validate a coherent local release using [BUILD.md](../BUILD.md). A
release is Omarchy A's own system and nothing else: the root as a block image,
its map and (arm64) its logo. The installer takes everything else (kernels,
modules, DTBs, initrd, install tools, board data, Pongo, m1n1, the 32-bit
boards' loaders) from the Orchard build the user chooses, a dev build or a
release. The arm64 and the 32-bit (armv7h) release are two releases of the
same shape, built side by side by the workflow below (the 32-bit one in Arch
Linux ARM's 32-bit environment on an arm64 runner: `ci/armv7-container`,
`ci/build-armv7`) and published together: `release.publish` takes one
`--release-dir` per root and pins the 32-bit one as `[releases.armv7]` in the
hosted index.

## Releases

A version change on main releases itself; nobody tags or publishes by hand.
The version lives in one place, the newest `## [X] - DATE` heading of
[CHANGELOG.md](../CHANGELOG.md):

1. A pull request renames `## Unreleased` to `## [X] - DATE` (and opens a new
   empty Unreleased). Its build already checks the version: newer than every
   release, with notes under it (`ci/release`).
2. Merging it runs `Build Omarchy A` on main. Its first job sees that vX has
   no tag yet, so this run is the release vX: it builds the full image, and
   its `release` job tags the commit and
   publishes the run's own files as the latest release, with that section as
   the notes (prefixed `Built on orchard X.` when the section does not say
   it). No second build, no draft. About 13 minutes from the merge.
3. A failed, skipped or timed-out job fails the release and publishes
   nothing; the next build of main (another merge, a manual dispatch of the
   workflow on main, or the hourly schedule) tries again, since vX still has
   no tag.

**A release needs no orchard release.** The root takes from orchard only its
static BusyBox and dropbear (for SSH and the USB network of every boot) and
its producers, from the orchard build a run names (`hardware_tag`, by default
orchard's newest dev build). A new orchard release or dev build reaches users
through the installer, which takes its kernels and loaders directly, without a
new Omarchy A release. Nothing in this repository starts a release from orchard.

**Every build of main is also a dev build** (`dev-YYYYMMDD.HHMM`, a
pre-release kept 7 days). Its notes list the CHANGELOG.md entries under
Unreleased that are new since the previous dev build (`ci/dev-notes`, the same
script as orchard's), or say in one line that nothing changed for users; the
release `dev` points at the newest and carries its notes too. An edge
tablet's update links there as what's new, a stable tablet's to the newest
release (`omarchy-update-confirm`).

**Then installed tablets get it.** The Orchard package repository
(OrchardLinux/packages) follows this repository's releases on its own
schedule: its *Follow sources* moves the `omarchy-a` package to the new tag
within about 20 minutes and publishes it; tablets take it with their next
Update > Omarchy. No token is needed. To check after a release:
OrchardLinux/packages has a *Follow sources* run that committed "omarchy-a:
the source's new release", and the *Build and publish* run after it is green.

CI publishes no package of its own. The old `pacman-nightly` release is
frozen at its last package, the one that moves tablets still listing
`[omarchy-a-nightly]` to the edge channel; nothing publishes to it or
removes it, and it will be deleted later.

A hand-pushed `v*` tag still works: its build releases that tag the same way.
A manual dispatch on another branch builds downloadable workflow artifacts
only. See [BUILD.md](../BUILD.md#github-actions).

Public release/manual builds attest all final assets, including `SHA256SUMS`, and retain `omarchy-a-build.sigstore.jsonl` with workflow/release assets. Private or unknown-visibility builds skip signing and bundle copying. Signing permissions belong only to the job that builds and assembles the root (`userspace`), and it signs what it builds; public signing failures prevent release creation. The bundle is not listed in the signed checksum manifest. Verify a file with `gh attestation verify FILE --repo OrchardLinux/omarchy-a`; this does not qualify the image on a device.

## What a release carries

CI stages the hosted assets with `release.publish` (BUILD.md): it rewrites the
manifests' artifact references as versioned GitHub URLs, so a release's index
never mixes releases. Only the entry point follows latest:

```text
https://github.com/OrchardLinux/omarchy-a/releases/latest/download/index.toml
```

Every public release carries its `install.sh`: tools' `distribution-install.sh` (from the latest tools release) for Omarchy A. It installs the Orchard app of [OrchardLinux/tools](https://github.com/OrchardLinux/tools) with Omarchy A chosen, and with `-s -- --cli` (or without a display) runs `orchard install omarchy-a` in the terminal; a build of main passes `--channel edge`. Nothing is stamped: the app lists the systems orchard's `distributions.toml` names, with Omarchy A's name and wordmark. The README's command runs the latest release's `install.sh`.

Before announcing a release:

- Resolve its hosted index with `orchard resolve https://github.com/OrchardLinux/omarchy-a/releases/latest/download/index.toml` from a clean host environment.
- Test installation and `orchard launch` after a cold restart on supported hardware; do not infer device qualification from unit tests or container checks.
- Confirm the published root comes from the audited build and retain their build receipts, source pins, licenses and corresponding source/build inputs.

## Updates

`install.sh` leaves the Orchard app and the `orchard` command on the user's computer; they update themselves from OrchardLinux/tools' releases. Installed tablets update with pacman (Update > Omarchy): the `omarchy-a` package from `[orchard]`, or its `-dev` twin from `[orchard-edge]` on the edge channel.
