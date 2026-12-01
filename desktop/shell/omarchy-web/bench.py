"""Cold, warm, and resident-instance page load benchmarks for omarchy-web."""
import argparse
import json
import os
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

from gi.repository import GLib, Gtk, WebKit2


PROCESS_NAMES = (b"WebKitWebProcess", b"WebKitNetworkProcess")


def child_processes(names=PROCESS_NAMES):
    """CPU ticks and resident pages of this browser's live helper processes."""
    want = set(names)
    processes = {}
    for entry in Path("/proc").iterdir():
        if entry.name.isdecimal():
            try:
                # The comm field in parentheses may contain spaces or parentheses.
                fields = (entry / "stat").read_bytes().rsplit(b") ", 1)[1].split()
                processes[int(entry.name)] = fields
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                continue

    result = {name: {} for name in names}
    me = os.getpid()
    for pid, fields in processes.items():
        parent = int(fields[1])  # ppid is field 4; fields begins at 3.
        while parent in processes and parent != me:
            parent = int(processes[parent][1])
        if parent != me:
            continue
        try:
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0", 1)[0]
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
        base = os.path.basename(cmd)
        if base in want:
            result[base][pid, fields[19]] = (int(fields[11]) + int(fields[12]), int(fields[21]))
    return result


def _ui_cpu():
    times = os.times()
    return times.user + times.system


def _delta_metrics(before, after):
    ticks = sum(cpu - before.get(key, (0, 0))[0] for key, (cpu, _) in after.items())
    cpu_s = ticks / os.sysconf("SC_CLK_TCK") if after else None
    rss_kib = sum(pages for _, pages in after.values()) * os.sysconf("SC_PAGE_SIZE") // 1024 if after else None
    pids = sorted(pid for pid, _ in after)
    return cpu_s, rss_kib, pids


def _load_url(view, url):
    if "#" in url and view.get_uri() == url:
        view.reload()
    else:
        view.load_uri(url)


def _nav_ok(record):
    return bool(
        record.get("status") == "finished"
        and record.get("web_processes")
        and 200 <= (record.get("http_status") or 0) < 400
    )


