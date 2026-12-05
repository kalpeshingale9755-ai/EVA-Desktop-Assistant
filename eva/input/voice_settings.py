"""All voice-input settings in one place. Change a value here, not inside the code."""
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class VoiceSettings:
    # ---- Speech-to-text: which engine is the main one ----------------------
    # "google"  = SpeechRecognition + recognize_google() (needs internet)
    # "whisper" = faster-whisper (offline) — Whisper is NEVER used as fallback (Kalpesh rule)
    stt_engine: str = "google"

    # Google settings
    google_language: str = "en-IN"      # Indian English. Use "hi-IN" for Hindi.
    google_timeout_s: float = 8.0       # wait this long, then treat Google as failed
    google_normalize: bool = True       # make quiet recordings louder before sending
    fallback_to_whisper: bool = True    # legacy setting; Stage 13 HotkeyFlow explicitly disables this and uses Vosk
    retry_google_after_s: float = 30.0  # after a failure, skip Google for this long

    # Whisper settings (offline fallback). CPU + int8 + small model = cool laptop.
    model_name: str = "base.en"
    device: str = "cpu"
    compute_type: str = "int8"
    language: str | None = "en"
    preload_model: bool = True      # preload Whisper at start-up (only if Whisper is the main engine)

    # After you say only the wake word ("Eva"): EVA answers, then listens for the command.
    ack_text: str = "Yes boss."
    ack_settle_ms: int = 200            # pause after her voice ends, so her own voice is not recorded
    ack_fallback_ms: int = 10000        # if her voice never reports "finished", listen anyway after this

    # Microphone.
    sample_rate: int = 16000
    mic_device: int | str | None = None   # None = Windows default microphone

    # When to stop recording.
    silence_seconds: float = 0.8        # quiet for this long after speech -> stop
    max_record_seconds: float = 12.0    # hard stop (about 12s for a phrase)
    no_speech_timeout: float = 1.0      # nobody spoke -> give up (~1s for continuous listening)
    speech_threshold: float = 0.005     # loudness that counts as speech (raise if noisy room)
    min_speech_seconds: float = 0.25    # shorter sounds (clicks, coughs) are ignored

    # --- Stage 13: Hotkey flow -------------------------------------------
    # EVA_HOTKEY: key that opens the mic (default ctrl+space)
    # EVA_FOLLOWUP_SECONDS: silent mic window after each answer
    # EVA_WAKE_WORD_ENABLED: old always-listening wake word gateway (default false)
    # EVA_STT_ONLINE_TIMEOUT: seconds before falling back to offline STT
    # These are read from env in HotkeyFlowSettings.from_env().
