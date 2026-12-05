import threading
import unittest
from unittest.mock import MagicMock, patch

from eva.input.audio_recorder import MicError, RecordOutcome, RecordResult
from eva.input.listener import listen_once, make_listen_once
from eva.input.speech_to_text import SttError, Transcript
from eva.input.voice_settings import VoiceSettings


class ListenOnceTests(unittest.TestCase):
    def test_no_speech_returns_none(self):
        with patch("eva.input.listener.record_until_silence") as mock_record:
            mock_record.return_value = RecordResult(RecordOutcome.NO_SPEECH)
            stt = MagicMock()
            fn = make_listen_once(VoiceSettings(), stt)
            self.assertIsNone(fn())
            stt.transcribe.assert_not_called()

    def test_cancelled_returns_none(self):
        with patch("eva.input.listener.record_until_silence") as mock_record:
            mock_record.return_value = RecordResult(RecordOutcome.CANCELLED)
            stt = MagicMock()
            fn = make_listen_once(VoiceSettings(), stt)
            self.assertIsNone(fn())
            stt.transcribe.assert_not_called()

    def test_junk_returns_none(self):
        with patch("eva.input.listener.record_until_silence") as mock_record:
            mock_record.return_value = RecordResult(RecordOutcome.OK, audio=b"fake_audio")
            stt = MagicMock()
            stt.transcribe.return_value = Transcript("...", 0.5)
            fn = make_listen_once(VoiceSettings(), stt)
            self.assertIsNone(fn())

    def test_valid_speech_returns_text(self):
        with patch("eva.input.listener.record_until_silence") as mock_record:
            mock_record.return_value = RecordResult(RecordOutcome.OK, audio=b"fake_audio")
            stt = MagicMock()
            stt.transcribe.return_value = Transcript("open chrome", 0.95)
            fn = make_listen_once(VoiceSettings(), stt)
            self.assertEqual(fn(), "open chrome")

    def test_mic_error_raises(self):
        with patch("eva.input.listener.record_until_silence") as mock_record:
            mock_record.side_effect = MicError("Mic disconnected")
            fn = make_listen_once(VoiceSettings(), MagicMock())
            with self.assertRaises(MicError):
                fn()

    def test_stt_error_raises(self):
        with patch("eva.input.listener.record_until_silence") as mock_record:
            mock_record.return_value = RecordResult(RecordOutcome.OK, audio=b"fake_audio")
            stt = MagicMock()
            stt.transcribe.side_effect = SttError("No internet connection")
            fn = make_listen_once(VoiceSettings(), stt)
            with self.assertRaises(SttError):
                fn()

    def test_settings_overrides_timing(self):
        with patch("eva.input.listener.record_until_silence") as mock_record:
            mock_record.return_value = RecordResult(RecordOutcome.NO_SPEECH)
            fn = make_listen_once(VoiceSettings(speech_threshold=0.02), MagicMock())
            fn()
            call_args = mock_record.call_args[0]
            settings_used = call_args[0]
            self.assertEqual(settings_used.no_speech_timeout, 1.0)
            self.assertEqual(settings_used.max_record_seconds, 12.0)
            self.assertEqual(settings_used.speech_threshold, 0.02)


if __name__ == "__main__":
    unittest.main()
