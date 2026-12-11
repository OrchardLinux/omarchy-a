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
    document += table('install', {'default_root': '/omarchy', 'base': 'pacman',
                                  'ready': '/run/omarchy-session/ready.json'})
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
