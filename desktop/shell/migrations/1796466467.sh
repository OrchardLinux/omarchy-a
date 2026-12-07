echo "Labwc keeps two screen buffers while the screen is still"

# labwc's 0015: once the screen has been still for a second, Labwc keeps the
# buffer on screen and one spare instead of every buffer a rotation needed
# (24 MiB on the iPad 5). An existing ~/.config/labwc/rc.xml gets the option
# where the shipped one has it; Labwc reads it at its next start.
rc="$HOME/.config/labwc/rc.xml"
if [[ -f $rc ]] && ! grep -q '<releaseIdleBuffers>' "$rc" && grep -q '^  </core>' "$rc"; then
  sed '0,/^  <\/core>/s##    <releaseIdleBuffers>yes</releaseIdleBuffers>\n  </core>#' "$rc" > "$rc.new"
  mv -- "$rc.new" "$rc"
fi
