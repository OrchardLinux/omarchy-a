"""Warm the launcher's on-disk icon cache without mapping a Qt Quick window."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import unquote, urlsplit


def prepare(request):
    converter = shutil.which("rsvg-convert")
    if not converter or not request["sources"]:
        return {}
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "omarchy/icon-raster"
    cache.mkdir(parents=True, exist_ok=True)
    index = {}
    for source in request["sources"]:
        path = Path(unquote(urlsplit(source).path))
        try:
            path = path.resolve(strict=True)
            stamp = path.stat().st_mtime_ns
        except (OSError, RuntimeError):
            continue
        key = hashlib.sha256(os.fsencode(path)).hexdigest()
        sizes = {}
        for pixels in request["sizes"]:
            target = cache / f"{key}-{stamp}-{pixels}.png"
            try:
                if not target.is_file():
                    with tempfile.NamedTemporaryFile(dir=cache) as tmp:
                        result = subprocess.run([converter, "--keep-aspect-ratio", "-w", str(pixels),
                                                 "-h", str(pixels), str(path)], stdout=tmp)
                        if result.returncode or not tmp.tell():
                            continue
                        # Publish a complete PNG even if the shell restarts mid-render.
                        try:
                            os.link(tmp.name, target)
                        except FileExistsError:
                            pass
                sizes[pixels] = target.as_uri()
            except OSError:
                continue
        index[source] = sizes
    return index


if __name__ == "__main__":
    try:
        index = prepare(json.loads(sys.stdin.readline()))
    except OSError:
        index = {}
    print(json.dumps(index))
