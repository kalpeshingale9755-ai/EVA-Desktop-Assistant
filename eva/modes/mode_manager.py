"""ModeManager: the brain of Stage 12a.

Every sentence the microphone hears goes into handle_transcript(). The manager
answers with ONE decision:

    IGNORE  -> do nothing (not for EVA, or EVA is muted/sleeping/speaking)
    RUN     -> send decision.text to the normal pipeline (Understanding -> Core)
    PROMPT  -> EVA should say decision.prompt out loud (empty text = stay silent)

It has no audio and no UI code, so it can be tested without a microphone.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Optional

from .settings import ModeSettings
from .text_utils import at_edge, equals_phrase, norms, tokenize
from .wake_gate import Verdict, WakeGate

log = logging.getLogger("eva.modes")


class Mode(Enum):
    COMMAND = "command"
    CONVERSATION = "conversation"


class Action(Enum):
    IGNORE = "ignore"
    RUN = "run"
    PROMPT = "prompt"


@dataclass(frozen=True)
class ModeDecision:
    action: Action
    text: str = ""          # for RUN: the command with the wake word removed
    prompt: str = ""        # for PROMPT: what EVA should say ("" = silent)
    prompt_key: str = ""
    mode: Mode = Mode.COMMAND
    mode_changed: bool = False
    reason: str = ""


class ModeManager:
    def __init__(
        self,
        settings: Optional[ModeSettings] = None,
        clock: Callable[[], float] = time.monotonic,
        on_mode_changed: Optional[Callable[[Mode], None]] = None,
    ) -> None:
        self.settings = settings or ModeSettings()
        self._clock = clock
        self._on_mode_changed = on_mode_changed
        self._gate = WakeGate(self.settings)
        self._lock = threading.RLock()

        self.mode: Mode = Mode.COMMAND
        self.sleeping = False
        self.muted = False

        self._speaking = False
        self._speech_ended_at: Optional[float] = None
        self._followup_until: Optional[float] = None
        self._followup_len = 0.0
        self._pending_confirm = False
        self._last_ambiguous_at: Optional[float] = None
        self._conv_last_activity: Optional[float] = None

    # ------------------------------------------------------------------ #
    # Events from the rest of the app
    # ------------------------------------------------------------------ #
    def set_muted(self, muted: bool) -> None:
        """Hard mute from the tray button. Nothing is heard while muted."""
        with self._lock:
            self.muted = muted
            self._close_followup()

    def on_speaking_started(self) -> None:
        with self._lock:
            self._speaking = True

    def on_speaking_finished(self) -> None:
        with self._lock:
            now = self._clock()
            self._speaking = False
            self._speech_ended_at = now
            if self.mode is Mode.CONVERSATION:
                self._conv_last_activity = now
            if self._followup_until is not None:
                # The wait for your answer starts AFTER she finishes speaking.
                self._followup_until = now + self._followup_len

    def expect_followup(self, seconds: Optional[float] = None, confirm: bool = False) -> None:
        """Core calls this when EVA asks a question ("Which file?").
        The next sentence is then accepted without saying "EVA" again."""
        with self._lock:
            self._open_followup(confirm=confirm, seconds=seconds)

    def tick(self) -> ModeDecision:
        """Call about once per second. Handles time-outs."""
        with self._lock:
            now = self._clock()
            self._followup_active()  # closes an expired follow-up
            if (
                self.mode is Mode.CONVERSATION
                and not self._speaking
                and self._conv_last_activity is not None
                and now - self._conv_last_activity > self.settings.conversation_idle_seconds
            ):
                self._set_mode(Mode.COMMAND)
                return self._prompt("conversation_timeout", mode_changed=True, reason="idle_timeout")
            return self._ignore("tick")

    def status(self) -> str:
        """Short word for the HUD: muted / sleeping / conversation / follow_up / waiting."""
        with self._lock:
            if self.muted:
                return "muted"
            if self.sleeping:
                return "sleeping"
            if self.mode is Mode.CONVERSATION:
                return "conversation"
            if self._followup_active():
                return "follow_up"
            return "waiting"

    # ------------------------------------------------------------------ #
    # Main entry: one heard sentence
    # ------------------------------------------------------------------ #
    def handle_transcript(self, text: str, wake_word_satisfied: bool = False) -> ModeDecision:
        with self._lock:
            text = (text or "").strip()
            if len(text) < self.settings.min_utterance_chars:
                return self._ignore("too_short")
            if self.muted:
                return self._ignore("muted")
            if self._in_echo_guard():
                return self._ignore("echo_guard")
            if self.sleeping:
                return self._handle_sleeping(text)
            if self.mode is Mode.CONVERSATION:
                return self._handle_conversation(text)
            return self._handle_command_mode(text, wake_word_satisfied=wake_word_satisfied)

    # ------------------------------------------------------------------ #
    # Sleeping
    # ------------------------------------------------------------------ #
    def _handle_sleeping(self, text: str) -> ModeDecision:
        res = self._gate.analyze(text)
        if res.verdict is Verdict.COMMAND:
            words = norms(res.command_text)
            if any(equals_phrase(words, p, self.settings.polite_words)
                   for p in self.settings.wake_up_phrases):
                self.sleeping = False
                self._set_mode(Mode.COMMAND)
                return self._prompt("awake", reason="woke_up")
        return self._ignore("sleeping")

    # ------------------------------------------------------------------ #
    # Command mode: wake word needed (unless wake_word_satisfied is True)
    # ------------------------------------------------------------------ #
    def _handle_command_mode(self, text: str, wake_word_satisfied: bool = False) -> ModeDecision:
        res = self._gate.analyze(text)

        # She just asked something ("Yes?", "Which file?", "Did you call me?"):
        # the next sentence is your answer, no wake word needed.
        if self._followup_active() and res.verdict in (Verdict.NONE, Verdict.AMBIGUOUS):
            return self._consume_followup(text)

        if res.verdict is Verdict.COMMAND:
            self._close_followup()
            return self._command_from_wake(res.command_text)
        if res.verdict is Verdict.CALLED:
            self._open_followup(confirm=False)
            return self._prompt("called", reason="name_only")
        if wake_word_satisfied:
            self._close_followup()
            return self._command_from_wake(text)
        if res.verdict is Verdict.AMBIGUOUS:
            return self._handle_ambiguous(res.reason)
        return self._ignore("no_wake_word")

    def _handle_ambiguous(self, why: str) -> ModeDecision:
        if self.settings.ambiguous_action != "ask":
            return self._ignore("ambiguous_ignored:" + why)
        now = self._clock()
        last = self._last_ambiguous_at
        if last is not None and now - last < self.settings.ambiguous_cooldown_seconds:
            return self._ignore("ambiguous_cooldown")
        self._last_ambiguous_at = now
        self._open_followup(confirm=True)
        return self._prompt("did_you_call", reason="ambiguous:" + why)

    def _consume_followup(self, text: str) -> ModeDecision:
        confirm = self._pending_confirm
        self._close_followup()
        toks = tokenize(text)
        if confirm and toks:
            first = toks[0].norm
            if first in self.settings.yes_words:
                rest = " ".join(t.raw for t in toks[1:]).strip()
                if not rest:
                    self._open_followup(confirm=False)
                    return self._prompt("called", reason="confirmed_called")
                return self._command_from_wake(rest)
            if first in self.settings.no_words:
                return self._ignore("declined")
        return self._command_from_wake(text)

    def _command_from_wake(self, cmd_text: str) -> ModeDecision:
        """The wake word is already removed. Check mode-switch phrases, else RUN."""
        words = norms(cmd_text)
        s = self.settings
        if len(words) <= s.phrase_max_words:
            if any(at_edge(words, p) for p in s.conversation_enter_phrases):
                self._set_mode(Mode.CONVERSATION)
                return self._prompt("enter_conversation", mode_changed=True, reason="enter_conversation")
            if any(equals_phrase(words, p, s.polite_words) for p in s.sleep_phrases):
                self.sleeping = True
                self._close_followup()
                return self._prompt("sleep", reason="sleep")
        return ModeDecision(Action.RUN, text=cmd_text.strip(), mode=self.mode, reason="command")

    # ------------------------------------------------------------------ #
    # Conversation mode: no wake word needed
    # ------------------------------------------------------------------ #
    def _handle_conversation(self, text: str) -> ModeDecision:
        s = self.settings
        res = self._gate.analyze(text)
        if res.verdict is Verdict.CALLED:
            return self._prompt("called", reason="name_only_in_conversation")
        body = res.command_text if res.verdict is Verdict.COMMAND else text
        words = norms(body)

        if words and all(w in s.noise_words for w in words):
            return self._ignore("noise_word")

        if len(words) <= s.phrase_max_words:
            if any(at_edge(words, p) for p in s.conversation_exit_phrases):
                self._set_mode(Mode.COMMAND)
                return self._prompt("exit_conversation", mode_changed=True, reason="exit_conversation")
            if any(equals_phrase(words, p, s.polite_words) for p in s.sleep_phrases):
                self.sleeping = True
                self._set_mode(Mode.COMMAND)
                return self._prompt("sleep", mode_changed=True, reason="sleep")

        self._conv_last_activity = self._clock()
        return ModeDecision(Action.RUN, text=body.strip(), mode=self.mode, reason="conversation")

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    def _in_echo_guard(self) -> bool:
        if self._speaking:
            return True
        if self._speech_ended_at is None:
            return False
        return (self._clock() - self._speech_ended_at) < self.settings.echo_guard_seconds

    def _open_followup(self, confirm: bool, seconds: Optional[float] = None) -> None:
        self._followup_len = self.settings.followup_seconds if seconds is None else seconds
        # Safety margin: until we hear "speaking finished", allow time for her own line.
        self._followup_until = self._clock() + self._followup_len + self.settings.speak_estimate_seconds
        self._pending_confirm = confirm

    def _close_followup(self) -> None:
        self._followup_until = None
        self._pending_confirm = False

    def _followup_active(self) -> bool:
        if self._followup_until is None:
            return False
        if self._clock() > self._followup_until:
            self._close_followup()
            return False
        return True

    def _set_mode(self, new_mode: Mode) -> None:
        if new_mode is self.mode:
            return
        self.mode = new_mode
        self._close_followup()
        self._conv_last_activity = self._clock() if new_mode is Mode.CONVERSATION else None
        log.info("mode changed to %s", new_mode.value)
        if self._on_mode_changed:
            try:
                self._on_mode_changed(new_mode)
            except Exception:  # a UI callback must never break listening
                log.exception("on_mode_changed callback failed")

    def _prompt(self, key: str, mode_changed: bool = False, reason: str = "") -> ModeDecision:
        return ModeDecision(
            Action.PROMPT,
            prompt=self.settings.prompts.get(key, ""),
            prompt_key=key,
            mode=self.mode,
            mode_changed=mode_changed,
            reason=reason,
        )

    def _ignore(self, reason: str) -> ModeDecision:
        return ModeDecision(Action.IGNORE, mode=self.mode, reason=reason)
