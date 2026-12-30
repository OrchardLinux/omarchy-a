"""Look up the commands referenced by menu definitions in one session PATH scan."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


def probe(command):
    try:
        return subprocess.run([command], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=4).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def hardware(hypr):
    machine = os.uname().machine
    model = Path("/proc/device-tree/model")
    mobile_apple = os.access(model, os.R_OK) and model.read_bytes().startswith((b"iPad", b"iPhone", b"Apple iPad", b"Apple iPhone"))
    backlights = [p for p in Path("/sys/class/backlight").glob("*") if (p / "max_brightness").is_file()]
    return {
        "omarchy-hw-x86": machine == "x86_64",
        "omarchy-hw-aarch64-apple": machine == "aarch64" and probe("omarchy-hw-aarch64-apple"),
        "omarchy-hw-laptop": not mobile_apple and probe("omarchy-hw-laptop"),
        "omarchy-hw-dell-xps-haptic-touchpad": machine == "x86_64" and probe("omarchy-hw-dell-xps-haptic-touchpad"),
        # These two helpers specifically detect devices configurable by Hyprland.
        "omarchy-hw-touchpad": hypr and probe("omarchy-hw-touchpad"),
        "omarchy-hw-touchscreen": hypr and probe("omarchy-hw-touchscreen"),
        "backlight": str(backlights[0]) if len(backlights) == 1 else "",
        "lightSensor": any(Path("/sys/bus/iio/devices").glob("iio:device*/in_illuminance_input"))
                       or any(Path("/sys/bus/iio/devices").glob("iio:device*/in_illuminance_raw")),
    }


def main():
    hypr = bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"))
    result = {"missing": {}, "hyprland": {}}
    if sys.argv[1] == "session":
        result["hardware"] = hardware(hypr)
    # Optional commands the shell's panels call even if the tool has been
    # withheld from this installation: only whether each is on PATH, no
    # source inspection.
    for name in ("omarchy-agent-make", "omarchy-audio-sink-availability", "omarchy-audio-output-sink",
                 "omarchy-bar-text-color", "omarchy-capture-screenrecording", "omarchy-reminder",
                 "omarchy-sudo-passwordless", "omarchy-update-available", "powerprofilesctl"):
        if not shutil.which(name):
            result.setdefault("unavailableReaders", {})[name] = True
    for name in sys.argv[2:]:
        path = shutil.which(name)
        if not path:
            result["missing"][name] = True
        elif not hypr and name != "omarchy-bar":
            try:
                stream = open(path, "rb")
            except OSError:
                continue
            with stream:
                # A native executable is opaque. Inspect only scripts.
                if stream.read(2) == b"#!" and re.search(rb"\bhyprctl\b|\bomarchy-hyprland-", stream.read()):
                    result["hyprland"][name] = True
    print(json.dumps(result))


if __name__ == "__main__":
    main()
