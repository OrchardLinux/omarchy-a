"""Write the release's install manifest and the index that pins it.

A release carries only its own system: the root as a block image, and on
arm64 its logo. Everything else an install needs (kernels, modules, DTBs,
initrd, install tools, board data, Pongo, m1n1, the 32-bit boards' loaders)
the installer takes from the Orchard build the user chose, not from here.
"""
import hashlib
import json
from pathlib import Path
import tomllib

from release.architecture import validate


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def receipt(path):
    return {'file': path.name, 'bytes': path.stat().st_size, 'sha256': sha(path)}


def table(name, row):
    return '\n[' + name + ']\n' + ''.join(key + ' = ' + json.dumps(value) + '\n' for key, value in row.items())


MIB = 1 << 20
# minimum_bytes is the least root the system installs and boots in (orchard
# docs/distribution-contract.md, Space a system needs); room for updates is the
# recommendation's job. On top of the root as built it needs only what is written
# there before and at the first boot:
#   - the kernel package the installer adds (linux-orchard-*: 28-30 MB installed);
#   - the first boot's move to the edge channel (lib/omarchy-a/channel-edge): pacman
#     -Sy's databases (about 10 MB) and the -dev twins and dev kernel it downloads and
#     keeps in its cache (about 100 MB, omarchy-a-dev 84 MB of it);
#   - the journal, capped at 64 MiB (journald.conf.d/90-omarchy-a-memory.conf);
#   - the keyring, host keys and the session's caches (fontconfig, QML, Mesa, WebKit):
#     tens of MB.
# About 300 MB in all; 512 MiB covers it with room to spare.
FIRST_BOOT_ROOM = 512 * MIB
STEP = 500_000_000          # minimum_bytes is rounded up to half gigabytes
RECOMMENDED = 16_000_000_000


def space(root_map):
    """[install]'s minimum_bytes and recommended_bytes, from the root as built (ROOT_MAP, the
    image's root.map.json): what it restores plus the first boot's room, never less than its
    file system, rounded up to half a gigabyte; and the recommendation (which leaves room for
    updates: a pacman upgrade keeps the new packages beside the old ones until it is done),
    never below that."""
    record = json.loads(Path(root_map).read_text())
    restored, filesystem = record['restored_bytes'], record['blocks'] * record['block_size']
    minimum = -(-max(restored + FIRST_BOOT_ROOM, filesystem) // STEP) * STEP
    return {'minimum_bytes': minimum, 'recommended_bytes': max(RECOMMENDED, minimum)}


def write(output, version, root, orchard, *, architecture='aarch64'):
    """release.toml and index.toml in OUTPUT.

    ROOT is orchard.image.root_image's table; ORCHARD the revision of the orchard
    snapshot the root was made with ({'commit', 'modified'}), for provenance.
    """
    validate(architecture)
    document = ('schema = 2\nkind = "orchard.install"\ndistro = "omarchy-a"\n'
                'name = "Omarchy A"\nversion = ' + json.dumps(version) + '\n')
    # The root's architecture, in the install schema's names: a 32-bit release
    # lists its root under the index's main entry, and installers tell it from
    # a 64-bit one by this field alone (without it a release counts as 64-bit).
    document += 'architecture = ' + json.dumps('armv7' if architecture == 'armv7h' else 'aarch64') + '\n'
    document += table('orchard', orchard)
    # The tablet user gets the password and the lock-screen PIN at install. The
    # installer waits over this boot's SSH for the session's ready record: its
    # lock, the PIN screen, is on.
    # base: the root's package manager, which installs the chosen Orchard's kernel as its package.
    # minimum_bytes, recommended_bytes: the space it needs, from the root built here.
    document += table('install', {'default_root': '/omarchy', 'base': 'pacman',
                                  'ready': '/run/omarchy-session/ready.json',
                                  **space(output / 'root.map.json')})
    document += table('install.account', {'user': 'tablet', 'password': True, 'pin': True,
                                          'passwordless_sudo': False})
    document += table('root', {key: value for key, value in root.items() if key != 'map'})
    document += table('root.map', root['map'])
    if architecture == 'aarch64':   # a 32-bit release has no logo
        document += table('logo', receipt(output / 'logo.bin'))
    manifest = output / 'release.toml'
    with manifest.open('x') as stream:
        stream.write(document)
    index = 'schema = 2\nkind = "orchard.index"\ndistro = "omarchy-a"\n' + table('release', receipt(manifest))
    with (output / 'index.toml').open('x') as stream:
        stream.write(index)
    return manifest


def read_release(manifest):
    """Read installation metadata for artifact audits and smoke tests."""
    value = tomllib.loads(Path(manifest).read_text())
    if value.get('schema') != 2 or value.get('kind') != 'orchard.install' or value.get('distro') != 'omarchy-a':
        raise ValueError('Expected an Omarchy Orchard installation manifest')
    return {'schema': value['schema'], 'release': value['version'], 'root': value['root'],
            'logo': value.get('logo')}
