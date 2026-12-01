#!/usr/bin/env python3
"""Regenerate the WebKit filter from a pinned AdAway hosts.txt download."""
import argparse
import hashlib
import json
import re
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("hosts", type=Path)
args = parser.parse_args()
hosts = set()
for line in args.hosts.read_text().splitlines():
    fields = line.partition("#")[0].split()
    if fields and fields[0] in {"127.0.0.1", "0.0.0.0"}:
        for host in fields[1:]:
            if host == "localhost":
                continue
            if not re.fullmatch(r"[a-z0-9_-]+(?:\.[a-z0-9_-]+)+", host):
                raise ValueError(f"Unexpected hosts entry: {host}")
            hosts.add(host)
if not hosts:
    raise ValueError("No hosts entries found")


def rule(pattern):
    return {"trigger": {"url-filter": "^https?://" + pattern,
                        "url-filter-is-case-sensitive": True,
                        "load-type": ["third-party"]},
            "action": {"type": "block"}}


# Hosts entries identify exact DNS names. WebKit canonicalizes scheme and host.
rules = [rule(host.replace(".", r"\.") + "[:/]") for host in sorted(hosts)]
# Social SDKs and embeddable widgets. Keep ordinary links and first-party use.
widgets = [
    r"connect\.facebook\.net/[^/]+/sdk\.js",
    r"connect\.facebook\.net/[^/]+/fbevents\.js",
    r"www\.facebook\.com/plugins/",
    r"platform\.twitter\.com/",
    r"platform\.x\.com/",
    r"platform\.linkedin\.com/in\.js",
    r"assets\.pinterest\.com/js/pinit",
    r"www\.instagram\.com/embed\.js",
]
rules.extend(rule(widget) for widget in widgets)
payload = ("[\n" + ",\n".join(json.dumps(r, separators=(",", ":")) for r in rules) + "\n]\n").encode()
output = Path(__file__).resolve().parents[1] / "desktop/shell/omarchy-web/rules.json"
output.write_bytes(payload)
output.with_suffix(".version").write_text(hashlib.sha256(payload).hexdigest() + "\n")
print(f"{len(hosts)} AdAway hosts + {len(widgets)} widget rules, {len(payload)} bytes")
print(f"sha256 {hashlib.sha256(payload).hexdigest()}")
