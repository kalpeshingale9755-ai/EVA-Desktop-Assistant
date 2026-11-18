# EVA Stage 7 - Verification and Recovery (+ screenshot fix)

## The problem
EVA said "screenshot taken and saved in EVA screenshots" but no such folder or file existed.
She reported success without checking. Stage 7 makes EVA check the real result first.

## What this zip adds (no existing file is overwritten, standard library only)
| File | What it does |
|------|--------------|
| `EVA/eva/capabilities/screenshot.py` | NEW screenshot capability. Absolute folder (`EVA/screenshots`), creates it, checks the file, returns the real path. Needs `pip install pillow` |
| `EVA/eva/safety/verifier.py` | Checks real results per capability. Outcomes: SUCCESS / FAILED / TIMEOUT / PARTIAL / UNKNOWN |
| `EVA/eva/safety/recovery.py` | Timeout, one safe retry, and an honest spoken message |
| `EVA/tests/test_stage7.py` | 14 offline tests (all pass) |

## Steps for AGY

### 1. Screenshot
Replace the old screenshot capability's body with a call to `take_screenshot()` from the new file.
Keep the existing registration name. The returned dict has `outcome`, `path`, `message`.
Run `pip install pillow` in EVA's environment. Add `screenshots/` to `.gitignore`.

### 2. Check capability names
Open `eva/safety/verifier.py`, find the `CHECKS` dict near the bottom.
The keys (`screenshot`, `open_app`, `open_url`, `web_search`, `site_search`, `set_volume`,
`get_time`, `get_date`, `get_battery`) MUST match the capability names used in EVA's
Capability System. Rename any key that is different.

### 3. Make capabilities return the extra facts the checks need
Each capability returns a dict with `outcome` and `message`. Add these small extras:
- `open_app`: add `"process": "notepad.exe"` (the real exe name it launched)
- `open_url`, `web_search`, `site_search`: add `"url": "<the link opened>"`
- `set_volume`: after setting, read the volume back and add `"read_back": <0-100>`
Without these, the verifier honestly returns UNKNOWN instead of guessing.

### 4. Wire it into Core (one place)
Where Core executes a capability and speaks the result, change it to:

```python
from eva.safety.verifier import verify
from eva.safety.recovery import run_with_recovery, spoken_message

final = run_with_recovery(
    execute=lambda: capability.run(**params),          # existing call
    verify_fn=lambda res: verify(capability_name, params, res),
    retries=1,
    safe_to_retry=capability_name in SAFE_TO_RETRY,    # see below
    timeout=10,
)
speech = spoken_message(final, action_name)            # e.g. "the screenshot"
# use final["outcome"] as the TaskOutcome, and speak `speech`
```
`SAFE_TO_RETRY = {"screenshot", "open_app", "open_url", "web_search", "site_search",
"set_volume", "get_time", "get_date", "get_battery"}`.
Anything that deletes, closes, sends or changes files must NOT be in this set (no auto retry).

### 5. Logging
`run_with_recovery` logs through `logging.getLogger("eva.verify")`.
Make sure EVA's logger setup shows or writes that logger (usually nothing extra is needed
if the root logger is configured).

## Tests
From the `EVA` folder: `python -m unittest tests.test_stage7`  -> `Ran 14 tests ... OK`
Then run the older tests (19 + 13) to make sure nothing broke.

## Manual voice checks
1. "EVA, take a screenshot" -> she names the folder, and a new `.png` really exists in `EVA/screenshots`
2. Break it on purpose: set `EVA_SCREENSHOT_DIR` to a fake drive like `Z:\nope` -> she must say she
   couldn't do it (not "saved")
3. "open notepad" -> opens, EVA says done. Close it, ask again -> works again
4. "open some app that does not exist" -> she says she couldn't, with a reason
5. "set volume to 40" -> volume is really 40
6. "search marathi songs on youtube" -> still works

## Notes
- Opening a browser can only be confirmed as "the browser accepted the link", not that the page loaded.
  This is stated honestly in the check's detail.
- A timed-out action can't be force-killed in Python. EVA stops waiting and answers, which is
  the right behaviour for voice.
