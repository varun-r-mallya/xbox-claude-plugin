---
description: Check your system, install the claude-xbox launcher, and start the controller daemon
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/xboxctl:*)
---
!`${CLAUDE_PLUGIN_ROOT}/bin/xboxctl setup 2>&1`

Summarize the setup output above for the user in a few short lines, then tell them how to use it based on what it found:

- If `keyboard:` says /dev/uinput is writable: the controller already works in this session (and any terminal). Nothing else to do.
- Otherwise (the common case): no sudo needed. They should quit and start Claude Code with `claude-xbox` instead of `claude` (all `claude` arguments work), or run Claude Code inside tmux. Mention the PATH note if the output printed one.
- If no controller is visible: plug in via USB or pair over Bluetooth (`bluetoothctl`); the daemon picks it up automatically.
- If python3 is missing, say so (the hooks will silently do nothing until it's installed).

Keep it brief. Don't run any other commands.
