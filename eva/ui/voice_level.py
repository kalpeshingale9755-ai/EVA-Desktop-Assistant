"""Stage 8 - real voice level for the HUD orb.  (No Qt in this file.)

Idea: before EVA speaks, we read the speech audio ONCE and build a "level
timeline" (how loud the voice is every 30 ms).  While the audio plays, a timer
asks the timeline "how loud is it right now?" and moves the orb with that number.
So the orb follows EVA's real voice, in sync, without touching how the audio plays.

If there is no audio to read (offline pyttsx3 voice, decoder missing, any error),
the orb uses a soft artificial "speaking" pulse instead.  It never crashes EVA.

Public pieces:
    build_timeline(audio)        -> LevelTimeline or None   (never raises)
    SpeakingLevelDriver          -> start / stop / tick, calls on_level + on_speaking
"""
from __future__ import annotations

import logging
import math
import time
from array import array
from typing import Callable, Optional, Sequence, Union

log = logging.getLogger("eva.ui.voice_level")

HOP_MS = 30           # one level value every 30 ms (about 33 per second)
NOISE_GATE = 0.08     # below 8% of the loudest part counts as silence


# ---------------------------------------------------------------- decoding

def decode_audio_to_mono(audio: Union[bytes, str]):
    """Return (samples as floats -1..1, sample_rate). Accepts mp3/wav bytes or a file path.
    Tries `miniaudio` first (pip install miniaudio, no ffmpeg needed), then `pydub`."""
    try:
        import miniaudio
        if isinstance(audio, (bytes, bytearray)):
            d = miniaudio.decode(bytes(audio), output_format=miniaudio.SampleFormat.SIGNED16,
                                 nchannels=1)
        else:
            d = miniaudio.decode_file(str(audio), output_format=miniaudio.SampleFormat.SIGNED16,
                                      nchannels=1)
        return [s / 32768.0 for s in d.samples], d.sample_rate
    except ImportError:
        pass
    # pyrefly: ignore[missing-import]
    from pydub import AudioSegment  # second chance; needs ffmpeg for mp3
    import io
    seg = (AudioSegment.from_file(io.BytesIO(audio)) if isinstance(audio, (bytes, bytearray))
           else AudioSegment.from_file(str(audio)))
    seg = seg.set_channels(1)
    scale = float(1 << (8 * seg.sample_width - 1))
    return [s / scale for s in seg.get_array_of_samples()], seg.frame_rate


# ---------------------------------------------------------------- envelope

def compute_envelope(samples: Sequence[float], sample_rate: int, hop_ms: int = HOP_MS) -> list:
    """Loudness (0..1) for every hop. Quiet noise -> 0, loudest part -> about 1."""
    hop = max(1, int(sample_rate * hop_ms / 1000))
    rms = []
    for i in range(0, len(samples), hop):
        block = samples[i:i + hop]
        if not block:
            break
        rms.append(math.sqrt(sum(x * x for x in block) / len(block)))
    if not rms:
        return []
    ordered = sorted(rms)
    ref = ordered[int(0.95 * (len(ordered) - 1))]   # ignore rare loud spikes
    if ref < 1e-4:
        return [0.0] * len(rms)                      # silence
    out = []
    for r in rms:
        x = r / ref
        out.append(0.0 if x < NOISE_GATE else min(1.0, x ** 0.7))
    return out


class LevelTimeline:
    """level_at(seconds) -> 0..1, smooth between hops, 0 after the end."""

    def __init__(self, envelope: list, hop_ms: int = HOP_MS):
        self.envelope = envelope
        self.hop_s = hop_ms / 1000.0
        self.duration = len(envelope) * self.hop_s

    def level_at(self, t: float) -> float:
        if t < 0 or not self.envelope:
            return 0.0
        pos = t / self.hop_s
        i = int(pos)
        if i >= len(self.envelope):
            return 0.0
        a = self.envelope[i]
        b = self.envelope[i + 1] if i + 1 < len(self.envelope) else 0.0
        frac = pos - i
        return a + (b - a) * frac


def build_timeline(audio, decoder: Callable = decode_audio_to_mono) -> Optional[LevelTimeline]:
    """Audio (bytes or path) -> LevelTimeline.  Returns None on ANY problem."""
    if audio is None:
        return None
    try:
        samples, rate = decoder(audio)
        env = compute_envelope(samples, rate)
        return LevelTimeline(env) if env else None
    except Exception as exc:
        log.warning("Could not read the voice audio, using a soft pulse instead: %s", exc)
        return None


# ---------------------------------------------------------------- smoothing + fallback

class Smoother:
    """Orb rises quickly and falls gently, so it looks alive and not jittery."""

    def __init__(self, attack: float = 0.65, release: float = 0.22):
        self.attack, self.release, self.value = attack, release, 0.0

    def step(self, target: float) -> float:
        k = self.attack if target > self.value else self.release
        self.value += (target - self.value) * k
        return self.value

    def reset(self):
        self.value = 0.0


class FakeSpeechLevel:
    """Soft speech-like pulse (between about 0.25 and 0.8) for voices with no audio to read."""

    def level_at(self, t: float) -> float:
        wave = 0.5 + 0.3 * math.sin(t * 9.0) + 0.2 * math.sin(t * 5.3 + 1.0)
        return max(0.25, min(0.8, wave))


# ---------------------------------------------------------------- the driver

class SpeakingLevelDriver:
    """start(timeline) when EVA begins speaking, stop() when she finishes,
    tick() about every 33 ms (the UI timer calls it).

    on_level(float 0..1)   -> orb.set_voice_level
    on_speaking(bool)      -> orb.set_speaking
    """

    def __init__(self, on_level: Callable[[float], None], on_speaking: Callable[[bool], None],
                 clock: Callable[[], float] = time.monotonic):
        self._on_level, self._on_speaking, self._clock = on_level, on_speaking, clock
        self._smoother = Smoother()
        self._fake = FakeSpeechLevel()
        self._timeline: Optional[LevelTimeline] = None
        self._t0 = 0.0
        self.speaking = False

    def _safe(self, fn, *args):
        try:
            fn(*args)
        except Exception as exc:  # a broken orb must never break EVA
            log.warning("Orb update failed: %s", exc)

    def start(self, timeline: Optional[LevelTimeline] = None):
        self._timeline = timeline
        self._t0 = self._clock()
        if not self.speaking:
            self.speaking = True
            self._smoother.reset()
            self._safe(self._on_speaking, True)

    def stop(self):
        if not self.speaking:
            return
        self.speaking = False
        self._timeline = None
        self._smoother.reset()
        self._safe(self._on_level, 0.0)
        self._safe(self._on_speaking, False)

    def tick(self):
        if not self.speaking:
            return
        t = self._clock() - self._t0
        if self._timeline is not None:
            if t > self._timeline.duration + 1.5:   # 'finished' signal got lost: stop by ourselves
                self.stop()
                return
            raw = self._timeline.level_at(t)
        else:
            raw = self._fake.level_at(t)
        self._safe(self._on_level, self._smoother.step(raw))
