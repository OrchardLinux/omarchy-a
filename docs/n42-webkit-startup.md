# What the iPhone 5 pays to open WebKit

The first optimization to measure is reusing the UI, WebProcess and NetworkProcess. A cold Wikipedia navigation took 7.5–8.2 s, with about 6 s of WebProcess CPU on the N42. The original `--bench` started that timer **after** loading a blank document. The system-wide perf recording covered process startup as well. Deducting the loader percentage from 8.2 s would mix timing windows. The new benchmark reports both clocks and the identities of the surviving helpers. [Install, four-site measurements and probes](../desktop/shell/omarchy-web/README.md#compare-cold-warm-and-resident-opens)

## The shipped armv7h ELF files

Inspected `webkit2gtk-4.1-2.54.3-1-armv7h.pkg.tar.xz` with LLVM 19 `llvm-readelf -W --dyn-syms`, `-Wr` and `-Wd`. Archive SHA-256 is `18b71286184e189cc890024b44815241d176654389abf63fa1953776e54bfb9e`. Counts exclude local symbols and the null entry. The four named relocation columns count records, including repeated uses of a symbol. [Exact Arch Linux ARM archive](https://de3.mirror.archlinuxarm.org/armv7h/extra/webkit2gtk-4.1-2.54.3-1-armv7h.pkg.tar.xz)

| Library | Defined dynsyms | Undefined dynsyms | GLOB_DAT | JUMP_SLOT | ABS32 | RELATIVE | Other relocs | Direct NEEDED |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| libwebkit2gtk-4.1.so.0.24.6 | 2,266 | 4,935 | 339 | 5,888 | 55,511 | 260,943 | 13 TLS | 59 |
| libjavascriptcoregtk-4.1.so.0.11.10 | 5,336 | 689 | 898 | 2,979 | 7,184 | 19,746 | 9 TLS | 11 |

Both have `DT_GNU_HASH`, `DT_FLAGS = BIND_NOW | STATIC_TLS` and `DT_FLAGS_1 = NOW`. Each of the Web, Network and GPU helper executables has 45 undefined dynsyms, flags `NOW PIE`, and the same four direct dependencies (WebKit, libgcc_s, libc and the ARM loader). Each helper therefore brings in the WebKit stack when its executable starts. The Python UI imports the stack through GI later in its startup.

The recursive WebProcess dependency graph contained **140 distinct dependency SONAMEs**, including the interpreter, plus the helper itself. The walk used the downloaded package, the earlier armv7h sysroot and 11 GStreamer/ORC DSOs from the local N42 r5 release image. Every edge resolved. This is the base ELF graph. A running UI also has Python and GI, and the processes can load TLS, graphics and other plugins later. Their lookup scopes and order can differ. The runbook gives the native loader's exact listing and runtime scope probes.

Across that graph and the helper there are **113,578 symbol-bearing relocations**, including 68,000 ABS32, 37,636 JUMP_SLOT and 7,919 GLOB_DAT. The other 23 are TLS. The two large libraries alone contain **280,689 RELATIVE** relocations. Those need base-address fixups and memory traffic but no symbol-name search.

Walking symbol-bearing relocations in file order with glibc's per-object last-symbol/type-class cache gives **48,296 modeled misses and 65,282 modeled hits** under eager resolution. WebKit contributes 6,489 misses and 55,253 hits, JSC 4,441 and 6,624. This accounts closely for the reported roughly 48,000 lookups plus 65,000 cached relocations per helper. One reason is repeated vtable entries. WebKit alone has 4,086 ABS32 references to `__cxa_pure_virtual` and 2,462 each to two individual JSC methods. A cache hit still patches a slot. The later increase in the device statistics can include newly loaded modules, symbol queries and lazy binding in other DSOs. The Python process's initial statistics cover its initial ELF closure, while imports can contribute significantly to its final counts. Use the per-PID log and timeline to attribute each line. [glibc relocation cache](https://github.com/bminor/glibc/blob/master/elf/dl-reloc.c) · [glibc lookup counter](https://github.com/bminor/glibc/blob/master/elf/dl-lookup.c) · [ARM relocation classes](https://github.com/bminor/glibc/blob/master/sysdeps/arm/dl-machine.h)

<details><summary>Direct DT_NEEDED entries in linker order</summary>

WebKit:

```text
libgio-2.0.so.0 libgmodule-2.0.so.0 libepoxy.so.0 libgtk-3.so.0 libgdk-3.so.0
libpango-1.0.so.0 libharfbuzz.so.0 libatk-1.0.so.0 libcairo.so.2 libz.so.1
libfreetype.so.6 libfontconfig.so.1 libwebpmux.so.3 libexpat.so.1 libgobject-2.0.so.0
libjavascriptcoregtk-4.1.so.0 libicui18n.so.78 libsystemd.so.0 libjpeg.so.8 libpng16.so.16
libglib-2.0.so.0 libicuuc.so.78 libxml2.so.16 libsqlite3.so.0 libxslt.so.1 liblcms2.so.2
libgcrypt.so.20 libgstallocators-1.0.so.0 libgstapp-1.0.so.0 libgstbase-1.0.so.0
libgstreamer-1.0.so.0 libgstpbutils-1.0.so.0 libgstaudio-1.0.so.0 libgsttag-1.0.so.0
libgstvideo-1.0.so.0 libgstgl-1.0.so.0 libgstfft-1.0.so.0 libwebpdemux.so.2 libwebp.so.7
libjxl.so.0.13 libavif.so.16 libharfbuzz-icu.so.0 libsoup-3.0.so.0 libX11.so.6
libwayland-server.so.0 libwayland-client.so.0 libmanette-0.2.so.0 libseccomp.so.2
libenchant-2.so.2 libgbm.so.1 libdrm.so.2 libtasn1.so.6 libhyphen.so.0 libsecret-1.so.0
libstdc++.so.6 libm.so.6 libgcc_s.so.1 libc.so.6 ld-linux-armhf.so.3
```

JSC:

```text
libicui18n.so.78 libicuuc.so.78 libgio-2.0.so.0 libgobject-2.0.so.0 libglib-2.0.so.0
libsystemd.so.0 libstdc++.so.6 libm.so.6 libgcc_s.so.1 libc.so.6 ld-linux-armhf.so.3
```

</details>

## Ranked savings estimates

These are hypotheses in **milliseconds of wall time to open a page**, assuming about 1.1 GHz, two cores, a warm filesystem page cache and similar page contents. They overlap. As a sensitivity calculation, if the system-wide trace spanned 8 seconds with equal sampling on both cores, the reported ld.so shares sum to about 3,440 CPU-ms (8.8% UI + 5.9% Web + 6.8% Network). The equivalent budgets for fontconfig and the trust libraries are 384 and 240 CPU-ms. Use the actual recording duration to rescale them. A CPU-ms removed matters to wall time only when it lies on the critical path. Nothing here predicts a corresponding percentage improvement in warm page rendering.

| Priority | Candidate | Estimated saving per open | Change and rationale |
|---|---|---:|---|
| 1 | Reuse the primary and helpers | 400–1,600 ms on a subsequent command; near zero for fresh-process reuse after trim if helpers respawn | Implemented, no rebuild. Range assumes 40–80% of the loader budget is avoidable initialization and 30–60% of that lies on the critical path. Blank prewarm pays work earlier. Record forwarding cost, PID changes and resident RSS. |
| 2 | Native GTK/WebKit UI in C | 50–300 ms on cold launch; native forwarding alone 0 up to the measured client-dispatch time | UI rewrite only. Both native and Python UIs still load WebKit and the helper closure. This range assumes 5–20% of the nominal 1,408 UI loader CPU-ms belongs to Python/GI or avoidable module discovery. Use cold `import_ms` and resident `ipc_ms` as inclusive bounds. A C wrapper which just execs Python retains its startup cost. |
| 3 | Bind internal functions locally or improve visibility | 30–180 ms cold across processes, roughly zero when already resident | Requires relinking/rebuilding WebKit and JSC. 1,496 WebKit and 9,176 JSC relocation records name functions defined in the same DSO, spanning 4,536 distinct functions total. At most roughly a tenth of full lookups per helper is a plausible first-order target. `-Bsymbolic-functions` preserves exports while changing interposition. Hidden visibility can also trim dynsym and hash entries. Audit the shared ABI first. 1,782 WebKit import names match JSC definitions. All 55,511 WebKit ABS32 records reference externally defined symbols. |
| 4 | Font configuration and cache reuse | 0–100 ms on a first open with valid caches; a stale-cache rescan could cost more | No rebuild. Range allows up to a quarter of the nominal fontconfig CPU budget to be avoidable critical-path work. Check inventory, cache validity and cold/repeat file activity first. |
| 5 | Lazy PLT binding | 0–150 ms on first open, potentially a regression during navigation | Requires relinking both shipped DSOs to remove NOW. Their 8,867 combined JUMP_SLOT records give a ceiling on deferred slots. ABS32, GLOB_DAT and RELATIVE remain eager. Used calls repay the lookup cost, and a caller requesting RTLD_NOW can force immediate resolution. The distro also loses full eager PLT protection on a lazy build. Setting LD_BIND_NOW only makes eligible lazy objects eager. |
| 6 | Reuse the TLS trust database | 0–80 ms on a later HTTPS open if the same NetworkProcess survives | No rebuild. Estimate assumes up to one third of the 240 CPU-ms nominal budget is one-time, critical-path parsing. Chain verification and fresh connections can still cost time. |
| 7 | Broad `-Bsymbolic` beyond functions | 0–30 ms incremental over function binding | Rebuild required. JSC has only 885 additional self-references to data, WebKit zero. Check object identity, RTTI, exceptions and interposition before considering this option. |
| 8 | `--as-needed`, static libstdc++, glibc tunables | Around 0–10 ms each; static linkage can cost time and RAM | The first two need a relink. Every direct NEEDED DSO exports at least one name imported by its consumer. Transitive consumers can still retain a dependency. WebKit and JSC import only 109 and 78 names respectively matching libstdc++ definitions, and ICU and other DSOs can still require the shared runtime. Static copies increase ABI and footprint risk. No identified ARM glibc tunable removes these symbol lookups. The modern DSO ordering algorithm is the default. |

With the stock package, measure residence first, then compare the forwarding interval, font activity and NetworkProcess reuse. Reserve linker experiments for cases where fresh starts remain important and the measured split supports them. [GNU ld binding and dependency flags](https://sourceware.org/binutils/docs/ld/Options.html) · [glibc dynamic linker tunables](https://sourceware.org/glibc/manual/latest/html_node/Dynamic-Linking-Tunables.html)

## Fonts and TLS on this installation

The N42 package inventory includes Adwaita, DejaVu, GNU FreeFont, JetBrains Mono Nerd and Nerd Font Symbols. Package counts cannot give the number of faces visible to `tablet`. Fontconfig reads per-directory caches and matches against the configured patterns in each process that uses it. Page-cache hits can share file data across processes, while match state and language comparisons can recur. `FcLangSetCompare` and `FcStrSetDestroy` samples alone cannot show whether a large font set, broken caches or frequent fallback requests dominate. Compare `fc-list`, unique files, the fallback chain and cache diagnostics from the runbook. [Fontconfig configuration and matching](https://fontconfig.pages.freedesktop.org/fontconfig/fontconfig-user.html)

If the inventory is large, try a private `FONTCONFIG_FILE` for one **fresh** cold/warm pair using a small font directory with sans, serif and monospace faces. Confirm the effective list with `FONTCONFIG_FILE="$file" fc-list` and verify the WebProcess can read that config and cache in its sandbox. Check non-Latin text, emoji, symbols and the GTK toolbar. Reusing the standard caches and repairing stale directories preserves the device's fallback coverage. No font subset ships with this change.

p11-kit supplies anchors, blocklists and site policy to the TLS stack. Limiting the CA set can break valid sites or lose local trust policy. Keep the system policy and compare the first and second HTTPS requests in one NetworkProcess. The runbook shows anchor counts, configured input paths and per-PID file activity. Repeated reads in new NetworkProcesses support reuse. libtasn1 CPU during later handshakes can also be certificate-chain parsing. [p11-kit trust policy and input paths](https://p11-glue.github.io/p11-glue/p11-kit/manual/trust-module.html)
