"""The release workflow builds beside the tests and keeps what need not be made again; no GitHub calls."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]


def job(text, name):
    match = re.search(r'^  ' + re.escape(name) + r':\n(.*?)(?=^  [\w-]+:\n|\Z)', text, re.M | re.S)
    if match is None:
        raise AssertionError('Missing job: ' + name)
    return match.group(1)


class CIEfficiency(unittest.TestCase):
    def setUp(self):
        self.workflow = (ROOT / '.github/workflows/build.yml').read_text()

    def test_builds_start_beside_the_tests_and_only_publishing_waits_for_them(self):
        for name in ('artwork-check', 'artwork', 'userspace', 'userspace-armv7'):
            needs = re.search(r'^    needs: (.*)$', job(self.workflow, name), re.M)
            self.assertNotIn('test', needs.group(1) if needs else '', name)
        # The userspace job builds and assembles; it waits for the boot artwork only.
        self.assertIn('    needs: [orchard, artwork-check, artwork]\n', job(self.workflow, 'userspace'))
        self.assertIn('    needs: [orchard, artwork-check, artwork]\n', job(self.workflow, 'userspace-armv7'))
        # Both roots are published together, as one release.
        self.assertIn('    needs: [orchard, userspace, userspace-armv7]\n', job(self.workflow, 'publication'))
        # Every job that publishes waits for the tests, and the release for every job before it.
        self.assertIn('needs: [orchard, test, artwork-check, artwork, userspace, userspace-armv7, publication]', job(self.workflow, 'release'))
        self.assertIn('needs: [orchard, test, userspace, userspace-armv7, publication]', job(self.workflow, 'dev'))

    def test_nothing_here_starts_another_repositorys_build_or_releases_on_orchards(self):
        # No cross-repository token: the package repository's schedule follows releases,
        # and a new orchard release is released on by hand.
        self.assertNotIn('/dispatches', job(self.workflow, 'release'))
        self.assertNotIn('DISPATCH_TOKEN', self.workflow)
        self.assertNotIn('orchard_release', self.workflow)
        self.assertNotIn('--orchard-wake', self.workflow)

    def test_orchards_downloads_are_retried(self):
        dependencies = (ROOT / 'ci/dependencies').read_text()
        self.assertIn('--retry-all-errors', dependencies)
        self.assertIn('HARDWARE_TAG=$(retry newest_dev)', dependencies)

    def test_artwork_needs_a_mac_only_when_boot_changed(self):
        key = "key: boot-artwork-v1-${{ hashFiles('boot/**') }}"
        check, artwork = job(self.workflow, 'artwork-check'), job(self.workflow, 'artwork')
        self.assertIn('runs-on: ubuntu-24.04', check)
        self.assertIn('lookup-only: true', check)
        self.assertIn(key, check)
        self.assertIn(key, artwork)
        self.assertIn('runs-on: ${{ needs.artwork-check.outputs.runner }}', artwork)
        self.assertEqual(artwork.count("steps.kept.outputs.cache-hit != 'true'"), 3)

    def test_no_package_but_omarchy_a_is_built_here(self):
        # Mesa, wlroots, Labwc and the rest come built from the Orchard package repository.
        body = job(self.workflow, 'userspace')
        for gone in ('ccache', 'makepkg', 'build-sources', 'build-labwc', 'labwc/install-toolchain', 'useradd',
                     'desktop/build '):
            self.assertNotIn(gone, body)
        # The one package: this commit's omarchy-a, with the package repository's recipe; the image
        # installs it and nothing publishes it (pacman-nightly is frozen, see test_dev).
        self.assertIn('python -m release.package --output out/package --architecture aarch64', body)
        self.assertIn('system/build-rootfs --package out/package', body)
        for gone in ('publish-package', 'package-armv7h', 'package-aarch64', 'repo-add'):
            self.assertNotIn(gone, self.workflow)
        self.assertEqual(self.workflow.count('release.package --output'), 1)
        self.assertFalse((ROOT / 'ci/publish-package').exists())
        self.assertFalse((ROOT / 'package').exists())
        for gone in ('desktop/build-sources', 'desktop/build-labwc', 'desktop/packages', 'desktop/labwc'):
            self.assertFalse((ROOT / gone).exists(), gone)
        # What is compiled is the keyboard and the cursor helper: the toolchain is a C compiler, no more.
        toolchain = (ROOT / 'desktop/install-toolchain').read_text()
        for gone in ('meson', 'llvm', 'clang', 'base-devel', 'mesa'):
            self.assertNotRegex(toolchain, r'(?m)^packages=.*\b' + gone + r'\b')
        self.assertNotIn('labwc', self.workflow.replace('Labwc', ''))

    def test_the_root_is_assembled_where_it_is_built_and_never_travels_as_an_artifact(self):
        body = job(self.workflow, 'userspace')
        self.assertLess(body.index('system/build-rootfs --package out/package'), body.index('python -m release.build'))
        self.assertIn('--base out/base/rootfs.tar.gz', body)
        self.assertNotIn('omarchy-userspace', self.workflow)
        self.assertNotRegex(self.workflow, r'(?m)^  assets:$')
        # The one artifact it takes is the small boot artwork, from this run.
        self.assertIn('name: omarchy-boot-inputs\n          path: out/downloads\n', body)


if __name__ == '__main__':
    unittest.main()
