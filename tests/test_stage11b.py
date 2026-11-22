import io
import os
import tempfile
import unittest
import wave
from pathlib import Path

from eva.audio.earcons import Earcons, GAP_MS, SAMPLE_RATE, SOUNDS, make_wav
from eva.response.language import choose_edge_voice, detect_language
from eva.ui.hud.subtitle_model import SubtitleModel


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class SubtitleTests(unittest.TestCase):
    def setUp(self):
        self.c = Clock()
        self.m = SubtitleModel(words_per_second=2.0, hold_s=2.0, fade_s=0.5, max_chars=40, clock=self.c)

    def test_nothing_shown_before_start(self):
        self.assertEqual(self.m.snapshot(), ("", 0.0))
        self.assertFalse(self.m.active)

    def test_words_appear_one_by_one(self):
        self.m.start("one two three four five")
        self.assertEqual(self.m.snapshot(), ("one", 1.0))          # the first word shows at once
        self.c.t += 1.0                                            # 2 words per second
        self.assertEqual(self.m.snapshot()[0], "one two three")
        self.c.t += 2.5
        self.assertEqual(self.m.snapshot()[0], "one two three four five")   # never past the end

    def test_finish_shows_everything_holds_then_fades_then_hides(self):
        self.m.start("one two three four five")
        self.c.t += 0.2
        self.m.finish()
        self.assertEqual(self.m.snapshot(), ("one two three four five", 1.0))
        self.c.t += 1.9
        self.assertEqual(self.m.snapshot()[1], 1.0)                 # still holding
        self.c.t += 0.35                                            # 0.25 s into a 0.5 s fade
        text, opacity = self.m.snapshot()
        self.assertEqual(text, "one two three four five")
        self.assertAlmostEqual(opacity, 0.5, places=2)
        self.c.t += 1.0
        self.assertEqual(self.m.snapshot(), ("", 0.0))
        self.assertFalse(self.m.active)

    def test_new_reply_replaces_the_old_one_at_once(self):
        self.m.start("old reply here")
        self.m.finish()
        self.c.t += 1.0
        self.m.start("new reply")
        self.assertEqual(self.m.snapshot(), ("new", 1.0))

    def test_lost_finish_signal_cannot_stick(self):
        self.m.start("a b c")
        self.c.t += 12                                              # far longer than 3 words need
        self.assertEqual(self.m.snapshot()[1], 1.0)                 # in its 2-second hold
        self.c.t += 3
        self.assertEqual(self.m.snapshot(), ("", 0.0))

    def test_long_text_shows_only_the_end(self):
        words = " ".join(f"word{n}" for n in range(30))
        self.m.start(words)
        self.m.finish()
        text, _ = self.m.snapshot()
        self.assertLessEqual(len(text), 41)
        self.assertTrue(text.startswith("\u2026"))
        self.assertTrue(text.endswith("word29"))

    def test_empty_and_hindi_text(self):
        self.m.start("   ")
        self.assertEqual(self.m.snapshot(), ("", 0.0))
        self.m.start("मैं यूट्यूब खोल रही हूँ")
        self.c.t += 4
        self.assertEqual(self.m.snapshot()[0], "मैं यूट्यूब खोल रही हूँ")

    def test_finish_twice_and_clear(self):
        self.m.start("one two")
        self.m.finish()
        t_end = self.m._t_end
        self.c.t += 1
        self.m.finish()
        self.assertEqual(self.m._t_end, t_end)
        self.m.clear()
        self.assertEqual(self.m.snapshot(), ("", 0.0))


