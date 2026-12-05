---
description: Show or change the Xbox controller button mapping
argument-hint: "[e.g. 'make X type yes and press enter']"
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/xboxctl:*), Read, Write, Edit
---
Current mapping:

!`${CLAUDE_PLUGIN_ROOT}/bin/xboxctl print-config 2>&1`

User request: $ARGUMENTS

If the request is empty, show the mapping as a compact table explaining what each binding does in Claude Code.

Otherwise edit `~/.config/claude-xbox/config.json` (create it with `{"mapping": {}}` if missing; only put overridden entries in it; defaults live in `${CLAUDE_PLUGIN_ROOT}/config/default.json`). Value formats:
- key combo held while the button is held: `enter`, `esc`, `ctrl+o`, `shift+tab`, `up`, `pageup`, `f5`, ...
- `text:...` types text on press; `\n` presses Enter (in JSON write it as `\\n`). US-layout ASCII only.
- `pause` toggles the controller on/off; `none` unbinds.

To undo a system key remapper (e.g. keyd swapping esc/capslock), use the top-level `output_remap` object instead, e.g. `{"output_remap": {"esc": "capslock", "capslock": "esc"}}`.

Button names: A B X Y LB RB LT RT VIEW MENU GUIDE SHARE L3 R3 DPAD_UP/DOWN/LEFT/RIGHT LS_UP/DOWN/LEFT/RIGHT RS_UP/DOWN/LEFT/RIGHT.

Then run `${CLAUDE_PLUGIN_ROOT}/bin/xboxctl reload` and confirm the change.
