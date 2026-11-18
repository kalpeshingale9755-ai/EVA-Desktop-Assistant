# EVA HUD: integration notes (for AGY)

## What this is
The full JARVIS-style EVA interface with the approved orb in the centre.
Only DISPLAY code. EVA Core stays the controller. The orb shows idle animation
only; its speaking animation is connected later through `set_speaking` and
`set_voice_level`.

## Files (same layout as the EVA project)
- `eva/ui/hud/`  : `hud_window.py` (HudWindow), `panels.py`, `theme.py`, `log_bridge.py`
- `eva/ui/orb/`  : updated `orb_widget.py` (new `transparent=` option) + the orb HTML. Replace the old orb folder.
- `run_hud_demo.py`, `run_orb_demo.py` : test windows

Copy into the real EVA folder. Needs: `pip install PySide6 psutil`.

## Put it in the app
`HudWindow` is a plain QWidget. Make it the main window's central widget (or show it directly).

    from eva.ui.hud import HudWindow, HudLogHandler
    self.hud = HudWindow()
    self.setCentralWidget(self.hud)

## Connect it to EVA
Input (typed text) : `self.hud.submitted.connect(<same handler the old input box used>)`
State manager      : `self.hud.set_state(state)`      # BACKGROUND/WAKING/LISTENING/PROCESSING/EXECUTING/RESPONDING/ERROR (enum or name)
Mode               : `self.hud.set_mode(mode)`        # COMMAND_MODE / CONVERSATION_MODE
What user said     : `self.hud.add_transcript("user", text)`
What EVA answered  : `self.hud.add_transcript("eva", text)`
Task result        : `self.hud.set_last_task("open notepad", "SUCCESS")`   # SUCCESS/FAILED/TIMEOUT/PARTIAL/UNKNOWN
Activity log       : `logging.getLogger().addHandler(HudLogHandler(self.hud))`
                     or `self.hud.log_activity("text", "info"|"ok"|"warn"|"error")`
Hotkey hint text   : `self.hud.set_input_hint("...")`

Orb speaking (later, from the voice code):
    self.hud.set_speaking(True)
    self.hud.set_voice_level(level)     # 0.0 to 1.0, about 30 times per second
    self.hud.set_speaking(False)

## Notes
- The old input box and old state label in main_window can be removed once these are wired.
- Do not edit the orb drawing in `eva/ui/orb/assets/eva_orb.html`.
- If the orb area shows a solid box instead of blending with the HUD, set `ORB_TRANSPARENT = False` in `hud_window.py`.
- Header texts (`HEADER_TITLE`, `HEADER_SUBTITLE`) are constants at the top of `hud_window.py`.
