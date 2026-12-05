# Recording a demo

A shot list for a 45–60 second clip: phone camera on your hands and controller, screen recording of the terminal. Put them side by side, or use picture-in-picture.

## Before you hit record

- Controller connected (`/xbox:status`), terminal focused, font size up (Ctrl+= a few times).
- Run `/voice` once if you haven't. Voice needs mode `hold`; R3 holds Space for you.
- Press **Y** until the bottom bar shows the **default** permission mode. Prompts don't appear in auto-accept mode, and the prompts are the best part.
- Keyboard out of frame. That's the whole joke.

## Take 1: voice → build (about 30 s)

| Time | Action | Viewers see |
|---|---|---|
| 0:00 | Hold the controller up to the camera | Controller only, no keyboard |
| 0:03 | **R3**, say *"run the xbox demo"*, **R3** | Voice text appears in the prompt |
| 0:08 | **A** | Prompt sent, controller rumbles (demo start) |
| 0:12 | **A** on the write prompt | Claude writes `banner.py` |
| 0:16 | **A** on the run prompt | Big `BUILT WITH A GAMEPAD` banner |
| 0:20 | **LB**, then **LB** | Output expands and collapses |
| 0:24 | **D-pad ↓**, **A** | Picks an option from Claude's question |
| 0:28 | **A**, **A** | Edit and re-run |
| 0:32 | Hold still | Controller rumbles: Claude is done. Show it buzzing on camera |

If voice doesn't trigger the command reliably, type `/xbox:demo` into the prompt before you start recording, and start the clip at the first **A**.

## Take 2: the "I'm on the couch" cut (optional, about 15 s)

1. Ask Claude something by voice (**R3** … **R3**, **A**).
2. Set the controller down and lean back.
3. The controller rumbles twice: Claude needs permission. Pick it up and press **A**.
4. It rumbles once: done.

## Tips

- Use a 16:9 terminal with large text. Most of the frame should be Claude's output.
- Leave the Xbox button alone on camera. It pauses the controller, and it may open the Steam overlay.
- Re-run the demo with `/xbox:demo`; it overwrites `/tmp/xbox-claude-demo`.