def _run_session(browser_class, nav_plan, *, no_filter, warm_mode, timing):
    process_start = timing["process_start"]
    cache = Path(GLib.get_user_cache_dir())
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="web-bench-", dir=cache) as profile:
        window = browser_class(profile=Path(profile))
        view = window.view
        window.maximize()
        window.show_all()

        startup = {"url": "about:blank", "phase": "startup", "spawn_to_first_paint_ms": None,
                   "import_ms": round((timing["gui_import_done"] - process_start) * 1000)}
        pending = iter(enumerate(nav_plan, 1))
        success = False
        startup_handlers = []
        timers = {}
        clock = view.get_frame_clock()
        starting = True

        def disconnect_startup():
            nonlocal starting
            starting = False
            for obj, handler in startup_handlers:
                obj.disconnect(handler)
            startup_handlers.clear()
            for source in timers.values():
                GLib.source_remove(source)
            timers.clear()

        def startup_failed(status, detail=None):
            if not starting:
                return False
            disconnect_startup()
            row = startup.copy() if warm_mode else {"url": nav_plan[0][1]}
            row.update(status=status, detail=detail)
            print(json.dumps(row), flush=True)
            Gtk.main_quit()
            return False

        def next_nav():
            nonlocal success
            item = next(pending, None)
            if item is None:
                success = True
                Gtk.main_quit()
                return False
            index, (kind, url) = item

            def report(row, rc):
                if warm_mode:
                    row.update(phase="nav", step=index, kind=kind)
                else:
                    row.pop("phase")
                    row.update({k: v for k, v in startup.items() if k.endswith("_ms")})
                print(json.dumps(row), flush=True)
                if rc:
                    Gtk.main_quit()
                else:
                    GLib.idle_add(next_nav)

            measure_navigation(window, url, no_filter=no_filter, on_done=report, spawn=process_start)
            return False

        def ready(status, setup_ms):
            if not starting:
                return
            startup.update(filter=status, filter_setup_ms=setup_ms)
            if status == "failed":
                startup_failed("filter-failed")
                return
            disconnect_startup()
            if warm_mode:
                for name, state in child_processes().items():
                    prefix = "web" if name == b"WebKitWebProcess" else "net"
                    cpu, rss, pids = _delta_metrics({}, state)
                    startup.update({f"{prefix}_cpu_s": cpu, f"{prefix}_rss_kib": rss,
                                    f"{prefix}_pids": pids})
                startup.update(status="finished", ui_cpu_s=round(_ui_cpu(), 4))
                print(json.dumps(startup), flush=True)
            GLib.idle_add(next_nav)

        def after_blank(painted_clock=None):
            timer = timers.pop("paint", None)
            if timer:
                GLib.source_remove(timer)
            if painted_clock is not None:
                startup["spawn_to_first_paint_ms"] = round((time.monotonic() - process_start) * 1000)
            if paint_handler is not None:
                clock.disconnect(paint_handler)
                startup_handlers.remove((clock, paint_handler))
            if no_filter:
                ready("off", 0)
            else:
                window.content_filter.start(ready)
            return False

        def blank_loaded(_view, event):
            nonlocal paint_handler
            if event == WebKit2.LoadEvent.FINISHED and "spawn_to_blank_ms" not in startup:
                startup["spawn_to_blank_ms"] = round((time.monotonic() - process_start) * 1000)
                if warm_mode and clock:
                    paint_handler = clock.connect("after-paint", after_blank)
                    startup_handlers.append((clock, paint_handler))
                    view.queue_draw()
                    timers["paint"] = GLib.timeout_add(1000, after_blank)
                else:
                    after_blank()

        paint_handler = None
        startup_handlers.extend([
            (view, view.connect("load-changed", blank_loaded)),
            (view, view.connect("load-failed", lambda _v, _e, _u, err:
                                startup_failed("load-failed", err.message) or True)),
            (view, view.connect("web-process-terminated", lambda _v, reason:
                                startup_failed("terminated", reason.value_nick))),
            (window, window.connect("destroy", lambda *_: startup_failed("closed"))),
        ])
        timers["startup"] = GLib.timeout_add_seconds(180, startup_failed, "timeout")
        view.load_uri("about:blank")
        Gtk.main()
        window.destroy()
        return 0 if success else 1


def run(browser_class, argv, *, timing):
    parser = argparse.ArgumentParser(prog="omarchy-web --bench")
    parser.add_argument("url")
    parser.add_argument("--no-filter", action="store_true")
    args = parser.parse_args(argv)
    if urlsplit(args.url).scheme not in {"https", "http"}:
        parser.error("expected an HTTP(S) URL")
    return _run_session(
        browser_class,
        [("cold", args.url)],
        no_filter=args.no_filter,
        warm_mode=False,
        timing=timing,
    )


def run_warm(browser_class, argv, *, timing):
    parser = argparse.ArgumentParser(prog="omarchy-web --bench-warm")
    parser.add_argument("urls", nargs="+", metavar="URL")
    parser.add_argument("--no-filter", action="store_true")
    parser.add_argument("--no-repeat", action="store_true",
                        help="do not navigate to the first URL a second time")
    args = parser.parse_args(argv)
    for url in args.urls:
        if urlsplit(url).scheme not in {"https", "http"}:
            parser.error(f"expected an HTTP(S) URL: {url}")

    nav_plan = [("first", args.urls[0])]
    if not args.no_repeat:
        nav_plan.append(("repeat", args.urls[0]))
    for url in args.urls[1:]:
        nav_plan.append(("next", url))
    return _run_session(
        browser_class,
        nav_plan,
        no_filter=args.no_filter,
        warm_mode=True,
        timing=timing,
    )


