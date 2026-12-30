"""Both architectures release the same way: the root as a block image, and nothing of orchard's."""
import argparse
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import orchard_source  # noqa: F401 (makes orchard importable outside CI)
import orchard
from release import build, manifests, smoke_desktop
from test_manifests_and_recovery import ROOT_MAP
from test_release_architecture import elf

SNAPSHOT = Path(orchard.__file__).resolve().parents[2]


class ReleaseContracts(unittest.TestCase):
    def arguments(self, root, architecture, *source):
        argv = ['build', '--release', 'contract-test', '--architecture', architecture,
                '--orchard', str(SNAPSHOT), '--output', str(root / 'output'), *source]
        for name in ('base', 'base-receipt', 'splash', 'logo', 'busybox', 'dropbear', 'dropbearkey'):
            path = root / name
            if not path.exists():
                path.write_bytes(elf(architecture) if name in ('busybox', 'dropbear', 'dropbearkey') else b'fixture')
            argv.extend(('--' + name, str(path)))
        (root / 'base-receipt').write_text(json.dumps({'release': 'base-fixture', 'architecture': architecture,
                                                       **manifests.receipt(root / 'base')}))
        return argv

    def assemble(self, events):
        def root(base, receipt, output, release, *args, architecture, **kwargs):
            events.append(('root', architecture))
            output.mkdir()
            (output / 'rootfs.tar.zst').write_bytes(b'root archive')
            result = {'architecture': architecture, 'compression': 'zstd', 'expanded_bytes': 100, 'members': 1,
                      **{key: value for key, value in manifests.receipt(output / 'rootfs.tar.zst').items()
                         if key != 'file'}}
            (output / 'rootfs.json').write_text(json.dumps(result))
            return result
        return root

    def release(self, architecture, *source):
        """Run release.build with orchard's producers faked; return its events, commands and manifest."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / 'output'
            events, commands = [], []

            def producer(snapshot, module, *argv, **kwargs):
                commands.append((module, argv))
                events.append(module)
                if module == 'orchard.image.root_image':
                    (output / 'root.blocks.zst').write_bytes(b'root.blocks.zst')
                    (output / 'root.map.json').write_text(json.dumps(ROOT_MAP))
                    block = {**manifests.receipt(output / 'root.blocks.zst'), 'compression': 'zstd',
                             'format': 'blocks', 'expanded_bytes': 100, 'members': 3,
                             'map': manifests.receipt(output / 'root.map.json')}
                    (output / 'root-image.json').write_text(json.dumps(block))
                else:
                    self.fail('Unexpected producer: ' + module)

            argv = self.arguments(root, architecture, *source)
            with patch.object(sys, 'argv', argv), patch.object(build, 'build_root', self.assemble(events)), \
                    patch.object(build.snapshot, 'command', producer):
                build.main()
            document = manifests.tomllib.loads((output / 'release.toml').read_text())
            receipt = json.loads((output / 'build-receipt.json').read_text())
            return events, commands, document, receipt

    def test_arm64_is_the_root_as_a_block_image_and_its_logo(self):
        events, commands, document, receipt = self.release('aarch64')
        self.assertEqual(events, [('root', 'aarch64'), 'orchard.image.root_image'])
        self.assertEqual(document['root']['format'], 'blocks')
        self.assertIn('logo', document)
        for absent in ('platforms', 'install_tools', 'board_data', 'pongo', 'm1n1', 'boot_method'):
            self.assertNotIn(absent, document)
        self.assertEqual(receipt['architecture'], 'aarch64')
        self.assertNotIn('platforms', receipt)

    def test_armv7_is_the_root_as_a_block_image_and_its_logo(self):
        events, commands, document, receipt = self.release('armv7h')
        self.assertEqual(events, [('root', 'armv7h'), 'orchard.image.root_image'])
        self.assertEqual(document['root']['format'], 'blocks')
        self.assertIn('logo', document)
        for absent in ('cascadia', 'm1n1_armv7', 'pongo', 'm1n1', 'platforms', 'install_tools'):
            self.assertNotIn(absent, document)
        self.assertEqual(receipt['architecture'], 'armv7h')

    def test_platforms_of_another_architecture_are_refused_before_assembly(self):
        for architecture, platform in (('armv7h', 'apple-16k'), ('aarch64', 'apple-armv7')):
            with self.subTest(architecture=architecture), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs = root / 'inputs.json'
                inputs.write_text(json.dumps({'orchard': {'commit': 'c' * 40, 'modified': False},
                                              'platforms': {platform: {'kernel': '/unused'}}}))
                argv = self.arguments(root, architecture, '--inputs', str(inputs))
                with patch.object(sys, 'argv', argv), patch.object(build, 'build_root') as assemble, \
                        redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit):
                    build.main()
                assemble.assert_not_called()
                self.assertIn('not a platform of the', errors.getvalue())

    def test_headless_block_release_uses_the_audited_root_archive(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            argv = ['smoke', '--manifest', str(root / 'release.toml'), '--output', str(root / 'evidence')]
            record = {'release': 'test', 'root': {'file': 'root.blocks.zst', 'format': 'blocks'}}
            with patch.object(sys, 'argv', argv), patch.object(smoke_desktop, 'audit', return_value={'root_sha256': 'a' * 64}), \
                    patch.object(smoke_desktop, 'read_release', return_value=record), \
                    patch.object(smoke_desktop.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1)) as run, \
                    redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                smoke_desktop.main()
            self.assertIn('OMA_ROOT_FILENAME=rootfs.tar.zst', run.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
