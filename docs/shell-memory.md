# Shell memory and panel latency

## What the default session loads

The stock bar instantiates Menu, Clock, Indicators (DND and Stay Awake), Audio, Bluetooth, Network, Monitor and Power per applicable output. The host also owns the plugin and widget registries, app library and icon index, keyboard-state watcher, settings controller, startup and wallpaper switching controllers, brightness keys, IPC sockets and shortcut registrations. Startup unlocks deferred work such as desktop entry indexing. The background layer, idle service, session lock/PAM and notification daemon remain available. Menu, flash and OSD keep their command handlers. The in-shell image picker loads only when summoned, because the picker runs in its own process. The four ordinary panel plugins (gallery, disk speed test, speed test and Wi-Fi QR) load when summoned. Settings creates a normal window on demand. The optional Hyprland dock is disabled in the default configuration. Its IPC name opens the Orchard launcher.

Previously every enabled widget's component was compiled, including unplaced Agents and Elsewhen. After first use the two centers, five duplicate Control Center modules, every launcher page, the banner surface and most plugin popup windows could remain resident. The notification daemon owns history independently of its windows. Timers, running processes, font glyphs, JS maps and compiled QML contribute to the remaining heap. The supplied smaps group allocations by mapping and cannot attribute the 55–65 MB difference to individual components.

## What to expect

| Change | Size or scaling on N42 | Latency consideration |
| --- | --- | --- |
| Share desktop, lock and wake-preload image cache keys | One avoided 640 × 1136 RGBA copy is 2.77 MiB. A landscape still decoded to cover portrait can be larger. A video or a different lock image may share nothing. | Lock preload survives. |
| Release an empty banner surface | Up to 2.77 MiB per full-screen RGBA buffer before alignment. Buffer count and driver accounting vary. Saving requires a toast to have appeared. | A new burst maps a fresh surface. |
| Release closed center and plugin window trees | Scales with cards, widgets and output count. Component bytes need the A/B. | Reopens within 1.5 s of unmapping reuse the tree. Later reopens rebuild it. Control Center creates settings controllers only as visited and lets their operations finish. Weather data stays warm. |
| Create visible launcher pages and keep its landing page warm | Each avoided 96 × 96 RGBA icon represents 36 KiB of decoded pixels before Qt cache retention, plus its tile objects. The tablet app grid already virtualizes cells. | Reopening reuses the landing page. Offscreen tabs build as needed. |
| Defer unplaced widget compilation and the Settings window | Depends on the enabled widget catalog, imports and disk-cache state. | Selected widgets use the existing asynchronous startup path. An unused widget compiles on first access. |
| Bound image bookkeeping | The icon helper admits published PNGs up to 32 MiB on disk, across concurrent callers. A cache already above budget accepts no new files. Overflow uses the original icon at display size. Wallpaper dimensions retain active paths. | Existing raster hits remain available. |

These defaults apply on both architectures. Pixel storage scales with output dimensions and buffer format. A 1536 × 2048 RGBA buffer is 12 MiB. Pointer-heavy object trees can cost more on arm64. Measurements on one architecture do not quantify the other. The existing lite/software instant wallpaper transition skips its unused prepared image. The visible transition, animation layers, glyph styles and renderer settings are preserved. The three unsized bar drag images consume widget-sized in-memory grabs. Wallpaper and launcher images already request an output-specific decode. The general-purpose SizedImage helper has a special intrinsic-aspect SVG path.

## Install and compare

From the linux-a9 checkout, remove the benchmark's documented timing assignment for both runs. The packaged session does not set it. If the measured process still shows it, inspect the session's actual launch wrapper.

```sh
scripts/a6/n42-ssh.sh 'f=/etc/environment.d/90-qsg-timing.conf; if test -f "$f"; then sed -i "/^[[:space:]]*QSG_RENDER_TIMING=/d" "$f"; fi; runuser -u tablet -- env XDG_RUNTIME_DIR=/run/user/1000 systemctl --user unset-environment QSG_RENDER_TIMING'
scripts/a6/n42-shell-ab.sh qs-mem-base build/omarchy-a-helpers
```

Unlock to a still desktop, with the same wallpaper, notifications, orientation, apps and jemalloc settings for both runs. Run the measurement below with `tag=qs-mem-base`. Then install the candidate, unlock and repeat with `tag=qs-mem`.

```sh
scripts/a6/n42-shell-ab.sh qs-mem build/omarchy-a-qsmem
```

The following command uses the existing usability script's instance selection, tablet credentials, IPC targets and Stay Awake restoration. The Python block underneath is its input. Run in Bash with pipefail to propagate a failed measurement.

```bash
set -o pipefail
tag=qs-mem
plan=build/omarchy-a-qsmem/docs/shell-memory.md
{ sed '/^if __name__ ==/,$d' scripts/a6/n42-usability-device.py
  sed -n '/^```python$/,/^```$/{ /^```/d; p; }' "$plan"
} | scripts/a6/n42-ssh.sh 'python3 -u -' | tee "build/a6-n42-flights/memory-$tag.txt"
```

```python
from concurrent.futures import ThreadPoolExecutor

