echo "Command (Super) with X, C, V and A cuts, copies, pastes and selects all"

# Upstream Omarchy's universal clipboard, in labwc-rc.xml now. An existing
# ~/.config/labwc/rc.xml gets the four bindings before </keyboard>, unless it
# binds one of those keys itself; labwc reads it at its next start, the next
# login.
rc="$HOME/.config/labwc/rc.xml"
[[ -f $rc ]] || exit 0
grep -qE '<keybind key="W-[xcva]"' "$rc" && exit 0
grep -q '^  </keyboard>$' "$rc" || exit 0
block=$(cat <<'XML'
    <!-- Super (Command on an Apple keyboard) with X, C, V and A: upstream
         Omarchy's universal clipboard. Apps get Ctrl; a terminal copies with
         Ctrl+Insert and pastes with Ctrl+Shift+V. Ghostty does not take
         Ctrl+Shift+C from the virtual keyboard as copy: it reaches the shell
         as Ctrl+C and stops what runs. The keys go through the virtual
         keyboard (omarchy-wtype), whose modifiers labwc keeps apart from the
         held Super. -->
    <keybind key="W-x">
      <action name="Execute" command="/usr/libexec/omarchy-wtype -M ctrl x -m ctrl" />
    </keybind>
    <keybind key="W-c">
      <action name="If">
        <query identifier="foot" />
        <query identifier="footclient" />
        <query identifier="org.omarchy.terminal" />
        <query identifier="com.mitchellh.ghostty" />
        <then><action name="Execute" command="/usr/libexec/omarchy-wtype -M ctrl -k Insert -m ctrl" /></then>
        <else><action name="Execute" command="/usr/libexec/omarchy-wtype -M ctrl c -m ctrl" /></else>
      </action>
    </keybind>
    <keybind key="W-v">
      <action name="If">
        <query identifier="foot" />
        <query identifier="footclient" />
        <query identifier="org.omarchy.terminal" />
        <query identifier="com.mitchellh.ghostty" />
        <then><action name="Execute" command="/usr/libexec/omarchy-wtype -M ctrl -M shift v -m shift -m ctrl" /></then>
        <else><action name="Execute" command="/usr/libexec/omarchy-wtype -M ctrl v -m ctrl" /></else>
      </action>
    </keybind>
    <keybind key="W-a">
      <action name="Execute" command="/usr/libexec/omarchy-wtype -M ctrl a -m ctrl" />
    </keybind>
XML
)
# Through the environment: awk -v rejects a value with newlines in some awks.
BLOCK=$block awk '$0 == "  </keyboard>" && !done { print ENVIRON["BLOCK"]; done = 1 } { print }' "$rc" > "$rc.new"
mv -- "$rc.new" "$rc"
