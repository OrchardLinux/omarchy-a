#!/usr/bin/env python3
"""Stage one or more Omarchy A roots with orchard's integrity-checked publisher."""
import argparse
import os
from pathlib import Path
import subprocess
import tomllib

from release import snapshot
from release.manifests import read_release, receipt


def release_version(directory):
    """The version pinned by one local release directory."""
    directory = Path(directory)
    index_path = directory / 'index.toml'
    if index_path.is_symlink():
        raise ValueError(f'Linked release index refused: {index_path}')
    index = tomllib.loads(index_path.read_text())
    pinned = index.get('release')
    name = pinned.get('file') if isinstance(pinned, dict) else None
    if not isinstance(name, str) or Path(name).name != name or name in ('.', '..') or '\\' in name:
        raise ValueError(f'{index_path} pins no local release manifest')
    manifest = directory / name
    if manifest.is_symlink() or not manifest.is_file():
        raise ValueError(f'Missing/linked release manifest: {manifest}')
    actual = receipt(manifest)
    if any(pinned.get(key) != value for key, value in actual.items()):
        raise ValueError(f'Release manifest differs from its index: {manifest}')
    version = read_release(manifest)['release']
    if not isinstance(version, str) or not version:
        raise ValueError(f'{manifest} names no release version')
    return version


def publish(directories, tag, output, orchard=None):
    """Stage one built release, or one release directory per root architecture."""
    if isinstance(directories, (str, os.PathLike)):
        directories = [directories]
    directories = list(map(Path, directories))
    versions = {release_version(directory) for directory in directories}
    if len(versions) > 1:
        raise ValueError('Release directories name different versions: ' + ', '.join(sorted(versions)))
    releases = [part for directory in directories for part in ('--release-dir', directory)]
    snapshot.command(snapshot.directory(orchard), 'orchard.image.publish', '--distro', 'omarchy-a', '--tag', tag,
                     *releases, '--output', output, stdout=subprocess.DEVNULL)
    return Path(output) / 'index.toml'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-dir", required=True, type=Path, action='append',
                        help='a built release; repeat with one per root architecture')
    parser.add_argument("--tag", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument('--orchard', type=Path, help='the orchard snapshot (default: ORCHARD_CHECKOUT)')
    args = parser.parse_args()
    print(publish(args.release_dir, args.tag, args.output, args.orchard))


if __name__ == "__main__":
    main()
