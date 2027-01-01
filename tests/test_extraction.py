"""Archive extraction and image assembly regression tests."""
import gzip
import hashlib
import io
import json
import os
import subprocess
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import orchard_source  # noqa: F401 (makes orchard importable outside CI)
from orchard.hardware import ROOT

PROJECT = Path(__file__).resolve().parents[1]
HARDWARE = ROOT

def stream(entries):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode='w:gz') as bundle:
        for name, kind, value in entries:
            member = tarfile.TarInfo(name)
            if kind in ('file', 'setuid'):
                member.size, member.mode = len(value), 0o4755 if kind == 'setuid' else 0o755
                bundle.addfile(member, io.BytesIO(value))
            elif kind == 'dir':
                member.type, member.mode = tarfile.DIRTYPE, value
                bundle.addfile(member)
                continue
            else:
                member.type = tarfile.SYMTYPE if kind == 'symlink' else tarfile.LNKTYPE
                member.linkname = value
                bundle.addfile(member)
    return output.getvalue()


class ImageProduction(unittest.TestCase):
    def test_public_producer_bakes_parent_directories_and_image_files(self):
        from release import public_root
        from pathlib import PurePosixPath
        # The base as assemble-rootfs leaves it: the packages, omarchy-a's among them.
        files = {'usr/lib/systemd/systemd': b'systemd', 'usr/bin/sudo': b'sudo',
                 'usr/share/omarchy/shell/shell.qml': b'shell', 'usr/libexec/omarchy-desktop-ready': b'ready',
                 'etc/group': b'seat:x:1:\nvideo:x:2:\ninput:x:3:\n',
                 'etc/gshadow': b'seat:!*::\nvideo:!*::\ninput:!*::\n'}
        parents = {str(p) for name in files for p in PurePosixPath(name).parents if str(p) != '.'}
        data = stream([(name, 'dir', 0o755) for name in sorted(parents)] +
                      [(name, 'file', value) for name, value in files.items()] + [('lib', 'symlink', 'usr/lib')])
        privileges = {'usr/bin/sudo': {'uid': 0, 'gid': 0, 'mode': 0o4755, 'type': 'file',
                      'bytes': 4, 'sha256': hashlib.sha256(b'sudo').hexdigest()}}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base, receipt = root / 'base.gz', root / 'base.json'
            base.write_bytes(data)
            receipt.write_text(json.dumps({'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}))
            splash = root / 'splash'
            splash.write_bytes(b'splash')
            with patch.object(public_root, 'privileged_entries', return_value=privileges):
                receipt = public_root.build(base, receipt, root / 'release', 'test', splash=splash)
            self.assertNotIn('kernel_release', receipt)
            raw = subprocess.check_output(['zstd', '-dq', '-c', str(root / 'release/rootfs.tar.zst')])
            with tarfile.open(fileobj=io.BytesIO(raw)) as bundle:
                parent = bundle.getmember('usr/share/orchard')
                self.assertTrue(parent.isdir())
                self.assertEqual((parent.uid, parent.gid, parent.mode), (0, 0, 0o755))
                self.assertEqual(bundle.extractfile('usr/share/orchard/splash').read(), b'splash')
                # No kernel, DTBs or modules: orchard's platform layer brings them at install.
                self.assertFalse([n for n in bundle.getnames() if n.startswith('usr/lib/modules')])
                self.assertNotIn('etc/kernel/devicetree', bundle.getnames())
                self.assertEqual(json.load(bundle.extractfile('etc/orchard/release.json')),
                                 {'protocol': 1, 'release': 'test'})
                # The package's files are the base's, as pacman installed them: nothing replaces them.
                self.assertEqual(bundle.extractfile('usr/share/omarchy/shell/shell.qml').read(), b'shell')
                self.assertNotIn('arch-ipad-ui-manifest.json', bundle.getnames())
                self.assertEqual(bundle.getmember('usr/bin/sudo').mode, 0o4755)
                # A directly booted system carries no recovery device runtime or USB diagnostics.
                names = bundle.getnames()
                self.assertFalse([n for n in names if 'orchard-j71b' in n or 'omarchy-diagnostics' in n or
                                  n in ('usr/bin/orchard-device', 'usr/libexec/omarchy-dropbear')])

    def test_file_capabilities_reach_the_public_root(self):
        from release import public_root
        # newuidmap's capability as shadow's package sets it (cap_setuid=ep), as GNU tar --xattrs
        # stores it in the base: a pax record of raw bytes.
        caps = b'\x01\x00\x00\x02\x80' + bytes(15)
        record = 'SCHILY.xattr.security.capability'
        files = {'usr/lib/systemd/systemd': b'systemd', 'usr/bin/sudo': b'sudo', 'usr/bin/newuidmap': b'map',
                 'usr/share/omarchy/shell/shell.qml': b'shell',
                 'etc/group': b'seat:x:1:\nvideo:x:2:\ninput:x:3:\n',
                 'etc/gshadow': b'seat:!*::\nvideo:!*::\ninput:!*::\n'}
        output = io.BytesIO()
        with tarfile.open(fileobj=output, mode='w:gz') as bundle:
            for name, value in files.items():
                member = tarfile.TarInfo(name)
                member.size, member.mode = len(value), 0o755
                if name == 'usr/bin/newuidmap':
                    member.pax_headers = {record: caps.decode('utf-8', 'surrogateescape')}
                bundle.addfile(member, io.BytesIO(value))
            link = tarfile.TarInfo('lib')
            link.type, link.linkname = tarfile.SYMTYPE, 'usr/lib'
            bundle.addfile(link)
        data = output.getvalue()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base, receipt = root / 'base.gz', root / 'base.json'
            base.write_bytes(data)
            receipt.write_text(json.dumps({'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}))
            with patch.object(public_root, 'privileged_entries', return_value={}):
                public_root.build(base, receipt, root / 'release', 'test')
            raw = subprocess.check_output(['zstd', '-dq', '-c', str(root / 'release/rootfs.tar.zst')])
            with tarfile.open(fileobj=io.BytesIO(raw)) as bundle:
                kept = bundle.getmember('usr/bin/newuidmap').pax_headers
                self.assertEqual(kept[record].encode('utf-8', 'surrogateescape'), caps)
                self.assertNotIn(record, bundle.getmember('usr/bin/sudo').pax_headers)

    def test_the_base_keeps_file_capabilities_and_no_other_attribute(self):
        script = (PROJECT / 'system/assemble-rootfs').read_text()
        command = script[script.index('\ntar --hard-dereference'):script.index('| gzip -1')]
        self.assertIn('--xattrs --xattrs-include=security.capability', command)
        self.assertIn('--format=posix', command)
        self.assertNotIn("--xattrs-include='*'", command)

    def test_an_upgrade_gives_shadows_helpers_their_capabilities_back(self):
        import re
        script = (PROJECT / 'system/overlay/usr/lib/omarchy-a/package-install').read_text()
        function = re.search(r'(?ms)^restore_shadow_capabilities\(\) \{.*?^\}', script).group(0)
        self.assertIn('SHADOW_CAPABILITIES=(/usr/bin/newuidmap=cap_setuid+ep /usr/bin/newgidmap=cap_setgid+ep)',
                      script)
        self.assertIn('post_upgrade() {\n  local old=${1:-}\n  restore_shadow_capabilities\n', script)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ('newuidmap', 'newgidmap', 'newsomething'):
                (root / name).write_bytes(b'elf')
            # getcap: newgidmap has its capability already; pacman: newsomething is not shadow's.
            stubs = (f'getcap() {{ [[ $1 != {root}/newgidmap ]] || echo "$1 cap_setgid=ep"; }}\n'
                     f'pacman() {{ [[ $2 == {root}/newsomething ]] && echo other || echo shadow; }}\n'
                     f'setcap() {{ echo "setcap $*" >> {root}/calls; }}\n'
                     f'SHADOW_CAPABILITIES=({root}/newuidmap=cap_setuid+ep {root}/newgidmap=cap_setgid+ep '
                     f'{root}/newsomething=cap_net_raw+ep {root}/missing=cap_setuid+ep)\n')
            subprocess.run(['bash', '-euo', 'pipefail', '-c', stubs + function + '\nrestore_shadow_capabilities'],
                           check=True, timeout=10)
            self.assertEqual((root / 'calls').read_text(), f'setcap cap_setuid+ep {root}/newuidmap\n')

    def test_a_base_with_kernel_modules_is_refused(self):
        from release import public_root
        data = stream([('usr/lib/modules/6.1-generic/modules.dep', 'file', b'')])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base, receipt = root / 'base.gz', root / 'base.json'
            base.write_bytes(data)
            receipt.write_text(json.dumps({'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}))
            with patch.object(public_root, 'privileged_entries', return_value={}), \
                 self.assertRaisesRegex(ValueError, 'platform layer provides them'):
                public_root.build(base, receipt, root / 'release', 'test')

    @unittest.skipUnless(__import__('shutil').which('node'), 'node is required for desktop model validation')
    def test_battery_startup_and_bluetooth_name_fallback_models(self):
        script = r'''
const assert = require('node:assert/strict');
const model = require(process.argv[1]);
const snapshot = model.parseKeyValue('percentage\t73%\nexternal_power\tconnected\n');
assert.equal(model.batteryPercentage(null, snapshot), 73);
assert.equal(model.batteryFraction(null, snapshot), .73);
assert.equal(model.batteryPercentage(null, {percentage:'0%'}), 0);
assert.equal(model.batteryPercentage(null, {}), null);
assert.equal(model.batteryPercentage(null, {percentage:'101%'}), null);
assert.equal(model.batteryPercentage({isPresent:true, percentage:.42}, {}), 42);
const bluetooth = require(process.argv[2]);
const address = 'AA:BB:CC:DD:EE:FF';
assert.equal(bluetooth.deviceLabel({deviceName:address,name:'Desk speaker',address}), 'Desk speaker');
assert.equal(bluetooth.deviceLabel({name:address,deviceName:'Headphones',address}), 'Headphones');
assert.equal(bluetooth.deviceLabel({name:'My alias',deviceName:'Factory name',address}), 'My alias');
assert.equal(bluetooth.deviceLabel({name:address,deviceName:address,address}), address);
assert.equal(bluetooth.hasHumanName({name:address,deviceName:address}), false);
assert.equal(bluetooth.deviceLabel(bluetooth.deviceRow({name:'My alias',deviceName:address,address})), 'My alias');
'''
        subprocess.run(['node', '-e', script, str(PROJECT / 'desktop/shell/shell/plugins/panels/power/Model.js'),
                        str(PROJECT / 'desktop/shell/shell/plugins/panels/bluetooth/Model.js')], check=True)

    def test_package_privileges_restore_only_matching_package_content(self):
        from release.package_permissions import parse_mtree, apply
        data = b'package executable'
        digest = hashlib.sha256(data).hexdigest()
        records = dict(parse_mtree('#mtree\n/set type=file uid=0 gid=0 mode=644\n'
                       './usr/bin/sudo mode=4755 size=' + str(len(data)) + ' sha256digest=' + digest + '\n'))
        member = tarfile.TarInfo('usr/bin/sudo')
        member.uid, member.gid, member.mode = 501, 20, 0o755
        apply(member, data, records[member.name], {})
        self.assertEqual((member.uid, member.gid, member.mode), (0, 0, 0o4755))
        with self.assertRaisesRegex(ValueError, 'content differs'):
            apply(member, b'X' * len(data), records[member.name], {})

    def test_recovery_adt_endpoint_owns_size_and_exact_binary_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            table = root / 'mtd'
            table.write_text('dev: size erasesize name\nmtd3: 00000004 00000001 "adt"\n')
            (root / 'mtd3').write_bytes(b'\x00\xff\r\n')
            env = {**os.environ, 'ADT_MTD_TABLE': str(table), 'ADT_MTD_DEV': str(root)}
            endpoint = HARDWARE / 'boot/initramfs/recovery/capture-adt'
            size = subprocess.check_output(['sh', str(endpoint), '--size'], env=env)
            self.assertEqual(int(size.strip(), 16), 4)
            self.assertEqual(subprocess.check_output(['sh', str(endpoint)], env=env), b'\x00\xff\r\n')
            table.write_text(table.read_text() + 'mtd4: 00000004 00000001 "adt"\n')
            result = subprocess.run(['sh', str(endpoint)], env=env, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, b'')
