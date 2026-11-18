"""Stage 7 - Recovery: timeout + one safe retry + honest spoken message.

run_with_recovery(execute, verify_fn, retries=1, safe_to_retry=True, timeout=10)
    execute()          -> result dict (what the capability returns)
    verify_fn(result)  -> Verification (use eva.safety.verifier.verify via lambda)

Returns {"outcome", "detail", "attempts", "result"}.
Dangerous actions: pass safe_to_retry=False -> exactly one attempt, no retry.
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

from eva.common.logging_setup import get_logger

log = get_logger("eva.verify")


def run_with_recovery(execute, verify_fn, retries=1, safe_to_retry=True, timeout=10.0) -> dict:
    max_attempts = 1 + (retries if safe_to_retry else 0)
    last = {"outcome": "UNKNOWN", "detail": "Nothing ran.", "attempts": 0, "result": {}}
    for attempt in range(1, max_attempts + 1):
        pool = ThreadPoolExecutor(max_workers=1)
        try:
            result = pool.submit(execute).result(timeout=timeout)
        except FutureTimeout:
            last = {"outcome": "TIMEOUT", "detail": f"Took longer than {timeout:g} seconds.",
                    "attempts": attempt, "result": {}}
            log.warning("attempt %d: TIMEOUT", attempt)
            pool.shutdown(wait=False)
            continue
        except Exception as exc:
            last = {"outcome": "FAILED", "detail": str(exc), "attempts": attempt, "result": {}}
            log.warning("attempt %d: crashed: %s", attempt, exc)
            pool.shutdown(wait=False)
            continue
        pool.shutdown(wait=False)

        v = verify_fn(result)
        last = {"outcome": v.outcome, "detail": v.detail, "attempts": attempt, "result": result}
        log.info("attempt %d: %s (%s)", attempt, v.outcome, v.detail)
        if v.outcome in ("SUCCESS", "UNKNOWN", "PARTIAL"):
            break  # retrying will not give a different answer for these

        # Retrying should only happen for TIMEOUT or a crash, never when the capability gave a clear answer
        if result.get("clear_answer") or result.get("no_retry"):
            break
        msg_check = (result.get("message") or "").lower()
        if any(phrase in msg_check for phrase in (
            "not allowed", "which one", "please say the full name",
            "is not open", "still open", "couldn't find", "could not find",
            "cannot find", "ambiguous", "blocked"
        )):
            break
    return last


def spoken_message(final: dict, action_name: str = "that") -> str:
    """What EVA says out loud. Honest for every outcome."""
    o = final.get("outcome")
    res = final.get("result") or {}
    res_outcome = res.get("outcome")
    msg = (res.get("message") or "").strip()
    detail = (final.get("detail") or "").strip()

    if o == "SUCCESS":
        return msg or f"Done, {action_name} worked."
    if o == "PARTIAL":
        return msg or (f"I did part of it. {detail}" if detail else "I did part of it.")
    if o == "UNKNOWN":
        return f"I tried {action_name}, but I can't confirm it worked."
    if o == "TIMEOUT":
        return f"{action_name.capitalize()} is taking too long, so I stopped."

    # FAILED outcome:
    # If the capability already returned a clear message, speak only that
    # (e.g. "I asked Notepad to close, but it's still open. It may be asking you to save.")
    # Don't add "I couldn't do ___" in front of it.
    if msg and (res_outcome in ("FAILED", "TIMEOUT", "PARTIAL") or any(
        msg.lower().startswith(p) for p in (
            "i couldn't", "i could not", "i asked", "i'm not", "i am not",
            "i cannot", "i can't", "i found", "sorry", "cannot", "could not"
        )
    )):
        return msg

    if detail:
        return f"I couldn't do {action_name}. {detail}".strip()
    return f"I couldn't do {action_name}."
