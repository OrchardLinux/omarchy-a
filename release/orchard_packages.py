"""The exact Orchard package closure used by a release root."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess


HEX40 = re.compile(r'^[0-9a-f]{40}$')
HEX64 = re.compile(r'^[0-9a-f]{64}$')
FIELDS = {'name', 'version', 'recipe_sha256', 'file', 'bytes', 'sha256'}


def policy(path, architecture):
    """Return ARCHITECTURE's checked lock, or None when it has no binary lock."""
    document = json.loads(Path(path).read_text())
    if document.get('schema') != 1 or set(document) != {'schema', 'architectures'}:
        raise ValueError('The Orchard package lock has an unsupported schema')
    section = document['architectures'].get(architecture)
    if section is None:
        return None
    if set(section) != {'packages_commit', 'packages'} or not HEX40.fullmatch(section['packages_commit']):
        raise ValueError(f'The {architecture} Orchard package lock has no exact packages commit')
    names, files = set(), set()
    for package in section['packages']:
        if set(package) != FIELDS:
            raise ValueError(f'The {architecture} Orchard package lock has incomplete package fields')
        name, filename = package['name'], package['file']
        if (not isinstance(name, str) or not name or name in names or '/' in name or
                not isinstance(filename, str) or not filename or filename in files or '/' in filename):
            raise ValueError(f'The {architecture} Orchard package lock has an invalid or duplicate package')
        if (not isinstance(package['version'], str) or not package['version'] or
                not HEX64.fullmatch(package['recipe_sha256']) or
                not isinstance(package['bytes'], int) or package['bytes'] <= 0 or
                not HEX64.fullmatch(package['sha256'])):
            raise ValueError(f'The {architecture} Orchard package lock has invalid evidence for {name}')
        names.add(name)
        files.add(filename)
    if not names:
        raise ValueError(f'The {architecture} Orchard package lock is empty')
    return section


def require_names(locked, names):
    expected = [package['name'] for package in locked['packages']]
    if list(names) != expected:
        raise ValueError(f'Orchard package names differ from the exact lock: {expected}')


def verify_checkout(checkout, architecture, plan, locked):
    """Bind pkgrepo's published plan to the clean packages checkout named by LOCKED."""
    checkout = Path(checkout)
    head = subprocess.check_output(['git', '-C', str(checkout), 'rev-parse', 'HEAD'], text=True).strip()
    if head != locked['packages_commit']:
        raise ValueError(f'{architecture} requires packages commit {locked["packages_commit"]}, found {head}')
    dirty = subprocess.check_output(
        ['git', '-C', str(checkout), 'status', '--porcelain', '--untracked-files=all'], text=True).strip()
    if dirty:
        raise ValueError(f'{architecture} requires a clean packages checkout at {head}')
    if plan.get('arch') != architecture or not isinstance(plan.get('packages'), list):
        raise ValueError(f'The packages checkout returned no {architecture} plan')
    rows = {row.get('name'): row for row in plan['packages'] if isinstance(row, dict)}
    expected = {package['name']: package for package in locked['packages']}
    if len(rows) != len(plan['packages']) or set(rows) != set(expected):
        raise ValueError(f'The {architecture} package plan differs from the exact lock')
    for name, package in expected.items():
        row = rows[name]
        if (row.get('version') != package['version'] or row.get('recipe') != package['recipe_sha256'] or
                row.get('published') != package['version'] or row.get('build') is not False):
            raise ValueError(f'{name} differs from its locked version, recipe, or published build')


def _sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def _pkginfo(path):
    text = subprocess.check_output(['bsdtar', '-xOf', str(path), '.PKGINFO'], text=True)
    found = {}
    for line in text.splitlines():
        key, separator, value = line.partition(' = ')
        if separator and key in ('pkgname', 'pkgver', 'arch'):
            if key in found:
                raise ValueError(f'{path.name} repeats {key} in .PKGINFO')
            found[key] = value
    if set(found) != {'pkgname', 'pkgver', 'arch'}:
        raise ValueError(f'{path.name} has incomplete .PKGINFO')
    return found


def verify_directory(directory, architecture, locked):
    """Verify each locked package file before pacman installs the root."""
    directory = Path(directory)
    for package in locked['packages']:
        path = directory / package['file']
        if path.is_symlink() or not path.is_file():
            raise ValueError(f'Missing locked Orchard package {package["file"]}')
        if path.stat().st_size != package['bytes'] or _sha256(path) != package['sha256']:
            raise ValueError(f'{package["file"]} differs from its locked size or SHA-256')
        info = _pkginfo(path)
        expected = {'pkgname': package['name'], 'pkgver': package['version'], 'arch': architecture}
        if info != expected:
            raise ValueError(f'{package["file"]} metadata differs from its exact lock')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--policy', type=Path, required=True)
    parser.add_argument('--architecture', required=True)
    parser.add_argument('--packages', type=Path, required=True)
    args = parser.parse_args(argv)
    locked = policy(args.policy, args.architecture)
    if locked is None:
        return
    verify_directory(args.packages, args.architecture, locked)
    print(f'Verified {len(locked["packages"])} exact Orchard packages for {args.architecture}')


if __name__ == '__main__':
    main()
