# Notes for coding agents

## Read orchard's AGENTS.md first

Every agent working in any OrchardLinux repository reads OrchardLinux/orchard's
AGENTS.md before it starts, every session, whatever the task:
https://github.com/OrchardLinux/orchard/blob/main/AGENTS.md
(raw: https://raw.githubusercontent.com/OrchardLinux/orchard/main/AGENTS.md).
Fetch it even without a local orchard checkout. Its rules apply here too,
above all: every build goes through `orchard build`, never a producer or a
build script run by hand. Where this file says more, both apply.


## Tests

Run the tests with `python3 -m unittest discover -s tests` (Python 3.11 or
newer with `jsonschema`; on the Mac `/opt/glustore/bin/python3.14`). They test
against orchard: CI installs orchard main, and elsewhere they take orchard's
`src/` from `ORCHARD_SRC` or from an orchard checkout beside this one (or
beside the main checkout of a worktree). The suite is green on main, on Linux
and macOS: a failing test is yours to fix. Don't compare against main. A test
that needs what a Mac lacks (a Linux-only tool) skips with its reason.

## Everything benefits every device

**Every change benefits every device it can.** A desktop, audio, power or
input change applies to every board that has the hardware, not only the one
you tested on. Key it on what the device has (a driver, a sensor, a property
it reports), not on a board name.

**Every opt-in or opt-out needs a very good reason, written next to it:** the
hardware is absent, or there is evidence that it breaks that board.
**"Untested" is never a reason.**

## Changelog

- CHANGELOG.md is curated: one entry per meaningful unit of work that someone
  using the tablet would notice (desktop, system or install behaviour), not
  per commit, refactor or CI change. Kernel, driver and device changes belong
  in orchard's changelog.
- Every meaningful change lands with its entry, without asking anyone: add
  it under Unreleased in the same pull request, described by its effect.
  A pull request that should have an entry and lacks one is not finished;
  whoever reviews or lands it adds the missing entry.

## Installed tablets

- Everything this repository puts on a tablet is the `omarchy-a` package
  (`release/package.py`; the recipe is OrchardLinux/packages' `packages/omarchy-a/arch`).
  Tablets get it with a release, through `[orchard]`, and `pacman -Syu` /
  `omarchy-update`. A changed file the package ships reaches them by itself.
- The tablet user's files (`~/.config`, seeded from `/etc/skel`) are theirs:
  a changed default reaches only new users. When existing ones need it, add a
  migration (`desktop/shell/bin/omarchy-dev-add-migration`, user-level, no
  sudo; replace a whole file with `omarchy-refresh-config`, which keeps a
  backup). Root's part of a change goes into
  `system/overlay/usr/lib/omarchy-a/package-install`.
- A new runtime dependency goes into the recipe's `depends` in
  OrchardLinux/packages, not `system/packages.txt`.
