"""See what EVA has learned, and what she is still counting.

    python tools/habits_inspect.py

Run from the EVA folder.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # so "eva" can be imported

from eva.memory.habits import HabitTracker

t = HabitTracker()
print("File:", t.path)
print("Learning:", "ON" if t.enabled else "OFF")
habits = t.habits()
print(f"\nHabits ({len(habits)}):")
for h in habits:
    print(f"  {h.sentence()}   [seen {h.count} times, last {h.last_seen}]")
if not habits:
    print("  none yet")
rest = [(k, c) for k, c in t.counters().items() if k not in {h.key for h in habits}]
print(f"\nStill counting ({len(rest)}):")
for k, c in sorted(rest, key=lambda kc: -kc[1]["count"]):
    flag = " (asked to forget, needs more)" if c.get("quiet") else ""
    print(f"  {c['name']}: {c['count']} times on {len(c['days'])} days{flag}")
