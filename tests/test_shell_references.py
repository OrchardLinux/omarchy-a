"""Every name a shell QML or JS file reaches for is there.

No test loads the shell's QML, so a component that names something it no
longer imports (a qualifier whose import a rework dropped, a file that moved,
an id or shell member that was removed) only fails on a device: the
component does not load and whatever opens it does nothing. These checks read
the files the way QML resolves them, without Qt, and fail on such a name.

What they check, over desktop/shell/shell:
- every relative import path and every qs.* module directory exists;
- every qmldir entry and every JS `.import` names a file that exists;
- a qualifier the shell itself defines (`import "..." as Q`) or a type the
  shell itself has (a .qml file) is used only where the file imports it;
- `Q.Type` with Q a directory import names a component of that directory;
- `Q.name` with Q a JS import names a function or variable of that file;
- `x.member` with x a lower-case name is something the file declares, an
  id or a known QML/JS name (an id a rework removed fails here);
- every `shell.X` / `rootShell.X` member exists in shell.qml.
"""
from pathlib import Path
import functools
import re
import tempfile
import unittest

SHELL = Path(__file__).resolve().parents[1] / 'desktop/shell/shell'

IMPORT = re.compile(r'^\s*import\s+(?:"([^"]+)"|([\w.]+))(?:\s+[\d.]+)?(?:\s+as\s+(\w+))?', re.M)
JS_IMPORT = re.compile(r'^\s*\.import\s+"([^"]+)"\s+as\s+(\w+)', re.M)
# A slash after one of these starts a regular expression, not a division.
REGEX_BEFORE = re.compile(r'(?:^|[(,=:\[!&|?{};+\-*%<>~^]|\breturn)\s*$')
QMLDIR_KEYWORDS = {'module', 'plugin', 'classname', 'typeinfo', 'depends', 'import',
                   'designersupported', 'optional', 'default', 'linktarget', 'prefer'}

# Lower-case names QML and JavaScript provide without a declaration: the
# globals, a delegate's context and the parameters Qt's signals pass.
GLOBAL_NAMES = set('''
  parent this console arguments model modelData index Qt Math JSON
  mouse wheel event drag point eventPoint touchPoints gesture key
  undefined null true false window globalThis
'''.split())
# Grouped and attached properties of Qt's own types (anchors.fill, font.bold).
QT_GROUPS = set('''
  anchors font border easing layer axis target transform contentItem
  background implicit palette icon label indicator handle header footer
  section delegate extra visualParent leftPadding topPadding
  ScrollBar ListView GridView Drag Keys Layout
  centroid point eventPoint translation xAxis yAxis rect childrenRect
  surfaceFormat
'''.split())
# Qt and Quickshell names that some shell file also uses as an import
# qualifier: in a file that imports their module they are Qt's.
QT_SHADOWED = {
    'Layout': 'QtQuick.Layouts',
    'Bluetooth': 'Quickshell.Bluetooth',
    'Status': 'Quickshell.Services.SystemTray',
}


def strip(text):
    """Text without comments, and strings and regular expressions emptied.

    Line breaks stay, so line numbers still match the file.
    """
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if text.startswith('//', i):
            j = text.find('\n', i)
            i = n if j < 0 else j
        elif text.startswith('/*', i):
            j = text.find('*/', i + 2)
            j = n if j < 0 else j + 2
            out.append('\n' * text.count('\n', i, j))
            i = j
        elif c in '"\'`' or (c == '/' and REGEX_BEFORE.search(''.join(out[-40:]))):
            j, in_class = i + 1, False
            while j < n and text[j] != '\n' and (text[j] != c or in_class):
                if text[j] == '\\':
                    j += 1
                elif c == '/' and text[j] in '[]':
                    in_class = text[j] == '['
                j += 1
            if c == '`':  # a template literal may span lines
                j = text.find('`', i + 1)
                j = n if j < 0 else j
            out.append(c + '\n' * text.count('\n', i, j) + c)
            i = j + 1
        else:
            out.append(c)
            i += 1
    return ''.join(out)


