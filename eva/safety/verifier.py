"""Stage 7 - Verifier. Checks the REAL result of a capability.

verify(capability, params, result) -> Verification(outcome, detail)
outcome is one of: SUCCESS, FAILED, TIMEOUT, PARTIAL, UNKNOWN.

Rule: if EVA cannot check, she says UNKNOWN. Never SUCCESS without proof.
`result` is the dict the capability returned (needs at least "outcome").
Standard library only.
"""
from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Verification:
    outcome: str
    detail: str = ""


def _already_bad(result: dict):
    if result.get("outcome") in ("FAILED", "TIMEOUT"):
        return Verification(result["outcome"], result.get("message", "Capability reported a problem."))
    return None


# ---- individual checks -------------------------------------------------

def check_screenshot(params, result, **_):
    bad = _already_bad(result)
    if bad:
        return bad
    p = result.get("path")
    if not p:
        return Verification("FAILED", "No screenshot path was returned.")
    f = Path(p)
    if not f.is_file():
        return Verification("FAILED", f"File not found: {p}")
    if f.stat().st_size < 1024:
        return Verification("FAILED", "Screenshot file is empty.")
    return Verification("SUCCESS", f"Screenshot file exists: {p}")


def _process_running(image_name: str, runner=None) -> bool:
    runner = runner or (lambda cmd: subprocess.run(
        cmd, capture_output=True, text=True, timeout=5).stdout)
    out = runner(["tasklist", "/FI", f"IMAGENAME eq {image_name}", "/NH"])
    return image_name.lower() in out.lower()


def check_open_app(params, result, runner=None, wait_seconds=3.0, sleep=time.sleep, **_):
    """Needs result['process'] (e.g. 'notepad.exe') to check. Without it -> UNKNOWN."""
    bad = _already_bad(result)
    if bad:
        return bad
    if result.get("window_verified") is True:
        return Verification("SUCCESS", f"{result.get('process', 'App')} is running.")
    if result.get("window_verified") is False:
        return Verification("FAILED", f"Could not find a window for {result.get('name', 'the app')}.")
    proc = result.get("process")
    if not proc:
        return Verification("UNKNOWN", "App was launched but its process name is unknown.")
    waited = 0.0
    while True:
        if _process_running(proc, runner):
            return Verification("SUCCESS", f"{proc} is running.")
        if waited >= wait_seconds:
            return Verification("FAILED", f"{proc} is not running after launch.")
        sleep(0.5)
        waited += 0.5


def check_browser_open(params, result, **_):
    """open_url / web_search / site_search. We can confirm the launch, not the page."""
    bad = _already_bad(result)
    if bad:
        return bad
    url = result.get("url") or ""
    if not url.startswith(("http://", "https://")):
        return Verification("FAILED", "No valid link was opened.")
    return Verification("SUCCESS", "Browser was asked to open the link and accepted it.")


def check_volume(params, result, tolerance=2, **_):
    """Needs result['read_back'] = volume read from Windows after setting it."""
    bad = _already_bad(result)
    if bad:
        return bad
    want, got = params.get("level"), result.get("read_back")
    if want is None or got is None:
        return Verification("UNKNOWN", "Volume was set but could not be read back.")
    if abs(int(got) - int(want)) <= tolerance:
        return Verification("SUCCESS", f"Volume is {got}.")
    return Verification("PARTIAL", f"Wanted {want}, but volume is {got}.")


def check_has_message(params, result, **_):
    """Read-only answers (time, date, battery): fine if there is an answer."""
    bad = _already_bad(result)
    if bad:
        return bad
    if (result.get("message") or "").strip():
        return Verification("SUCCESS", "Got an answer.")
    return Verification("FAILED", "Empty answer.")


# ---- registry ----------------------------------------------------------
# Keys must match the capability names used in EVA's Capability System.
# AGY: rename keys here if your capability names differ.
CHECKS = {
    # screenshot
    "screenshot": check_screenshot,
    "take_screenshot": check_screenshot,
    # app
    "open_app": check_open_app,
    # browser
    "open_url": check_browser_open,
    "web_search": check_browser_open,
    "site_search": check_browser_open,
    # volume
    "set_volume": check_volume,
    "volume_up": check_has_message,
    "volume_down": check_has_message,
    "volume_mute": check_has_message,
    # info
    "get_time": check_has_message,
    "tell_time": check_has_message,
    "clock": check_has_message,
    "get_date": check_has_message,
    "tell_date": check_has_message,
    "get_battery": check_has_message,
    "battery_status": check_has_message,
}


def register(name: str, fn) -> None:
    CHECKS[name] = fn


def verify(capability: str, params: dict, result: dict, **kw) -> Verification:
    fn = CHECKS.get(capability)
    if fn is None:
        return Verification("UNKNOWN", f"No check exists for '{capability}'.")
    try:
        return fn(params or {}, result or {}, **kw)
    except Exception as exc:  # a broken check must never crash EVA
        return Verification("UNKNOWN", f"Check crashed: {exc}")
