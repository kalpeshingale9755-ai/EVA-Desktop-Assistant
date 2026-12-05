"""Speech-to-text listener function for Stage 12a ContinuousListener."""
from __future__ import annotations

import dataclasses
import threading
from typing import Callable, Optional

from eva.common.logging_setup import get_logger
from eva.input.audio_recorder import MicError, RecordOutcome, record_until_silence
from eva.input.speech_to_text import SpeechToText, SttError
from eva.input.voice_logic import is_junk
from eva.input.voice_settings import VoiceSettings

log = get_logger("eva.listener")


def make_listen_once(
    settings: Optional[VoiceSettings] = None,
    stt: Optional[SpeechToText] = None,
    cancel: Optional[threading.Event] = None,
) -> Callable[[], Optional[str]]:
    """Creates a reusable listen_once() callable using the configured STT engine.

    Listens up to ~1 s for speech start and ~12 s for a phrase.
    Returns text, returns None if nothing / not understood,
    and lets real errors (no internet, mic missing) raise.
    """
    s = settings or VoiceSettings()
    engine = stt or SpeechToText(s)

    listen_settings = dataclasses.replace(
        s,
        no_speech_timeout=1.0,
        max_record_seconds=12.0,
    )

    def _listen() -> Optional[str]:
        c = cancel or threading.Event()
        result = record_until_silence(listen_settings, c)
        if result.outcome is RecordOutcome.CANCELLED or result.outcome is RecordOutcome.NO_SPEECH:
            return None
        if result.audio is None:
            return None

        transcript = engine.transcribe(result.audio)
        text = (transcript.text or "").strip()
        if not text or is_junk(text):
            return None
        return text

    return _listen


_DEFAULT_LISTENER: Optional[Callable[[], Optional[str]]] = None


def listen_once(
    settings: Optional[VoiceSettings] = None,
    stt: Optional[SpeechToText] = None,
) -> Optional[str]:
    """Single listen_once() call for ContinuousListener."""
    global _DEFAULT_LISTENER
    if settings is not None or stt is not None or _DEFAULT_LISTENER is None:
        fn = make_listen_once(settings, stt)
        if settings is None and stt is None:
            _DEFAULT_LISTENER = fn
        return fn()
    return _DEFAULT_LISTENER()
