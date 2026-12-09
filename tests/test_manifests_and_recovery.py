"""The release manifest names the root alone; no kernel execution or physical devices."""
import hashlib
from pathlib import Path
import tempfile
import unittest

from release import manifests


def release_files(output):
    """A fake release directory: the root image, its map and its logo."""
    for name in ('root.blocks.zst', 'root.map.json', 'logo.bin'):
        (output / name).write_bytes(name.encode())
    return {**manifests.receipt(output / 'root.blocks.zst'), 'compression': 'zstd', 'format': 'blocks',
            'expanded_bytes': 100, 'members': 3, 'map': manifests.receipt(output / 'root.map.json')}


ORCHARD = {'commit': 'c' * 40, 'modified': False}


class Publication(unittest.TestCase):
    def test_the_manifest_names_only_the_root_and_its_logo_and_the_index_pins_its_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            root = release_files(output)
            path = manifests.write(output, 'test-1', root, ORCHARD)
            doc = manifests.tomllib.loads(path.read_text())
            index = manifests.tomllib.loads((output / 'index.toml').read_text())
            self.assertEqual(index, {'schema': 2, 'kind': 'orchard.index', 'distro': 'omarchy-a',
                                     'release': manifests.receipt(path),
                                     'releases': {'aarch64': manifests.receipt(path)}})
            self.assertEqual((doc['schema'], doc['kind'], doc['distro'], doc['name'], doc['version']),
                             (2, 'orchard.install', 'omarchy-a', 'Omarchy A', 'test-1'))
            self.assertEqual(doc['root'], root)
            self.assertEqual(doc['logo'], manifests.receipt(output / 'logo.bin'))
            self.assertEqual(doc['orchard'], ORCHARD)
            self.assertEqual(doc['install'], {'default_root': '/omarchy', 'base': 'pacman', 'ready': '/run/omarchy-session/ready.json', 'account': {
                'user': 'tablet', 'password': True, 'pin': True, 'passwordless_sudo': False}})
            # The installer takes these from the chosen Orchard.
            for absent in ('platforms', 'install_tools', 'board_data', 'pongo', 'm1n1', 'cascadia', 'boot_method'):
                self.assertNotIn(absent, doc)
            self.assertEqual(doc['root']['sha256'], hashlib.sha256(b'root.blocks.zst').hexdigest())
            self.assertEqual(manifests.read_release(path)['root'], root)
            with self.assertRaises(FileExistsError):
                manifests.write(output, 'test-1', root, ORCHARD)
            path.write_text(path.read_text() + '# modified\n')
            self.assertNotEqual(index['release']['sha256'], manifests.receipt(path)['sha256'])

    def test_a_local_armv7_release_pins_its_manifest_for_the_32_bit_installer(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            path = manifests.write(output, 'test-arm', release_files(output), ORCHARD, architecture='armv7h')
            index = manifests.tomllib.loads((output / 'index.toml').read_text())
            pinned = manifests.receipt(path)
            self.assertEqual(index['releases'], {'armv7': pinned})
            self.assertEqual(index['release'], pinned)

    def test_another_distro_is_not_accepted_by_omarchy_auditor_adapter(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'manifest.toml'
            path.write_text('schema=1\nkind="orchard.install"\ndistro="another"\n')
            with self.assertRaises(ValueError):
                manifests.read_release(path)


if __name__ == '__main__':
    unittest.main()