def components(directory):
    """The component names a directory gives: its .qml files and qmldir entries."""
    names = {p.stem for p in directory.glob('*.qml')}
    qmldir = directory / 'qmldir'
    if qmldir.exists():
        for line in qmldir.read_text().splitlines():
            parts = line.split()
            if not parts or parts[0] in QMLDIR_KEYWORDS or parts[0].startswith('#'):
                continue
            if parts[0] in ('singleton', 'internal'):
                parts = parts[1:]
            if parts:
                names.add(parts[0])
    return names


def js_names(path):
    """The functions and variables a JS file defines, and what it imports."""
    text = strip(path.read_text())
    names = set(re.findall(r'^\s*function\s+(\w+)', text, re.M))
    for decl in re.findall(r'^\s*(?:var|let|const)\s+([^;\n]+)', text, re.M):
        names.update(re.findall(r'(?:^|,)\s*(\w+)\s*(?==|,|$)', decl))
    names.update(name for _, name in JS_IMPORT.findall(path.read_text()))
    return names


def declared(text):
    """Every lower-case name a QML file declares, in its objects or its JavaScript."""
    names = set(re.findall(r'\bid\s*:\s*(\w+)', text))
    names.update(re.findall(r'\bproperty\s+[\w.<>]+\s+(\w+)', text))
    names.update(re.findall(r'\b(?:function|signal)\s+(\w+)', text))
    names.update(re.findall(r'\b(?:var|let|const)\s+(\w+)', text))
    for group in re.findall(r'\b(?:var|let|const)\s+[{\[]([^}\]]*)[}\]]', text):
        names.update(re.findall(r'\w+', group))
    names.update(re.findall(r'\bfor\s*\(\s*(?:var|let|const)?\s*(\w+)\s+(?:in|of)\b', text))
    names.update(re.findall(r'\bcatch\s*\(\s*(\w+)', text))
    names.update(re.findall(r'\b(\w+)\s*=>', text))
    for params in re.findall(r'\bfunction\s*\w*\s*\(([^)]*)\)', text):
        names.update(re.findall(r'\w+', params))
    for params in re.findall(r'\(([^()]*)\)\s*=>', text):
        names.update(re.findall(r'\w+', params))
    for params in re.findall(r'\bsignal\s+\w+\s*\(([^)]*)\)', text):
        names.update(re.findall(r'(\w+)\s*(?:,|$)', params))
    return names


def without_ids(text):
    return re.sub(r'\bid\s*:\s*\w+', '', text)


