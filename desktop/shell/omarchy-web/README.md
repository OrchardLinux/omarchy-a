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