def measure_navigation(window, url, *, no_filter=False, client_t0=None, on_done=None, spawn=None):
    """Time one navigation on the supplied WebView, through main-frame FINISHED."""
    received = time.monotonic()
    view = window.view
    filter_override = False
    started = None
    before_procs = None
    before_ui = None
    timeout_id = 0
    handlers = []
    finished = False

    record = {
        "phase": "resident",
        "url": url,
        "filter": "off" if no_filter else ("cached" if window.content_filter.compiled is not None else "pending"),
    }
    if client_t0 is not None:
        record["ipc_ms"] = round((received - client_t0) * 1000)

    def cleanup():
        nonlocal timeout_id, filter_override
        if timeout_id:
            GLib.source_remove(timeout_id)
            timeout_id = 0
        for obj, hid in handlers:
            obj.disconnect(hid)
        handlers.clear()
        if filter_override:
            filter_override = False
            window.content_filter.set_suspended(False)

    def finish(status, detail=None):
        nonlocal finished
        if finished:
            return False
        finished = True
        now = time.monotonic()
        record["status"] = status
        if detail:
            record["detail"] = detail
        if started is not None:
            record["elapsed_ms"] = round((now - started) * 1000)
            if spawn is not None:
                record["spawn_to_finished_ms"] = round((now - spawn) * 1000)
            if client_t0 is not None:
                record["total_ms"] = round((now - client_t0) * 1000)
            after_procs = child_processes()
            web_before = before_procs[b"WebKitWebProcess"]
            web_after = after_procs[b"WebKitWebProcess"]
            net_before = before_procs[b"WebKitNetworkProcess"]
            net_after = after_procs[b"WebKitNetworkProcess"]
            web_cpu_s, web_rss_kib, web_pids = _delta_metrics(web_before, web_after)
            net_cpu_s, net_rss_kib, net_pids = _delta_metrics(net_before, net_after)
            record["web_cpu_s"] = web_cpu_s
            record["web_rss_kib"] = web_rss_kib
            record["web_processes"] = len(web_after)
            record["web_pids"] = web_pids
            record["web_pid_changed"] = set(web_after) != set(web_before)
            record["net_cpu_s"] = net_cpu_s
            record["net_rss_kib"] = net_rss_kib
            record["net_pids"] = net_pids
            record["net_spawned"] = bool(set(net_after) - set(net_before))
            record["ui_cpu_s"] = round(_ui_cpu() - before_ui, 4)
            record["final_uri"] = view.get_uri()
            record["filter_attached"] = window.content_filter.attached
            record["javascript"] = view.get_settings().get_enable_javascript()
        cleanup()
        rc = 0 if _nav_ok(record) else 1
        if on_done:
            on_done(record, rc)
        return False

    def load_changed(_view, event):
        if event != WebKit2.LoadEvent.FINISHED or finished or started is None:
            return
        resource = view.get_main_resource()
        response = resource.get_response() if resource else None
        record["http_status"] = response.get_status_code() if response else None
        finish("finished")

    def failed(_view, _event, _uri, error):
        finish("load-failed", error.message)
        return True

    def terminated(_view, reason):
        finish("terminated", reason.value_nick)

    def begin_load():
        nonlocal started, before_procs, before_ui, timeout_id, filter_override
        if finished:
            return
        if no_filter:
            filter_override = True
            window.content_filter.set_suspended(True)
        handlers.append((view, view.connect("load-changed", load_changed)))
        handlers.append((view, view.connect("load-failed", failed)))
        handlers.append((view, view.connect("web-process-terminated", terminated)))
        handlers.append((window, window.connect("destroy", lambda *_: finish("closed"))))
        timeout_id = GLib.timeout_add_seconds(180, finish, "timeout")
        before_procs = child_processes()
        before_ui = _ui_cpu()
        started = time.monotonic()
        _load_url(view, url)

    def filter_ready(status, setup_ms):
        record.update(filter=status, filter_setup_ms=setup_ms)
        if status == "failed":
            finish("filter-failed")
        else:
            begin_load()

    if no_filter:
        begin_load()
    else:
        window.content_filter.start(filter_ready)
