#!/usr/bin/env python3
"""Stage built releases as one hosted GitHub release: every file checked against its receipt, immutable URLs.

One --release-dir per root architecture (release/build.py's output). The
hosted index pins the 64-bit root's manifest as [release] and the 32-bit one's
as [releases.armv7] (orchard docs/distribution-contract.md, "Two roots in one
release"). Every file is this repository's own: the root image, its map and
the logo. A file name the second root shares for a different file gets the
architecture added (release-armv7.toml, root-armv7.blocks.zst).
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import tomllib

from release.manifests import sha

DISTRO = 'omarchy-a'
BASE = 'https://github.com/OrchardLinux/' + DISTRO + '/releases/download/'
# Root architecture (build-receipt.json) -> its key under [releases] in the hosted index.
INDEX_KEYS = {'aarch64': None, 'armv7h': 'armv7'}


def toml(document, prefix=()):
    lines = ['[' + '.'.join(json.dumps(key) for key in prefix) + ']'] if prefix else []
    lines += [json.dumps(key) + ' = ' + json.dumps(value) for key, value in document.items() if not isinstance(value, dict)]
    for key, value in document.items():
        if isinstance(value, dict):
            lines.extend(['', toml(value, prefix + (key,))])
    return '\n'.join(lines) + '\n'


def local_asset(directory, receipt):
    name = receipt.get('file', '')
    if not name or Path(name).name != name or name in ('.', '..') or '\\' in name:
        raise ValueError('Publication requires local sibling artifact files')
    path = directory / name
    if path.is_symlink() or not path.is_file():
        raise ValueError('Missing/linked artifact: ' + name)
    if path.stat().st_size != receipt['bytes'] or sha(path) != receipt['sha256']:
        raise ValueError('Artifact differs from receipt: ' + name)
    return path


def receipts(manifest):
    """Every file receipt of a release manifest: the root, its map and the logo."""
    for name in ('root', 'logo'):
        if name in manifest:
            yield manifest[name]
    if 'map' in manifest.get('root', {}):
        yield manifest['root']['map']


def hosted_name(name, suffix, hosted, digest):
    if name in hosted and hosted[name] != digest:
        stem, dot, rest = name.partition('.')
        name = f'{stem}-{suffix}{dot}{rest}'
        if name in hosted and hosted[name] != digest:
            raise ValueError('Conflicting release artifact names')
    hosted[name] = digest
    return name


def publish(directories, tag, output):
    """Stage the release DIRECTORIES (one per root architecture) as one hosted release in OUTPUT."""
    if tag in ('latest', 'main', 'master') or not re.fullmatch(r'v?[A-Za-z0-9][A-Za-z0-9._-]*', tag):
        raise ValueError('Invalid release tag')
    output = Path(output)
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    roots = {}
    for directory in map(Path, directories):
        index_path = directory / 'index.toml'
        if index_path.is_symlink():
            raise ValueError('Linked index refused')
        index = tomllib.loads(index_path.read_text())
        if index.get('schema') != 2 or index.get('kind') != 'orchard.index' or index.get('distro') != DISTRO:
            raise ValueError('Expected an Omarchy A release index')
        source = local_asset(directory, index['release'])
        manifest = tomllib.loads(source.read_text())
        if manifest.get('kind') != 'orchard.install' or manifest.get('distro') != DISTRO:
            raise ValueError('Manifest does not match its index')
        architecture = json.loads((directory / 'build-receipt.json').read_text()).get('architecture')
        if architecture not in INDEX_KEYS:
            raise ValueError(f'{directory}: unknown root architecture {architecture!r}')
        if architecture in roots:
            raise ValueError(f'Two {architecture} releases; a release has one root per architecture')
        roots[architecture] = (directory, source, manifest)
    if not roots:
        raise ValueError('Name at least one release directory')
    if len(roots) > 1 and 'aarch64' not in roots:
        raise ValueError('A release of several roots has a 64-bit one')
    base = BASE + tag
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.publish-', dir=output.parent) as temporary:
        stage = Path(temporary) / 'release'
        stage.mkdir()
        hosted_index = {'schema': 2, 'kind': 'orchard.index', 'distro': DISTRO}
        hosted = {'index.toml': None}
        # The 64-bit root first: its files keep their names.
        for architecture in sorted(roots, key=lambda name: name != 'aarch64'):
            directory, source, manifest = roots[architecture]
            suffix = INDEX_KEYS[architecture] or architecture
            for receipt in list(receipts(manifest)):
                artifact = local_asset(directory, receipt)
                name = hosted_name(artifact.name, suffix, hosted, receipt['sha256'])
                target = stage / name
                if not target.exists():
                    try:
                        os.link(artifact, target)
                    except OSError:
                        shutil.copyfile(artifact, target)
                del receipt['file']
                receipt['url'] = base + '/' + name
            text = toml(manifest)
            name = hosted_name(source.name, suffix, hosted, hashlib.sha256(text.encode()).hexdigest())
            target = stage / name
            with target.open('x') as stream:
                stream.write(text)
            pinned = {'url': base + '/' + name, 'bytes': target.stat().st_size, 'sha256': sha(target)}
            if INDEX_KEYS[architecture] is None or len(roots) == 1:
                hosted_index['release'] = pinned
            else:
                hosted_index.setdefault('releases', {})[INDEX_KEYS[architecture]] = pinned
        (stage / 'index.toml').write_text(toml(hosted_index))
        stage.rename(output)
    return output / 'index.toml'


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--release-dir', required=True, type=Path, action='append',
                        help='a built release; repeat with one per root architecture (aarch64, armv7h)')
    parser.add_argument('--tag', required=True, help='immutable GitHub release tag, not latest')
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    print(publish(args.release_dir, args.tag, args.output))


if __name__ == '__main__':
    main()
