echo "About shows the installed Omarchy A version"

# The version line of About (fastfetch) said "development" on every tablet;
# it shows the installed omarchy-a package's version now. An existing
# ~/.config/fastfetch/config.jsonc gets it where the line is as shipped.
config="$HOME/.config/fastfetch/config.jsonc"
[[ -f $config ]] || exit 0
sed -i "s/\"text\": \"printf 'development'\"/\"text\": \"omarchy-version\"/" "$config"