class EarconTests(unittest.TestCase):
    def read(self, data: bytes):
        with wave.open(io.BytesIO(data), "rb") as w:
            frames = w.readframes(w.getnframes())
            return w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes(), frames

    def test_wav_is_valid_and_the_right_length(self):
        for name, notes in SOUNDS.items():
            rate, ch, width, n, _ = self.read(make_wav(name))
            expected_ms = sum(ms for _, ms in notes) + GAP_MS * (len(notes) - 1)
            self.assertEqual((rate, ch, width), (SAMPLE_RATE, 1, 2))
            self.assertAlmostEqual(n * 1000 / rate, expected_ms, delta=3)
            self.assertLess(n * 1000 / rate, 400)                   # short

    def test_quiet_and_without_clicks(self):
        import struct
        _, _, _, n, frames = self.read(make_wav("wake", volume=0.25))
        samples = struct.unpack("<%dh" % n, frames)
        self.assertLessEqual(max(abs(s) for s in samples), int(32767 * 0.25) + 1)
        self.assertLess(abs(samples[0]), 50)                        # starts at silence
        self.assertLess(abs(samples[-1]), 400)                      # ends near silence

    def test_files_are_written_once_and_repaired(self):
        with tempfile.TemporaryDirectory() as d:
            e = Earcons(folder=Path(d) / "sounds", player=lambda p, w: True)
            self.assertTrue(e.play("wake"))
            wake = Path(d) / "sounds" / "wake.wav"
            self.assertTrue(wake.is_file())
            stamp = wake.stat().st_mtime_ns
            e.play("wake")
            self.assertEqual(wake.stat().st_mtime_ns, stamp)        # not rewritten
            wake.write_bytes(b"broken")
            e.play("wake")
            self.assertGreater(wake.stat().st_size, 100)            # repaired

    def test_player_gets_the_path_and_wait_flag(self):
        calls = []
        with tempfile.TemporaryDirectory() as d:
            e = Earcons(folder=d, player=lambda p, w: calls.append((p.name, w)) or True)
            e.play("sleep")
            e.play("wake", wait=True)
        self.assertEqual(calls, [("sleep.wav", False), ("wake.wav", True)])

    def test_never_raises(self):
        with tempfile.TemporaryDirectory() as d:
            def boom(p, w): raise RuntimeError("no sound card")
            self.assertFalse(Earcons(folder=d, player=boom).play("wake"))
            self.assertFalse(Earcons(folder=d, player=lambda p, w: True).play("nope"))
            self.assertFalse(Earcons(folder=d, enabled=False, player=lambda p, w: True).play("wake"))

    def test_default_player_without_windows_sound_returns_false(self):
        import unittest.mock as mock
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict("sys.modules", {"winsound": None}):
                self.assertFalse(Earcons(folder=d).play("wake"))         # no winsound here: a quiet False

    def test_can_be_turned_off_by_environment(self):
        old = os.environ.get("EVA_SOUNDS")
        os.environ["EVA_SOUNDS"] = "off"
        try:
            self.assertFalse(Earcons(folder=tempfile.gettempdir(), player=lambda p, w: True).enabled)
        finally:
            if old is None:
                os.environ.pop("EVA_SOUNDS")
            else:
                os.environ["EVA_SOUNDS"] = old


class LanguageTests(unittest.TestCase):
    def test_detect(self):
        self.assertEqual(detect_language("Opened Notepad."), "en")
        self.assertEqual(detect_language("youtube pe arijit singh ke gaane dhundo"), "en")   # Hinglish in Latin letters
        self.assertEqual(detect_language("मैं यूट्यूब खोल रही हूँ"), "hi")
        self.assertEqual(detect_language("आपका exam कल है"), "mixed")
        self.assertEqual(detect_language("12345 ?!"), "none")
        self.assertEqual(detect_language(""), "none")

    def test_voice_choice(self):
        en, hi = "en-IN-NeerjaNeural", "hi-IN-SwaraNeural"
        self.assertEqual(choose_edge_voice("Opened Notepad.", en, hi), en)
        self.assertEqual(choose_edge_voice("कॉलेज सुबह नौ बजे है", en, hi), hi)
        self.assertEqual(choose_edge_voice("Your exam is on कल", en, hi), en)          # mostly English
        self.assertEqual(choose_edge_voice("आपका exam है", en, hi), hi)                # enough Hindi
        self.assertEqual(choose_edge_voice("", en, hi), en)
        self.assertEqual(choose_edge_voice("12345", en, hi), en)


if __name__ == "__main__":
    unittest.main()
