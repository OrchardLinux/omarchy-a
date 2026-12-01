# Omarchy Web content blocking

WebKit blocks third-party HTTP(S) requests to 6,540 exact hosts from the AdAway default blocklist (mobile ads, trackers and analytics). Eight additional rules cover embedded social widgets and SDKs. First-party visits to those hosts still work. Add the exact **page hostname** to `~/.config/omarchy-web/filter-allowlist`, one per line, then restart Web. The browser creates the file on first use. Both configuration and cache respect XDG paths.

The first launch starts navigation immediately and compiles the JSON in the background. Requests issued before the filter arrives can pass. Reload to apply it to the whole page. Subsequent launches load the compiled WebKit filter from `$XDG_CACHE_HOME/omarchy-web/filters` (normally under `~/.cache`), keyed by the SHA-256 of the shipped JSON. Editing the allowlist takes effect without recompiling. A missing or unreadable ruleset is reported to stderr and browsing continues.

## Source and redistribution

The hosts come from Kicelo, Dominik Schuermann and the AdAway contributors, under Creative Commons Attribution 3.0 Unported. Omarchy converted hosts entries to third-party WebKit blocking rules, omitted the loopback alias and added the eight widget rules. The generated list is distributed under the same license. [Pinned upstream source and credits](https://github.com/AdAway/adaway.github.io/blob/f39ba0a523564447dfa94e40327c1a14c02304dc/hosts.txt) · [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)

To reproduce the list, run the following in the repository root. For an update, choose the new upstream commit, check its license and changes, then update the pin and counts here. Deploy `rules.json` and `rules.version` together.

```sh
rev=f39ba0a523564447dfa94e40327c1a14c02304dc
curl -fLsS "https://raw.githubusercontent.com/AdAway/adaway.github.io/$rev/hosts.txt" -o /tmp/adaway-hosts.txt
python3 tools/update-web-filter.py /tmp/adaway-hosts.txt
```

As a size check, macOS 27 WebKit on an M4 Pro compiled the 1,044,566-byte JSON in 53 ms in a fresh rule store and produced 1,183,970 bytes. A lookup took under 1 ms. The phone uses a different CPU and WebKit build. Measure its first compile separately from page loads.

Tap **JS** in the toolbar to turn off JavaScript on the current hostname and reload. **JS ×** turns it back on. JavaScript starts enabled everywhere else. Preferences live in `~/.config/omarchy-web/javascript-off`. WebKit applies the destination's setting to the whole page, including its frames, before parsing the main response.
