---
description: Install dependencies for the Xbox controller daemon and start it
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/xboxctl:*)
---
Run `${CLAUDE_PLUGIN_ROOT}/bin/xboxctl setup`, then `${CLAUDE_PLUGIN_ROOT}/bin/xboxctl start`, then `${CLAUDE_PLUGIN_ROOT}/bin/xboxctl status`.

Report the result briefly. If /dev/uinput is not writable, tell the user the exact fix the setup output suggests (it needs sudo, so they must run it themselves with `! <command>`). If no controller is connected, remind them to plug it in via USB or pair it over Bluetooth (`bluetoothctl`), and that the daemon picks it up automatically.
