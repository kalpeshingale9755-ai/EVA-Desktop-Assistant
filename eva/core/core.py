"""EVA Core: the controller. It receives a RequestObject and always returns a CoreResult.

Flow (COMMAND_MODE):
  PROCESSING -> find capability -> permission gate -> EXECUTING -> verify -> outcome -> BACKGROUND
CONVERSATION_MODE waits for the Brain (later stage).

Core has NO Qt and NO microphone. It is plain Python, so it is easy to test.
It never raises: whatever happens, the caller gets a CoreResult with a sentence to say.
"""
from __future__ import annotations

import dataclasses
import inspect
import threading
import time
from dataclasses import dataclass
from typing import Callable

from eva.brain import ArgSpec, Brain, BrainResult, BrainSettings, CapabilitySpec
from eva.brain.brain_settings import load_env_file
from eva.brain.gateway import GatewayUnavailable, make_gateway
from eva.common.logging_setup import get_logger
from eva.common.types import InterfaceState, Mode, TaskOutcome
from eva.core.capability import Capability, CapabilityResult
from eva.core.gate import GateDecision, PermissionGate
from eva.core.registry import CapabilityRegistry
from eva.capabilities.quick_actions import (
    battery_status,
    take_screenshot,
    tell_date,
    tell_time,
    volume_down,
    volume_mute,
    volume_up,
)
from eva.capabilities.site_search import parse_site_search
from eva.core.settings import CoreSettings
from eva.memory.habit_commands import HabitAssistant
from eva.memory.habits import HabitTracker
from eva.memory.memory_chat import MemoryChat
from eva.memory.memory_store_v2 import MemoryStoreV2
from eva.memory.session_history import SessionHistory
from eva.memory.short_term import ShortTermContext
from eva.memory.typed_memory_assistant import TypedMemoryAssistant
from eva.planner import (
    PlanOutcome,
    PlanResult,
    PlanRunner,
    PlanSettings,
    PlanStep,
    Planner,
    parse_web_command,
    web_specs,
)
from eva.planner.local_quick import parse_quick_command
from eva.planner.quick_specs import quick_specs
from eva.safety.recovery import run_with_recovery, spoken_message
from eva.safety.verifier import Verification, verify
from eva.understanding.request import InputSource, RequestObject

log = get_logger("eva.core")
_DEFAULT = object()

SAFE_TO_RETRY = {
    "screenshot", "take_screenshot",
    "open_url", "web_search", "site_search",
    "set_volume", "volume_up", "volume_down", "volume_mute",
    "get_time", "tell_time", "clock",
    "get_date", "tell_date",
    "get_battery", "battery_status",
}

NO_RETRY_CAPABILITIES = {"open_app", "open_file", "close_app"}

ACTION_NAMES = {
    "take_screenshot": "the screenshot",
    "screenshot": "the screenshot",
    "open_app": "opening the app",
    "close_app": "closing the app",
    "open_file": "opening the file",
    "open_url": "opening the website",
    "web_search": "the web search",
    "site_search": "the search",
    "set_volume": "setting the volume",
    "volume_up": "raising the volume",
    "volume_down": "lowering the volume",
    "volume_mute": "muting the sound",
    "tell_time": "telling the time",
    "tell_date": "telling the date",
    "battery_status": "checking the battery",
}


def default_core_specs() -> dict[str, CapabilitySpec]:
    return {
        "open_app": CapabilitySpec(
            name="open_app",
            description="Open an installed Windows app by its name",
            args={"name": ArgSpec(max_len=60, description="app name, e.g. notepad")},
        )
    }


def build_specs_from_registry(registry: CapabilityRegistry | None) -> dict[str, CapabilitySpec]:
    specs: dict[str, CapabilitySpec] = {}
    if registry and hasattr(registry, "names"):
        try:
            names = set(registry.names())
        except Exception:
            names = set()
    else:
        names = set()
    if "open_app" in names:
        specs["open_app"] = CapabilitySpec(
            name="open_app",
            description="Open an installed Windows app by its name",
            args={"name": ArgSpec(max_len=60, description="app name, e.g. notepad")},
        )
    if "close_app" in names:
        specs["close_app"] = CapabilitySpec(
            name="close_app",
            description="Close a running Windows app by its name",
            args={"name": ArgSpec(max_len=60, description="app name, e.g. notepad")},
        )
    if "open_file" in names:
        specs["open_file"] = CapabilitySpec(
            name="open_file",
            description="Open a file by its name",
            args={"name": ArgSpec(max_len=120, description="file name, e.g. notes.txt")},
        )
    if "site_search" in names:
        specs["site_search"] = CapabilitySpec(
            name="site_search",
            description="Search inside a specific site (YouTube, Maps, Amazon, Wikipedia, Spotify, etc.)",
            args={
                "site": ArgSpec(type="str", max_len=60, description="the site name, e.g. youtube, amazon, maps"),
                "query": ArgSpec(type="str", max_len=200, allow_special=True, description="the words to search for"),
            },
        )
    return specs


