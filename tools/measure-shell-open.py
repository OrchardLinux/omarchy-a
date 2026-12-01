"""Measure a settled, unlocked N42 session from a staged file under /var/tmp."""
from collections import Counter
import os
from pathlib import Path
import re
import runpy
import select
import signal
import subprocess as sp
import sys
import time

bench = runpy.run_path(str(Path(__file__).with_name("n42-usability-device.py")))
session = bench["Session"]()
pid = session.pids["qs"]
stat = Path(f"/proc/{pid}/stat")
env = dict(session.env, OMARCHY_SHELL_IPC_TIMEOUT="40s")
clock = time.monotonic
tag = sys.argv[1]


def cpu():
    fields = stat.read_text().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")


def pixels():
    raw = sp.check_output(["grim", "-s", "0.125", "-t", "ppm", "-"], env=env,
                          **session.creds, timeout=8)
    header = re.match(rb"P6\s+(\d+)\s+(\d+)\s+255\s", raw)
    width, height = map(int, header.groups())
    data = raw[header.end():]
    assert len(data) == width * height * 3
    return data[(height // 10) * width * 3:]


def visible(command):
    base = pixels()
    start = previous = clock()
    with sp.Popen([command], env=env, **session.creds, stdin=sp.DEVNULL) as client:
        ack = None
        while clock() - start < 45:
            before = clock()
            if ack is None and client.poll() is not None:
                ack = before
            frame = pixels()
            end = clock()
            if sum(abs(a - b) > 12 for a, b in zip(base, frame)) > len(base) * .02:
                if client.wait(timeout=45):
                    raise RuntimeError(f"{command} failed")
                print(command, "visible ms", round((previous-start)*1000), round((end-start)*1000),
                      "client completed by ms", round(((ack or clock())-start)*1000), flush=True)
                return
            previous = before
    raise RuntimeError(f"No visible change for {command}")


def record(label, command=None):
    data = Path(__file__).parent / f"{tag}-{label}.perf"
    ctl_r, ctl_w = os.pipe()
    ack_r, ack_w = os.pipe()
    with sp.Popen(["perf", "record", "-a", "-D", "-1", f"--control=fd:{ctl_r},{ack_w}",
                   "-e", "sched:sched_process_exec", "-o", str(data)],
                  pass_fds=(ctl_r, ack_w), stdin=sp.DEVNULL) as perf:
        os.close(ctl_r)
        os.close(ack_w)
        try:
            os.write(ctl_w, b"enable\n")
            if not select.select([ack_r], [], [], 10)[0] or not os.read(ack_r, 32).startswith(b"ack"):
                raise RuntimeError("perf did not enable sched_process_exec")
            before = cpu()
            start = clock()
            if command:
                session.command(command)
            time.sleep(max(0, 22 - (clock() - start)))
            elapsed, used = clock() - start, cpu() - before
        finally:
            if perf.poll() is None:
                perf.send_signal(signal.SIGINT)
            perf.wait(timeout=10)
            os.close(ctl_w)
            os.close(ack_r)
    trace = sp.check_output(["perf", "script", "-i", str(data)], text=True)
    names = Counter(re.findall(r"\bfilename=(.*?)\s+pid=", trace))
    (data.with_suffix(".txt")).write_text(trace)
    print(label, f"{elapsed:.2f} s, qs CPU {used:.2f} s, {sum(names.values())} execs", names, flush=True)


with bench["stay_awake"](session):
    session.ipc("omarchy.settings", "close")
    session.ipc("omarchy.dock", "closeApps")
    time.sleep(20)
    record("idle")
    for cycle in range(1, 4):
        for command, target, close in [("omarchy-settings", "omarchy.settings", "close"),
                                       ("omarchy-home-button", "omarchy.dock", "closeApps")]:
            try:
                print("cycle", cycle, flush=True)
                visible(command)
            finally:
                session.ipc(target, close)
                time.sleep(4)
    for i in range(3):
        try:
            record(f"settings-{i+1}", "omarchy-settings")
        finally:
            session.ipc("omarchy.settings", "close")
            time.sleep(4)
