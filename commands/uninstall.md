---
description: Completely remove the Xbox controller plugin (daemon, launcher, config, logs, plugin files)
argument-hint: "[--keep-config]"
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/xboxctl:*)
---
!`${CLAUDE_PLUGIN_ROOT}/bin/xboxctl uninstall $ARGUMENTS 2>&1`

Show the user the list above of what was removed, in a compact form. Then tell them to restart Claude Code to finish (this session still has the plugin loaded in memory), and that they can reinstall any time with `claude plugin marketplace add varun-r-mallya/xbox-claude-plugin && claude plugin install xbox@xbox-claude`. Don't run any other commands.
