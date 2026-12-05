# Omarchy Web content blocking

WebKit blocks third-party HTTP(S) requests to 6,540 exact hosts from the AdAway default blocklist (mobile ads, trackers and analytics). Eight additional rules cover embedded social widgets and SDKs. First-party visits to those hosts still work. Add the exact **page hostname** to `~/.config/omarchy-web/filter-allowlist`, one per line, then restart Web. The browser creates the file on first use. Both configuration and cache respect XDG paths.

The first launch starts navigation immediately and compiles the JSON in the background. Requests issued before the filter arrives can pass. Reload to apply it to the whole page. Subsequent launches load the compiled WebKit filter from `$XDG_CACHE_HOME/omarchy-web/filters` (normally under `~/.cache`), keyed by the SHA-256 of the shipped JSON. Editing the allowlist takes effect without recompiling. A missing or unreadable ruleset is reported to stderr and browsing continues.

Tap **JS** in the toolbar to turn off JavaScript on the current hostname and reload. **JS ×** turns it back on. JavaScript starts enabled everywhere else. Preferences live in `~/.config/omarchy-web/javascript-off`. WebKit applies the destination's setting to the whole page, including its frames, before parsing the main response.

## Source and redistribution

The hosts come from Kicelo, Dominik Schuermann and the AdAway contributors, under Creative Commons Attribution 3.0 Unported. Omarchy converted hosts entries to third-party WebKit blocking rules, omitted the loopback alias and added the eight widget rules. The generated list is distributed under the same license. [Pinned upstream source and credits](https://github.com/AdAway/adaway.github.io/blob/f39ba0a523564447dfa94e40327c1a14c02304dc/hosts.txt) · [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)

To reproduce the list, run the following in the repository root. For an update, choose the new upstream commit, check its license and changes, then update the pin and counts here. Deploy `rules.json` and `rules.version` together.

```sh
rev=f39ba0a523564447dfa94e40327c1a14c02304dc
curl -fLsS "https://raw.githubusercontent.com/AdAway/adaway.github.io/$rev/hosts.txt" -o /tmp/adaway-hosts.txt
python3 tools/update-web-filter.py /tmp/adaway-hosts.txt
```

As a size check, macOS 27 WebKit on an M4 Pro compiled the 1,044,566-byte JSON in 53 ms in a fresh rule store and produced 1,183,970 bytes. A lookup took under 1 ms. The phone uses a different CPU and WebKit build. Measure its first compile separately from page loads.

## Measure on the iPhone 5

Install from the checkout as root using Bash. The package's normal install already includes the data directory.

```sh
install -Dm755 desktop/shell/bin/omarchy-web /usr/local/bin/omarchy-web
install -Dm644 -t /usr/share/omarchy/omarchy-web desktop/shell/omarchy-web/{rules.json,rules.version,bench.py,README.md}
```

As `tablet`, run the following in Bash with other browser windows closed. It uses a fresh configuration and filter cache for this session and a cold site-data directory per navigation. Each pair uses the same mobile UA with JavaScript enabled. The first filtered row includes cold compilation in `filter_setup_ms`. Later filtered rows report cache lookup. Both variants load a blank page before timing.

```bash
export XDG_RUNTIME_DIR=/run/user/1000 WAYLAND_DISPLAY=wayland-0
mkdir -p "${XDG_CACHE_HOME:-$HOME/.cache}"
session=$(mktemp -d "${XDG_CACHE_HOME:-$HOME/.cache}/omarchy-bench.XXXXXX")
export XDG_CONFIG_HOME="$session/config" XDG_CACHE_HOME="$session/cache"
for order in 'on off' 'off on' 'on off'; do
  for url in 'https://www.theguardian.com/international' \
             'https://en.wikipedia.org/wiki/IPhone_5' \
             'https://duckduckgo.com/?q=linux' \
             'https://github.com/torvalds/linux'; do
    for mode in $order; do
      flags=()
      if [[ $mode == off ]]; then flags+=(--no-filter); fi
      timeout -k 5 200 /usr/local/bin/omarchy-web --bench "$url" "${flags[@]}" >> "$session/results.jsonl"
    done
  done
done
cat "$session/results.jsonl"
```

For each URL compare median `elapsed_ms`, `web_cpu_s` and `web_rss_kib` by mode. Use successful HTTP responses with matching final URLs, `status=finished`, JavaScript enabled and the expected attachment state. Check for consent or challenge pages when the results differ substantially. Time spans `load_uri` through the main-frame `FINISHED` callback. CPU is the user + system time accrued by this browser's WebKitWebProcess children still alive at FINISHED. RSS sums those children's resident sizes at that instant. Short-lived processes that exited during navigation are excluded. An empty process sample produces null metrics and a failing exit status. For hangs, record the timeout separately. Results and the isolated profile cache live under `$session`.

## Opening a URL in the running browser

`omarchy-web URL` presents the main window on the current session bus. Subsequent invocations forward the URL before importing GTK or WebKit. `--new-window URL` opens a separate window. The existing `omarchy-launch-webapp` continues to use the configured launcher in this checkout, which runs Firefox with `--new-window`.

Use `omarchy-web --resident URL` to make closing the main window hide it. This is opt-in because a hidden WebKit process still occupies RAM. For subsequent sessions, set `OMARCHY_WEB_RESIDENT=1` or create `~/.config/omarchy-web/resident`. To start hidden, use `omarchy-web --daemon`. It loads `about:blank` in the view that will open the URL. The 2.54.3 GTK3 GIR has no explicit process-prewarm call.

When every window is hidden, the browser terminates the hidden WebProcess after five minutes, or on a low-memory warning from the session's GIO memory monitor. `--idle-trim-minutes N` changes the timeout. Memory-pressure notification availability depends on the session's monitor backend. The UI and persistent website data survive trimming. Opening a URL after trim starts a WebProcess. Opening without a URL reloads the previous URI and can lose unsaved page state. Use `omarchy-web --quit` to exit the instance.

## Compare cold, warm and resident opens

Install the two Python files and matching filter data with the two `install` commands above, from the root of the `n42-web` checkout. Run the following in Bash as `tablet`, screen on and unlocked. An isolated session bus keeps these commands from forwarding to a desktop browser with personal tabs. Keep this shell open for the probes below.

```bash
export XDG_RUNTIME_DIR=/run/user/1000 WAYLAND_DISPLAY=wayland-0
dbus-run-session -- bash
```

In that shell, run the following. Each site and round gets a fresh browser profile. The resident rows distinguish a prewarmed process opening a new site from the same resident opening it again. The cold and warm commands each create their own fresh site profile. The modes share only session settings and the compiled filter within each site/round. Three rounds rotate the mode order.

```bash
web=/usr/local/bin/omarchy-web
mkdir -p "$HOME/.cache"
session=$(mktemp -d "$HOME/.cache/web-open.XXXXXX")
urls=('https://www.theguardian.com/international'
      'https://en.wikipedia.org/wiki/IPhone_5'
      'https://duckduckgo.com/?q=linux'
      'https://github.com/torvalds/linux')

resident_pair() (
  "$web" --daemon >"$run/daemon.log" 2>&1 &
  primary=$!
  trap '"$web" --quit >/dev/null; wait "$primary"' EXIT
  for ((i=0; i<60; i++)); do
    kill -0 "$primary" 2>/dev/null || return 1
    timeout 3 "$web" --ping && break
    sleep 0.5
  done
  (( i < 60 )) || return 1
  timeout -k 5 200 "$web" --bench-open "$1" --hide-after >"$run/resident-first.jsonl" || return 1
  timeout -k 5 200 "$web" --bench-open "$1" --hide-after >"$run/resident-repeat.jsonl"
)

for round in 1 2 3; do
  case $round in
    1) modes=(cold warm resident) ;;
    2) modes=(warm resident cold) ;;
    3) modes=(resident cold warm) ;;
  esac
  for index in "${!urls[@]}"; do
    url=${urls[index]}
    run=$session/$round-$index
    mkdir -p "$run"
    export XDG_CONFIG_HOME="$run/config" XDG_CACHE_HOME="$run/cache" XDG_DATA_HOME="$run/data"
    for mode in "${modes[@]}"; do
      case $mode in
        cold) timeout -k 5 200 "$web" --bench "$url" >"$run/cold.jsonl" ;;
        warm) timeout -k 5 570 "$web" --bench-warm "$url" >"$run/warm.jsonl" ;;
        resident) resident_pair "$url" ;;
      esac || echo "failed: round=$round mode=$mode $url" >&2
    done
  done
done
cat "$session"/*/*.jsonl
```

For a cross-site comparison within one process, run `"$web" --bench-warm "${urls[1]}" "${urls[3]}"`. This emits one startup row and three navigation rows (Wikipedia, Wikipedia again, GitHub). The optional `--no-filter` flag works in all three modes.

| Question | Read from the JSON |
|---|---|
| How long before a fresh UI paints blank? | Warm startup row, `spawn_to_first_paint_ms`. Starts at Linux process creation (one scheduler tick of precision). Ends at the first GTK frame-clock after-paint following blank FINISHED and a queued redraw. This is a GTK paint proxy. A missing frame within one second produces null. `spawn_to_blank_ms` ends at blank FINISHED. |
| How long from invoking the command until the site finishes? | Cold `spawn_to_finished_ms` versus resident `total_ms`. Cold includes blank priming and any filter setup. Resident includes the forwarding client, dispatch and navigation. `ipc_ms` includes client startup and primary preparation before the navigation sampler. |
| How much work does the page itself need? | Compare `elapsed_ms`, `web_cpu_s`, `net_cpu_s` and `ui_cpu_s` for like final URIs and filter states. CPU deltas are for live processes, keyed by PID and process start time. A new helper contributes its lifetime CPU to the navigation. One which exits before FINISHED drops out. Check `web_pids`, `web_pid_changed`, `net_pids` and `net_spawned`. |
| Did the cache or the process help? | Compare the cold-site first opens before using repeat rows. Repeats can also reuse HTTP cache entries, TLS connections and parsed resources. Warm-session `spawn_to_finished_ms` is cumulative. Record failed loads, different final pages and filter compilations separately. |

To exercise the trim path in the same shell, run the following. A new WebProcess PID on the second open shows the cost of waking a trimmed resident.

```bash
"$web" --daemon --idle-trim-minutes 0.1 &
primary=$!
for ((i=0; i<60; i++)); do timeout 3 "$web" --ping && break; sleep 0.5; done
"$web" --bench-open "${urls[1]}" --hide-after
sleep 9
"$web" --bench-open "${urls[1]}" --hide-after
"$web" --quit
wait "$primary"
```

## Linker, fonts and trust-store probes

Run these separately from timing comparisons. `/proc/PID/stat` measures CPU per process. Instruction-pointer sampling is required to attribute time to ld.so.

```bash
url=${urls[1]}
LD_DEBUG=statistics LD_DEBUG_OUTPUT="$session/ld" "$web" --bench "$url" >"$session/ld-run.jsonl"
grep -EH 'runtime linker statistics|time needed|number of relocations' "$session"/ld.*
# The loader appends .PID; match the Web/Network PID arrays from the JSON.
# If sandboxed helpers cannot write the output path, collect inherited stderr instead.
LD_DEBUG=statistics "$web" --bench "$url" >"$session/ld-stderr-run.jsonl" 2>"$session/ld-stderr.log"

helper=/usr/lib/webkit2gtk-4.1/WebKitWebProcess
/lib/ld-linux-armhf.so.3 --list "$helper" | tee "$session/web-dsos"
awk '/=> \/|^[[:space:]]*\// {n++} END {print n, "dependency paths"}' "$session/web-dsos"
LD_DEBUG=scopes /lib/ld-linux-armhf.so.3 --list "$helper" 2>"$session/scopes.log"
# For runtime scope/order including dlopen, run the actual load with LD_DEBUG=scopes.
LD_DEBUG=scopes "$web" --bench "$url" >"$session/scope-run.jsonl" 2>"$session/runtime-scopes.log"

perf record -o "$session/tree.perf" -e cpu-clock:u -F 99 -- "$web" --bench "$url"
perf report -i "$session/tree.perf" --stdio --no-children --sort comm,dso --percent-limit 0.1
# System-wide denominator, including idle, for comparison with the original profile.
# perf needs privilege here. The browser continues to run as tablet.
sudo perf record -a -o "$session/all.perf" -e cpu-clock -F 99 -- \
  sudo -u tablet env HOME="$HOME" XDG_RUNTIME_DIR="$XDG_RUNTIME_DIR" WAYLAND_DISPLAY="$WAYLAND_DISPLAY" \
    DBUS_SESSION_BUS_ADDRESS="$DBUS_SESSION_BUS_ADDRESS" XDG_CACHE_HOME="$XDG_CACHE_HOME" \
    XDG_CONFIG_HOME="$XDG_CONFIG_HOME" XDG_DATA_HOME="$XDG_DATA_HOME" "$web" --bench "$url"
sudo perf report -i "$session/all.perf" --stdio --no-children --sort comm,dso --percent-limit 0.1

fc-list | wc -l
fc-list -f '%{file}\n' | sort -u | wc -l
fc-match -s sans-serif -f '%{family} %{file}\n' | head -20
fc-conflist
ls -ld /var/cache/fontconfig "$XDG_CACHE_HOME/fontconfig" "$HOME/.cache/fontconfig" 2>/dev/null
fc-cache -v                         # reports validity; can fill missing caches
trust list --filter=ca-anchors | grep -c '^pkcs11:'
pkg-config --variable=p11_trust_paths p11-kit-1
readlink -f /etc/ssl/certs/ca-certificates.crt
# If strace is installed and permitted, separate per-PID file activity for two navigations.
strace -f -qq -e trace=%file -o "$session/files.trace" "$web" --bench-warm "$url" >"$session/file-run.jsonl"
grep -Ei 'fonts\.conf|conf\.d/.*conf|fontconfig|p11-kit|ca-certificates|cert\.pem' "$session/files.trace" | head -120
```

Read the matching package audit and savings estimates in [N42 WebKit startup](../../../docs/n42-webkit-startup.md).
