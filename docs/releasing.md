# Publishing Omarchy A

Build and validate a coherent local release using [BUILD.md](../BUILD.md). Its
root and orchard's files must come from that build. The arm64 and the 32-bit
(armv7h) release are two releases of the same shape, each its root as a block
image. Each architecture is built into its own release directory. Publication
can stage both directories under one tag and one index.

## Releases

A version change on main releases itself; nobody tags or publishes by hand.
The version lives in one place, the newest `## [X] - DATE` heading of
[CHANGELOG.md](../CHANGELOG.md):

1. A pull request renames `## Unreleased` to `## [X] - DATE` (and opens a new
   empty Unreleased). Its build already checks the version: newer than every
   release, with notes under it (`ci/release`).
2. Merging it runs `Build Omarchy A` on main. Its first job sees that vX has
   no tag yet, so this run is the release vX: it builds the full image on
   orchard's newest release, and its `release` job tags the commit and
   publishes the run's own files as the latest release, with that section as
   the notes (prefixed `Built on orchard X.` when the section does not say
   it). No second build, no draft. About 13 minutes from the merge.
3. A failed, skipped or timed-out job fails the release and publishes
   nothing; the next build of main (another merge, a manual dispatch of the
   workflow on main, or the nightly schedule) tries again, since vX still has
   no tag.

**A new orchard release never releases Omarchy A by itself:** it may need
changes here first. After an orchard release, check Omarchy A on it (a manual
dispatch of `Build Omarchy A` with `hardware_tag=vY` builds on it, as
downloadable artifacts; the nightly takes orchard's newest nightly), land what
it needs, and release with a version change as above. Nothing in this
repository starts a release from orchard.

**Then installed tablets get it.** The Orchard package repository
(OrchardLinux/packages) follows this repository's releases on its own
schedule: its *Follow sources* moves the `omarchy-a` package to the new tag
within about 20 minutes and publishes it; tablets take it with their next
Update > Omarchy. No token is needed. To check after a release:
OrchardLinux/packages has a *Follow sources* run that committed "omarchy-a:
the source's new release", and the *Build and publish* run after it is green.

A hand-pushed `v*` tag still works: its build releases that tag the same way.
A manual dispatch on another branch builds downloadable workflow artifacts
only. See [BUILD.md](../BUILD.md#github-actions).

Public release/manual builds attest all final assets, including `SHA256SUMS`, and retain `omarchy-a-build.sigstore.jsonl` with workflow/release assets. Private or unknown-visibility builds skip signing and bundle copying. Signing permissions belong only to final assembly; public signing failures prevent release creation. The bundle is not listed in the signed checksum manifest. Verify a file with `gh attestation verify FILE --repo OrchardLinux/omarchy-a`; this does not qualify the image on a device.

## Prepare hosted assets

Build each root through orchard with the same version. Since a distribution
build writes `out/releases/VERSION`, preserve the first directory before
building the other architecture:

```sh
version=0.1.0-orchard.3
orchard build --version "$version" --platform all
mv "out/releases/$version" "out/releases/$version-aarch64"
orchard build --version "$version" --platform apple-armv7
```

The second build stays at its normal path, so `out/releases/latest.json`
continues to name an existing local release. It names the ARMv7 build after
these commands.

Then stage both roots from `omarchy-a/`:

```sh
version=0.1.0-orchard.3
python3 -m release.publish \
  --release-dir "out/releases/$version-aarch64" \
  --release-dir "out/releases/$version" \
  --tag "v$version" \
  --output "out/publication/v$version"
```

Use the intended immutable GitHub release tag. The tool:

1. Verifies each local index, manifest, and artifact receipt.
2. Rewrites manifest artifact references as versioned GitHub HTTPS URLs.
3. Recomputes each manifest's size and hash in the hosted index.
4. Stages the images and metadata in a new output directory, leaving local metadata unchanged.

The combined index keeps the AArch64 manifest under `[release]` and places the
32-bit manifest under `[releases.armv7]`. Files whose names collide get an
architecture suffix, including `release-armv7.toml`,
`root-armv7.blocks.zst`, and `root-armv7.map.json`. A single
`--release-dir` remains valid for an architecture-specific publication.

Image files are hardlinked when possible, copied otherwise. Treat the staged files and original release as immutable. This prepares assets; it neither uploads nor qualifies a build on hardware.

## Publish

Upload all files from the publication directory to the matching `OrchardLinux/omarchy-a` GitHub release. Mark the release as latest so this stable entry point works:

```text
https://github.com/OrchardLinux/omarchy-a/releases/latest/download/index.toml
```

Only that entry point follows latest. Its manifest and image references point to specific release tags, preventing cross-release mixing.

Every public release carries its `install.sh`, stamped for the release by tools' `stamp.py --script-only` (from the latest tools release): it installs the `orchard` command of [OrchardLinux/tools](https://github.com/OrchardLinux/tools) with that command's own install script (which also offers usbmuxd on Linux, asking first), then opens the installer's window from the `installer` release, or with `-s -- --cli` (or without a display) runs `orchard install` for that release's index in the terminal. The README's command runs the latest release's `install.sh`; the repository's `install.sh` only forwards to it, for older instructions. Publish the pinned [orchard release](https://github.com/OrchardLinux/orchard/blob/main/docs/releases.md) first: its tag provides the components and the loaders. Change the README's install command only once a release with `install.sh` is published.

Before announcing a release:

- Resolve its hosted index with `orchard resolve https://github.com/OrchardLinux/omarchy-a/releases/latest/download/index.toml` from a clean host environment.
- Test installation and `orchard launch` after a cold restart on supported hardware; do not infer device qualification from unit tests or container checks.
- Confirm the published root and orchard files come from the audited build and retain their build receipts, source pins, licenses and corresponding source/build inputs.

## Updates

`install.sh` leaves the `orchard` command on the user's computer (`install`, `launch`, `devices`, `update`, and the rest); `orchard update` replaces it with its latest release (an as-new or newer one stays), and running an `install.sh` again does the same.

Running the README command again installs the latest release. Cached images are verified and reused by hash. This updates available installation data; upgrading an existing desktop installation is a separate, currently unimplemented workflow.
