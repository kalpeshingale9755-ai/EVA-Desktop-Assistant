"""EVA Stage 12c - Speaking by herself, carefully.

ProactiveSpeaker   gatekeeper: speak now / wait / show only / drop
ReminderStore + ReminderService   reminders and timers that survive restart
BatteryWatcher     low-battery warnings
parsers            local phrase readers: reminder, timer, do-not-disturb, cancel
messages           every self-started line in English, Hindi and Hinglish
"""
from . import messages
from .battery import BatteryWatcher, default_battery_reader
from .models import AttentionState, Delivery, Outcome, Priority, SpeakRequest
from .parsers import (
    DndCommand,
    ParsedReminder,
    parse_cancel_reminders,
    parse_dnd,
    parse_duration_seconds,
    parse_reminder,
)
from .reminders import Reminder, ReminderService, ReminderStore
from .settings import ProactiveSettings
from .speaker import ProactiveSpeaker

__all__ = [
    "ProactiveSettings",
    "AttentionState",
    "Delivery",
    "Outcome",
    "Priority",
    "SpeakRequest",
    "ProactiveSpeaker",
    "Reminder",
    "ReminderService",
    "ReminderStore",
    "BatteryWatcher",
    "default_battery_reader",
    "DndCommand",
    "ParsedReminder",
    "parse_cancel_reminders",
    "parse_dnd",
    "parse_duration_seconds",
    "parse_reminder",
    "messages",
]
