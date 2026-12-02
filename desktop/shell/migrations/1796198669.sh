echo "The on-screen keyboard's microphone key dictates"

# The keyboard's microphone key sends XF86Dictate, which labwc binds to
# omarchy-dictation (docs/dictation.md). An existing ~/.config/labwc/rc.xml
# gets the binding before </keyboard>, unless it binds the key already; labwc
# reads it at its next start, the next login.
rc="$HOME/.config/labwc/rc.xml"
[[ -f $rc ]] || exit 0
grep -q 'key="XF86Dictate"' "$rc" && exit 0
grep -q '</keyboard>' "$rc" || exit 0
awk '/<\/keyboard>/ && !done {
  print "    <keybind key=\"XF86Dictate\">"
  print "      <action name=\"Execute\" command=\"omarchy-dictation\" />"
  print "    </keybind>"
  done = 1
}
{ print }' "$rc" > "$rc.new"
mv -- "$rc.new" "$rc"
