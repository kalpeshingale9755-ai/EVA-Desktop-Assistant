import tempfile, time, unittest
from datetime import datetime
from pathlib import Path

from eva.capabilities.screenshot import take_screenshot
from eva.safety.verifier import verify, Verification
from eva.safety.recovery import run_with_recovery, spoken_message


class FakeImage:
    def __init__(self, size=5000): self.size = size
    def save(self, path): Path(path).write_bytes(b"x" * self.size)


class ScreenshotTests(unittest.TestCase):
    def test_creates_missing_folder_and_file(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d) / "does" / "not" / "exist"
            r = take_screenshot(grabber=lambda: FakeImage(), base_dir=base,
                                now=datetime(2026, 11, 3, 10, 0, 0))
            self.assertEqual(r["outcome"], "SUCCESS")
            self.assertTrue(Path(r["path"]).is_file())
            self.assertTrue(r["path"].endswith("eva_screenshot_20261103_100000.png"))
            self.assertEqual(verify("screenshot", {}, r).outcome, "SUCCESS")

    def test_grab_error_is_failed_not_success(self):
        def boom(): raise OSError("no display")
        with tempfile.TemporaryDirectory() as d:
            r = take_screenshot(grabber=boom, base_dir=d)
            self.assertEqual(r["outcome"], "FAILED")
            self.assertIn("no display", r["message"])

    def test_tiny_file_is_failed(self):
        with tempfile.TemporaryDirectory() as d:
            r = take_screenshot(grabber=lambda: FakeImage(10), base_dir=d)
            self.assertEqual(r["outcome"], "FAILED")

    def test_verifier_catches_fake_success(self):
        fake = {"outcome": "SUCCESS", "path": "C:/nope/missing.png", "message": "saved"}
        self.assertEqual(verify("screenshot", {}, fake).outcome, "FAILED")


class VerifierTests(unittest.TestCase):
    def test_open_app(self):
        res = {"outcome": "SUCCESS", "process": "notepad.exe"}
        run_yes = lambda cmd: "notepad.exe    1234 Console"
        run_no = lambda cmd: "INFO: No tasks are running"
        self.assertEqual(verify("open_app", {}, res, runner=run_yes).outcome, "SUCCESS")
        self.assertEqual(verify("open_app", {}, res, runner=run_no,
                                wait_seconds=0, sleep=lambda s: None).outcome, "FAILED")
        self.assertEqual(verify("open_app", {}, {"outcome": "SUCCESS"}).outcome, "UNKNOWN")

    def test_browser(self):
        self.assertEqual(verify("site_search", {}, {"outcome": "SUCCESS",
                         "url": "https://www.youtube.com/results?search_query=x"}).outcome, "SUCCESS")
        self.assertEqual(verify("open_url", {}, {"outcome": "SUCCESS", "url": ""}).outcome, "FAILED")

    def test_volume(self):
        self.assertEqual(verify("set_volume", {"level": 50}, {"outcome": "SUCCESS", "read_back": 51}).outcome, "SUCCESS")
        self.assertEqual(verify("set_volume", {"level": 50}, {"outcome": "SUCCESS", "read_back": 20}).outcome, "PARTIAL")
        self.assertEqual(verify("set_volume", {"level": 50}, {"outcome": "SUCCESS"}).outcome, "UNKNOWN")

    def test_unknown_capability_and_crashing_check(self):
        self.assertEqual(verify("mystery", {}, {"outcome": "SUCCESS"}).outcome, "UNKNOWN")
        self.assertEqual(verify("screenshot", {}, None).outcome, "FAILED")  # None -> {} -> no path

    def test_capability_failure_passes_through(self):
        self.assertEqual(verify("get_time", {}, {"outcome": "FAILED", "message": "boom"}).outcome, "FAILED")


class RecoveryTests(unittest.TestCase):
    def test_retry_once_then_success(self):
        calls = []
        def execute():
            calls.append(1)
            return {"outcome": "SUCCESS" if len(calls) == 2 else "FAILED", "message": "ok"}
        v = lambda r: Verification(r["outcome"], "d")
        out = run_with_recovery(execute, v, retries=1)
        self.assertEqual((out["outcome"], out["attempts"]), ("SUCCESS", 2))

    def test_dangerous_action_never_retried(self):
        calls = []
        def execute():
            calls.append(1)
            return {"outcome": "FAILED"}
        out = run_with_recovery(execute, lambda r: Verification("FAILED", "x"), safe_to_retry=False)
        self.assertEqual((out["outcome"], len(calls)), ("FAILED", 1))

    def test_timeout(self):
        out = run_with_recovery(lambda: time.sleep(1) or {}, lambda r: Verification("SUCCESS"),
                                retries=0, timeout=0.1)
        self.assertEqual(out["outcome"], "TIMEOUT")

    def test_crash_is_failed(self):
        def boom(): raise RuntimeError("bad")
        out = run_with_recovery(boom, lambda r: Verification("SUCCESS"), retries=0)
        self.assertEqual(out["outcome"], "FAILED")

    def test_spoken_messages_are_honest(self):
        base = {"detail": "why", "result": {"message": "Screenshot saved."}}
        self.assertEqual(spoken_message({**base, "outcome": "SUCCESS"}), "Screenshot saved.")
        self.assertIn("can't confirm", spoken_message({**base, "outcome": "UNKNOWN"}, "that"))
        self.assertIn("couldn't", spoken_message({**base, "outcome": "FAILED"}, "the screenshot"))

    def test_spoken_message_speaks_clear_failure_without_generic_prefix(self):
        # When capability gives a clear failure message, say only that
        msg = "I asked Notepad to close, but it’s still open. It may be asking you to save."
        final = {
            "outcome": "FAILED",
            "detail": msg,
            "result": {"outcome": "FAILED", "message": msg},
        }
        res = spoken_message(final, "closing the app")
        self.assertEqual(res, msg)
        self.assertNotIn("I couldn't do", res)

        # Clear rejection like "not allowed"
        blocked = {
            "outcome": "FAILED",
            "detail": "I'm not allowed to open Command Prompt.",
            "result": {"outcome": "FAILED", "message": "I'm not allowed to open Command Prompt."},
        }
        self.assertEqual(spoken_message(blocked, "opening the app"), "I'm not allowed to open Command Prompt.")

        # When there is NO message, use generic "I couldn't do ___"
        no_msg = {"outcome": "FAILED", "detail": "", "result": {}}
        self.assertEqual(spoken_message(no_msg, "closing the app"), "I couldn't do closing the app.")

    def test_clear_answer_never_retried(self):
        calls = []
        def execute():
            calls.append(1)
            return {"outcome": "FAILED", "message": "I'm not allowed to open that.", "clear_answer": True}
        out = run_with_recovery(execute, lambda r: Verification("FAILED", "not allowed"), retries=1)
        self.assertEqual(len(calls), 1)

    def test_no_retry_for_app_and_file_capabilities(self):
        from eva.core.core import NO_RETRY_CAPABILITIES, SAFE_TO_RETRY
        for name in ("open_app", "open_file", "close_app"):
            self.assertIn(name, NO_RETRY_CAPABILITIES)
            self.assertNotIn(name, SAFE_TO_RETRY)


if __name__ == "__main__":
    unittest.main()