class Tree:
    def __init__(self, root):
        root = self.root = root.resolve()
        self.qml = sorted(root.rglob('*.qml'))
        self.js = sorted(root.rglob('*.js'))
        self.texts = {p: p.read_text() for p in self.qml}
        # The body without comments, strings and import lines (kept blank,
        # for line numbers).
        self.bodies = {p: IMPORT.sub('', strip(t)) for p, t in self.texts.items()}
        self.components = functools.lru_cache(None)(components)
        self.js_names = functools.lru_cache(None)(js_names)
        # Names the shell defines, which a file must import to use: the
        # components of its qs.* modules (Style, Color, the Ui kit) and every
        # qualifier it gives a relative import. Other components are found in
        # the file's own directory, and their names can be Qt's too.
        self.module_types = set().union(*(self.components(q.parent) for q in root.rglob('qmldir')))
        self.local_qualifiers = {q for t in self.texts.values()
                                 for path, _, q in IMPORT.findall(t) if path and q}
        # A property, function or variable of any shell file: QML finds a
        # name through the objects a component is created in and the types
        # it extends, so another file may give it. An id is found only in
        # its own file (that is how the shell uses them), so a reference to
        # an id that was removed fails.
        self.properties = set().union(*(declared(without_ids(b)) for b in self.bodies.values()))
        shell = self.bodies[root / 'shell.qml']
        self.shell_members = declared(without_ids(shell))
        self.shell_members |= {'on' + m[0].upper() + m[1:] for m in self.shell_members}
        # ShellRoot's own members, which Quickshell gives.
        self.shell_members |= {'settings', 'children', 'data', 'objectName', 'destroy', 'toString'}

    def rel(self, path):
        return str(path.relative_to(self.root))

    def problems(self):
        out = []
        for path in self.qml:
            out += self.file_problems(path)
        for path in self.js:
            for target, _ in JS_IMPORT.findall(path.read_text()):
                if not (path.parent / target).exists():
                    out.append(f'{self.rel(path)}: .import "{target}" does not exist')
        for qmldir in sorted(self.root.rglob('qmldir')):
            for line in qmldir.read_text().splitlines():
                parts = line.split()
                if parts and parts[-1].endswith(('.qml', '.js')) and not (qmldir.parent / parts[-1]).exists():
                    out.append(f'{self.rel(qmldir)}: {parts[-1]} does not exist')
        return out

    def imports(self, path, out):
        """The file's qualifiers (a path, or None for Qt's), the components
        it can name unqualified, and the Qt and Quickshell modules it imports."""
        types = self.components(path.parent) | set(re.findall(r'\bcomponent\s+(\w+)', self.bodies[path]))
        qualifiers, modules = {}, set()
        for rel_path, module, qualifier in IMPORT.findall(self.texts[path]):
            if rel_path:
                target = (path.parent / rel_path).resolve()
                if not target.exists():
                    out.append(f'{self.rel(path)}: import "{rel_path}" does not exist')
                    continue
            elif module.startswith('qs.'):
                target = self.root.joinpath(*module.split('.')[1:])
                if not target.is_dir():
                    out.append(f'{self.rel(path)}: import {module} does not exist')
                    continue
            else:
                modules.add(module)
                if qualifier:
                    qualifiers[qualifier] = None
                continue
            if qualifier:
                qualifiers[qualifier] = target
            elif target.is_dir():
                types |= self.components(target)
        return qualifiers, types, modules

    def file_problems(self, path):
        out = []
        body = self.bodies[path]
        where = lambda m: f'{self.rel(path)}:{body.count(chr(10), 0, m.start()) + 1}'
        qualifiers, types, modules = self.imports(path, out)
        local = declared(body)

        # Q.member with a capital Q: a qualifier, a singleton or an enum.
        for m in re.finditer(r'(?<![\w.$])([A-Z]\w*)\.(\w+)', body):
            q, member = m.groups()
            if q in qualifiers:
                target = qualifiers[q]
                if target is None:
                    continue
                if target.is_dir() and member[0].isupper() and member not in self.components(target):
                    out.append(f'{where(m)}: {q}.{member}: no {member} in {self.rel(target)}')
                elif target.suffix == '.js' and member not in self.js_names(target):
                    out.append(f'{where(m)}: {q}.{member}: not defined in {self.rel(target)}')
            elif q in types or q in local or QT_SHADOWED.get(q) in modules:
                continue
            elif q in self.local_qualifiers or q in self.module_types:
                out.append(f'{where(m)}: {q}.{member}: {q} is not imported here')
        # Q.Type { and property Q.Type: only an import gives a qualified type.
        for m in re.finditer(r'(?<![\w.$])([A-Z]\w*)\.([A-Z]\w*)\s*\{|\bproperty\s+([A-Z]\w*)\.\w+', body):
            q = m.group(1) or m.group(3)
            if q not in qualifiers:
                out.append(f'{where(m)}: {q}.{m.group(2) or ""}: {q} is not imported here')
        # Type { with a type of the shell's modules.
        for m in re.finditer(r'(?<![\w.$])([A-Z]\w*)\s*\{', body):
            t = m.group(1)
            if t in self.module_types and t not in types and t not in qualifiers:
                out.append(f'{where(m)}: {t} is not imported here')

        # x.member with a lower-case x: something declared, or Qt's.
        known = local | self.properties | GLOBAL_NAMES | QT_GROUPS
        # Plugins get an API object as `shell` (shellApi in shell.qml), not
        # the shell itself; rootShell is always the shell.
        core = not self.rel(path).startswith('plugins/')
        for m in re.finditer(r'(?<![\w.$/])([a-z_]\w*)\s*\.\s*([A-Za-z_]\w*)', body):
            name, member = m.groups()
            if name not in known:
                out.append(f'{where(m)}: {name}.{member}: {name} is not declared')
            if (name == 'rootShell' or name == 'shell' and core) and member not in self.shell_members:
                out.append(f'{where(m)}: {name}.{member}: shell.qml has no {member}')
        return out


