"""Look at EVA's memory, grouped by type.

    python tools/memory_inspect.py          what is true today
    python tools/memory_inspect.py --all    also show expired ones still kept for 7 days

Run from the EVA folder. The first run also imports the old eva_memory.json (once).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # so "eva" can be imported

from eva.memory.memory_store_v2 import MemoryStoreV2
from eva.memory.memory_model import MemoryItem

store = MemoryStoreV2()
print("File:", store.path)


def show(i: MemoryItem):
    when = f"  [until {i.expires_on}]" if i.expires_on else ""
    print(f"  #{i.id} {i.subject}: {i.statement}{when}")


groups = store.grouped()
if not groups:
    print("Nothing active right now.")
for mtype, items in groups.items():
    print(f"\n{mtype}")
    for i in items:
        show(i)
if "--all" in sys.argv:
    hidden = store.hidden()
    print(f"\nExpired (kept for 7 days): {len(hidden)}")
    for i in hidden:
        show(i)
