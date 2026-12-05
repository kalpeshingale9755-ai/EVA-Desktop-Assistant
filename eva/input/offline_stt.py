"""Offline speech-to-text using Vosk (not Whisper).

This module is ONLY used when Google STT fails because there is no network.
The model is loaded lazily — it does NOT sit in RAM while EVA is idle.
Whisper is never used here (standing rule from Kalpesh).

Usage
-----
    from eva.input.offline_stt import VoskEngine, is_network_error

    engine = VoskEngine()          # nothing loaded yet
    # ... later, when google fails with a network error:
    text = engine.transcribe(audio_array)   # loads model on first call
    engine.unload()                # call after the conversation to free RAM
"""
from __future__ import annotations

import logging
import os
import threading
from typing import Optional

from eva.input.speech_to_text import Transcript, SttError

log = logging.getLogger("eva.offline_stt")

# ---------------------------------------------------------------------------
# Network-error detection
# ---------------------------------------------------------------------------
_NETWORK_PATTERNS = (
    "connection",
    "timed out",
    "timeout",
    "unreachable",
    "network",
    "could not be reached",
    "no route",
    "failed to establish",
    "name or service not known",
    "getaddrinfo",
    "socket",
    "errno 11001",   # Windows: host not found
    "errno 10060",   # Windows: connection timed out
    "errno 10061",   # Windows: connection refused
)


def is_network_error(exc: Exception) -> bool:
    """Return True when *exc* looks like a network / connectivity failure."""
    msg = str(exc).lower()
    return any(pat in msg for pat in _NETWORK_PATTERNS)


# ---------------------------------------------------------------------------
# Vosk engine (lazy-loaded, unloadable)
# ---------------------------------------------------------------------------
_DEFAULT_MODEL_PATH = os.environ.get(
    "EVA_VOSK_MODEL_PATH",
    os.path.join(os.path.dirname(__file__), "..", "..", "data", "vosk-model-small-en-in-0.4"),
)


class VoskEngine:
    """Offline STT using Vosk.  Loads only when first needed; can be unloaded."""

    def __init__(
        self,
        model_path: Optional[str] = None,
        sample_rate: int = 16000,
    ) -> None:
        self._model_path = model_path or _DEFAULT_MODEL_PATH
        self._sample_rate = sample_rate
        self._model = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    def _load(self) -> None:
        """Load the Vosk model if not already loaded.  Thread-safe."""
        with self._lock:
            if self._model is not None:
                return
            try:
                from vosk import Model, KaldiRecognizer  # noqa: F401 — just check import
                model_path = os.path.abspath(self._model_path)
                if not os.path.isdir(model_path):
                    raise SttError(
                        f"Vosk model not found at '{model_path}'. "
                        "Download it once: see the README for the exact command."
                    )
                log.info("Loading Vosk model from '%s' …", model_path)
                model = Model(model_path)
                self._model = model
                log.info("Vosk model loaded.")
            except SttError:
                raise
            except ImportError as exc:
                raise SttError(
                    "vosk is not installed. Run: pip install vosk"
                ) from exc
            except Exception as exc:
                raise SttError(f"Could not load Vosk model: {exc}") from exc

    # ------------------------------------------------------------------
    def transcribe(self, audio) -> Transcript:
        """Transcribe a numpy float32 audio array (16 kHz mono)."""
        self._load()
        try:
            import numpy as np
            from vosk import KaldiRecognizer
            import json as _json

            rec = KaldiRecognizer(self._model, self._sample_rate)
            # Convert float32 → int16 PCM bytes
            arr = np.asarray(audio, dtype=np.float32).reshape(-1)
            arr = np.clip(arr, -1.0, 1.0)
            pcm = (arr * 32767).astype("<i2").tobytes()

            # Feed in one chunk (Vosk works on streaming too, but one-shot is fine)
            rec.AcceptWaveform(pcm)
            result = _json.loads(rec.FinalResult())
            text = str(result.get("text", "")).strip()
            conf = result.get("confidence")
            try:
                conf = round(float(conf), 2) if conf is not None else None
            except (TypeError, ValueError):
                conf = None
            log.info("Vosk transcript: %r (confidence=%s)", text, conf)
            return Transcript(text=text, confidence=conf)
        except SttError:
            raise
        except Exception as exc:
            raise SttError(f"Vosk transcription failed: {exc}") from exc

    # ------------------------------------------------------------------
    def unload(self) -> None:
        """Release the model from RAM (call after a session ends)."""
        with self._lock:
            self._model = None
            log.info("Vosk model unloaded.")

    @property
    def is_loaded(self) -> bool:
        return self._model is not None
