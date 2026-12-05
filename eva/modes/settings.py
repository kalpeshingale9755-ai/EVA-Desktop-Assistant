"""All tunable values for Stage 12a. Change things here, not in the logic."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Tuple

# What EVA says for each situation. An empty string means "stay silent".
DEFAULT_PROMPTS: Dict[str, str] = {
    "called": "Yes?",
    "did_you_call": "Did you call me?",
    "enter_conversation": "Okay, let's talk.",
    "exit_conversation": "Okay, back to commands.",
    "conversation_timeout": "Okay, I'm here if you need me.",
    "sleep": "Going to sleep. Say EVA, wake up, when you need me.",
    "awake": "I'm awake.",
}


@dataclass(frozen=True)
class ModeSettings:
    # --- wake word -------------------------------------------------------
    # Speech-to-text sometimes writes the name differently, so we accept a few
    # spellings. Do NOT add real words like "eve" or "ever": they cause false wakes.
    wake_words: Tuple[str, ...] = ("eva", "evaa", "ewa", "iva", "ईवा", "इवा", "एवा")
    # Small words people say before a name: "hey EVA", "ok EVA"
    leading_fillers: Tuple[str, ...] = (
        "hey", "hi", "hello", "ok", "okay", "oye", "arre", "are", "suno",
        "अरे", "ओए", "सुनो", "हे",
    )

    # --- timing (seconds) ------------------------------------------------
    followup_seconds: float = 6.0          # after "Yes?" she waits this long for your command
    speak_estimate_seconds: float = 6.0    # safety margin while her own line is being spoken
    conversation_idle_seconds: float = 45.0  # silence before Conversation mode ends
    echo_guard_seconds: float = 0.8        # ignore the mic right after she speaks (her own voice)

    # --- behaviour -------------------------------------------------------
    min_utterance_chars: int = 2
    # When "EVA" is said inside a normal sentence ("EVA is working well"):
    #   "ask"    -> she asks "Did you call me?"
    #   "ignore" -> she stays silent
    ambiguous_action: str = "ask"
    ambiguous_cooldown_seconds: float = 30.0  # do not ask again too soon
    phrase_max_words: int = 6              # mode-switch phrases only count in short sentences

    # Sounds that are not real speech. Ignored in Conversation mode.
    noise_words: Tuple[str, ...] = ("hmm", "hm", "mm", "um", "umm", "uh", "uhh", "ah", "oh")
    # Polite extra words ignored when matching "go to sleep please"
    polite_words: Tuple[str, ...] = ("please", "pls", "plz", "now", "ab")

    # --- phrases (matched locally, no LLM needed) ------------------------
    conversation_enter_phrases: Tuple[str, ...] = (
        "let's talk", "lets talk", "let us talk", "conversation mode", "talk to me",
        "chat with me", "start conversation", "baat karte hain", "baat karo",
        "baat kare", "बात करते हैं", "बात करो", "बात करें",
    )
    conversation_exit_phrases: Tuple[str, ...] = (
        "bye", "goodbye", "good bye", "bye bye", "stop talking", "command mode",
        "that's all", "thats all", "that is all", "bas itna hi", "bas itna",
        "chalo kaam karte hain", "बस इतना ही", "अलविदा",
    )
    sleep_phrases: Tuple[str, ...] = (
        "go to sleep", "sleep", "sleep mode", "mute", "so jao", "सो जाओ",
    )
    wake_up_phrases: Tuple[str, ...] = (
        "wake up", "uth jao", "jaag jao", "उठ जाओ", "जाग जाओ", "i'm back", "im back",
    )
    yes_words: Tuple[str, ...] = ("yes", "yeah", "yep", "haan", "han", "ha", "हाँ", "हां")
    no_words: Tuple[str, ...] = ("no", "nope", "nahi", "nahin", "na", "नहीं")

    prompts: Dict[str, str] = field(default_factory=lambda: dict(DEFAULT_PROMPTS))
