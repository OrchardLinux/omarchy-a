echo "The volume and Mute keys act at once, from omarchy-powerd"

# labwc ran omarchy-volume for the volume and Mute keys. omarchy-powerd now
# reads those keys itself and changes the volume on the press; labwc only keeps
# them from the focused app and the lock screen. Left as they were, both would
# act on every press. An existing ~/.config/labwc/rc.xml gets the swallowing
# bindings where they are as shipped; labwc reads it at its next start, the
# next login.
rc="$HOME/.config/labwc/rc.xml"
if [[ -f $rc ]] && grep -Eq 'command="omarchy-volume (raise|lower|mute-key|mute-toggle)"' "$rc"; then
  true='<action name="Execute" command="/usr/bin/true" />'
  sed -E \
    -e '/<keybind key="XF86AudioRaiseVolume" allowWhenLocked="yes">/{n;s#<action name="Execute" command="omarchy-volume raise" />#'"$true"'#;}' \
    -e '/<keybind key="XF86AudioLowerVolume" allowWhenLocked="yes">/{n;s#<action name="Execute" command="omarchy-volume lower" />#'"$true"'#;}' \
    -e '/<keybind key="XF86AudioMute" allowWhenLocked="yes">/{n;s#<action name="Execute" command="omarchy-volume mute-(key|toggle)" />#'"$true"'#;}' \
    "$rc" > "$rc.new"
  mv -- "$rc.new" "$rc"
fi
