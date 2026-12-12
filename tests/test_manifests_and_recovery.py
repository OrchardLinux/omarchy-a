"""The release manifest names the root alone; no kernel execution or physical devices."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from release import manifests


# A root map as orchard.image.root_image writes it: 3.75 GB restored in a 4.9 GB file system.
ROOT_MAP = {'format': 1, 'block_size': 4096, 'blocks': 1_196_286, 'restored_bytes': 3_746_783_232, 'ranges': []}


def release_files(output):
    """A fake release directory: the root image, its map and its logo."""
    for name in ('root.blocks.zst', 'logo.bin'):
        (output / name).write_bytes(name.encode())
    (output / 'root.map.json').write_text(json.dumps(ROOT_MAP))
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
                                     'release': manifests.receipt(path)})
            self.assertEqual((doc['schema'], doc['kind'], doc['distro'], doc['name'], doc['version']),
                             (2, 'orchard.install', 'omarchy-a', 'Omarchy A', 'test-1'))
            self.assertEqual(doc['root'], root)
            self.assertEqual(doc['logo'], manifests.receipt(output / 'logo.bin'))
            self.assertEqual(doc['orchard'], ORCHARD)
            # 3.75 GB restored + 512 MiB for the first boot = 4.28 GB, under its 4.9 GB file
            # system: 4.9 GB, rounded up to 5 GB. Room for updates is the recommendation's.
            self.assertEqual(doc['install'], {'default_root': '/omarchy', 'base': 'pacman', 'ready': '/run/omarchy-session/ready.json',
                'minimum_bytes': 5_000_000_000, 'recommended_bytes': 16_000_000_000, 'account': {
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

    def test_the_space_it_needs_follows_the_root_it_was_built_from(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'root.map.json'
            for restored, blocks, minimum in ((3_746_783_232, 1_196_286, 5_000_000_000),
                                              # 2 GB + 512 MiB for the first boot, no room for updates.
                                              (2_000_000_000, 500_000, 3_000_000_000),
                                              (4_352_360_448, 500_000, 5_000_000_000),
                                              # Never less than the file system the image holds.
                                              (1_000_000_000, 2_000_000, 8_500_000_000)):
                path.write_text(json.dumps({**ROOT_MAP, 'restored_bytes': restored, 'blocks': blocks}))
                self.assertEqual(manifests.space(path), {'minimum_bytes': minimum, 'recommended_bytes': 16_000_000_000})
            # A root that needs more than the recommendation raises it.
            path.write_text(json.dumps({**ROOT_MAP, 'restored_bytes': 16_000_000_000}))
            self.assertEqual(manifests.space(path), {'minimum_bytes': 17_000_000_000, 'recommended_bytes': 17_000_000_000})

    def test_another_distro_is_not_accepted_by_omarchy_auditor_adapter(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'manifest.toml'
            path.write_text('schema=1\nkind="orchard.install"\ndistro="another"\n')
            with self.assertRaises(ValueError):
                manifests.read_release(path)


if __name__ == '__main__':
    unittest.main()
