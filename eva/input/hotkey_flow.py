"""HotkeyFlow: hotkey-triggered listen → process → silent follow-up window.

This replaces the always-on ContinuousListener.  The mic only opens when:
  1. Kalpesh presses the hotkey (default ctrl+space).
  2. EVA has just finished speaking and the 10-second follow-up window is active.

States
------
  IDLE        — waiting for the hotkey.  Mic is closed.
  LISTENING   — mic is open, recording.
  PROCESSING  — audio recorded, waiting for Core to finish.  Hotkey ignored.
  SPEAKING    — EVA is speaking.  Mic closed.  Hotkey → stop speech & listen.
  FOLLOWUP    — silent 10-second window after EVA's answer.  Mic is open.

All UI callbacks (set_state, on_transcript, on_error) are called from the
background thread and must be Qt-safe (emit a signal, not call UI directly).
"""
from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Optional

from eva.common.types import InterfaceState
from eva.input.audio_recorder import MicError, RecordOutcome, record_until_silence
from eva.input.offline_stt import VoskEngine, is_network_error
from eva.input.speech_to_text import GoogleEngine, SpeechToText, SttError, Transcript
from eva.input.voice_logic import is_junk
from eva.input.voice_settings import VoiceSettings

log = logging.getLogger("eva.hotkey_flow")


# ---------------------------------------------------------------------------
# Settings (all from env or passed in)
# ---------------------------------------------------------------------------
@dataclass
class HotkeyFlowSettings:
    hotkey: str = "ctrl+space"
    followup_seconds: float = 10.0
    online_timeout_s: float = 4.0
    wake_word_enabled: bool = False
    processing_timeout_s: float = 45.0
    end_phrases: tuple = (
        "no", "nothing", "that's all", "thats all", "stop", "bas",
        "done", "exit", "quit", "nevermind", "never mind",
    )

    @classmethod
    def from_env(cls) -> "HotkeyFlowSettings":
        return cls(
            hotkey=os.environ.get("EVA_HOTKEY", "ctrl+space"),
            followup_seconds=float(os.environ.get("EVA_FOLLOWUP_SECONDS", "10")),
            online_timeout_s=float(os.environ.get("EVA_STT_ONLINE_TIMEOUT", "4")),
            wake_word_enabled=os.environ.get(
                "EVA_WAKE_WORD_ENABLED", "false"
            ).strip().lower() in ("1", "true", "yes", "on"),
            processing_timeout_s=float(os.environ.get("EVA_PROCESSING_TIMEOUT_SECONDS", "45")),
        )


# ---------------------------------------------------------------------------
# Internal state
# ---------------------------------------------------------------------------
class _State(Enum):
    IDLE = "IDLE"
    LISTENING = "LISTENING"
    PROCESSING = "PROCESSING"
    SPEAKING = "SPEAKING"
    FOLLOWUP = "FOLLOWUP"


