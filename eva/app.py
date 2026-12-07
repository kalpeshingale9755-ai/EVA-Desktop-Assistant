"""Starts the Qt app: state manager, main window, system tray, and voice input.

Stage 13 changes
----------------
- ContinuousListener is DISABLED (wake-word gateway disabled by default).
  Set EVA_WAKE_WORD_ENABLED=true in the environment to re-enable it.
- Mic now only opens on hotkey press (default: Ctrl+Space).
  Change with EVA_HOTKEY env var, e.g. EVA_HOTKEY=ctrl+alt+space.
- 10-second silent follow-up window after each answer (EVA_FOLLOWUP_SECONDS).
- Offline STT via Vosk (not Whisper) when Google fails due to no network.
  Network-only capabilities tell Kalpesh "no internet" instead of hanging.
- "Anything else boss?" prompt removed — the follow-up window is silent.
"""
import logging
import os
import sys

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from eva.common.config import load_config
from eva.common.logging_setup import get_logger
from eva.capabilities.defaults import register_default_capabilities
from eva.common.types import InterfaceState
from eva.core.runner import CoreRunner
from eva.input.hotkey import HotkeyListener
from eva.input.hotkey_flow import HotkeyFlow, HotkeyFlowSettings
from eva.input.listener import make_listen_once
from eva.input.offline_stt import VoskEngine
from eva.input.speech_to_text import SpeechToText
from eva.input.voice_settings import VoiceSettings
from eva.modes import Action, ContinuousListener, Mode, ModeManager
from eva.proactive import (
    AttentionState, BatteryWatcher, ProactiveSpeaker, ReminderService,
    ReminderStore, default_battery_reader,
)
from eva.response.speaker import build_default_speaker
from eva.understanding.request import InputSource
from eva.understanding.understand import understand
from eva.ui.hud import HudLogHandler
from eva.ui.main_window import MainWindow
from eva.ui.state_manager import StateManager
from eva.ui.tray import EvaTray

log = get_logger("eva.app")

# ---------------------------------------------------------------------------
# Stage 13 settings from environment
# ---------------------------------------------------------------------------
_WAKE_WORD_ENABLED = os.environ.get(
    "EVA_WAKE_WORD_ENABLED", "false"
).strip().lower() in ("1", "true", "yes", "on")


class SpeechBridge(QObject):
    speech_started = Signal()
    speech_ended = Signal()
    speech_error = Signal(str)


class VoiceListenerBridge(QObject):
    transcript_heard = Signal(str)
    hotkey_heard = Signal(str)
    continuous_heard = Signal(str)
    listen_error = Signal(str)


