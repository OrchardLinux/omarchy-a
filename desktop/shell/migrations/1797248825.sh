echo "Swiping in from the left screen edge goes back, from the right edge forward"

# labwc's 0022 runs leftSwipeCommand and rightSwipeCommand for a swipe in from
# the left and right edges; the shipped rc.xml sends Alt+Left and Alt+Right
# there. An existing ~/.config/labwc/rc.xml gets both in its <touch> element,
# unless it sets either one itself or has no <touch> element; labwc reads it
# again at once.
rc="$HOME/.config/labwc/rc.xml"
[[ -f $rc ]] && grep -q '<touch[[:space:]/>]' "$rc" || exit 0
grep -Eq 'leftSwipeCommand|rightSwipeCommand' "$rc" && exit 0
python3 - "$rc" <<'PY'
import os, re, sys
path = sys.argv[1]
text = open(path).read()
wtype = '/usr/libexec/omarchy-wtype'
added = (f'\n    leftSwipeCommand="{wtype} -M alt -k Left -m alt"'
         f'\n    rightSwipeCommand="{wtype} -M alt -k Right -m alt"')
new = re.sub(r'(<touch\b[^>]*?)(\s*/?>)', lambda m: m.group(1) + added + m.group(2), text, count=1)
if new != text:
    open(path + '.new', 'w').write(new)
    os.replace(path + '.new', path)
PY
labwc=${LABWC_PID:-$(pgrep -u "$(id -u)" -x labwc | head -1 || true)}
[[ -z $labwc ]] || kill -HUP "$labwc"