s = Session()
s.ensure_unlocked()
pid = s.pids["qs"]
proc = Path("/proc") / str(pid)
env = dict(entry.split("=", 1) for entry in read(proc / "environ").split("\0") if "=" in entry)
for key in ("QSG_RENDER_TIMING", "QT_QPA_PLATFORMTHEME", "QT_QUICK_BACKEND", "QSG_RHI_BACKEND", "MALLOC_CONF"):
    print(key, env.get(key, "<unset>"))
print("GTK mappings", sorted({line.split()[-1] for line in read(proc / "maps").splitlines()
                              if any(x in line for x in ("libqgtk3", "libgtk-3", "libgdk-3"))}))
cache = Path(s.env["HOME"]) / ".cache/omarchy/icon-raster"
files = list(cache.glob("*.png"))
print("cached PNGs", len(files), "disk bytes", sum(f.stat().st_size for f in files))

def memory(label):
    print(label, *(l for l in read(proc / "smaps_rollup").splitlines()
                   if l.split(":")[0] in ("Rss", "Pss", "Pss_Anon", "Pss_File", "Private_Dirty", "Swap", "SwapPss")))

def pixels():
    ppm = sp.check_output(["grim", "-s", "0.125", "-t", "ppm", "-"], env=s.env, **s.creds, timeout=5)
    header = re.match(rb"P6\s+(\d+)\s+(\d+)\s+255\s", ppm)
    w, h = map(int, header.groups())
    data = ppm[header.end():]
    assert len(data) == 3*w*h
    return data[(h//10)*w*3:]  # exclude the clock and status bar

def open_panel(target, method):
    s.ipc(target, method)
    return time.monotonic()

def ticks():
    return sum(map(int, (proc / "stat").read_text().rsplit(")", 1)[1].split()[11:13]))

with stay_awake(s), ThreadPoolExecutor(max_workers=1) as pool:
    time.sleep(20)
    memory("settled KiB")
    for cycle in range(1, 4):
        for name, (target, show, hide) in PANELS.items():
            baseline = pixels()
            before = ticks()
            start = previous = time.monotonic()
            ack = pool.submit(open_panel, target, show)
            try:
                while time.monotonic() - start < 45:
                    capture_start = time.monotonic()
                    frame = pixels()
                    end = time.monotonic()
                    if sum(abs(a-b) > 12 for a,b in zip(frame, baseline)) > len(frame)*0.02:
                        break
                    previous = capture_start
                else:
                    raise RuntimeError(f"No visible change for {name}")
                first_ticks = ticks() - before
                print(cycle, name, "IPC ms", round(1000*(ack.result()-start)),
                      "visible change ms interval", round(1000*(previous-start)), round(1000*(end-start)),
                      "qs ticks through capture", first_ticks, "CLK_TCK", HZ)
                time.sleep(1.5)
            finally:
                try:
                    ack.result()
                finally:
                    s.ipc(target, hide)
            time.sleep(4)
        memory(f"closed cycle {cycle} KiB")
    time.sleep(20)
    memory("settled after 3 cycles KiB")
```

Compare first opens separately from cycles two and three. The interval brackets the first sampled visible change above a 2% channel threshold. The IPC time includes client startup. Both capture and CPU scheduling add uncertainty. A difference smaller than the capture interval is unresolved. Compare Pss_Anon together with SwapPss to distinguish reclaimed pages from pages moved to zram.

## Runtime options

Qt 6.12 enables the QML disk cache by default. Keep the N42 local-QML-cache Quickshell build for both measurements. The QV4 heap uses incremental collection by default. The observed 1.7 MB JIT code mapping bounds the direct code-page opportunity for a separate interpreter trial (`QV4_FORCE_INTERPRETER=1`). Aggressive GC would add work throughout allocation. The candidate keeps the existing environment. [Qt memory management](https://doc.qt.io/qt-6/qtqml-javascript-memory.html)

Qt's gtk3 platform-theme plugin links GTK3 and implements native dialogs as well as appearance settings. The map check above establishes whether this build loaded it. For a separate, shell-only comparison, stage a temporary copy with a Quickshell environment pragma before QApplication starts. Run the same measurement and inspect themed fallback icons, fonts, colors and Settings on the phone and tablet before choosing a system default. [Qt GTK3 plugin](https://github.com/qt/qtbase/tree/v6.12.1/src/plugins/platformthemes/gtk3) · [Qt generic Unix theme](https://github.com/qt/qtbase/blob/v6.12.1/src/gui/platform/unix/qgenericunixtheme.cpp)

```bash
stage=$(mktemp -d)
mkdir -p "$stage/desktop/shell"
cp -R build/omarchy-a-qsmem/desktop/shell/shell "$stage/desktop/shell/"
python3 -c 'from pathlib import Path; import sys; p = Path(sys.argv[1]); p.write_text("//@ pragma Env QT_QPA_PLATFORMTHEME = generic\n" + p.read_text())' "$stage/desktop/shell/shell/shell.qml"
scripts/a6/n42-shell-ab.sh qs-mem-generic "$stage"
```

Use `tag=qs-mem-generic` for the measurement and reinstall the candidate with the earlier command afterwards. Quickshell applies the pragma after process launch, so confirm the GTK comparison through the mappings. The process's initial environment in procfs can still show gtk3.
