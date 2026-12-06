echo "Actions that need the password ask for it"

# The password window (omarchy.polkit) was switched off from the first tablet
# build, so an action that needs the password (a DNS provider in the network
# panel, Tailscale's setup) did nothing at all. It is on now; an existing
# ~/.config/omarchy-ipad/shell.json still lists it as disabled.
config="$HOME/.config/omarchy-ipad/shell.json"
[[ -f $config ]] || exit 0
python3 - "$config" <<'PY'
import json, os, sys
path = sys.argv[1]
with open(path) as f:
    config = json.load(f)
disabled = config.get("disabledPlugins")
if isinstance(disabled, list) and "omarchy.polkit" in disabled:
    disabled.remove("omarchy.polkit")
    with open(path + ".new", "w") as f:
        json.dump(config, f, indent=2)
        f.write("\n")
    os.replace(path + ".new", path)
PY
