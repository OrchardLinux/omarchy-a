# Upstream Omarchy's commands expect OMARCHY_PATH in login shells. Use the
# packaged tree as the default and keep a path the caller already set.
: "${OMARCHY_PATH:=/usr/share/omarchy}"
export OMARCHY_PATH