def run_app() -> int:
    config = load_config()

    app = QApplication(sys.argv)
    app.setApplicationName(config.app_name)
    app.setQuitOnLastWindowClosed(False)  # EVA keeps running in the tray

    states = StateManager()
    window = MainWindow(config, states)

    # Activity log: bridge Python log records into HUD terminal
    hud_log_handler = HudLogHandler(window.hud)
    logging.getLogger().addHandler(hud_log_handler)
    app.aboutToQuit.connect(lambda: logging.getLogger().removeHandler(hud_log_handler))

    # Voice output: bridge forwards speaker thread callbacks to UI thread
    bridge = SpeechBridge(app)
    bridge.speech_error.connect(lambda msg: log.error("Voice output error: %s", msg))

    speaker = build_default_speaker(
        on_start=bridge.speech_started.emit,
        on_end=bridge.speech_ended.emit,
        on_error=bridge.speech_error.emit,
        voice_bridge=window.voice_bridge,
    )
    app.aboutToQuit.connect(speaker.shutdown)

    # EVA Core: decides what to do and returns an outcome. It runs on its own thread.
    core_runner = CoreRunner(parent=app)
    register_default_capabilities(core_runner.registry)
    core_runner.state_changed.connect(states.set_state)
    app.aboutToQuit.connect(core_runner.end_session)
    app.aboutToQuit.connect(core_runner.shutdown)

    # Stage 12a ModeManager: manages Command and Conversation modes
    def on_mode_changed(new_mode: Mode) -> None:
        mode_label = f"{new_mode.value.upper()}_MODE"
        if hasattr(window, "hud"):
            window.hud.set_mode(mode_label)
            window.hud.log_activity(f"Mode: {new_mode.value}", "ok")

    modes = ModeManager(on_mode_changed=on_mode_changed)

    # Stage 12c Proactive System
    def get_proactive_state() -> AttentionState:
        return AttentionState(
            eva_speaking=modes._speaking,
            core_busy=(states.state in (InterfaceState.PROCESSING, InterfaceState.EXECUTING)),
            mode=modes.mode.value,
            sleeping=modes.sleeping,
            muted=modes.muted,
        )

    def speak_proactive(text: str) -> None:
        window.show_understood(text)
        if hasattr(window, "hud"):
            window.hud.add_transcript("eva", text)
        speaker.speak(text)

    def show_proactive(text: str) -> None:
        window.show_understood(text)
        if hasattr(window, "hud"):
            window.hud.add_transcript("eva", text)

    def on_proactive_delivery(delivery) -> None:
        reminders.handle_delivery(delivery)
        if hasattr(window, "hud") and hasattr(window.hud, "character"):
            if hasattr(window.hud.character, "raise_hand"):
                window.hud.character.raise_hand()

    def get_proactive_lang() -> str:
        if hasattr(core_runner.core, "personality") and core_runner.core.personality:
            try:
                return core_runner.core.personality.language.current
            except Exception:
                pass
        return "english"

    proactive = ProactiveSpeaker(
        get_state=get_proactive_state,
        speak=speak_proactive,
        show=show_proactive,
        language_fn=get_proactive_lang,
        on_delivery=on_proactive_delivery,
    )

    from eva.memory.long_term import default_path
    try:
        reminders_path = str(default_path().parent / "reminders.json")
    except Exception:
        reminders_path = "EVA/data/reminders.json"

    store = ReminderStore(reminders_path)
    reminders = ReminderService(store, proactive)

    def read_battery_status():
        try:
            from eva.capabilities.quick_actions import _read_power_status
            s = _read_power_status()
            if s["flag"] == 128 or s["percent"] > 100:
                return None
            return int(s["percent"]), bool(s["ac"] == 1)
        except Exception:
            return default_battery_reader()

    battery = BatteryWatcher(read_battery_status, proactive)

    core_runner.core.reminders = reminders
    core_runner.core.proactive = proactive

    # Stage 5: Gmail notifications (off unless EVA_MAIL_ENABLED=true and Gmail is authorized)
    from eva.mail.runtime import start_mail_monitor
    mail_monitor = start_mail_monitor(proactive)
    if mail_monitor is not None:
        app.aboutToQuit.connect(mail_monitor.stop)

    # Stage 12b: keep remaining text if reply was shortened
    last_remaining = [""]
    last_was_error = [False]

    def on_core_result(request, result) -> None:
        display_text = getattr(result, "display", None) or result.reply
        spoken_text = getattr(result, "spoken", None) or result.reply
        window.show_understood(display_text)
        if hasattr(window, "hud"):
            window.hud.add_transcript("eva", display_text)
            task_label = (request.clean_text if request and request.clean_text else getattr(result, "capability", None)) or "task"
            outcome_val = getattr(result.outcome, "value", str(result.outcome))
            window.hud.set_last_task(task_label, outcome_val)

        from eva.common.types import TaskOutcome
        is_success = (getattr(result, "outcome", None) == TaskOutcome.SUCCESS)
        last_was_error[0] = not is_success

        if request and request.source is InputSource.VOICE:
            spoke = speaker.speak(spoken_text) if spoken_text else False
            if not spoke:
                if is_success:
                    hotkey_flow.on_core_finished()
                else:
                    hotkey_flow.reset_to_idle()
        else:
            # Text input: Core finished without voice input
            if is_success:
                hotkey_flow.on_core_finished()
            else:
                hotkey_flow.reset_to_idle()

        last_remaining[0] = getattr(result, "remaining", "") or ""

        # Stage 12b & 12a integration:
        from eva.personality import reply_expects_answer
        plan = getattr(result, "plan", None)
        mode_str = getattr(plan, "mode", None) if plan else None
        if is_success and ((mode_str == "command" and reply_expects_answer(spoken_text)) or (spoken_text and spoken_text.strip().endswith("?"))):
            modes.expect_followup()

        if result.reason == "internal_error":
            QTimer.singleShot(
                2000,
                lambda: states.set_state(InterfaceState.BACKGROUND)
                if states.state == InterfaceState.ERROR
                else None,
            )

    core_runner.result_ready.connect(on_core_result)

    # Typed OR spoken text -> Understanding System -> EVA Core.
    def handle_input(raw_text: str, source: InputSource, confidence: float | None = None,
                      force_command: bool = False, offline: bool = False) -> None:
        proactive.note_user_activity()
        if hasattr(window, "hud"):
            window.hud.add_transcript("user", raw_text)
        clean_norm = " ".join((raw_text or "").lower().split()).strip(" .,!?")
        if clean_norm in ("stop", "cancel", "eva stop", "eva cancel", "hey eva stop", "hey eva cancel"):
            core_runner.cancel()
            speaker.stop()
            if source is InputSource.VOICE:
                hotkey_flow.reset_to_idle()
            return
        if clean_norm in ("continue", "go on", "tell me more", "more", "aur batao", "aage batao") and last_remaining[0]:
            cont = last_remaining[0]
            last_remaining[0] = ""
            window.show_understood(cont)
            if hasattr(window, "hud"):
                window.hud.add_transcript("eva", cont)
            if source is InputSource.VOICE:
                spoke = speaker.speak(cont)
                if not spoke:
                    hotkey_flow.on_core_finished()
            else:
                hotkey_flow.on_core_finished()
            return
        request = understand(raw_text, source, confidence, force_command=force_command, offline=offline)
        if request is None:
            window.show_understood("Nothing to do.")
            if source is InputSource.VOICE:
                hotkey_flow.reset_to_idle()
            return
        if hasattr(window, "hud"):
            window.hud.set_mode(request.mode)
        log.info(
            "Request %s | source=%s | mode=%s | confidence=%s | text=%s",
            request.request_id, request.source.value,
            request.mode.value, request.confidence, request.clean_text,
        )
        prefix = "Heard: " if source is InputSource.VOICE else ""
        window.show_understood(f"{prefix}[{request.mode.value}] {request.clean_text}")
        core_runner.submit(request)

    window.text_submitted.connect(lambda text: handle_input(text, InputSource.TEXT))

    # ------------------------------------------------------------------ #
    # Stage 13: HotkeyFlow — the new voice input system
    # ------------------------------------------------------------------ #

    voice_settings = VoiceSettings()
    stt = SpeechToText(voice_settings)
    offline_stt = VoskEngine()

    hk_settings = HotkeyFlowSettings.from_env()

    # Bridge: HotkeyFlow runs on background threads, so we emit signals to
    # deliver transcripts and state changes to the Qt main thread safely.
    listener_bridge = VoiceListenerBridge(app)

    def _on_hkflow_state(ui_state: InterfaceState) -> None:
        """Called from HotkeyFlow background thread → emit signal for Qt."""
        states.set_state(ui_state)

    hotkey_flow = HotkeyFlow(
        settings=hk_settings,
        voice_settings=voice_settings,
        stt=stt,
        offline_stt=offline_stt,
        on_transcript=listener_bridge.hotkey_heard.emit,
        on_error=listener_bridge.listen_error.emit,
        on_state_change=_on_hkflow_state,
        stop_speaker=speaker.stop,
        speak=speaker.speak,
    )
    core_runner.state_changed.connect(lambda _: hotkey_flow.touch())
    app.aboutToQuit.connect(hotkey_flow.shutdown)

    # When the hotkey flow delivers a transcript, process it (wake word satisfied)
    def on_hotkey_heard(text: str) -> None:
        proactive.note_user_activity()
        if hasattr(window, "hud") and hasattr(window.hud, "poke"):
            window.hud.poke()
        clean_text = (text or "").strip()
        if not clean_text or len(clean_text) < 2:
            log.info("Hotkey heard empty or noise text (%r); resetting to idle", text)
            hotkey_flow.reset_to_idle()
            return
        d = modes.handle_transcript(clean_text, wake_word_satisfied=True)
        if d.action is Action.RUN:
            is_offline = getattr(hotkey_flow, "is_offline", False)
            handle_input(d.text, InputSource.VOICE, force_command=(d.mode is Mode.COMMAND),
                         offline=is_offline)
        elif d.action is Action.PROMPT and d.prompt:
            window.show_understood(d.prompt)
            if hasattr(window, "hud"):
                window.hud.add_transcript("eva", d.prompt)
            spoke = speaker.speak(d.prompt)
            if not spoke:
                hotkey_flow.on_core_finished()
        else:
            # Action.IGNORE or any unhandled decision
            log.info("ModeManager ignored hotkey transcript (%s); resetting to idle", d.reason)
            hotkey_flow.reset_to_idle()

        if modes.sleeping and hasattr(window, "hud") and hasattr(window.hud, "sleep_now"):
            window.hud.sleep_now()

    # When ContinuousListener delivers a transcript (wake word required)
    def on_continuous_heard(text: str) -> None:
        proactive.note_user_activity()
        if hasattr(window, "hud") and hasattr(window.hud, "poke"):
            window.hud.poke()
        clean_text = (text or "").strip()
        if not clean_text:
            return
        d = modes.handle_transcript(clean_text, wake_word_satisfied=False)
        if d.action is Action.RUN:
            handle_input(d.text, InputSource.VOICE, force_command=(d.mode is Mode.COMMAND),
                         offline=False)
        elif d.action is Action.PROMPT and d.prompt:
            window.show_understood(d.prompt)
            if hasattr(window, "hud"):
                window.hud.add_transcript("eva", d.prompt)
            speaker.speak(d.prompt)

        if modes.sleeping and hasattr(window, "hud") and hasattr(window.hud, "sleep_now"):
            window.hud.sleep_now()

    def on_touch_wake() -> None:
        log.info("Character woke by touch")
        if modes.sleeping:
            modes.sleeping = False
        on_hotkey_heard("EVA")

    if hasattr(window, "hud") and hasattr(window.hud.orb, "woke_by_touch"):
        window.hud.orb.woke_by_touch.connect(on_touch_wake)

    def on_listen_error(err_msg: str) -> None:
        log.warning("Voice input error: %s", err_msg)
        if hasattr(window, "hud"):
            window.hud.log_activity(f"Voice error: {err_msg}", "error")

    listener_bridge.hotkey_heard.connect(on_hotkey_heard)
    listener_bridge.continuous_heard.connect(on_continuous_heard)
    listener_bridge.transcript_heard.connect(on_hotkey_heard)
    listener_bridge.listen_error.connect(on_listen_error)

    # Wire TTS events into HotkeyFlow
    def on_speech_started() -> None:
        states.set_state(InterfaceState.RESPONDING)
        modes.on_speaking_started()
        hotkey_flow.on_speech_started()   # Stage 13: mic already closed by HotkeyFlow state

    def on_speech_ended() -> None:
        modes.on_speaking_finished()
        proactive.note_eva_speech_finished()
        if last_was_error[0]:
            last_was_error[0] = False
            hotkey_flow.reset_to_idle()
            if states.state == InterfaceState.RESPONDING:
                states.set_state(InterfaceState.BACKGROUND)
        else:
            hotkey_flow.on_speech_ended()     # Stage 13: starts the silent follow-up window
        if states.state == InterfaceState.RESPONDING:
            # HotkeyFlow will transition to LISTENING (follow-up); do not force BACKGROUND
            pass

    bridge.speech_started.connect(on_speech_started)
    bridge.speech_ended.connect(on_speech_ended)

    # Wire hotkey
    hotkey_listener = HotkeyListener(hk_settings.hotkey, parent=app)
    hotkey_listener.pressed.connect(hotkey_flow.on_hotkey_pressed)
    registered = hotkey_listener.start()
    if not registered:
        log.error(
            "Could not register hotkey '%s'. Try a different key with EVA_HOTKEY env var.",
            hk_settings.hotkey,
        )
        if hasattr(window, "hud"):
            window.hud.log_activity(
                f"Hotkey '{hk_settings.hotkey}' could not be registered. "
                "Change EVA_HOTKEY env var.", "error"
            )
    else:
        log.info("Hotkey registered: %s", hk_settings.hotkey)

    app.aboutToQuit.connect(hotkey_listener.stop)

    # ------------------------------------------------------------------ #
    # Stage 13: Old always-on ContinuousListener (wake-word gateway)
    # Disabled by default. Enable with EVA_WAKE_WORD_ENABLED=true.
    # ------------------------------------------------------------------ #
    listener = None
    if _WAKE_WORD_ENABLED:
        log.info("Wake word gateway ENABLED (EVA_WAKE_WORD_ENABLED=true)")
        listen_fn = make_listen_once(voice_settings)
        listener = ContinuousListener(
            listen_once=listen_fn,
            on_transcript=listener_bridge.continuous_heard.emit,
            on_error=lambda exc: listener_bridge.listen_error.emit(str(exc)),
        )
        listener.start()
        app.aboutToQuit.connect(listener.stop)
        if hasattr(window, "hud"):
            window.hud.log_activity("Wake word gateway ACTIVE", "ok")
    else:
        log.info(
            "Wake word gateway DISABLED (hotkey mode active). "
            "Set EVA_WAKE_WORD_ENABLED=true to re-enable."
        )

    # Step 6: 1000ms QTimer for ModeManager timeouts and scheduled prompts
    tick_timer = QTimer(app)

    def on_tick() -> None:
        reminders.tick()
        battery.tick()
        proactive.tick()
        log.debug("Proactive waiting: %s", proactive.why_waiting())
        d = modes.tick()
        if d.action is Action.PROMPT and d.prompt:
            window.show_understood(d.prompt)
            if hasattr(window, "hud"):
                window.hud.add_transcript("eva", d.prompt)
            # Stage 13: mode-tick prompts are display-only (no voice for follow-up hints)
        if hasattr(window, "hud"):
            window.hud.status.set_value("STATE", modes.status().upper())

    tick_timer.timeout.connect(on_tick)
    tick_timer.start(1000)

    # Welcome transcript & activity logs
    if hasattr(window, "hud"):
        window.hud.add_transcript("eva", "Good evening. All systems are online. How may I help?")
        window.hud.log_activity("EVA core online", "ok")

    hint = f"Press {hk_settings.hotkey.upper()} to talk, or type here (Enter to send)"
    if hasattr(window, "hud"):
        window.hud.set_input_hint(hint)
    window.show_understood(f"Press {hk_settings.hotkey.upper()} to talk.")

    # Step 8: System tray with Mute/Unmute support
    def on_mute_toggled(muted: bool) -> None:
        modes.set_muted(muted)
        if muted:
            if listener is not None:
                listener.pause()
            if hasattr(window, "hud"):
                window.hud.status.set_value("STATE", "MUTED")
        else:
            if listener is not None:
                listener.resume()
            if hasattr(window, "hud"):
                window.hud.status.set_value("STATE", modes.status().upper())

    tray = None
    if QSystemTrayIcon.isSystemTrayAvailable():
        tray = EvaTray(window, states, app, on_mute_toggled=on_mute_toggled)
        tray.show()
        window.set_tray_available(True)
    else:
        log.warning("No system tray found. Closing the window will quit EVA.")
        app.setQuitOnLastWindowClosed(True)

    if not (config.start_hidden and tray is not None):
        window.show()

    return app.exec()
