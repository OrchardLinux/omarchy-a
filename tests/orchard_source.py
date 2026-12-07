"""Make orchard importable for the tests that test against it.

CI installs orchard main into the test environment (ci/dependencies). Elsewhere
the tests take orchard's src/ from ORCHARD_SRC, or from an orchard checkout
beside this one: beside this checkout or, for a worktree, beside the main
checkout it belongs to (~/projects/OrchardLinux/orchard).
"""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys

PROJECT = Path(__file__).resolve().parents[1]


def _candidates():
    if os.environ.get('ORCHARD_SRC'):
        yield Path(os.environ['ORCHARD_SRC'])
    yield PROJECT.parent / 'orchard/src'
    try:
        common = subprocess.run(['git', '-C', str(PROJECT), 'rev-parse', '--path-format=absolute', '--git-common-dir'],
                                capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        common = ''
    if common:
        yield Path(common).parent.parent / 'orchard/src'


if importlib.util.find_spec('orchard') is None:
    for source in _candidates():
        if (source / 'orchard/__init__.py').is_file():
            sys.path.insert(0, str(source))
            # Commands the tests start find it too.
            os.environ['PYTHONPATH'] = os.pathsep.join(filter(None, (str(source), os.environ.get('PYTHONPATH'))))
            break
    else:
        raise ImportError('orchard not found: set ORCHARD_SRC to an orchard checkout\'s src/, '
                          'or put an orchard checkout beside this one')
