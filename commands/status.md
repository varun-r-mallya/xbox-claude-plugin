---
description: Show Xbox controller daemon status
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/xboxctl:*)
---
!`${CLAUDE_PLUGIN_ROOT}/bin/xboxctl status 2>&1`

Show the status above to the user as-is (it is short).
