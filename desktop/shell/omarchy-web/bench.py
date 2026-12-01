"""One cold-site load through omarchy-web, invoked by omarchy-web --bench."""
import argparse
import json
import os
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

from gi.repository import GLib, Gtk, WebKit2


def web_processes():
    """CPU ticks and resident pages of this browser's live web processes."""
    processes = {}
    for entry in Path("/proc").iterdir():
        if entry.name.isdecimal():
            try:
                # The comm field in parentheses may contain spaces or parentheses.
                fields = (entry / "stat").read_bytes().rsplit(b") ", 1)[1].split()
                processes[int(entry.name)] = fields
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                continue

    result = {}
    for pid, fields in processes.items():
        parent = int(fields[1])  # ppid is field 4; fields begins at 3.
        while parent in processes and parent != os.getpid():
            parent = int(processes[parent][1])
        if parent != os.getpid():
            continue
        try:
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0", 1)[0]
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
        if os.path.basename(cmd) == b"WebKitWebProcess":
            result[pid, fields[19]] = (int(fields[11]) + int(fields[12]), int(fields[21]))
    return result


def run(browser_class, argv):
    parser = argparse.ArgumentParser(prog="omarchy-web --bench")
    parser.add_argument("url")
    parser.add_argument("--no-filter", action="store_true")
    args = parser.parse_args(argv)
    if urlsplit(args.url).scheme not in {"https", "http"}:
        parser.error("expected an HTTP(S) URL")

    cache = Path(GLib.get_user_cache_dir())
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="web-bench-", dir=cache) as profile:
        window = browser_class(profile=Path(profile))
        view = window.view
        window.maximize()
        window.show_all()

        record = {"url": args.url, "filter": "off" if args.no_filter else "pending"}
        started = None
        before = {}
        complete = False

        def finish(status, detail=None):
            nonlocal complete
            if complete:
                return False
            complete = True
            record["status"] = status
            if detail:
                record["detail"] = detail
            if started is not None:
                record["elapsed_ms"] = round((time.monotonic() - started) * 1000)
                after = web_processes()
                ticks = sum(cpu - before.get(key, (0, 0))[0] for key, (cpu, _) in after.items())
                record["web_cpu_s"] = ticks / os.sysconf("SC_CLK_TCK") if after else None
                rss = sum(pages for _, pages in after.values())
                record["web_rss_kib"] = rss * os.sysconf("SC_PAGE_SIZE") // 1024 if after else None
                record["web_processes"] = len(after)
                record["final_uri"] = view.get_uri()
                record["filter_attached"] = window.content_filter.attached
                record["javascript"] = view.get_settings().get_enable_javascript()
            print(json.dumps(record), flush=True)
            Gtk.main_quit()
            return False

        def navigate():
            nonlocal before, started
            before = web_processes()
            started = time.monotonic()
            view.load_uri(args.url)
            return False

        def filter_ready(status, elapsed_ms):
            record.update(filter=status, filter_setup_ms=elapsed_ms)
            if status == "failed":
                finish("filter-failed")
            else:
                navigate()

        def load_changed(_view, event):
            if event != WebKit2.LoadEvent.FINISHED or complete:
                return
            if started is None:
                # Prime the process with the same blank document in both runs.
                if args.no_filter:
                    navigate()
                else:
                    window.content_filter.start(filter_ready)
                return
            resource = view.get_main_resource()
            response = resource.get_response() if resource else None
            record["http_status"] = response.get_status_code() if response else None
            finish("finished")

        def failed(_view, _event, _uri, error):
            finish("load-failed", error.message)
            return True

        view.connect("load-changed", load_changed)
        view.connect("load-failed", failed)
        view.connect("web-process-terminated", lambda _, reason: finish("terminated", reason.value_nick))
        window.connect("destroy", lambda *_: finish("closed"))
        GLib.timeout_add_seconds(180, finish, "timeout")
        view.load_uri("about:blank")
        Gtk.main()
        return 0 if (record.get("status") == "finished" and record.get("web_processes")
                     and 200 <= (record.get("http_status") or 0) < 400) else 1
