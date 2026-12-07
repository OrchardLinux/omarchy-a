echo "A swipe up from the bottom goes on through the overview to the home screen; Super+Space opens its search"

# labwc's 0014: swiped on past the overview the windows shrink on and go,
# leaving the home screen; the launcher no longer takes over there, and the
# two settings that named it (and its follower socket) are gone. Super+Space
# opens the home screen's search on a touch screen (the launcher elsewhere).
rc="$HOME/.config/labwc/rc.xml"
[[ -f $rc ]] || exit 0
changed=0
if grep -q 'bottomSwipeFar' "$rc"; then
  sed -e '/^[[:space:]]*bottomSwipeFarCommand="[^"]*"[[:space:]]*$/d' \
    -e '/^[[:space:]]*bottomSwipeFarSocket="[^"]*"[[:space:]]*$/d' "$rc" > "$rc.new"
  mv -- "$rc.new" "$rc"
  changed=1
fi
if grep -q '<keybind key="W-space">' "$rc"; then
  awk '/<keybind key="W-space">/ { inside = 1 }
    inside && /omarchy-shell omarchy.dock apps/ { sub(/omarchy.dock apps/, "omarchy.dock search"); changed = 1 }
    /<\/keybind>/ { inside = 0 }
    { print }' "$rc" > "$rc.new"
  if ! cmp -s "$rc" "$rc.new"; then mv -- "$rc.new" "$rc"; changed=1; else rm -f -- "$rc.new"; fi
fi
if (( changed )); then
  labwc=${LABWC_PID:-$(pgrep -u "$(id -u)" -x labwc | head -1 || true)}
  [[ -z $labwc ]] || kill -HUP "$labwc"
fi
