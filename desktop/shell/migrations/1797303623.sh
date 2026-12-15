echo "About names the system Omarchy A, with its version and channel"

# The OS lines of About (fastfetch) said "Omarchy for iPad · Community
# Preview" and "iPad hardware demo" on every tablet and phone; they show
# "Omarchy A <version>" and the package channel now, as upstream's show
# Omarchy's version and channel. An existing ~/.config/fastfetch/config.jsonc
# gets them where the lines are as shipped.
config="$HOME/.config/fastfetch/config.jsonc"
[[ -f $config ]] || exit 0
grep -Eq "iPad hardware demo|Community Preview" "$config" || exit 0
python3 - "$config" <<'PY'
import os, re, sys
path = sys.argv[1]
text = open(path).read()
new = text.replace('''"text": "printf 'Omarchy for iPad · Community Preview'"''',
                   '''"text": "version=$(omarchy-version) && echo \\"Omarchy A $version\\""''')
demo = re.compile(r'''\n[ \t]*\{[^{}]*"text": "printf 'iPad hardware demo'"[^{}]*\},''')
if demo.search(new):
    new = demo.sub('', new, count=1)
    new = re.sub(r'("key": "│ ├󰔫",\s*"keyColor": "blue",\s*"text": )"omarchy-version"',
                 r'\1"omarchy-channel-current"', new, count=1)
if new != text:
    open(path + '.new', 'w').write(new)
    os.replace(path + '.new', path)
PY
