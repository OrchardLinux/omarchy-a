"""ci/release: a version heading merged to main, a pushed tag or a new orchard release is a release."""
import contextlib
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import io
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
loader = SourceFileLoader('ci_release', str(ROOT / 'ci/release'))
release = module_from_spec(spec_from_loader('ci_release', loader))
loader.exec_module(release)

MAIN = 'refs/heads/main'
TAGS = {'v0.4.1', 'v0.4.2', 'nightly', 'vpreview-1'}
RELEASED = """# Changelog

## Unreleased

### Desktop

- Something new.

## [0.4.2] - 2026-11-30

Built on orchard 0.3.16.

- Something.
"""
VERSIONED = RELEASED.replace('## Unreleased\n', '## Unreleased\n\n## [0.4.3] - 2026-12-01\n', 1)


class Plan(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.changelog = Path(directory.name) / 'CHANGELOG.md'

    def plan(self, text, event='push', ref=MAIN, tags=TAGS, **orchard):
        self.changelog.write_text(text)
        return release.plan(event, ref, tags, self.changelog, **orchard)[:2]

    def test_a_new_version_heading_on_main_is_released(self):
        self.assertEqual(self.plan(VERSIONED), ('v0.4.3', 'changelog'))
        self.assertEqual(self.plan(VERSIONED, event='schedule'), ('v0.4.3', 'changelog'))

    def test_a_released_version_on_main_is_no_release(self):
        self.assertEqual(self.plan(RELEASED), ('', ''))

    def test_pull_requests_and_branches_never_release(self):
        self.assertEqual(self.plan(VERSIONED, event='pull_request', ref='refs/pull/1/merge'), ('', ''))
        self.assertEqual(self.plan(VERSIONED, event='workflow_dispatch', ref='refs/heads/topic'), ('', ''))

    def test_a_version_not_newer_than_the_last_release_fails_already_on_its_pull_request(self):
        older = RELEASED.replace('## Unreleased\n', '## Unreleased\n\n## [0.4.0.1] - 2026-12-01\n\n- x\n', 1)
        with self.assertRaisesRegex(ValueError, 'released already'):
            self.plan(older, event='pull_request', ref='refs/pull/1/merge')

    def test_a_version_without_notes_fails(self):
        empty = RELEASED.replace('## Unreleased\n\n### Desktop\n\n- Something new.\n', '## [0.4.3] - 2026-12-01\n', 1)
        with self.assertRaisesRegex(ValueError, 'no notes'):
            self.plan(empty)

    def test_a_pushed_tag_is_its_release_and_needs_notes(self):
        self.assertEqual(self.plan(RELEASED, ref='refs/tags/v0.4.2'), ('v0.4.2', 'tag'))
        with self.assertRaisesRegex(ValueError, 'no notes'):
            self.plan(RELEASED, ref='refs/tags/v0.9.0')

    def test_a_new_orchard_release_cuts_the_next_patch_release(self):
        orchard = {'orchard_latest': 'v0.3.17', 'orchard_released': 'v0.3.16'}
        self.assertEqual(self.plan(RELEASED, event='workflow_dispatch', wake=True, **orchard), ('v0.4.3', 'orchard'))
        self.assertEqual(self.plan(RELEASED, event='schedule', **orchard), ('v0.4.3', 'orchard'))
        # Only when asked: a push or a plain dispatch does not look at orchard.
        self.assertEqual(self.plan(RELEASED, **orchard), ('', ''))
        self.assertEqual(self.plan(RELEASED, event='workflow_dispatch', **orchard), ('', ''))

    def test_an_orchard_release_already_built_on_or_unknown_is_no_release(self):
        self.assertEqual(self.plan(RELEASED, event='schedule', orchard_latest='v0.3.16', orchard_released='v0.3.16'),
                         ('', ''))
        self.assertEqual(self.plan(RELEASED, event='schedule', orchard_latest='v0.3.17', orchard_released=''), ('', ''))

    def test_a_pending_version_heading_wins_over_an_orchard_release(self):
        self.assertEqual(self.plan(VERSIONED, event='schedule', orchard_latest='v0.3.17', orchard_released='v0.3.16'),
                         ('v0.4.3', 'changelog'))


class Notes(unittest.TestCase):
    def notes(self, text, tag, orchard='v0.3.17'):
        with tempfile.TemporaryDirectory() as directory:
            changelog = Path(directory) / 'CHANGELOG.md'
            changelog.write_text(text)
            return release.notes(changelog, tag, orchard)

    def test_a_version_section_keeps_its_orchard_line(self):
        self.assertEqual(self.notes(RELEASED, 'v0.4.2'), 'Built on orchard 0.3.16.\n\n- Something.')

    def test_a_section_without_an_orchard_line_gets_one(self):
        self.assertTrue(self.notes(VERSIONED.replace('## [0.4.3] - 2026-12-01\n', '## [0.4.3] - 2026-12-01\n\n- New.\n'),
                                   'v0.4.3').startswith('Built on orchard 0.3.17.\n\n- New.'))

    def test_an_orchard_release_names_it_and_what_main_adds(self):
        self.assertEqual(self.notes(RELEASED, 'v0.4.3'), 'Built on orchard 0.3.17.\n\n### Desktop\n\n- Something new.')


class Command(unittest.TestCase):
    def test_plan_prints_step_outputs_and_built_on_reads_release_toml(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            (directory / 'CHANGELOG.md').write_text(VERSIONED)
            (directory / 'tags').write_text('\n'.join(sorted(TAGS)))
            (directory / 'release.toml').write_text(
                '"url" = "https://github.com/OrchardLinux/orchard/releases/download/v0.3.16/m1n1.bin"\n'
                '"url" = "https://github.com/OrchardLinux/orchard/releases/download/v0.3.16/pongo.bin"\n')
            output = io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(release.main(['plan', '--event', 'push', '--ref', MAIN,
                                               '--tags', str(directory / 'tags'),
                                               '--changelog', str(directory / 'CHANGELOG.md')]), 0)
                self.assertEqual(release.main(['built-on', str(directory / 'release.toml')]), 0)
            self.assertEqual(output.getvalue().splitlines(), ['release=v0.4.3', 'kind=changelog', 'v0.3.16'])


if __name__ == '__main__':
    unittest.main()
