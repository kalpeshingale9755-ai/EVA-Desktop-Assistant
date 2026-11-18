# EVA orb: integration notes (for AGY)

## What this is
The approved orb design, unchanged, shown inside a Qt widget with QtWebEngine.
Only the idle animation is active. Tap-to-speak (test only) was removed.

## Files (same layout as the EVA project)
- `eva/ui/orb/assets/eva_orb.html`  the design. Do NOT edit the drawing code.
- `eva/ui/orb/orb_widget.py`        `OrbWidget` (QWidget wrapper)
- `eva/ui/orb/__init__.py`
- `run_orb_demo.py`                 opens only the orb, to test it

Copy these into the real EVA folder. If the UI package is not at `eva/ui/`,
move the `orb` folder to the real UI package and fix the import.

## Use inside the main window
    from eva.ui.orb import OrbWidget
    self.orb = OrbWidget()
    layout.addWidget(self.orb)          # put it in the centre of the HUD

## Speaking hooks (to be connected to EVA's real voice later)
    self.orb.set_speaking(True)         # EVA starts talking
    self.orb.set_voice_level(level)     # 0.0 to 1.0, about 30 times per second
    self.orb.set_speaking(False)        # EVA stops talking
    self.orb.set_voice_level(None)      # optional: back to test simulation

The orb animation reacts only to these calls. Nothing else is needed.
If `set_speaking(True)` is called without any voice level, the orb uses a
built-in fake wave, so always send real levels while speaking.

## Notes
- Needs `pip install PySide6` (WebEngine is included in the normal wheel).
- The page background is the design's own dark green gradient. When the orb
  goes into the full HUD, we will decide how to blend it with the panels.
