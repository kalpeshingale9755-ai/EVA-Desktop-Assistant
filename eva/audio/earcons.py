"""Stage 11b - small start and sleep sounds, made by code (no audio files to ship).

    earcons = Earcons()
    earcons.play("wake")      # soft rising two-note chime
    earcons.play("sleep")     # soft falling two-note chime

- Quiet on purpose (volume 0.25) and very short (about 0.25 s), so the microphone is unlikely to hear them.
- The WAV files are written once to EVA/data/sounds and made again if they go missing or are damaged.
- Turn them off with the environment variable EVA_SOUNDS=off.
- Never raises. On a computer without Windows sound support, play() just returns False.
"""
from __future__ import annotations

import io
import logging
import math
import os
import struct
import wave
from pathlib import Path
from typing import Callable, Optional

log = logging.getLogger("eva.audio")

SAMPLE_RATE = 22050
GAP_MS = 15
# name -> notes of (frequency in Hz, length in ms)
SOUNDS = {
    "wake": [(880, 80), (1320, 130)],
    "sleep": [(1175, 80), (784, 150)],
}


def _tone(freq: float, ms: int, volume: float, fade_ms: int = 12) -> list:
    n = int(SAMPLE_RATE * ms / 1000)
    fade = max(1, int(SAMPLE_RATE * fade_ms / 1000))
    out = []
    for i in range(n):
        env = 1.0
        if i < fade:
            env = 0.5 - 0.5 * math.cos(math.pi * i / fade)            # soft start, no click
        elif i >= n - fade:
            env = 0.5 - 0.5 * math.cos(math.pi * (n - 1 - i) / fade)  # soft end
        out.append(int(32767 * volume * env * math.sin(2 * math.pi * freq * i / SAMPLE_RATE)))
    return out


def make_wav(name: str, volume: float = 0.25) -> bytes:
    """The sound as the bytes of a 16-bit mono WAV file."""
    samples: list = []
    for k, (freq, ms) in enumerate(SOUNDS[name]):
        if k:
            samples += [0] * int(SAMPLE_RATE * GAP_MS / 1000)
        samples += _tone(freq, ms, max(0.0, min(1.0, volume)))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(struct.pack("<%dh" % len(samples), *samples))
    return buf.getvalue()


def _is_good_wav(path: Path) -> bool:
    try:
        with wave.open(str(path), "rb") as w:
            return w.getnframes() > 0 and w.getframerate() == SAMPLE_RATE
    except Exception:
        return False


def _windows_player(path: Path, wait: bool) -> bool:
    import winsound                                  # only exists on Windows
    flags = winsound.SND_FILENAME | (0 if wait else winsound.SND_ASYNC)
    winsound.PlaySound(str(path), flags)
    return True


def default_folder() -> Path:
    return Path(__file__).resolve().parents[2] / "data" / "sounds"


class Earcons:
    def __init__(self, folder=None, enabled: Optional[bool] = None, volume: float = 0.25,
                 player: Optional[Callable[[Path, bool], bool]] = None):
        self.folder = Path(folder) if folder else default_folder()
        self.enabled = (os.environ.get("EVA_SOUNDS", "on").lower() != "off") if enabled is None else enabled
        self.volume = volume
        self._player = player or _windows_player

    def ensure_files(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        for name in SOUNDS:
            path = self.folder / f"{name}.wav"
            if not _is_good_wav(path):
                path.write_bytes(make_wav(name, self.volume))

    def play(self, name: str, wait: bool = False) -> bool:
        if not self.enabled or name not in SOUNDS:
            return False
        try:
            self.ensure_files()
            return bool(self._player(self.folder / f"{name}.wav", wait))
        except Exception as exc:                      # no sound card, not Windows, ... never a problem
            log.warning("Could not play the %s sound: %s", name, exc)
            return False