# ---------------------------------------------------------------------------
# Main class
# ---------------------------------------------------------------------------
class HotkeyFlow:
    """Orchestrates hotkey → record → STT → pipeline → follow-up window."""

    def __init__(
        self,
        settings: Optional[HotkeyFlowSettings] = None,
        voice_settings: Optional[VoiceSettings] = None,
        stt: Optional[SpeechToText] = None,
        offline_stt: Optional[VoskEngine] = None,
        # Callbacks (all must be Qt-signal-safe i.e. called from any thread)
        on_transcript: Optional[Callable[[str], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
        on_state_change: Optional[Callable[[InterfaceState], None]] = None,
        stop_speaker: Optional[Callable[[], None]] = None,
        speak: Optional[Callable[[str], None]] = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._s = settings or HotkeyFlowSettings.from_env()
        self._vs = voice_settings or VoiceSettings()
        self._stt = stt or SpeechToText(self._vs)
        self._offline = offline_stt or VoskEngine()
        self._on_transcript = on_transcript or (lambda t: None)
        self._on_error = on_error or (lambda e: None)
        self._on_state_change = on_state_change or (lambda s: None)
        self._stop_speaker = stop_speaker or (lambda: None)
        self._speak_fn = speak
        self._clock = clock

        self.is_offline: bool = False
        self._lock = threading.RLock()
        self._state = _State.IDLE
        self._cancel = threading.Event()
        self._listen_thread: Optional[threading.Thread] = None

        # Follow-up window timer
        self._followup_deadline: Optional[float] = None
        self._followup_timer: Optional[threading.Timer] = None

        # Watchdog for stuck PROCESSING
        self._watchdog_timer: Optional[threading.Timer] = None
        self._last_activity_time: float = self._clock()

    # ------------------------------------------------------------------ #
    # Public interface (called from Qt main thread or hotkey thread)
    # ------------------------------------------------------------------ #

    def on_hotkey_pressed(self) -> None:
        """Call this when the hotkey fires."""
        with self._lock:
            state = self._state
            log.info("Hotkey pressed in state %s", state.value)

            if state is _State.IDLE:
                self._start_listening()

            elif state is _State.SPEAKING:
                # Stop EVA speaking immediately, then open the mic
                self._stop_speaker()
                self._start_listening()

            elif state in (_State.LISTENING, _State.FOLLOWUP):
                # Acts as a cancel: close the mic immediately
                self._cancel.set()
                self._stop_followup_timer()
                self._transition(_State.IDLE)

            elif state is _State.PROCESSING:
                # Ignore while Core is working
                log.debug("Hotkey ignored during PROCESSING/EXECUTING")

    def on_speech_started(self) -> None:
        """Call when TTS playback starts."""
        with self._lock:
            self._stop_watchdog()
            self._stop_followup_timer()
            self._transition(_State.SPEAKING)

    def on_speech_ended(self) -> None:
        """Call when TTS playback finishes.  Starts the follow-up window."""
        with self._lock:
            self._stop_watchdog()
            if self._state is _State.SPEAKING:
                self._start_followup()

    def on_core_started(self) -> None:
        """Call when Core begins processing a request."""
        with self._lock:
            if self._state not in (_State.PROCESSING,):
                self._transition(_State.PROCESSING)

    def on_core_finished(self) -> None:
        """Call when Core is done AND if EVA will NOT speak (silent result).
        If she WILL speak, on_speech_started/on_speech_ended drive the flow."""
        with self._lock:
            self._stop_watchdog()
            if self._state is _State.PROCESSING:
                # No speech → start follow-up immediately
                self._start_followup()

    def reset_to_idle(self) -> None:
        """Safely reset to IDLE (e.g. transcript ignored, noise, or cancelled)."""
        with self._lock:
            self._stop_watchdog()
            self._stop_followup_timer()
            self._transition(_State.IDLE)

    def touch(self) -> None:
        """Signal progress during long multi-step execution. Resets watchdog timer."""
        with self._lock:
            self._last_activity_time = self._clock()
            if self._state is _State.PROCESSING:
                self._restart_watchdog()

    # ------------------------------------------------------------------ #
    # Watchdog implementation
    # ------------------------------------------------------------------ #

    def _start_watchdog(self) -> None:
        self._stop_watchdog()
        self._last_activity_time = self._clock()
        t = threading.Timer(self._s.processing_timeout_s, self._watchdog_timeout)
        t.daemon = True
        self._watchdog_timer = t
        t.start()

    def _restart_watchdog(self) -> None:
        self._stop_watchdog()
        t = threading.Timer(self._s.processing_timeout_s, self._watchdog_timeout)
        t.daemon = True
        self._watchdog_timer = t
        t.start()

    def _stop_watchdog(self) -> None:
        if self._watchdog_timer is not None:
            self._watchdog_timer.cancel()
            self._watchdog_timer = None

    def _watchdog_timeout(self) -> None:
        with self._lock:
            if self._state is not _State.PROCESSING:
                return
            log.warning(
                "Watchdog: PROCESSING state timed out after %s seconds with no activity.",
                self._s.processing_timeout_s,
            )
            # 1. Briefly signal ERROR state to UI
            self._on_state_change(InterfaceState.ERROR)

            # 2. Stop any speaker action
            try:
                if self._stop_speaker:
                    self._stop_speaker()
            except Exception:
                pass

            # 3. Speak short message if speaker callback provided
            msg = "Sorry, I can't reach my brain right now."
            try:
                if self._speak_fn:
                    self._speak_fn(msg)
            except Exception:
                pass

            # 4. Return to IDLE so hotkey works again
            self._transition(_State.IDLE)

    # ------------------------------------------------------------------ #
    # Private: state transitions
    # ------------------------------------------------------------------ #

    def _transition(self, new: _State) -> None:
        """Change internal state and emit the matching InterfaceState."""
        old = self._state
        if old is new:
            return
        self._state = new
        log.debug("HotkeyFlow: %s → %s", old.value, new.value)

        # Manage watchdog on state transitions
        if new is _State.PROCESSING:
            self._start_watchdog()
        else:
            self._stop_watchdog()

        _map = {
            _State.IDLE: InterfaceState.BACKGROUND,
            _State.LISTENING: InterfaceState.LISTENING,
            _State.FOLLOWUP: InterfaceState.LISTENING,   # still looks like LISTENING
            _State.PROCESSING: InterfaceState.PROCESSING,
            _State.SPEAKING: InterfaceState.RESPONDING,
        }
        ui_state = _map.get(new, InterfaceState.BACKGROUND)
        try:
            self._on_state_change(ui_state)
        except Exception:
            log.exception("on_state_change callback raised")

    # ------------------------------------------------------------------ #
    # Private: recording
    # ------------------------------------------------------------------ #

    def _start_listening(self) -> None:
        """Open the mic and start recording in a background thread."""
        self._cancel.clear()
        self._stop_followup_timer()
        self._transition(_State.LISTENING)
        t = threading.Thread(target=self._record_and_transcribe, daemon=True)
        self._listen_thread = t
        t.start()

    def _record_and_transcribe(self) -> None:
        """Background thread: record audio, run STT, deliver transcript."""
        try:
            # Use a generous timeout: wait up to 30s for user to speak
            vs = self._vs
            import dataclasses
            listen_vs = dataclasses.replace(
                vs,
                no_speech_timeout=float(os.environ.get("EVA_NO_SPEECH_TIMEOUT", "5.0")),
                max_record_seconds=30.0,
            )
            result = record_until_silence(listen_vs, self._cancel)
        except MicError as exc:
            log.error("Microphone error: %s", exc)
            self._on_error(str(exc))
            with self._lock:
                self._transition(_State.IDLE)
            return

        with self._lock:
            if self._state not in (_State.LISTENING, _State.FOLLOWUP):
                return  # cancelled while recording
            current_state = self._state

        if result.outcome is RecordOutcome.CANCELLED:
            with self._lock:
                self._transition(_State.IDLE)
            return

        if result.outcome is RecordOutcome.NO_SPEECH or result.audio is None:
            # No speech → silent close
            with self._lock:
                if current_state is _State.FOLLOWUP:
                    self._stop_followup_timer()
                self._transition(_State.IDLE)
            return

        # Got audio — transcribe
        try:
            transcript = self._transcribe_with_fallback(result.audio)
        except SttError as exc:
            log.error("STT failed: %s", exc)
            self._on_error(str(exc))
            with self._lock:
                self._transition(_State.IDLE)
            return

        text = (transcript.text or "").strip()

        if not text or is_junk(text):
            # Noise / junk → silent close
            with self._lock:
                self._transition(_State.IDLE)
            return

        # Check end-phrase (only if it's the WHOLE utterance, not part of longer command)
        words = text.lower().split()
        if self._is_end_phrase(words):
            log.info("End-phrase detected: %r — closing mic silently", text)
            with self._lock:
                self._stop_followup_timer()
                self._transition(_State.IDLE)
            return

        # Deliver to pipeline
        with self._lock:
            self._transition(_State.PROCESSING)
        self._deliver_transcript(text)

    def _deliver_transcript(self, text: str) -> None:
        try:
            import inspect
            sig = inspect.signature(self._on_transcript)
            if len(sig.parameters) >= 2:
                self._on_transcript(text, self.is_offline)
            else:
                self._on_transcript(text)
        except Exception:
            try:
                self._on_transcript(text)
            except Exception:
                log.exception("on_transcript callback raised")

    def _transcribe_with_fallback(self, audio) -> Transcript:
        """Try Google first; fall back to Vosk only on network errors."""
        try:
            # Apply the online timeout to Google
            import dataclasses
            vs_timed = dataclasses.replace(
                self._vs,
                google_timeout_s=self._s.online_timeout_s,
                fallback_to_whisper=False,  # never fall back to Whisper
            )
            google = GoogleEngine(vs_timed)
            tr = google.transcribe(audio)
            self.is_offline = False
            return tr
        except SttError as exc:
            if is_network_error(exc):
                log.info("Google STT failed (no network), trying offline Vosk …")
                self.is_offline = True
                return self._offline.transcribe(audio)
            raise

    def _is_end_phrase(self, words: list) -> bool:
        """True only if the ENTIRE utterance matches one of the end phrases."""
        text_norm = " ".join(str(w).lower() for w in words).strip()
        for phrase in self._s.end_phrases:
            if text_norm == phrase.lower().strip():
                return True
        return False

    # ------------------------------------------------------------------ #
    # Private: follow-up window
    # ------------------------------------------------------------------ #

    def _start_followup(self) -> None:
        """Open the follow-up window for `followup_seconds` seconds."""
        self._stop_followup_timer()
        secs = self._s.followup_seconds
        self._followup_deadline = self._clock() + secs
        self._transition(_State.FOLLOWUP)

        # Start recording immediately (the mic stays open)
        self._cancel.clear()
        t = threading.Thread(target=self._record_and_transcribe, daemon=True)
        self._listen_thread = t
        t.start()

        # Also set a timer to close the mic if nothing is heard
        self._followup_timer = threading.Timer(secs, self._followup_timeout)
        self._followup_timer.daemon = True
        self._followup_timer.start()

    def _stop_followup_timer(self) -> None:
        if self._followup_timer is not None:
            self._followup_timer.cancel()
            self._followup_timer = None

    def _followup_timeout(self) -> None:
        """Called when the follow-up window expires with no speech."""
        with self._lock:
            if self._state is _State.FOLLOWUP:
                log.info("Follow-up window expired — mic closing silently")
                self._cancel.set()
                self._transition(_State.IDLE)

    # ------------------------------------------------------------------ #
    # Shutdown
    # ------------------------------------------------------------------ #

    def shutdown(self) -> None:
        """Stop all background threads."""
        self._cancel.set()
        self._stop_watchdog()
        self._stop_followup_timer()
        with self._lock:
            self._transition(_State.IDLE)
