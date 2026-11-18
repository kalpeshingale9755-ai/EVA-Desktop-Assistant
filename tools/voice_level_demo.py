"""Check that EVA can read a speech file and see its loudness.

    python tools/voice_level_demo.py path\to\speech.mp3

Prints the length and a small bar picture. Good for confirming the mp3 decoder works.
Run from the EVA folder.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eva.ui.voice_level import build_timeline  # noqa: E402

if len(sys.argv) < 2:
    sys.exit("Usage: python tools/voice_level_demo.py <audio file>")

tl = build_timeline(sys.argv[1])
if tl is None:
    sys.exit("Could not read this audio. Run: pip install miniaudio   (then try again)")
print(f"Length: {tl.duration:.1f} s   values: {len(tl.envelope)}")
step = max(1, len(tl.envelope) // 60)
for i in range(0, len(tl.envelope), step):
    print(f"{i * tl.hop_s:5.1f}s | " + "#" * int(tl.envelope[i] * 40))
