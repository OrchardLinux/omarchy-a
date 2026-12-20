echo "The brightness keys show the brightness on screen"

# A keyboard's brightness keys (a Bluetooth Magic Keyboard, say) changed the
# brightness without showing it; they now show the overlay bar the volume
# keys show. An existing ~/.config/labwc/rc.xml gets it where the bindings
# are as shipped; labwc reads it at its next start, the next login.
rc="$HOME/.config/labwc/rc.xml"
[[ -f $rc ]] || exit 0
sed -E \
  -e 's#command="omarchy-brightness-display --no-osd ([+-]5%)"#command="omarchy-brightness-display \1"#' \
  "$rc" > "$rc.new"
if cmp -s -- "$rc" "$rc.new"; then
  rm -f -- "$rc.new"
else
  mv -- "$rc.new" "$rc"
fi
