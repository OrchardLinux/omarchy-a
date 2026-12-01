# Publishing Omarchy A

Build and validate a coherent local release using [BUILD.md](../BUILD.md). Its
root and orchard's files must come from that build. The arm64 and the 32-bit
(armv7h) release are two releases of the same shape, each its root as a block
image; the 32-bit one is not published by the workflow below yet.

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

**A new orchard release** releases Omarchy A on it too. orchard's release
workflow starts this one (`gh workflow run build.yml -R OrchardLinux/omarchy-a
--ref main -f orchard_release=vY`, with `ORCHARD_DISPATCH_TOKEN`, below);
the nightly schedule checks the same, as a fallback. When orchard's newest
release is not the one the latest Omarchy A release links its files from
(its `release.toml`), the run releases the next patch version of main
(0.4.2 -> 0.4.3), notes `Built on orchard Y.` and what is under Unreleased.
That is a tag only: main takes pull requests only, so no commit changes
CHANGELOG.md, and the next version heading must be newer than it (the pull
request's build says so).

**Then installed tablets get it.** Right after publishing, the `release` job
tells the Orchard package repository (OrchardLinux/packages) about the new
tag, whose *Follow sources* moves the `omarchy-a` package to it and publishes
it; tablets take it with their next Update > Omarchy. The whole chain, in
short:

- an **orchard** release starts this build (above) and moves the kernel
  packages to itself;
- an **Omarchy A** release moves the `omarchy-a` package to itself;
- a **tools** release stamps the installer with itself.

The starts across repositories use one organisation secret,
`ORCHARD_DISPATCH_TOKEN`: a fine-grained token with *Actions: read and write*
and *Contents: read and write* on OrchardLinux/omarchy-a and
OrchardLinux/packages. They come after publishing, so they can never hold back
or undo a release: without the secret, or if a start fails, the job only
warns, and the package repository's scheduled run moves the package within
about 20 minutes anyway. To check after a release: the `release` job's last
step shows no warning, OrchardLinux/packages has a *Follow sources* run
(started by `repository_dispatch`) that committed "omarchy-a: the source's new
release", and the *Build and publish* run after it is green.

A hand-pushed `v*` tag still works: its build releases that tag the same way.
A manual dispatch on another branch builds downloadable workflow artifacts
only. See [BUILD.md](../BUILD.md#github-actions).

Public release/manual builds attest all final assets, including `SHA256SUMS`, and retain `omarchy-a-build.sigstore.jsonl` with workflow/release assets. Private or unknown-visibility builds skip signing and bundle copying. Signing permissions belong only to final assembly; public signing failures prevent release creation. The bundle is not listed in the signed checksum manifest. Verify a file with `gh attestation verify FILE --repo OrchardLinux/omarchy-a`; this does not qualify the image on a device.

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

Every public release carries its `install.sh`, stamped for the release by tools' `stamp.py --script-only` (from the latest tools release): it installs the `orchard` command of [OrchardLinux/tools](https://github.com/OrchardLinux/tools) with that command's own install script (which also offers usbmuxd on Linux, asking first), then opens the installer's window from the `installer` release, or with `-s -- --cli` (or without a display) runs `orchard install` for that release's index in the terminal. The README's command runs the latest release's `install.sh`; the repository's `install.sh` only forwards to it, for older instructions. Publish the pinned [orchard release](https://github.com/OrchardLinux/orchard/blob/main/docs/releases.md) first: its tag provides the components and the loaders. Change the README's install command only once a release with `install.sh` is published.

Before announcing a release:

- Resolve its hosted index with `orchard resolve https://github.com/OrchardLinux/omarchy-a/releases/latest/download/index.toml` from a clean host environment.
- Test installation and `orchard launch` after a cold restart on supported hardware; do not infer device qualification from unit tests or container checks.
- Confirm the published root and orchard files come from the audited build and retain their build receipts, source pins, licenses and corresponding source/build inputs.

## Updates

`install.sh` leaves the `orchard` command on the user's computer (`install`, `launch`, `devices`, `update`, and the rest); `orchard update` replaces it with its latest release (an as-new or newer one stays), and running an `install.sh` again does the same.

Running the README command again installs the latest release. Cached images are verified and reused by hash. This updates available installation data; upgrading an existing desktop installation is a separate, currently unimplemented workflow.
