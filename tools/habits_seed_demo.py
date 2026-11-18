"""Fill a TEST habits file with pretend history, so you can try the voice commands today
(real habits need 5 uses on 3 different days).

SAFETY: this only works when EVA_MEMORY_FILE points to a TEST folder. It refuses otherwise,
so your real habits are never touched.

    $env:EVA_MEMORY_FILE="C:\\Temp\\eva_test\\eva_memory.json"
    python tools/habits_seed_demo.py
    (start EVA from the same window, then try: "what have you learned about me")
"""
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # so "eva" can be imported

if not os.environ.get("EVA_MEMORY_FILE"):
    sys.exit("Refusing to run: set EVA_MEMORY_FILE to a TEST folder first, so your real habits stay untouched.")

from eva.memory.habits import HabitTracker

start = datetime.now() - timedelta(days=8)
clock = [start]
tracker = HabitTracker(now=lambda: clock[0])
print("Writing pretend habits to:", tracker.path)
for n in range(8):
    day = start + timedelta(days=n)
    for hour, cap, params in (
        (19, "open_app", {"apps": [{"name": "Spotify"}]}),
        (9, "open_app", {"apps": [{"name": "Chrome"}]}),
        (20, "open_url", {"url": "github.com"}),
    ):
        clock[0] = day.replace(hour=hour, minute=5)
        tracker.observe(cap, params, "SUCCESS")
for h in tracker.habits():
    print("  ", h.sentence(), f"(seen {h.count} times)")
