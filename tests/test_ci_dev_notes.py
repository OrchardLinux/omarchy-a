"""ci/dev-notes: a dev build's notes are the CHANGELOG entries new since the previous dev build."""
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
loader = SourceFileLoader('ci_dev_notes', str(ROOT / 'ci/dev-notes'))
dev_notes = module_from_spec(spec_from_loader('ci_dev_notes', loader))
loader.exec_module(dev_notes)

HEAD = '# Changelog\n\nAdd an entry under **Unreleased**.\n\n'
OLD = HEAD + '''## Unreleased

### iPhone

- The iPhone 8 sleeps.
- Wi-Fi comes up faster on the
  iPhone X.

## [0.4.5] - 2026-12-15

- An older entry.
'''


class DevNotes(unittest.TestCase):
    def test_only_entries_new_since_the_previous_build(self):
        new = OLD.replace('- The iPhone 8 sleeps.\n', '- The iPhone 8 sleeps.\n- The iPhone 7 charges.\n  - Also at 2 A.\n')
        new = new.replace('## [0.4.5]', '### iPad\n\n- The iPad 6 has sound.\n\n## [0.4.5]')
        self.assertEqual(dev_notes.notes(OLD, new, 'dev-20261227.1716'),
                         'New in this dev build since dev-20261227.1716:\n\n### iPhone\n\n'
                         '- The iPhone 7 charges.\n  - Also at 2 A.\n\n### iPad\n\n- The iPad 6 has sound.\n')

    def test_rewrapped_or_moved_entries_are_not_new(self):
        new = OLD.replace('Wi-Fi comes up faster on the\n  iPhone X.', 'Wi-Fi comes up\n  faster on the iPhone X.')
        new = new.replace('### iPhone', '### Phones')
        self.assertEqual(dev_notes.notes(OLD, new, 'dev-1'), 'Nothing new for users since dev-1: no changelog entry was added.\n')

    def test_a_reworded_entry_is_new(self):
        new = OLD.replace('The iPhone 8 sleeps.', 'The iPhone 8 sleeps and wakes.')
        self.assertIn('- The iPhone 8 sleeps and wakes.', dev_notes.notes(OLD, new))

    def test_a_release_since_then_is_named(self):
        new = OLD.replace('## Unreleased', '## [0.4.6] - 2026-12-28')
        self.assertEqual(dev_notes.notes(OLD, new, 'dev-1', 'OrchardLinux/omarchy-a'),
                         'This dev build is also the release [v0.4.6](https://github.com/OrchardLinux/omarchy-a/releases/tag/v0.4.6): '
                         'its notes list what it brings.\n')

    def test_entries_released_meanwhile_are_not_repeated(self):
        new = OLD.replace('## Unreleased', '## Unreleased\n\n- The iPad 7 boots.\n\n## [0.4.6] - 2026-12-28')
        notes = dev_notes.notes(OLD, new, 'dev-1', 'OrchardLinux/omarchy-a')
        self.assertIn('release [v0.4.6]', notes)
        self.assertIn('- The iPad 7 boots.', notes)
        self.assertNotIn('iPhone 8', notes)

    def test_paragraphs_and_points_are_entries(self):
        lines = ['Some prose', 'on two lines.', '', '- A point', '', '  still the point.', 'Lazy line.', '', 'Prose again.']
        self.assertEqual([entry for _, entry in dev_notes.entries(lines)],
                         ['Some prose\non two lines.', '- A point\n\n  still the point.\nLazy line.', 'Prose again.'])

    def test_no_previous_build_lists_all_of_unreleased(self):
        notes = dev_notes.notes('', OLD)
        self.assertTrue(notes.startswith('In this dev build, not released yet:\n\n### iPhone\n\n- The iPhone 8 sleeps.\n'))
        self.assertNotIn('older entry', notes)
        self.assertNotIn('release', notes.split(':', 1)[1])

    def test_other_sources_that_moved_are_named(self):
        old = {'commit': 'a' * 40, 'sources': {'linux': 'b' * 40, 'm1n1': 'c' * 40, 'orchard': 'a' * 40}}
        new = {'commit': 'd' * 40, 'sources': {'linux': 'e' * 40, 'm1n1': 'c' * 40, 'orchard': 'd' * 40}}
        self.assertEqual(dev_notes.notes(OLD, OLD, 'dev-1', previous_record=old, record=new),
                         'Built from newer linux (eeeeeeeeeeee).\nNothing new for users since dev-1: no changelog entry was added.\n')

    def test_the_dev_build_publishes_these_notes(self):
        workflow = (ROOT / '.github/workflows/build.yml').read_text()
        dev = workflow[workflow.index('\n  dev:\n'):]
        self.assertIn('source/ci/dev-notes --previous previous/CHANGELOG.md --changelog source/CHANGELOG.md', dev)
        self.assertIn('--notes-file notes.md', dev)
        # The previous build is the one the pointer names, read before the pointer moves.
        self.assertLess(dev.index('gh release download dev --pattern latest.json'), dev.index('for pointer in dev nightly'))


if __name__ == '__main__':
    unittest.main()
