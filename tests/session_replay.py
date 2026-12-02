"""Run the compiled session helper behind the existing policy input replays."""
import functools
import os
from pathlib import Path
import subprocess

PROJECT = Path(__file__).resolve().parents[1]


@functools.cache
def binary():
    if override := os.environ.get("OMARCHY_TEST_SESSION_HELPER"):
        return Path(override).resolve()
    build = PROJECT / "out" / "session-tests"
    target = build / "omarchy-session-helper"
    subprocess.run(["make", f"BUILD={build}", str(target)], cwd=PROJECT, check=True)
    return target


def replay(test, policy):
    process = subprocess.Popen([binary(), "replay-" + policy], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, text=True)

    def close():
        process.stdin.close()
        process.wait(timeout=3)
        process.stdout.close()
        test.assertEqual(process.returncode, 0)
    test.addCleanup(close)

    def exchange(line):
        process.stdin.write(line + "\n")
        process.stdin.flush()
        result = process.stdout.readline()
        test.assertTrue(result, "session helper exited during replay")
        return result.strip()
    return exchange