def build_specs_for_planner(registry: CapabilityRegistry | None) -> dict[str, CapabilitySpec]:
    specs = build_specs_from_registry(registry)
    if not specs:
        specs = default_core_specs()
    return {**specs, **web_specs(), **quick_specs()}


@dataclass(frozen=True)
class CoreResult:
    request_id: str
    outcome: TaskOutcome
    reply: str                    # what EVA shows and says
    reason: str                   # short code, for logs and tests
    capability: str | None = None
    seconds: float = 0.0
    display: str | None = None
    remaining: str = ""
    spoken: str | None = None
    plan: object | None = None


def run_with_timeout(fn: Callable[[], object], timeout: float):
    """Run fn in a helper thread. Raises TimeoutError if it takes too long.
    (A stuck thread cannot be killed in Python, so it is a daemon: it never blocks exit.)"""
    box: dict = {}

    def target() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - re-raised below in the caller thread
            box["error"] = exc

    thread = threading.Thread(target=target, name="eva-capability", daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        raise TimeoutError(f"no answer after {timeout:.1f}s")
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _build_memory_generate(settings: BrainSettings | None, gateway, llm_obj=None, plain_text: bool = False):
    if settings is None and llm_obj is None:
        return None
    s = settings or getattr(llm_obj, "settings", None)
    gw = gateway or getattr(llm_obj, "_gateway", None)
    if s is None and gw is None:
        return None

    def memory_generate(system_prompt: str, user_text: str) -> str:
        if s is not None and not s.enabled:
            raise GatewayUnavailable("brain disabled by setting")
        active_gw = gw or getattr(llm_obj, "_gateway", None)
        if active_gw is None:
            if s is None:
                raise GatewayUnavailable("memory classifier gateway not configured")
            active_gw = make_gateway(s)
            if llm_obj is not None and hasattr(llm_obj, "_gateway"):
                llm_obj._gateway = active_gw
        if plain_text and "response_mime_type" in inspect.signature(active_gw.generate).parameters:
            return active_gw.generate(
                system_prompt,
                [("user", user_text)],
                response_mime_type=None,
                temperature=0.3,
                max_output_tokens=120,
            )
        return active_gw.generate(system_prompt, [("user", user_text)])

    return memory_generate


class EvaCore:
    def __init__(
        self,
        registry: CapabilityRegistry | None = None,
        settings: CoreSettings | None = None,
        gate: PermissionGate | None = None,
        on_state: Callable[[InterfaceState], None] | None = None,
        brain: Brain | None | object = _DEFAULT,
        planner: Planner | None | object = _DEFAULT,
        confirm: Callable[[str], bool] | None = None,
        cancel_event: threading.Event | None = None,
        plan_settings: PlanSettings | None = None,
        memory=None,
        context: ShortTermContext | None = None,
        memory_chat: MemoryChat | None = None,
        history: SessionHistory | None = None,
        habits: HabitTracker | None = None,
        habit_assistant: HabitAssistant | None = None,
        personality=None,
        reminders=None,
        proactive=None,
    ) -> None:
        self.registry = registry if registry is not None else CapabilityRegistry()
        self.settings = settings or CoreSettings()
        self.gate = gate or PermissionGate()
        self._on_state = on_state
        self._confirm = confirm
        self._cancel_event = cancel_event
        self._plan_settings = plan_settings or PlanSettings()

        b_settings: BrainSettings | None = None
        gateway = None
        if planner is not _DEFAULT:
            self.planner: Planner | None = planner
            self.brain: Brain | None = brain if brain is not _DEFAULT else None
        elif brain is not _DEFAULT:
            if brain is None:
                self.brain = None
                self.planner = None
            elif hasattr(brain, "plan"):
                self.planner = brain
                self.brain = None
            else:
                self.brain = brain
                self.planner = None
        else:
            b_settings = BrainSettings.from_env()
            specs = build_specs_for_planner(self.registry)
            gateway = make_gateway(b_settings)
            self.planner = Planner(settings=b_settings, gateway=gateway, specs=specs,
                                   plan_settings=self._plan_settings)
            self.brain = None

        llm_obj = self.planner or self.brain
        if memory is None:
            load_env_file()
            mem_gen = _build_memory_generate(b_settings, gateway, llm_obj)
            self.memory = TypedMemoryAssistant(MemoryStoreV2(), generate=mem_gen)
        else:
            self.memory = memory
        self.context = context if context is not None else ShortTermContext()
        self.history = history if history is not None else SessionHistory()
        self.habits = habits if habits is not None else HabitTracker()
        self.habit_assistant = habit_assistant if habit_assistant is not None else HabitAssistant(self.habits)
        if memory_chat is None:
            chat_gen = _build_memory_generate(b_settings, gateway, llm_obj, plain_text=True)
            chat_store = self.memory.store if isinstance(getattr(self.memory, "store", None), MemoryStoreV2) else MemoryStoreV2()
            self.memory_chat = MemoryChat(chat_store, generate=chat_gen)
        else:
            self.memory_chat = memory_chat

        if hasattr(personality, "prepare"):
            self.personality = personality
        elif personality is True:
            self.personality = self._make_default_personality()
        else:
            self.personality = None

        self.reminders = reminders
        self.proactive = proactive

    def _make_default_personality(self):
        from eva.personality import PersonalityEngine
        return PersonalityEngine(
            session_turns=lambda limit: [
                (m["role"], m["content"]) for m in (self.history.messages() if self.history else [])
            ],
            recall=lambda q, limit: (
                [item.statement for _, item in self.memory.store.find(q, limit=limit)]
                if getattr(self, "memory", None) and getattr(self.memory, "store", None)
                else []
            ),
            habits=lambda limit: (
                [h.sentence() for h in self.habits.habits()[:limit]]
                if getattr(self, "habits", None) and hasattr(self.habits, "habits")
                else []
            ),
        )

    def _init_default_proactive(self) -> None:
        from eva.proactive import ProactiveSpeaker, AttentionState
        def get_state():
            return AttentionState(mode="command")
        self.proactive = ProactiveSpeaker(
            get_state=get_state,
            speak=lambda text: None,
        )

    def _init_default_reminders(self) -> None:
        from eva.proactive import ReminderStore, ReminderService
        if self.proactive is None:
            self._init_default_proactive()
        try:
            from eva.memory.long_term import default_path
            path = str(default_path().parent / "reminders.json")
        except Exception:
            path = "EVA/data/reminders.json"
        store = ReminderStore(path)
        self.reminders = ReminderService(store, self.proactive)
        self.proactive._on_delivery = self.reminders.handle_delivery

    def notify_task_done(self, task_id: str, text: str = "") -> None:
        if self.proactive is not None:
            from eva.proactive import SpeakRequest, Priority, messages
            self.proactive.submit(SpeakRequest(
                key=f"task:{task_id}",
                texts=messages.all_langs(lambda l: messages.task_done(text, l)),
                priority=Priority.NORMAL,
            ))

    def notify_task_failed(self, task_id: str, text: str = "") -> None:
        if self.proactive is not None:
            from eva.proactive import SpeakRequest, Priority, messages
            self.proactive.submit(SpeakRequest(
                key=f"task:{task_id}",
                texts=messages.all_langs(lambda l: messages.task_failed(text, l)),
                priority=Priority.NORMAL,
            ))

    def _handle_proactive_commands(self, request: RequestObject) -> CoreResult | None:
        from eva.proactive import parse_reminder, parse_cancel_reminders, parse_dnd, messages

        lang = "english"
        if getattr(self, "personality", None) and hasattr(self.personality, "language"):
            try:
                lang = getattr(self.personality.language.current, "value", str(self.personality.language.current))
            except Exception:
                lang = "english"

        # 1. parse_reminder (timer or reminder)
        parsed = parse_reminder(request.clean_text)
        if parsed is not None:
            if self.reminders is None:
                self._init_default_reminders()
            try:
                item = self.reminders.add_from_parsed(parsed)
            except ValueError:
                msg = messages.reminder_too_far(lang)
                return self._result(request, TaskOutcome.FAILED, "reminder_too_far", msg, capability="set_reminder")
            except OSError:
                msg = messages.reminder_failed(lang)
                return self._result(request, TaskOutcome.FAILED, "reminder_failed", msg, capability="set_reminder")
            else:
                store_items = self.reminders.store.list() if hasattr(self.reminders, "store") else [item]
                saved = any(getattr(i, "id", None) == item.id for i in store_items)
                if not saved:
                    msg = messages.reminder_failed(lang)
                    return self._result(request, TaskOutcome.FAILED, "reminder_failed", msg, capability="set_reminder")

                if parsed.kind == "timer":
                    msg = messages.timer_set(parsed.delay_seconds, lang)
                else:
                    when = messages.when_phrase(parsed.absolute, parsed.delay_seconds, parsed.clock_label, lang)
                    msg = messages.reminder_set(parsed.text, when, lang)
                return self._result(request, TaskOutcome.SUCCESS, "ok", msg, capability="set_reminder")

        # 2. cancel_reminders ("reminder", "timer", "all")
        cancel = parse_cancel_reminders(request.clean_text)
        if cancel is not None:
            if self.reminders is None:
                self._init_default_reminders()
            target_kind = None if cancel == "all" else cancel
            n = self.reminders.cancel(target_kind)
            msg = messages.reminders_cancelled(n, lang)
            return self._result(request, TaskOutcome.SUCCESS, "ok", msg, capability="cancel_reminders")

        # 3. do_not_disturb (DndCommand)
        dnd = parse_dnd(request.clean_text)
        if dnd is not None:
            if self.proactive is None:
                self._init_default_proactive()
            if dnd.action == "on":
                secs = self.proactive.set_dnd(dnd.seconds)
                msg = messages.dnd_on(secs, lang)
            else:
                self.proactive.clear_dnd()
                msg = messages.dnd_off(lang)
            return self._result(request, TaskOutcome.SUCCESS, "ok", msg, capability="do_not_disturb")

        return None

    def end_session(self) -> None:
        self.history.end_session()

    def cancel(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()

    # ---- public ---------------------------------------------------------------
    def handle(self, request: RequestObject, cancel: threading.Event | None = None) -> CoreResult:
        started = time.perf_counter()
        original_text = request.clean_text
        if cancel is not None:
            self._cancel_event = cancel
        elif self._cancel_event is None:
            self._cancel_event = threading.Event()
        try:
            result = self._handle(request, original_text=original_text)
            self._set_state(InterfaceState.BACKGROUND)
        except Exception:
            log.exception("Core crashed on request %s", request.request_id)
            self._set_state(InterfaceState.ERROR)
            result = CoreResult(request.request_id, TaskOutcome.FAILED,
                                "Something went wrong inside EVA. I wrote it in the log.",
                                "internal_error")
        result = dataclasses.replace(result, seconds=round(time.perf_counter() - started, 2))
        self.history.record(
            original_text,
            result.reply,
            request.mode.value,
            result.outcome.value,
            result.reason,
        )
        log.info("Core result | id=%s | %s | reason=%s | capability=%s | %.2fs | reply=%r",
                 result.request_id, result.outcome.value, result.reason,
                 result.capability, result.seconds, result.reply)
        return result

    # ---- steps ----------------------------------------------------------------
    def _handle(self, request: RequestObject, original_text: str | None = None) -> CoreResult:
        if original_text is None:
            original_text = request.clean_text
        self._set_state(InterfaceState.PROCESSING)
        log.info("Core received %s | mode=%s | source=%s | confidence=%s | text=%r",
                 request.request_id, request.mode.value, request.source.value,
                 request.confidence, request.clean_text)

        if request.mode is Mode.COMMAND_MODE:
            min_conf = self.settings.min_command_confidence
            if request.confidence is not None and request.confidence < min_conf:
                return self._result(request, TaskOutcome.FAILED, "low_confidence",
                                    "I'm not sure I heard that right. Please say it again.")

        # (a0) habit commands before memory commands
        hab = self.habit_assistant.handle(request.clean_text)
        if hab is not None:
            outcome = getattr(TaskOutcome, hab.get("outcome", "FAILED"), TaskOutcome.FAILED)
            return CoreResult(
                request_id=request.request_id,
                outcome=outcome,
                reply=hab["message"],
                reason="habits",
                capability=hab.get("capability"),
            )

        # (a) memory commands first (sees "yes" after "forget everything" too)
        mem = self.memory.handle(request.clean_text)
        if mem is not None:
            outcome = getattr(TaskOutcome, mem.get("outcome", "FAILED"), TaskOutcome.FAILED)
            return CoreResult(
                request_id=request.request_id,
                outcome=outcome,
                reply=mem["message"],
                reason="memory",
                capability=mem.get("capability"),
            )

        # (b) follow-ups: "again", "close it"
        rewritten = self.context.rewrite(request.clean_text)
        if rewritten:
            log.info("Follow-up %r -> %r", request.clean_text, rewritten)
            request = dataclasses.replace(request, clean_text=rewritten, mode=Mode.COMMAND_MODE)

        # (b1) proactive commands: reminders, timers, cancel reminders, do not disturb
        proactive_res = self._handle_proactive_commands(request)
        if proactive_res is not None:
            return proactive_res

        if request.mode is Mode.CONVERSATION_MODE:
            if getattr(request, "offline", False):
                return self._result(request, TaskOutcome.FAILED, "no_internet",
                                    "There is no internet connection for that request.")
            if self.planner is None and self.brain is None:
                return self._result(request, TaskOutcome.FAILED, "conversation_not_ready",
                                    f"I heard: {request.clean_text}. I can't chat yet.")
            return self._handle_with_llm(request, "CONVERSATION_MODE", original_text=original_text)

        # Local understanding, quick commands first:
        quick_match = parse_quick_command(request.clean_text)
        if quick_match:
            cap = self.registry.get(quick_match.capability)
            if cap is not None:
                quick_req = RequestObject(
                    raw_text=request.raw_text,
                    clean_text=request.clean_text,
                    source=request.source,
                    mode=Mode.COMMAND_MODE,
                    confidence=request.confidence,
                    request_id=request.request_id,
                    offline=getattr(request, "offline", False),
                )
                return self._run_capability(quick_req, cap, quick_match.args)
            elif any(k in self.registry.names() for k in ("tell_time", "tell_date", "battery_status", "volume_up", "volume_down", "volume_mute", "take_screenshot")):
                return self._result(request, TaskOutcome.FAILED, "no_capability",
                                    "I don't know how to do that yet.")

        # Local understanding, site search first (before web_search):
        hit = parse_site_search(request.clean_text)
        if hit:
            if getattr(request, "offline", False):
                return self._result(request, TaskOutcome.FAILED, "no_internet",
                                    "There is no internet connection for that request.")
            site, query = hit
            cap = self.registry.get("site_search")
            if cap is not None:
                site_req = RequestObject(
                    raw_text=request.raw_text,
                    clean_text=request.clean_text,
                    source=request.source,
                    mode=Mode.COMMAND_MODE,
                    confidence=request.confidence,
                    request_id=request.request_id,
                    offline=getattr(request, "offline", False),
                )
                return self._run_capability(site_req, cap, {"site": site, "query": query})
            elif "open_app" in self.registry.names() and not any(k in self.registry.names() for k in ("open_url", "web_search", "site_search")):
                return self._result(request, TaskOutcome.FAILED, "no_capability",
                                    "I don't know how to do that yet.")

        # Local understanding, web commands next:
        # Before LLM fallback and BEFORE open_app lookup, check web commands
        # so "open youtube" or "search for ..." do not become app searches.
        web_match = parse_web_command(request.clean_text)
        if web_match:
            if getattr(request, "offline", False):
                return self._result(request, TaskOutcome.FAILED, "no_internet",
                                    "There is no internet connection for that request.")
            cap = self.registry.get(web_match.capability)
            if cap is not None:
                web_req = RequestObject(
                    raw_text=request.raw_text,
                    clean_text=request.clean_text,
                    source=request.source,
                    mode=Mode.COMMAND_MODE,
                    confidence=request.confidence,
                    request_id=request.request_id,
                    offline=getattr(request, "offline", False),
                )
                return self._run_capability(web_req, cap, web_match.args)
            elif "open_app" in self.registry.names() and not any(k in self.registry.names() for k in ("open_url", "web_search")):
                return self._result(request, TaskOutcome.FAILED, "no_capability",
                                    "I don't know how to do that yet.")

        matches = self.registry.find(request)
        if len(matches) > 1:
            names = ", ".join(c.name for c, _ in matches)
            log.warning("Request %s matched several capabilities: %s", request.request_id, names)
            return self._result(request, TaskOutcome.FAILED, "ambiguous",
                                "I'm not sure which action you mean. Please be more specific.")

        if matches:
            capability, args = matches[0]
            return self._run_capability(request, capability, args)

        # Local understanding did not match: LLM fallback
        if self.planner is None and self.brain is None:
            return self._result(request, TaskOutcome.FAILED, "no_capability",
                                "I don't know how to do that yet.")

        return self._handle_with_llm(request, "COMMAND_MODE", original_text=original_text)

    def _run_capability(self, request: RequestObject, capability: Capability, args: dict) -> CoreResult:
        if getattr(request, "offline", False) and capability.name in ("open_url", "web_search", "site_search"):
            return self._result(request, TaskOutcome.FAILED, "no_internet",
                                "There is no internet connection for that request.", capability)

        decision = self.gate.check(capability, request)
        if decision is not GateDecision.ALLOW:
            reason = decision.value.lower()
            return self._result(
                request, TaskOutcome.FAILED, reason,
                "That needs your confirmation, and I can't ask for it yet, so I didn't do it."
                if decision is GateDecision.NEEDS_CONFIRMATION
                else "I'm not allowed to do that.",
                capability)

        return self._execute(request, capability, args)

    def _handle_with_llm(self, request: RequestObject, mode: str,
                         original_text: str | None = None) -> CoreResult:
        if getattr(request, "offline", False):
            return self._result(request, TaskOutcome.FAILED, "no_internet",
                                "There is no internet connection for that request.")
        if self.planner is not None:
            return self._handle_with_planner(request, mode, original_text=original_text)
        if self.brain is not None:
            return self._handle_with_brain(request, mode, original_text=original_text)
        return self._result(request, TaskOutcome.FAILED, "no_brain",
                            "My language brain is not available right now.")

    def _handle_with_planner(self, request: RequestObject, mode: str,
                             original_text: str | None = None) -> CoreResult:
        assert self.planner is not None
        specs = build_specs_for_planner(self.registry)
        if self.planner.specs:
            specs = {**self.planner.specs, **specs}
        if specs:
            self.planner.specs = specs

        plan = None
        if self.personality is not None:
            plan = self.personality.prepare(request.clean_text, mode)
            if plan.warnings:
                for w in plan.warnings:
                    log.warning("Personality plan warning: %s", w)

        result: PlanResult = self.planner.plan(
            request.clean_text,
            mode=mode,
            history=self.history,
            current_text=original_text,
            plan=plan,
            personality=self.personality,
        )
        log.info("Planner result | status=%s | kind=%s | outcome=%s | reply=%r",
                 result.status.value, result.kind, result.task_outcome, result.reply)
        if result.detail:
            log.info("Planner technical detail: %s", result.detail)

        if result.kind == "plan" and result.ok:
            single_step = len(result.steps) == 1
            runner = PlanRunner(
                run_step=lambda step: self._run_plan_step(step, record=single_step, original_text=request.clean_text),
                confirm=self._confirm,
                settings=self._plan_settings,
            )
            self._set_state(InterfaceState.EXECUTING)
            outcome: PlanOutcome = runner.run(result, cancel=self._cancel_event)
            self._set_state(InterfaceState.RESPONDING)
            log.info("Plan finished | outcome=%s | message=%r", outcome.outcome, outcome.message)
            for s_res in outcome.results:
                log.info("  step %s -> %s: %s", s_res.step.capability, s_res.outcome, s_res.message)

            task_outcome = getattr(TaskOutcome, outcome.outcome, TaskOutcome.FAILED)
            reason = "ok" if outcome.outcome == "SUCCESS" else f"plan_{outcome.outcome.lower()}"
            return CoreResult(
                request_id=request.request_id,
                outcome=task_outcome,
                reply=outcome.message,
                reason=reason,
                capability=None,
                display=outcome.message,
                spoken=outcome.message,
                plan=plan,
            )

        reply = self._enhance_chat_reply(request.clean_text, result)
        display = reply
        spoken = reply
        remaining = ""
        if self.personality is not None and plan is not None and reply:
            shaped = self.personality.shape_reply(reply, plan)
            spoken = shaped.spoken
            display = shaped.display
            remaining = shaped.remaining
            reply = spoken

        outcome = getattr(TaskOutcome, result.task_outcome, TaskOutcome.FAILED)
        if mode == "COMMAND_MODE":
            reason = "no_capability"
        else:
            reason = "chat" if (result.ok and result.kind == "chat") else f"planner_{result.status.value.lower()}"
        return self._result(request, outcome, reason, reply, display=display, remaining=remaining, spoken=spoken, plan=plan)

    def _run_plan_step(self, step: PlanStep, record: bool = True, original_text: str | None = None) -> tuple[str, str]:
        capability = self.registry.get(step.capability)
        if capability is None:
            log.warning("Plan step requested unknown capability '%s'", step.capability)
            return "FAILED", f"I don't know how to {step.capability}."

        step_args = step.args or {}
        if step.capability == "open_app":
            name = step_args.get("name", "")
            clean_text = f"open {name}"
        elif step.capability == "close_app":
            name = step_args.get("name", "")
            clean_text = f"close {name}"
        elif step.capability == "open_file":
            name = step_args.get("name", "")
            clean_text = f"open {name}"
        elif step.capability == "open_url":
            url = step_args.get("url", "")
            clean_text = f"open {url}"
        elif step.capability == "web_search":
            query = step_args.get("query", "")
            clean_text = f"search for {query}"
        else:
            clean_text = f"{step.capability}"

        step_request = RequestObject(
            raw_text=clean_text,
            clean_text=clean_text,
            source=InputSource.VOICE,
            mode=Mode.COMMAND_MODE,
        )

        decision = self.gate.check(capability, step_request)
        if decision is GateDecision.DENY or (decision is GateDecision.NEEDS_CONFIRMATION and not self._confirm):
            msg = ("That needs your confirmation, and I can't ask for it yet, so I didn't do it."
                   if decision is GateDecision.NEEDS_CONFIRMATION else "I'm not allowed to do that.")
            return "FAILED", msg

        if step.capability in ("volume_up", "volume_down", "volume_mute", "tell_time", "tell_date", "battery_status", "take_screenshot"):
            args = step_args
        else:
            args = capability.match(step_request)
            if args is None:
                if step.capability == "open_app":
                    return "FAILED", f"I couldn't find an app named {step_args.get('name', '')}."
                if step.capability == "open_file":
                    return "FAILED", f"I couldn't find a file named {step_args.get('name', '')}."
                args = step_args

        record_text = original_text if (original_text and clean_text == step.capability) else clean_text
        core_result = self._execute(step_request, capability, args, record=record, record_text=record_text)
        return core_result.outcome.value, core_result.reply

    def _handle_with_brain(self, request: RequestObject, mode: str,
                           original_text: str | None = None) -> CoreResult:
        if self.brain is None:
            return self._result(request, TaskOutcome.FAILED, "no_brain",
                                "My language brain is not available right now.")

        specs = build_specs_from_registry(self.registry)
        if specs:
            self.brain.specs = specs

        plan = None
        if self.personality is not None:
            plan = self.personality.prepare(request.clean_text, mode)
            if plan.warnings:
                for w in plan.warnings:
                    log.warning("Personality plan warning: %s", w)

        result = self.brain.think(
            request.clean_text,
            mode=mode,
            history=self.history,
            current_text=original_text,
            plan=plan,
            personality=self.personality,
        )
        log.info("Brain result | status=%s | kind=%s | outcome=%s | reply=%r",
                 result.status.value, result.kind, result.task_outcome, result.reply)
        if result.detail:
            log.info("Brain technical detail: %s", result.detail)

        if result.kind == "action" and result.ok and result.proposal:
            return self._handle_brain_action(request, result)

        reply = self._enhance_chat_reply(request.clean_text, result)
        display = reply
        spoken = reply
        remaining = ""
        if self.personality is not None and plan is not None and reply:
            shaped = self.personality.shape_reply(reply, plan)
            spoken = shaped.spoken
            display = shaped.display
            remaining = shaped.remaining
            reply = spoken

        outcome = getattr(TaskOutcome, result.task_outcome, TaskOutcome.FAILED)
        if mode == "COMMAND_MODE":
            reason = "no_capability"
        else:
            reason = "chat" if (result.ok and result.kind == "chat") else f"brain_{result.status.value.lower()}"
        return self._result(request, outcome, reason, reply, display=display, remaining=remaining, spoken=spoken, plan=plan)

    def _handle_brain_action(self, request: RequestObject, brain_result: BrainResult) -> CoreResult:
        proposal = brain_result.proposal
        assert proposal is not None

        capability = self.registry.get(proposal.capability)
        if capability is None:
            log.warning("Brain proposed capability '%s' which is not in registry", proposal.capability)
            return self._result(request, TaskOutcome.FAILED, "unknown_capability",
                                brain_result.reply or "I don't know how to do that yet.")

        target_name = proposal.args.get("name") or request.clean_text
        if proposal.capability == "open_app":
            clean_text = f"open {target_name}"
        elif proposal.capability == "close_app":
            clean_text = f"close {target_name}"
        else:
            clean_text = request.clean_text

        prop_request = RequestObject(
            raw_text=request.raw_text,
            clean_text=clean_text,
            source=request.source,
            mode=Mode.COMMAND_MODE,
            confidence=proposal.confidence,
            request_id=request.request_id,
        )

        decision = self.gate.check(capability, prop_request)
        if proposal.needs_confirmation or decision is GateDecision.NEEDS_CONFIRMATION:
            return self._result(
                prop_request, TaskOutcome.FAILED, "needs_confirmation",
                "That needs your confirmation, and I can't ask for it yet, so I didn't do it.",
                capability)
        if decision is not GateDecision.ALLOW:
            return self._result(
                prop_request, TaskOutcome.FAILED, decision.value.lower(),
                "I'm not allowed to do that.",
                capability)

        args = capability.match(prop_request)
        if args is None:
            if proposal.capability == "open_app":
                return self._result(prop_request, TaskOutcome.FAILED, "app_not_found",
                                    f"I couldn't find an app named {target_name}.", capability)
            args = proposal.args

        return self._execute(prop_request, capability, args)

    def _execute(
        self,
        request: RequestObject,
        capability: Capability,
        args: dict,
        record: bool = True,
        record_text: str | None = None,
    ) -> CoreResult:
        self._set_state(InterfaceState.EXECUTING)
        log.info("Executing '%s' with %s", capability.name, args)

        raw_result_box: list[CapabilityResult | None] = [None]
        crash_box: list[Exception | None] = [None]
        type_error_box: list[bool] = [False]
        verify_error_box: list[bool] = [False]
        verified_failed_box: list[bool] = [False]

        def _execute_cap() -> dict:
            try:
                res = capability.execute(args)
            except Exception as exc:
                crash_box[0] = exc
                raise
            if not isinstance(res, CapabilityResult):
                type_error_box[0] = True
                raise TypeError(f"Capability '{capability.name}' returned {type(res).__name__} instead of CapabilityResult")
            raw_result_box[0] = res
            d = {"outcome": res.outcome.value, "message": res.message, **res.details}
            if res.outcome != TaskOutcome.SUCCESS:
                d["clear_answer"] = True
            return d

        def _verify_result(res_dict: dict) -> Verification:
            if res_dict.get("outcome") in ("FAILED", "TIMEOUT", "PARTIAL"):
                return Verification(res_dict["outcome"], res_dict.get("message", ""))

            cap_res = raw_result_box[0]
            if cap_res is not None and type(capability).verify is not Capability.verify:
                try:
                    verified = capability.verify(args, cap_res)
                    if verified is False:
                        verified_failed_box[0] = True
                        res_dict["window_verified"] = False
                        return Verification("FAILED", "Could not confirm it worked.")
                    elif verified is True:
                        res_dict["window_verified"] = True
                except Exception as exc:
                    verify_error_box[0] = True
                    log.exception("Verification of '%s' failed to run", capability.name)
                    return Verification("UNKNOWN", f"verify_error: {exc}")

            v = verify(capability.name, args, res_dict)
            if v.outcome == "FAILED":
                verified_failed_box[0] = True
            elif v.outcome == "UNKNOWN" and cap_res is not None and type(capability).verify is not Capability.verify:
                return Verification("SUCCESS", res_dict.get("message", "Done."))
            return v

        timeout = getattr(capability, "timeout_s", 10.0)
        if capability.name in NO_RETRY_CAPABILITIES:
            retries = 0
            safe = False
        else:
            retries = 1 if capability.name in SAFE_TO_RETRY else 0
            safe = capability.name in SAFE_TO_RETRY

        final = run_with_recovery(
            execute=_execute_cap,
            verify_fn=_verify_result,
            retries=retries,
            safe_to_retry=safe,
            timeout=timeout,
        )

        action_name = ACTION_NAMES.get(capability.name, "that")
        speech = spoken_message(final, action_name)

        outcome_str = final.get("outcome", "FAILED")
        if record:
            self.context.record(record_text or request.clean_text, capability.name, args, outcome_str)
        self.habits.observe(capability.name, args, outcome_str)
        task_outcome = getattr(TaskOutcome, outcome_str, TaskOutcome.FAILED)

        if type_error_box[0] or crash_box[0] is not None:
            reason = "capability_error"
        elif outcome_str == "TIMEOUT":
            reason = "timeout"
        elif verify_error_box[0]:
            reason = "verify_error"
        elif verified_failed_box[0]:
            reason = "verified_failed"
        elif task_outcome == TaskOutcome.SUCCESS:
            reason = "ok"
        else:
            reason = f"capability_{outcome_str.lower()}"

        return self._result(request, task_outcome, reason, speech, capability)

    # ---- helpers --------------------------------------------------------------
    def _enhance_chat_reply(self, user_text: str, llm_result) -> str:
        reply = llm_result.reply
        status_val = getattr(llm_result.status, "value", llm_result.status)
        if status_val == "OK" and llm_result.kind == "chat":
            better = self.memory_chat.enhance(user_text, reply, kind="chat")
            if better:
                return better
        return reply

    @staticmethod
    def _result(request: RequestObject, outcome: TaskOutcome, reason: str, reply: str,
                capability: Capability | str | None = None,
                display: str | None = None,
                remaining: str = "",
                spoken: str | None = None,
                plan: object | None = None) -> CoreResult:
        cap_name = getattr(capability, "name", capability) if capability else None
        return CoreResult(
            request.request_id, outcome, reply, reason,
            cap_name,
            display=display if display is not None else reply,
            remaining=remaining,
            spoken=spoken if spoken is not None else reply,
            plan=plan,
        )

    def _set_state(self, state: InterfaceState) -> None:
        if self._on_state is None:
            return
        try:
            self._on_state(state)
        except Exception:
            log.exception("State callback failed")
