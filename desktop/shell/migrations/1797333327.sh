echo "The side switch on silent no longer keeps the compositor busy"

# The side ring/silent switch reports its Mute key held down while it is on
# silent, and labwc repeats a held binding: it started /usr/bin/true about
# 20 times a second for as long as the switch stayed there. The binding now
# acts on the release, so nothing runs while the key is down. An existing
# ~/.config/labwc/rc.xml gets it where the binding is as shipped; labwc reads
# it at its next start, the next login.
rc="$HOME/.config/labwc/rc.xml"
[[ -f $rc ]] || exit 0
sed -E \
  -e '/<keybind key="XF86AudioMute" allowWhenLocked="yes">/{N;s#<keybind key="XF86AudioMute" allowWhenLocked="yes">(\n[[:space:]]*<action name="Execute" command="/usr/bin/true" />)#<keybind key="XF86AudioMute" allowWhenLocked="yes" onRelease="yes">\1#;}' \
  "$rc" > "$rc.new"
if cmp -s -- "$rc" "$rc.new"; then
  rm -f -- "$rc.new"
else
  mv -- "$rc.new" "$rc"
fi
