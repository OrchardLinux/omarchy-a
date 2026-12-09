# Publishing Omarchy A

Build and validate a coherent local release using [BUILD.md](../BUILD.md). A
release is Omarchy A's own system and nothing else: the root as a block image,
its map and (arm64) its logo. The installer takes everything else (kernels,
modules, DTBs, initrd, install tools, board data, Pongo, m1n1, the 32-bit
boards' loaders) from the Orchard build the user chooses, a dev build or a
release. The arm64 and the 32-bit (armv7h) release are two releases of the
same shape; the 32-bit one is not published by the workflow below yet.
`release.publish` takes one `--release-dir` per root and pins the 32-bit one
as `[releases.armv7]` in the hosted index.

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
orchard's newest nightly). A new orchard release or dev build reaches users
through the installer, which takes its kernels and loaders directly, without a
new Omarchy A release. Nothing in this repository starts a release from orchard.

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

## Prepare hosted assets

From `omarchy-a/`:

```sh
python3 -m release.publish \
  --release-dir out/releases/0.1.0-orchard.3 \
  --tag v0.1.0-orchard.3 \
  --output out/publication/v0.1.0-orchard.3
```

Use the intended immutable GitHub release tag. The tool:

1. Verifies the local index, manifests, and artifact receipts.
2. Rewrites manifest artifact references as versioned GitHub HTTPS URLs.
3. Recomputes each manifest's size/hash in the hosted index.
4. Stages the images and metadata in a new output directory, leaving local metadata unchanged.

Image files are hardlinked when possible, copied otherwise. Treat the staged files and original release as immutable. This prepares assets; it neither uploads nor qualifies a build on hardware.

## Publish

Upload all files from the publication directory to the matching `OrchardLinux/omarchy-a` GitHub release. Mark the release as latest so this stable entry point works:

```text
https://github.com/OrchardLinux/omarchy-a/releases/latest/download/index.toml
```

Only that entry point follows latest. Its manifest and image references point to specific release tags, preventing cross-release mixing.

Every public release carries its `install.sh`: tools' `distribution-install.sh` (from the latest tools release) for Omarchy A. It installs the Orchard app of [OrchardLinux/tools](https://github.com/OrchardLinux/tools) with Omarchy A chosen, and with `-s -- --cli` (or without a display) runs `orchard install omarchy-a` in the terminal; a nightly's passes `--channel dev`. Nothing is stamped: the app lists the systems orchard's `distributions.toml` names, with Omarchy A's name and wordmark. The README's command runs the latest release's `install.sh`; the repository's `install.sh` only forwards to it, for older instructions.

Before announcing a release:

- Resolve its hosted index with `orchard resolve https://github.com/OrchardLinux/omarchy-a/releases/latest/download/index.toml` from a clean host environment.
- Test installation and `orchard launch` after a cold restart on supported hardware; do not infer device qualification from unit tests or container checks.
- Confirm the published root comes from the audited build and retain their build receipts, source pins, licenses and corresponding source/build inputs.

## Updates

`install.sh` leaves the `orchard` command on the user's computer (`install`, `launch`, `devices`, `update`, and the rest); `orchard update` replaces it with its latest release (an as-new or newer one stays), and running an `install.sh` again does the same.

Running the README command again installs the latest release. Cached images are verified and reused by hash. This updates available installation data; upgrading an existing desktop installation is a separate, currently unimplemented workflow.
