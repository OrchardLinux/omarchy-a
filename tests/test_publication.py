"""Hosted metadata binds immutable artifact URLs to the local release bytes."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from release import manifests
from release.publish import publish
from test_manifests_and_recovery import ORCHARD, release_files


def bundle(directory, architecture='aarch64'):
    directory.mkdir()
    root = release_files(directory)
    if architecture != 'aarch64':
        (directory / 'logo.bin').unlink()
        (directory / 'root.blocks.zst').write_bytes(b'armv7 root')
        root.update(manifests.receipt(directory / 'root.blocks.zst'))
    manifests.write(directory, 'test-1', root, ORCHARD, architecture=architecture)
    (directory / 'build-receipt.json').write_text(json.dumps({'architecture': architecture}))


class HostedPublication(unittest.TestCase):
    def test_hosted_index_pins_rewritten_manifest_and_immutable_images(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle(root / 'local')
            original = (root / 'local/index.toml').read_bytes()
            output = root / 'public'
            path = publish([root / 'local'], 'v1.2.3', output)
            index = manifests.tomllib.loads(path.read_text())
            pin = index['release']
            manifest = output / 'release.toml'
            self.assertEqual(pin['sha256'], hashlib.sha256(manifest.read_bytes()).hexdigest())
            self.assertEqual(pin['bytes'], manifest.stat().st_size)
            self.assertNotIn('file', pin)
            self.assertNotIn('releases', index)
            doc = manifests.tomllib.loads(manifest.read_text())
            receipts = [doc['root'], doc['root']['map'], doc['logo']]
            for receipt in receipts:
                self.assertNotIn('file', receipt)
                self.assertIn('/OrchardLinux/omarchy-a/releases/download/v1.2.3/', receipt['url'])
            self.assertEqual(sorted(p.name for p in output.iterdir()),
                             ['index.toml', 'logo.bin', 'release.toml', 'root.blocks.zst', 'root.map.json'])
            self.assertEqual((root / 'local/index.toml').read_bytes(), original)
            self.assertEqual((output / 'root.blocks.zst').read_bytes(), b'root.blocks.zst')
            with self.assertRaises(FileExistsError):
                publish([root / 'local'], 'v1.2.3', output)

    def test_corrupt_asset_cannot_be_published(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle(root / 'local')
            (root / 'local/root.map.json').write_bytes(b'corrupt')
            with self.assertRaisesRegex(ValueError, 'differs from receipt'):
                publish([root / 'local'], 'v1', root / 'public')
            self.assertFalse((root / 'public').exists())

    def test_a_32_bit_root_is_pinned_beside_the_64_bit_one(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle(root / 'arm64')
            bundle(root / 'armv7', 'armv7h')
            path = publish([root / 'armv7', root / 'arm64'], 'v2', root / 'public')
            index = manifests.tomllib.loads(path.read_text())
            self.assertTrue(index['release']['url'].endswith('/v2/release.toml'))
            self.assertEqual(set(index['releases']), {'armv7'})
            self.assertTrue(index['releases']['armv7']['url'].endswith('/v2/release-armv7.toml'))
            arm = manifests.tomllib.loads((root / 'public/release-armv7.toml').read_text())
            self.assertTrue(arm['root']['url'].endswith('/root-armv7.blocks.zst'))
            # The same map file is hosted once, under its own name.
            self.assertTrue(arm['root']['map']['url'].endswith('/root.map.json'))
            self.assertNotIn('logo', arm)
            with self.assertRaisesRegex(ValueError, 'Two aarch64'):
                publish([root / 'arm64', root / 'arm64'], 'v3', root / 'again')


if __name__ == '__main__':
    unittest.main()
