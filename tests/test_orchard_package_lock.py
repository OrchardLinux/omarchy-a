"""The ARMv7 root consumes one reviewed Orchard package closure."""
import copy
import hashlib
import io
import json
from pathlib import Path
import shutil
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from release import orchard_packages


PROJECT = Path(__file__).resolve().parents[1]
LOCK = PROJECT / 'system/orchard-packages.lock.json'


def names(architecture):
    found = []
    for line in (PROJECT / 'system/orchard-packages.txt').read_text().splitlines():
        fields = line.split('#', 1)[0].split()
        if fields and (len(fields) == 1 or architecture in fields[1:]):
            found.append(fields[0])
    return found


class Policy(unittest.TestCase):
    def test_armv7_policy_covers_the_exact_repository_list(self):
        locked = orchard_packages.policy(LOCK, 'armv7h')
        self.assertEqual([package['name'] for package in locked['packages']], names('armv7h'))
        self.assertIn('omaweb', names('armv7h'))
        self.assertIn('omacam', names('armv7h'))
        self.assertIn('omarchy-speedtest', names('armv7h'))
        self.assertIsNone(orchard_packages.policy(LOCK, 'aarch64'))

    def test_policy_rejects_an_incomplete_or_duplicate_entry(self):
        document = json.loads(LOCK.read_text())
        for change in ('missing', 'duplicate'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as folder:
                changed = copy.deepcopy(document)
                packages = changed['architectures']['armv7h']['packages']
                if change == 'missing':
                    del packages[0]['sha256']
                else:
                    packages[1]['name'] = packages[0]['name']
                path = Path(folder) / 'lock.json'
                path.write_text(json.dumps(changed))
                with self.assertRaises(ValueError):
                    orchard_packages.policy(path, 'armv7h')


class Checkout(unittest.TestCase):
    def setUp(self):
        self.locked = orchard_packages.policy(LOCK, 'armv7h')
        self.plan = {'arch': 'armv7h', 'packages': [
            {'name': package['name'], 'version': package['version'],
             'recipe': package['recipe_sha256'], 'published': package['version'],
             'build': False, 'needs': []}
            for package in self.locked['packages']]}

    def verify(self, plan=None, commit=None, status=''):
        answers = [(commit or self.locked['packages_commit']) + '\n', status]
        with patch.object(orchard_packages.subprocess, 'check_output', side_effect=answers):
            orchard_packages.verify_checkout('/packages', 'armv7h', plan or self.plan, self.locked)

    def test_exact_clean_checkout_and_plan_are_accepted(self):
        self.verify()

    def test_another_commit_or_dirty_checkout_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'requires packages commit'):
            self.verify(commit='a' * 40)
        with self.assertRaisesRegex(ValueError, 'clean packages checkout'):
            self.verify(status=' M packages/omacam/arch/PKGBUILD\n')

    def test_missing_extra_or_changed_package_is_rejected(self):
        cases = []
        missing = copy.deepcopy(self.plan)
        missing['packages'].pop()
        cases.append(missing)
        extra = copy.deepcopy(self.plan)
        extra['packages'].append({'name': 'other'})
        cases.append(extra)
        for field, value in (('version', '9-1'), ('recipe', 'f' * 64), ('published', '9-1'), ('build', True)):
            changed = copy.deepcopy(self.plan)
            changed['packages'][0][field] = value
            cases.append(changed)
        for plan in cases:
            with self.subTest(plan=plan), self.assertRaises(ValueError):
                self.verify(plan)


@unittest.skipUnless(shutil.which('bsdtar'), 'bsdtar is required')
class PackageFiles(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.file = self.root / 'camera.pkg.tar.zst'
        self.package = {'name': 'omacam', 'version': '0.1.1-1', 'recipe_sha256': 'a' * 64,
                        'file': self.file.name, 'bytes': 0, 'sha256': ''}
        self.write('omacam', '0.1.1-1', 'armv7h')

    def write(self, name, version, architecture):
        data = f'pkgname = {name}\npkgver = {version}\narch = {architecture}\n'.encode()
        with tarfile.open(self.file, 'w') as archive:
            member = tarfile.TarInfo('.PKGINFO')
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
        self.package['bytes'] = self.file.stat().st_size
        self.package['sha256'] = hashlib.sha256(self.file.read_bytes()).hexdigest()

    def test_exact_file_and_internal_metadata_are_accepted(self):
        orchard_packages.verify_directory(self.root, 'armv7h', {'packages': [self.package]})

    def test_changed_bytes_or_metadata_are_rejected(self):
        self.file.write_bytes(self.file.read_bytes() + b'x')
        with self.assertRaisesRegex(ValueError, 'size or SHA-256'):
            orchard_packages.verify_directory(self.root, 'armv7h', {'packages': [self.package]})
        self.write('omacam', '0.1.2-1', 'armv7h')
        with self.assertRaisesRegex(ValueError, 'metadata differs'):
            orchard_packages.verify_directory(self.root, 'armv7h', {'packages': [self.package]})


if __name__ == '__main__':
    unittest.main()
