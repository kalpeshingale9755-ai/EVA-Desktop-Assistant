"""Stage 7 - screenshot capability (fixed).

Old bug: EVA said "saved in EVA screenshots" but no file / folder existed.
Now:
  - the folder is an ABSOLUTE path (EVA/screenshots by default), created if missing
  - the file is checked after saving (exists, not empty)
  - EVA only says "saved" after that check, and says the real full path
  - any error gives outcome FAILED with the reason (never a fake success)

Override the folder with the env var EVA_SCREENSHOT_DIR.
Needs Pillow (pip install pillow). Falls back to pyautogui if Pillow's grab fails.
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

MIN_BYTES = 1024  # a real PNG screenshot is always bigger than this


def default_dir() -> Path:
    env = os.environ.get("EVA_SCREENSHOT_DIR")
    if env:
        return Path(env).expanduser().resolve()
    # .../EVA/eva/capabilities/screenshot.py -> project root is parents[2]
    return Path(__file__).resolve().parents[2] / "screenshots"


def _default_grabber():
    try:
        from PIL import ImageGrab
        return ImageGrab.grab(all_screens=True)
    except Exception:
        import pyautogui  # second chance
        return pyautogui.screenshot()


def take_screenshot(grabber=None, base_dir=None, now=None) -> dict:
    grabber = grabber or _default_grabber
    folder = Path(base_dir) if base_dir else default_dir()
    stamp = (now or datetime.now()).strftime("%Y%m%d_%H%M%S")
    path = folder / f"eva_screenshot_{stamp}.png"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        image = grabber()
        image.save(str(path))
    except Exception as exc:
        return {"outcome": "FAILED", "path": None,
                "message": f"I couldn't take the screenshot: {exc}"}

    # verify the real result before claiming anything
    if not path.is_file():
        return {"outcome": "FAILED", "path": str(path),
                "message": "The screenshot file was not created."}
    if path.stat().st_size < MIN_BYTES:
        return {"outcome": "FAILED", "path": str(path),
                "message": "The screenshot file is empty or broken."}
    return {"outcome": "SUCCESS", "path": str(path),
            "message": f"Screenshot saved in {folder.name} folder."}
