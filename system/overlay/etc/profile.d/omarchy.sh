# Upstream Omarchy's commands expect OMARCHY_PATH in login shells, and the
# coding agents expect mise's command wrappers, shims and user programs there.
# The graphical session uses the same bootstrap after pinning its base PATH.
if [ -r /usr/share/omarchy/default/bash/env-bootstrap ]; then
  . /usr/share/omarchy/default/bash/env-bootstrap
else
  : "${OMARCHY_PATH:=/usr/share/omarchy}"
  export OMARCHY_PATH
fi
