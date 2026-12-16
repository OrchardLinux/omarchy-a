echo "Enable the night light service"

# The night light service (omarchy.nightlight) was disabled while it could only
# drive hyprsunset. It now holds the display's gamma table through
# /usr/libexec/omarchy-nightlight, for the control center's Night tile. Remove
# it from an existing ~/.config/omarchy-ipad/shell.json's disabledPlugins list.
config="$HOME/.config/omarchy-ipad/shell.json"
[[ -f $config ]] || exit 0
python3 - "$config" <<'PY'
import json, os, sys
path = sys.argv[1]
with open(path) as f:
    config = json.load(f)
disabled = config.get("disabledPlugins")
if isinstance(disabled, list) and "omarchy.nightlight" in disabled:
    disabled.remove("omarchy.nightlight")
    with open(path + ".new", "w") as f:
        json.dump(config, f, indent=2)
        f.write("\n")
    os.replace(path + ".new", path)
PY
