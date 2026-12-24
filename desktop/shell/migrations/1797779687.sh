echo "Build the coding agents' mise wrappers and lazy shims"

# The Agents panel installs Claude, Codex and Grok through mise, but the tablet
# session had neither mise's account-dispatch wrappers nor its shims on PATH.
# Upstream's user setup builds them once without resolving or downloading the
# lazy tools. Do the same for every tablet user: /etc/skel cannot carry the
# generated shims, so install-tree leaves this pending for a new user too.
# omarchy:first-login=true
if command -v mise >/dev/null 2>&1; then
  # A user who removed Omarchy's preinstall declarations keeps that choice;
  # the wrappers are still built, as they dispatch whichever CLI is installed.
  if omarchy-mise-default-tools declares claude; then
    MISE_OFFLINE=true mise reshim --system
  fi
  MISE_OFFLINE=true mise reshim
fi
