echo "Coding agents get Omarchy A's skills"

# Each coding agent (Claude Code, Codex, OpenCode, Grok, Antigravity and the
# rest) reads skills from a directory of its own. The package ships Omarchy
# A's in default/agents/skills, among them omarchy-a-app, which builds apps
# for this device as QML rather than web apps; upstream's linker links each
# one into every agent's directory. A skill the package adds later needs a
# migration like this one to be linked.
omarchy-agent-skills-link
