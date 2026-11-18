"""See which memories EVA would use for a sentence, and exactly what would be sent to the LLM.
No LLM call is made.

    python tools/memory_chat_demo.py "I am getting late for the college"

Run from the EVA folder.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # so "eva" can be imported

from eva.memory.memory_chat import MemoryChat

if len(sys.argv) < 2:
    sys.exit('Usage: python tools/memory_chat_demo.py "what the user said"')

chat = MemoryChat()
items = chat.relevant(sys.argv[1])
if not items:
    sys.exit("No memory matches this sentence. Nothing extra would be sent.")
print("Memories that match:")
for i in items:
    print(f"  #{i.id} [{i.type}] {i.statement}")
print("\n--- System prompt that would be sent ---\n")
print(chat.build_prompt(items))
