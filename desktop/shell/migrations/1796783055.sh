echo "Enable battery service for automatic power profile switching"

# The battery service (omarchy.battery) was disabled in early tablet builds
# before power profiles were wired up. It applies the saved/default AC and
# battery power profiles on startup and power-source changes, and notifies the
# idle service when power-saver is active. Remove it from an existing
# ~/.config/omarchy-ipad/shell.json's disabledPlugins list.
config="$HOME/.config/omarchy-ipad/shell.json"
[[ -f $config ]] || exit 0
python3 - "$config" <<'PY'
import json, os, sys
path = sys.argv[1]
with open(path) as f:
    config = json.load(f)
disabled = config.get("disabledPlugins")
if isinstance(disabled, list) and "omarchy.battery" in disabled:
    disabled.remove("omarchy.battery")
    with open(path + ".new", "w") as f:
        json.dump(config, f, indent=2)
        f.write("\n")
    os.replace(path + ".new", path)
PY
