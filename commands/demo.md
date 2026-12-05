---
description: Run a short scripted demo that shows off the controller (for screen recordings)
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/xboxctl:*)
---
Controller check:

!`${CLAUDE_PLUGIN_ROOT}/bin/xboxctl status 2>&1; ${CLAUDE_PLUGIN_ROOT}/bin/xboxctl rumble long --quiet 2>&1`

You are running a **live, on-camera demo** of driving Claude Code with an Xbox controller. The person is holding a controller, not a keyboard, and may be filming. Keep every message short and big-picture; the screen is the show. Never ask them to type.

If the status above says the daemon is not running or no controller is connected, say so in one line, suggest `/xbox:setup`, and stop.

Otherwise run this scene in order. Work only inside `/tmp/xbox-claude-demo` (create it). Use only the Python standard library.

1. **Cue card.** Print exactly this, then continue straight to step 2 in the same turn:

   ```
   🎮  Xbox × Claude Code — demo
   A = approve   D-pad = choose   LB = expand output   B = interrupt
   R3 = voice   Y = permission mode   (you'll feel a rumble when I'm done)
   ```

2. **Write** `/tmp/xbox-claude-demo/banner.py`: under 40 lines, prints the words `BUILT WITH A GAMEPAD` as large block letters made of `█` characters (hand-coded 5-row font for just the letters needed), no colors, finishes instantly. Use the Write tool so a permission prompt appears (the person approves with **A**).

3. **Run** it with Bash: `python3 /tmp/xbox-claude-demo/banner.py` (another prompt: **A**). Then say one line: "Press **LB** to expand the output, **LB** again to close."

4. **Ask** with AskUserQuestion: "What should we add?" with three short, visually distinct options, e.g. "Box border around it", "Drop shadow", "Make it scroll in line by line". (The person picks with the **D-pad** and **A**.)

5. **Apply** the choice with the Edit tool, re-run the script, and finish with a single line: `Done — every step of this was driven from a controller. 🎮`

Rules: no extra explanation between steps, no summaries, no follow-up questions after step 5. If a permission prompt is rejected (**B**), say "Rejected with B — that's the point." and skip to the next step. If no permission prompts appear, the session is in an auto-approve mode; after the demo, mention in one line that pressing **Y** before the demo cycles back to the default mode so the prompts show on camera.
