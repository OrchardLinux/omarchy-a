"""ci/dev: a scheduled run builds only when the dev build's inputs changed; no GitHub calls."""
import contextlib
from datetime import datetime, timezone
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import io
import json
from pathlib import Path
import re
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
loader = SourceFileLoader('ci_dev', str(ROOT / 'ci/dev'))
dev = module_from_spec(spec_from_loader('ci_dev', loader))
loader.exec_module(dev)

COMMIT, OTHER = 'a' * 40, 'b' * 40
ORCHARD = 'dev-20261115.0312'
NOW = datetime(2026, 11, 16, 4, 30, 5, tzinfo=timezone.utc)


def run(*argv, stdin=''):
    output = io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
        import sys
        saved, sys.stdin = sys.stdin, io.StringIO(stdin)
        try:
            dev.main(list(argv), now=NOW)
        finally:
            sys.stdin = saved
    return output.getvalue()


class Plan(unittest.TestCase):
    def planned(self, previous, *extra, event='schedule', commit=COMMIT, orchard=ORCHARD, wanted=''):
        with tempfile.TemporaryDirectory() as directory:
            argv = ['plan', '--event', event, '--wanted', wanted, '--commit', commit, '--input', 'orchard=' + orchard,
                    *extra]
            if previous is not None:
                path = Path(directory) / 'latest.json'
                path.write_text(previous if isinstance(previous, str) else json.dumps(previous))
                argv += ['--previous', str(path)]
            else:
                argv += ['--previous', str(Path(directory) / 'missing.json')]
            return dict(line.split('=', 1) for line in run(*argv).splitlines())

    def last(self, **inputs):
        return json.loads(run('record', '--name', 'dev-20261115.0430', '--commit', COMMIT, '--run-id', '7',
                              *(part for name, value in inputs.items() for part in ('--input', f'{name}={value}'))))

    def test_a_scheduled_run_with_the_inputs_of_the_last_dev_build_builds_nothing(self):
        self.assertEqual(self.planned(self.last(orchard=ORCHARD)), {'dev': 'false', 'name': ''})

    def test_a_new_commit_here_or_a_new_orchard_dev_build_builds(self):
        last = self.last(orchard=ORCHARD)
        self.assertEqual(self.planned(last, commit=OTHER), {'dev': 'true', 'name': 'dev-20261116.0430'})
        self.assertEqual(self.planned(last, orchard='dev-20261116.0100'),
                         {'dev': 'true', 'name': 'dev-20261116.0430'})

    def test_no_or_an_unreadable_earlier_record_builds(self):
        for previous in (None, 'not json', {'schema': 1, 'name': 'x'}, {'inputs': 'none'}):
            with self.subTest(previous=previous):
                self.assertEqual(self.planned(previous)['dev'], 'true')

    def test_a_further_input_takes_part_in_the_comparison(self):
        packages = ('--input', 'packages=sha256:1111')
        # The first run with the new input builds once; after that only its change does.
        self.assertEqual(self.planned(self.last(orchard=ORCHARD), *packages)['dev'], 'true')
        last = self.last(orchard=ORCHARD, packages='sha256:1111')
        self.assertEqual(self.planned(last, *packages)['dev'], 'false')
        self.assertEqual(self.planned(last, '--input', 'packages=sha256:2222')['dev'], 'true')
        self.assertEqual(self.planned(last)['dev'], 'true')

    def test_a_dispatch_builds_only_when_it_asks_and_a_pull_request_never(self):
        last = self.last(orchard=ORCHARD)
        self.assertEqual(self.planned(last, event='workflow_dispatch', wanted='true')['dev'], 'true')
        self.assertEqual(self.planned(last, event='workflow_dispatch', wanted='false'), {'dev': 'false', 'name': ''})
        self.assertEqual(self.planned(None, event='pull_request', commit=OTHER)['dev'], 'false')

    def test_every_push_to_main_is_a_dev_build_even_with_unchanged_inputs(self):
        self.assertEqual(self.planned(self.last(orchard=ORCHARD), event='push'),
                         {'dev': 'true', 'name': 'dev-20261116.0430'})

    def test_the_record_names_what_the_dev_build_was_built_from(self):
        self.assertEqual(self.last(orchard=ORCHARD),
                         {'schema': 1, 'name': 'dev-20261115.0430', 'commit': COMMIT,
                          'built': '2026-11-16T04:30:05Z', 'run_id': 7,
                          'inputs': {'omarchy-a': COMMIT, 'orchard': ORCHARD}})

    def test_malformed_inputs_are_refused(self):
        for argv in (['--commit', 'main', '--input', 'orchard=x'], ['--commit', COMMIT, '--input', 'orchard'],
                     ['--commit', COMMIT, '--input', 'omarchy-a=x'], ['--commit', COMMIT, '--input', 'a=1', '--input', 'a=2']):
            with self.subTest(argv=argv), self.assertRaises(SystemExit):
                run('plan', '--event', 'schedule', *argv)


