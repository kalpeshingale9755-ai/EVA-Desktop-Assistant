import math
import unittest

from eva.ui.voice_level import (
    compute_envelope, LevelTimeline, build_timeline, Smoother,
    FakeSpeechLevel, SpeakingLevelDriver,
)

SR = 8000


def tone(seconds, amp):
    return [amp * math.sin(2 * math.pi * 220 * i / SR) for i in range(int(SR * seconds))]


class EnvelopeTests(unittest.TestCase):
    def test_silence_loud_silence(self):
        samples = tone(0.3, 0.0) + tone(0.3, 0.5) + tone(0.3, 0.0)
        env = compute_envelope(samples, SR)
        n = len(env)
        self.assertEqual(env[1], 0.0)                 # start is silent
        self.assertGreater(env[n // 2], 0.9)          # middle is loud
        self.assertEqual(env[-2], 0.0)                # end is silent

    def test_quiet_and_loud_parts(self):
        env = compute_envelope(tone(0.3, 0.1) + tone(0.3, 0.5), SR)
        self.assertLess(env[3], env[-3])              # quiet part < loud part
        self.assertTrue(all(0.0 <= x <= 1.0 for x in env))

    def test_all_silence_and_empty(self):
        self.assertTrue(all(x == 0.0 for x in compute_envelope([0.0] * 4000, SR)))
        self.assertEqual(compute_envelope([], SR), [])


class TimelineTests(unittest.TestCase):
    def test_level_at(self):
        tl = LevelTimeline([0.0, 1.0, 0.0], hop_ms=100)
        self.assertEqual(tl.level_at(-1), 0.0)
        self.assertAlmostEqual(tl.level_at(0.1), 1.0)
        self.assertAlmostEqual(tl.level_at(0.05), 0.5)   # smooth between hops
        self.assertEqual(tl.level_at(5), 0.0)            # after the end
        self.assertAlmostEqual(tl.duration, 0.3)

    def test_build_timeline_never_raises(self):
        self.assertIsNone(build_timeline(None))
        def boom(_): raise RuntimeError("no decoder")
        self.assertIsNone(build_timeline(b"abc", decoder=boom))
        self.assertIsNone(build_timeline(b"abc", decoder=lambda a: ([], SR)))
        ok = build_timeline(b"abc", decoder=lambda a: (tone(0.5, 0.4), SR))
        self.assertIsNotNone(ok)
        self.assertAlmostEqual(ok.duration, 0.5, delta=0.05)


class SmootherTests(unittest.TestCase):
    def test_rises_fast_falls_slow(self):
        s = Smoother()
        up = s.step(1.0)
        self.assertGreater(up, 0.5)
        down = s.step(0.0)
        self.assertGreater(down, 0.3 * up)            # does not drop to zero at once
        self.assertLess(down, up)

    def test_fake_level_in_range(self):
        f = FakeSpeechLevel()
        vals = [f.level_at(i / 30) for i in range(300)]
        self.assertTrue(all(0.25 <= v <= 0.8 for v in vals))
        self.assertGreater(max(vals) - min(vals), 0.2)   # it moves


class DriverTests(unittest.TestCase):
    def make(self):
        self.t = [0.0]
        self.levels, self.states = [], []
        d = SpeakingLevelDriver(self.levels.append, self.states.append, clock=lambda: self.t[0])
        return d

    def test_follows_timeline_then_stops(self):
        d = self.make()
        tl = LevelTimeline([0.0, 1.0, 1.0, 0.0], hop_ms=100)
        d.start(tl)
        self.assertEqual(self.states, [True])
        self.t[0] = 0.15
        d.tick()
        self.assertGreater(self.levels[-1], 0.3)
        d.stop()
        self.assertEqual(self.states, [True, False])
        self.assertEqual(self.levels[-1], 0.0)        # orb goes calm
        d.stop()                                       # second stop does nothing
        self.assertEqual(self.states, [True, False])

    def test_no_timeline_uses_soft_pulse(self):
        d = self.make()
        d.start(None)
        for i in range(1, 20):
            self.t[0] = i / 30
            d.tick()
        self.assertGreater(max(self.levels), 0.2)

    def test_lost_finished_signal_stops_by_itself(self):
        d = self.make()
        d.start(LevelTimeline([0.5, 0.5], hop_ms=100))
        self.t[0] = 5.0
        d.tick()
        self.assertFalse(d.speaking)
        self.assertEqual(self.states[-1], False)

    def test_tick_when_not_speaking_does_nothing(self):
        d = self.make()
        d.tick()
        self.assertEqual(self.levels, [])

    def test_second_sentence_restarts_without_blinking(self):
        d = self.make()
        d.start(LevelTimeline([1.0] * 10, hop_ms=100))
        d.start(LevelTimeline([1.0] * 10, hop_ms=100))
        self.assertEqual(self.states, [True])         # speaking=True only once

    def test_broken_orb_never_crashes(self):
        def bad(_): raise RuntimeError("orb gone")
        d = SpeakingLevelDriver(bad, bad, clock=lambda: 0.0)
        d.start(None); d.tick(); d.stop()


if __name__ == "__main__":
    unittest.main()
