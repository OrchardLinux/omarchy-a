"""Hosted metadata binds immutable artifact URLs to the local release bytes."""
from contextlib import redirect_stdout
import hashlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import orchard_source  # noqa: F401 (makes orchard importable outside CI)
import orchard

from release import manifests, publish as publication
from release.publish import publish
from test_manifests_and_recovery import ORCHARD, release_files
from test_release_contracts import armv7_files


# The publisher is orchard's (python -m orchard.image.publish), run from the orchard under test.
os.environ.setdefault('ORCHARD_CHECKOUT', str(Path(orchard.__file__).resolve().parents[2]))


class HostedPublication(unittest.TestCase):
    def bundle(self, root, architecture='aarch64', version='test-1'):
        root.mkdir()
        files = release_files if architecture == 'aarch64' else armv7_files
        image, offered = files(root)
        if architecture == 'armv7h':
            for path, receipt in ((root / image['file'], image),
                                  (root / image['map']['file'], image['map'])):
                path.write_bytes(b'armv7 ' + path.name.encode())
                receipt.update(manifests.receipt(path))
        manifests.write(root, version, image, offered, ORCHARD, architecture=architecture)

    def test_hosted_index_pins_rewritten_manifest_and_immutable_images(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.bundle(root / 'local')
            original = (root / 'local/index.toml').read_bytes()
            output = root / 'public'
            path = publish(root / 'local', 'v1.2.3', output)
            index = manifests.tomllib.loads(path.read_text())
            pin = index['release']
            manifest = output / 'release.toml'
            self.assertEqual(pin['sha256'], hashlib.sha256(manifest.read_bytes()).hexdigest())
            self.assertEqual(pin['bytes'], manifest.stat().st_size)
            self.assertNotIn('file', pin)
            doc = manifests.tomllib.loads(manifest.read_text())
            receipts = [doc['root'], doc['root']['map'], doc['logo'], doc['pongo'], doc['m1n1'], doc['install_tools']]
            receipts += [files['layer'] for files in doc['platforms'].values()]
            self.assertEqual(len(receipts), 8)
            for receipt in receipts:
                self.assertNotIn('file', receipt)
                self.assertIn('/releases/download/v1.2.3/', receipt['url'])
            self.assertEqual(doc['platforms']['apple-4k']['boards'], ['n61'])
            self.assertEqual((root / 'local/index.toml').read_bytes(), original)
            self.assertEqual((output / 'root.blocks.zst').read_bytes(), b'root.blocks.zst')
            with self.assertRaises(subprocess.CalledProcessError):
                publish(root / 'local', 'v1.2.3', output)

    def test_two_roots_stage_one_index_with_an_armv7_release(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            arm64, armv7 = root / 'arm64', root / 'armv7'
            self.bundle(arm64)
            self.bundle(armv7, 'armv7h')
            originals = {path: path.read_bytes() for release in (arm64, armv7)
                         for path in (release / 'index.toml', release / 'release.toml')}

            output = root / 'public'
            index = manifests.tomllib.loads(publish([arm64, armv7], 'v1.2.3', output).read_text())
            base = 'https://github.com/OrchardLinux/omarchy-a/releases/download/v1.2.3/'
            pins = ((index['release'], 'release.toml'),
                    (index['releases']['armv7'], 'release-armv7.toml'))
            for pin, name in pins:
                staged = output / name
                self.assertEqual(pin['url'], base + name)
                self.assertEqual(pin['bytes'], staged.stat().st_size)
                self.assertEqual(pin['sha256'], hashlib.sha256(staged.read_bytes()).hexdigest())

            hosted_arm64 = manifests.tomllib.loads((output / 'release.toml').read_text())
            hosted_armv7 = manifests.tomllib.loads((output / 'release-armv7.toml').read_text())
            self.assertEqual(hosted_arm64['root']['url'], base + 'root.blocks.zst')
            self.assertEqual(hosted_armv7['root']['url'], base + 'root-armv7.blocks.zst')
            self.assertEqual(hosted_armv7['root']['map']['url'], base + 'root-armv7.map.json')
            self.assertEqual(hosted_armv7['m1n1']['url'], base + 'm1n1-armv7.macho')
            self.assertEqual(hosted_armv7['cascadia']['p105']['url'], base + 'cascadia-p105.bin')
            self.assertEqual({path: path.read_bytes() for path in originals}, originals)

    def test_two_roots_must_name_the_same_release_version(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            arm64, armv7 = root / 'arm64', root / 'armv7'
            self.bundle(arm64, version='one')
            self.bundle(armv7, 'armv7h', version='two')
            with self.assertRaisesRegex(ValueError, 'different versions'):
                publish([arm64, armv7], 'v1.2.3', root / 'public')
            self.assertFalse((root / 'public').exists())

    def test_command_line_accepts_one_release_directory_per_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            arm64, armv7, output = root / 'arm64', root / 'armv7', root / 'public'
            argv = ['publish', '--release-dir', str(arm64), '--release-dir', str(armv7),
                    '--tag', 'v1.2.3', '--output', str(output)]
            with patch.object(sys, 'argv', argv), patch.object(
                    publication, 'publish', return_value=output / 'index.toml') as stage, \
                    redirect_stdout(io.StringIO()):
                publication.main()
            stage.assert_called_once_with([arm64, armv7], 'v1.2.3', output, None)

    def test_corrupt_asset_cannot_be_published(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.bundle(root / 'local')
            (root / 'local/platform-apple-4k.tar.gz').write_bytes(b'corrupt')
            with self.assertRaises(subprocess.CalledProcessError):
                publish(root / 'local', 'v1', root / 'public')
            self.assertFalse((root / 'public').exists())


if __name__ == '__main__':
    unittest.main()
