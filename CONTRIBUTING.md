# Contributing

This repository holds the Omarchy A desktop, its root filesystem and its release.
Hardware support, kernel and driver work, firmware recipes and the `orchard` tool
belong in [orchard](https://github.com/OrchardLinux/orchard); bringing up a new
device follows its
[bring-up guide](https://github.com/OrchardLinux/orchard/blob/main/docs/device-bring-up.md)
and needs no distribution.

## Everything benefits every device

**Every change benefits every device it can.** A desktop, audio, power or
input change applies to every board that has the hardware, not only the one
you tested on. Key it on what the device has (a driver, a sensor, a property
it reports), not on a board name.

**Every opt-in or opt-out needs a very good reason, written next to it:** the
hardware is absent, or there is evidence that it breaks that board.
**"Untested" is never a reason.**

## Evidence in every pull request

From 2026-12-11, a pull request without this evidence is closed without review:

- **Visible changes (UI, motion, wording):** screenshots of every changed screen,
  before and after, on a real device or the simulator; a short video where
  something moves (animations, gestures, transitions). New UI needs a design
  first (open an issue before building it).
- **Resource use:** memory (RSS/PSS of the processes you touch, at idle and
  in use), and CPU or wake-ups where the change affects them, before and
  after, on the board you tested. Changes may lower memory or keep it the
  same; an increase needs a strong reason and must be bounded (say when the
  memory is taken and freed).

## When something is missing: draft

When a review finds something missing (a fix, a test result, evidence, an
answer), we say exactly what in the pull request and set it to **draft**.
Add what's missing, then mark it **Ready for review** again (the button at
the bottom of the pull request): that puts it back in our next review. A pull
request that is not a draft is always waiting on us, never on you.

After three days without activity on a draft, we look at it again and decide
whether it is ready as it stands. A draft whose request goes unanswered for a
week is closed; reopen it any time once you've added what was asked.

## What ships on the device

What a tablet runs in production (services, helpers, settings pages, apps) is
written in shell (POSIX sh), C, or QML/JavaScript inside Quickshell, as the
rest of the desktop is. No Python and no GTK: Python is fine for prototyping a
feature and for tests and host-side tools, but a pull request that adds a
Python script or a GTK program to what the device runs is reworked before it
lands.

## Performance and memory changes

Changes that make the desktop faster or leaner are welcome when they meet this
bar. A pull request that doesn't is reviewed once, with what is missing; it is
yours to bring up to it, and one that isn't brought up to it is closed after
14 days.

- **Fix the cause, don't switch things off.** Turning off a feature (the GPU
  path, a system service, accessibility) to save memory is not a fix; find
  where the cost comes from and reduce that.
- **Measure on a device:** before and after numbers from the board you
  tested (memory, start time, CPU), in the pull request.
- **Name every trade-off.** Nothing is removed, disabled or narrowed silently
  (mount options, security flags, services, packages). Each cost is stated
  next to its saving.
- **One change per pull request,** so each can be judged and reverted on its
  own.
- **Install and update keep working:** a fresh install still runs end to end,
  and the change reaches tablets that are already installed through the normal
  update (the `omarchy-a` package and `pacman -Syu`), with a migration where a
  user's existing config needs it (see AGENTS.md, Installed tablets).

## Set up

```sh
git clone https://github.com/OrchardLinux/omarchy-a
cd omarchy-a
orchard --version
```

Install the `orchard` command first (the install line is in the README). `orchard`
builds from orchard's newest dev build here; your own orchard checkout runs with its
`bin/orchard`, and
`orchard.local.toml` (never committed) can name your board. See [BUILD.md](BUILD.md) for compiler and container
dependencies.

## Work that spans both

If a desktop change needs an orchard change, make it on an orchard branch, build
with that checkout's `bin/orchard`, and open one PR in each repository. Say in
each which one it needs and in which order they merge.

Pull requests land as in orchard: we usually rework them to fit the structure
before merging, on your PR branch and with your authorship, unless you ask us
not to (see orchard's [CONTRIBUTING](https://github.com/OrchardLinux/orchard/blob/main/CONTRIBUTING.md#how-pull-requests-land)).
Read the merge comment carefully: merges are often partial, and the comment
says what changed on your branch, what was left out and which follow-up work
is open.

If someone using the tablet would notice the change, add a line under
Unreleased in [CHANGELOG.md](CHANGELOG.md). It becomes the release notes. If
you don't, we add it when the PR lands.

## Test

```sh
../orchard/bin/orchard python -m unittest discover -s tests
```

The tests run in an orchard checkout's Python environment, here one beside this
repository.

Report physical boot and desktop results separately from compilation and test
results. Keep firmware bytes, calibration, raw ADT captures, ECIDs and credentials
out of public commits and logs.
