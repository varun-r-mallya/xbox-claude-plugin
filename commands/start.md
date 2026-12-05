---
description: Start the Xbox controller daemon
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/xboxctl:*)
---
!`${CLAUDE_PLUGIN_ROOT}/bin/xboxctl start 2>&1; ${CLAUDE_PLUGIN_ROOT}/bin/xboxctl status 2>&1`

Summarize the output above in one or two lines. If it says "keys go to: none", suggest restarting Claude Code with `claude-xbox` (see `/xbox:setup`).
