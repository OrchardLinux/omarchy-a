"""Read data for the Settings page being displayed. Paths in JSON can contain newlines."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

home = Path.home()
current = home / ".local/state/omarchy/current"
config = home / ".config/omarchy"
omarchy = Path(os.environ["OMARCHY_PATH"])
pictures = {".jpg", ".jpeg", ".png", ".webp"}
videos = {".mp4", ".webm", ".mov", ".mkv"}


def read(path):
    try:
        return path.read_text(errors="replace").strip("\0\n ")
    except OSError:
        return ""


def output(*argv):
    try:
        return subprocess.check_output(argv, stderr=subprocess.DEVNULL, text=True, timeout=4).strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def appearance():
    background = (current / "background").resolve().stem
    return {"font": output("fc-match", "monospace", "-f", "%{family}").partition(",")[0],
            "background": re.sub(r"^\d+-", "", background).replace("-", " ") if (current / "background").exists() else ""}


def entries(kind):
    seen = set()
    for base in (config, omarchy):
        for path in sorted((base / kind).glob("*/")):
            if path.name not in seen and path.is_dir() and (kind != "themes" or (path / "colors.toml").is_file()):
                seen.add(path.name)
                yield path


def theme_roots():
    """Directories omarchy-theme-set reads, in the order a shared name is shown.

    ~/.config/omarchy/themes is where a theme install writes and where Settings
    already looks. $XDG_CONFIG_HOME/omarchy/themes is included when it is a
    different directory. The packaged themes come last, so a user's copy of a
    built-in name is the one listed.
    """
    home_config = Path(os.path.normpath(home / ".config"))
    roots = [home_config / "omarchy" / "themes"]
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        xdg_config = Path(os.path.normpath(xdg))
        if xdg_config != home_config:
            roots.append(xdg_config / "omarchy" / "themes")
    roots.append(omarchy / "themes")
    return roots


def theme_images(folder):
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.glob("*") if not p.name.startswith("._")
                  and p.suffix.lower() in pictures and p.is_file())


def themes():
    rows = []
    seen = set()
    for root_dir in theme_roots():
        for path in sorted(root_dir.glob("*/")):
            if path.name in seen or not path.is_dir() or not (path / "colors.toml").is_file():
                continue
            seen.add(path.name)
            images = theme_images(path / "backgrounds")
            # A user theme that only replaces colors still starts on the
            # packaged wallpaper, which is what a switch to it applies.
            packaged = omarchy / "themes" / path.name / "backgrounds"
            if not images and path / "backgrounds" != packaged:
                images = theme_images(packaged)
            rows.append({"slug": path.name, "colors": read(path / "colors.toml"),
                         "wallpaper": str(images[0]) if images else ""})
    return {"current": read(current / "theme.name"), "rows": rows}


def icons():
    rows = [{"id": p.name, "preview": str(p / "preview.png") if (p / "preview.png").is_file() else ""}
            for p in entries("icons")]
    if all(row["id"] != "original" for row in rows):
        rows.append({"id": "original", "preview": ""})
    return {"current": read(current / "icons.name") or "papercraft", "rows": rows}


def backgrounds():
    rows = []
    theme = read(current / "theme.name")
    for folder in (current / "theme/backgrounds", config / "backgrounds" / theme):
        for p in sorted(folder.glob("*")):
            ext = p.suffix.lower()
            if ext in pictures | videos | {".gif", ".bmp"} and p.is_file():
                rows.append({"path": str(p), "real": str(p.resolve()), "video": ext in videos})
    return {"current": str((current / "background").resolve()), "rows": rows}


def about():
    import platform
    usage = shutil.disk_usage("/")
    memory = next((line.split()[1] for line in read(Path("/proc/meminfo")).splitlines()
                   if line.startswith("MemTotal:")), "")
    return {"Device": read(Path("/proc/device-tree/model")) or read(Path("/sys/class/dmi/id/product_name")),
            "Name": os.uname().nodename, "System": platform.freedesktop_os_release().get("PRETTY_NAME", ""),
            "Version": output("omarchy-version"), "Kernel": os.uname().release,
            "Memory": f"{int(memory) / 1048576:.1f} GB" if memory else "",
            "Storage": f"{usage.free / 1e9:.0f} GB of {usage.total / 1e9:.0f} GB free"}


if __name__ == "__main__":
    print(json.dumps({"appearance": appearance, "themes": themes, "icons": icons,
                      "backgrounds": backgrounds, "about": about}[sys.argv[1]]()))