class Expired(unittest.TestCase):
    def test_old_dev_builds_go_but_never_the_newest_and_nothing_else(self):
        tags = ['v0.3.0', 'vpreview-43089136668', 'dev', 'nightly-20261101-' + 'a' * 12, 'dev-20261101.0100',
                'dev-20261109.0200', 'dev-20261114.0300']
        self.assertEqual(run('expired', '--keep-days', '7', stdin='\n'.join(tags)).split(), ['dev-20261101.0100'])
        self.assertEqual(run('expired', '--keep-days', '7', stdin='dev-20260101.0100'), '')


class Workflow(unittest.TestCase):
    """The workflow around it: only a dev build run publishes, only from main, and tags release as before."""
    def setUp(self):
        self.text = (ROOT / '.github/workflows/build.yml').read_text()

    def job(self, name):
        return re.search(r'^  ' + re.escape(name) + r':\n(.*?)(?=^  [\w-]+:\n|\Z)', self.text, re.M | re.S).group(1)

    def test_checked_hourly_and_decided_in_the_first_job(self):
        self.assertIn("    - cron: '23 * * * *'", self.text)
        # Main: one build running, only the newest waiting; pull requests cancel their older build.
        self.assertIn("concurrency:\n  group: build-${{ github.ref }}\n"
                      "  cancel-in-progress: ${{ github.event_name == 'pull_request' }}\n", self.text)
        plan = self.job('orchard')
        self.assertIn('ci/dev plan', plan)
        self.assertIn('--input "orchard=$ORCHARD_TAG"', plan)
        # The third input: the Orchard package repository's index, planned and recorded alike.
        self.assertIn('releases/download/repo-aarch64/orchard.db', plan)
        # A missing index fails the job: it is downloaded before it is hashed, never piped into the checksum.
        self.assertIn('-o orchard.db https://github.com/OrchardLinux/packages/releases/download/repo-aarch64/orchard.db\n', plan)
        self.assertIn('--input "packages=$PACKAGES"', plan)
        self.assertIn('--input "orchard=$ORCHARD_TAG" --input "packages=$PACKAGES" > assets/dev.json',
                      self.job('dev'))
        self.assertIn('PACKAGES: ${{ needs.orchard.outputs.packages }}', self.job('dev'))
        self.assertNotIn('needs:', plan)
        for name in ('artwork-check', 'artwork'):
            self.assertIn("    if: needs.orchard.outputs.release != '' || github.event_name == 'workflow_dispatch' || "
                          "needs.orchard.outputs.dev == 'true'\n", self.job(name), name)
        # The userspace job always builds the image, after the artwork: a push to main is a dev build.
        userspace = self.job('userspace')
        self.assertIn("needs.orchard.result == 'success' && needs.artwork.result == 'success'\n", userspace)
        self.assertIn("&& (needs.orchard.outputs.release != '' || github.event_name == 'workflow_dispatch' || "
                      "needs.orchard.outputs.dev == 'true') }}\n", userspace)

    def test_only_a_dev_build_run_on_main_publishes_and_the_pointer_installs_it(self):
        publish = self.job('dev')
        self.assertIn("    if: needs.orchard.outputs.dev == 'true' && github.ref == 'refs/heads/main'\n", publish)
        self.assertIn('needs: [orchard, test, userspace, userspace-armv7, publication]', publish)
        self.assertIn('sha256sum --check --strict SHA256SUMS', publish)
        self.assertIn('cp assets/dev.json pointer/latest.json', publish)
        self.assertIn('cp assets/install.sh pointer/', publish)
        self.assertEqual(publish.count('--prerelease --verify-tag --latest=false'), 2)
        self.assertIn('for pointer in dev nightly; do', publish)
        # The pointers move in place: Edge is never left without one (2026-12-20).
        pointers = publish[publish.index('for pointer in dev nightly; do'):publish.index('Remove dev builds older')]
        self.assertNotIn('gh release delete', pointers)
        self.assertNotIn('-X DELETE', pointers)
        self.assertIn('git/refs/tags/$pointer" -f sha="$GITHUB_SHA" -F force=true', pointers)
        self.assertIn('gh release upload "$pointer" pointer/* --clobber', pointers)
        # A run whose commit's workflows main has since changed cannot tag it (HTTP 403):
        # it publishes nothing, before any tag, and leaves the build to the newer run.
        superseded = publish.index('compare/$GITHUB_SHA...main')
        self.assertIn('select(startswith(".github/workflows/"))', publish)
        self.assertLess(superseded, publish.index('ci/dev record'))
        self.assertLess(superseded, publish.index('gh release delete'))
        self.assertEqual(self.text.count('contents: write'), 2)
        self.assertIn("    if: ${{ !cancelled() && needs.orchard.outputs.release != '' }}\n", self.job('release'))

    def test_a_push_to_main_publishes_the_full_dev_build(self):
        userspace = self.job('userspace')
        self.assertNotIn('IMAGE', userspace)
        self.assertNotIn('--tools-only', userspace)

    def test_no_job_publishes_to_pacman_nightly(self):
        # pacman-nightly is frozen at the package that moves its tablets to edge: no workflow
        # writes to it or removes it, so a tablet that updates late still gets that package.
        for workflow in sorted((ROOT / '.github/workflows').glob('*.y*ml')):
            text = workflow.read_text()
            self.assertNotIn('pacman-nightly', text, workflow.name)
            self.assertNotIn('nightly-repo', text, workflow.name)
        self.assertFalse((ROOT / 'ci/nightly-repo').exists())
        # The move itself stays in the package (package-install, channel-repository).
        self.assertIn('[omarchy-a-nightly]',
                      (ROOT / 'system/overlay/usr/lib/omarchy-a/channel-repository').read_text())
        self.assertIn('omarchy-a-nightly', (ROOT / 'system/overlay/usr/lib/omarchy-a/package-install').read_text())

    def test_the_package_version_is_read_where_git_has_the_history(self):
        plan = self.job('orchard')
        self.assertIn('fetch-depth: 0', plan)
        self.assertIn('python3 -m release.package --print-version', plan)
        self.assertIn('VERSION: ${{ needs.orchard.outputs.version }}', self.job('userspace'))

    def test_orchard_comes_from_its_published_release_not_from_a_checkout(self):
        dependencies = (ROOT / 'ci/dependencies').read_text()
        self.assertIn('"$base/orchard-source.tar.gz"', dependencies)
        # Only the tests, which follow orchard main, clone it.
        self.assertEqual(dependencies.count('git clone'), 1)
        self.assertIn('elif [[ -n "${ORCHARD_REF:-}" ]]; then\n'
                      '  # git removes what a failed clone left, so a try starts clean.\n  retry git clone', dependencies)
        self.assertEqual(self.text.count('ORCHARD_REF'), 1)
        self.assertIn('ORCHARD_REF: main', self.job('test'))
        # A build takes orchard's static tools for the root, and none of its kernels or loaders.
        self.assertIn('tool-components.tar.gz', dependencies)
        self.assertNotIn('-components.tar.gz"', dependencies)
        assets = self.job('userspace')
        for gone in ('orchard.inputs', '--orchard-release', 'hardware_run_id', 'orchard.manifests', 'OrchardLinux/orchard/releases/latest'):
            self.assertNotIn(gone, self.text)
        self.assertIn('--busybox "$tools/busybox"', assets)


class SnapshotRevision(unittest.TestCase):
    """The release names orchard's commit also when the snapshot is the published archive, unpacked."""
    def test_an_unpacked_archive_names_its_recorded_commit_and_never_the_repository_around_it(self):
        from release import snapshot
        # Below this checkout, as CI's .orchard is: its repository is not orchard's.
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as directory:
            root = Path(directory)
            self.assertIsNone(snapshot.revision(root))
            (root / '.source-commit').write_text(COMMIT + '\n')
            self.assertEqual(snapshot.revision(root), {'commit': COMMIT, 'modified': False})
            (root / '.source-commit').write_text('main\n')
            self.assertIsNone(snapshot.revision(root))

    def test_a_checkout_names_its_own_commit(self):
        from release import snapshot
        self.assertRegex(snapshot.revision(ROOT)['commit'], '^[0-9a-f]{40}$')


if __name__ == '__main__':
    unittest.main()
