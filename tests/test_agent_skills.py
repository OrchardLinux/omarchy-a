"""Omarchy A's agent skills: shipped in the package where upstream's linker
looks, linked for every user by a migration, and the omarchy-a-app example
working as the skill says."""
from pathlib import Path
import shutil
import subprocess
import unittest

from package_tree import PROJECT, tree

SKILLS = PROJECT / 'desktop/shell/default/agents/skills'
MIGRATIONS = PROJECT / 'desktop/shell/migrations'


def frontmatter(skill):
    text = (skill / 'SKILL.md').read_text()
    head = text.split('---\n')[1]
    return dict(line.split(': ', 1) for line in head.splitlines() if ': ' in line)


class AgentSkills(unittest.TestCase):
    def test_each_skill_names_itself_and_says_when_to_use_it(self):
        skills = sorted(path for path in SKILLS.iterdir() if path.is_dir())
        self.assertIn(SKILLS / 'omarchy-a-app', skills)
        for skill in skills:
            fields = frontmatter(skill)
            self.assertEqual(fields.get('name'), skill.name, skill)
            self.assertGreater(len(fields.get('description', '')), 80, skill)

    @unittest.skipUnless(shutil.which('bash'), 'bash runs desktop/install-tree')
    def test_the_package_ships_them_where_the_linker_looks(self):
        # omarchy-agent-skills-link reads $OMARCHY_PATH/default/agents/skills.
        shipped = tree() / 'usr/share/omarchy/default/agents/skills/omarchy-a-app'
        self.assertTrue((shipped / 'SKILL.md').is_file())
        for path in ('src/Main.qml', 'src/Rules.js', 'bin/install', 'tests/rules_test.qml'):
            self.assertTrue((shipped / 'example' / path).is_file(), path)

    def test_a_migration_links_them_for_every_user(self):
        # Migrations run at each login, a new user's first one included.
        linking = [path.name for path in MIGRATIONS.glob('*.sh')
                   if 'omarchy-agent-skills-link' in path.read_text()]
        self.assertEqual(len(linking), 1, linking)

    def test_the_skill_points_at_the_example_it_ships(self):
        text = (SKILLS / 'omarchy-a-app/SKILL.md').read_text()
        self.assertIn('`example/` beside this file', text)
        # Nothing from one person's machine.
        for private in ('/home/tablet', 'n61-input', '~/Work'):
            self.assertNotIn(private, text)
        self.assertIn('QT_QUICK_BACKEND=software', (SKILLS / 'omarchy-a-app/example/bin/install').read_text())


class ExampleRules(unittest.TestCase):
    example = SKILLS / 'omarchy-a-app/example'

    @unittest.skipUnless(shutil.which('node'), 'the example rules test with node here')
    def test_the_examples_rules_hold_under_node(self):
        result = subprocess.run(['node', str(self.example / 'tests/rules.test.js')],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('FAIL', result.stdout)


if __name__ == '__main__':
    unittest.main()