class ShellReferences(unittest.TestCase):
    def test_every_reference_in_the_shell_resolves(self):
        problems = Tree(SHELL).problems()
        self.assertEqual(problems, [], '\n' + '\n'.join(problems))


class CheckFindsBreaks(unittest.TestCase):
    """The check itself: each kind of break in a small tree is found."""

    BASE = {
        'shell.qml': 'import QtQuick\nimport qs.Commons\nimport "panels/power" as PowerPanel\n'
                     'Item {\n  id: shell\n  property var bar: null\n  function toggle() {}\n'
                     '  PowerPanel.Status { id: battery }\n  width: Style.space + battery.level\n}\n',
        'Commons/qmldir': 'module qs.Commons\nsingleton Style 1.0 Style.qml\n',
        'Commons/Style.qml': 'pragma Singleton\nimport QtQuick\nQtObject { property int space: 4 }\n',
        'panels/power/Status.qml': 'import QtQuick\nimport "Model.js" as Model\n'
                                   'Item { property int level: Model.level() }\n',
        'panels/power/Model.js': 'function level() { return 1 }\n',
        'panels/power/Row.qml': 'import QtQuick\nItem { property var shell: null\n'
                                '  Component.onCompleted: shell.toggle() }\n',
    }

    def problems(self, **changes):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = dict(self.BASE)
            files.update({k.replace('__', '/').replace('_dot_', '.'): v for k, v in changes.items()})
            for name, text in files.items():
                if text is None:
                    continue
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text)
            return Tree(root).problems()

    def test_the_base_tree_is_clean(self):
        self.assertEqual(self.problems(), [])

    def test_a_dropped_qualifier_import(self):
        shell = self.BASE['shell.qml'].replace('import "panels/power" as PowerPanel\n', '')
        self.assertTrue(any('PowerPanel' in p for p in self.problems(shell_dot_qml=shell)))

    def test_a_dropped_module_import(self):
        shell = self.BASE['shell.qml'].replace('import qs.Commons\n', '')
        self.assertTrue(any('Style.space: Style is not imported' in p for p in self.problems(shell_dot_qml=shell)))

    def test_a_missing_import_path_and_component(self):
        self.assertTrue(any('import "panels/power" does not exist' in p
                            for p in self.problems(panels__power__Status_dot_qml=None, panels__power__Model_dot_js=None,
                                                   panels__power__Row_dot_qml=None)))
        self.assertTrue(any('no Status in panels/power' in p for p in self.problems(panels__power__Status_dot_qml=None)))

    def test_a_missing_js_function(self):
        self.assertTrue(any('Model.level: not defined' in p
                            for p in self.problems(panels__power__Model_dot_js='function other() {}\n')))

    def test_a_qmldir_entry_without_its_file(self):
        self.assertTrue(any('Style.qml does not exist' in p for p in self.problems(Commons__Style_dot_qml=None)))

    def test_a_removed_id(self):
        shell = self.BASE['shell.qml'].replace('id: battery', 'id: cell')
        self.assertTrue(any('battery.level: battery is not declared' in p for p in self.problems(shell_dot_qml=shell)))

    def test_a_removed_shell_member(self):
        shell = self.BASE['shell.qml'].replace('  function toggle() {}\n', '')
        self.assertTrue(any('shell.qml has no toggle' in p for p in self.problems(shell_dot_qml=shell)))

    def test_a_js_import_without_its_file(self):
        self.assertTrue(any('.import "Gone.js" does not exist' in p
                            for p in self.problems(panels__power__Model_dot_js='.import "Gone.js" as Gone\nfunction level() {}\n')))


if __name__ == '__main__':
    for problem in Tree(SHELL).problems():
        print(problem)
