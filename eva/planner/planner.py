"""Planner: the single LLM fallback for Core (replaces brain.think from Stage 5).

    planner = Planner(settings=settings, gateway=gateway, specs=specs)
    result = planner.plan("search for python tutorials and open youtube", mode)

plan() is BLOCKING (up to the gateway timeout). Call it from a worker thread.
It never raises and never runs anything. Share ONE gateway object with Brain so
both use the same rate guard:  gateway = make_gateway(settings)
"""
from __future__ import annotations

import logging
from typing import Dict, Optional

from eva.brain.brain_settings import BrainSettings
from eva.brain.brain_types import BrainStatus
from eva.brain.gateway import (BaseGateway, GatewayBadResponse, GatewayError, GatewayRateLimited,
                               GatewayTimeout, GatewayUnavailable, make_gateway, with_history)
from eva.brain.interpreter import InterpretError
from eva.brain.specs import CapabilitySpec, default_specs

from .plan_interpreter import interpret_plan
from .plan_prompts import build_plan_prompt
from .plan_settings import PlanSettings
from .plan_specs import web_specs
from .plan_types import PlanResult

log = logging.getLogger("eva.planner")

_SAY = {
    BrainStatus.UNAVAILABLE: "My language brain is not available right now.",
    BrainStatus.RATE_LIMITED: "I am a bit busy. Please try again in a minute.",
    BrainStatus.TIMEOUT: "That took too long. Please try again.",
    BrainStatus.REJECTED: "I could not understand that safely. Please say it again.",
    BrainStatus.ERROR: "Something went wrong in my brain. Please try again.",
}


class Planner:
    def __init__(self, settings: Optional[BrainSettings] = None,
                 gateway: Optional[BaseGateway] = None,
                 specs: Optional[Dict[str, CapabilitySpec]] = None,
                 plan_settings: Optional[PlanSettings] = None,
                 history=None):
        self.settings = settings or BrainSettings.from_env()
        self.plan_settings = plan_settings or PlanSettings()
        self.specs = specs if specs is not None else {**default_specs(), **web_specs()}
        self._gateway = gateway
        self._history = history

    def clear_history(self) -> None:
        if self._history is not None:
            self._history.end_session()

    def plan(self, text: str, mode: str = "COMMAND_MODE", history=None,
             current_text: Optional[str] = None,
             plan=None, personality=None) -> PlanResult:
        text = (text or "").strip()[: self.settings.max_input_chars]
        if not text:
            return self._fail(BrainStatus.REJECTED, "empty input")
        if not self.settings.enabled:
            return self._fail(BrainStatus.UNAVAILABLE, "brain disabled by setting")
        try:
            if self._gateway is None:
                self._gateway = make_gateway(self.settings)
            active_history = history if history is not None else self._history
            user_msg = ((current_text if current_text is not None else text) or "").strip()[: self.settings.max_input_chars] or text
            if plan is None and personality is not None:
                plan = personality.prepare(user_msg, mode)
            system_prompt, messages = with_history(
                build_plan_prompt(self.specs, mode, self.plan_settings.max_steps),
                user_msg,
                active_history,
                logger=log,
                plan=plan,
            )
            raw = self._gateway.generate(system_prompt, messages)
            kind, reply, steps, needs_conf = interpret_plan(
                raw, self.specs, self.settings.min_confidence, self.plan_settings.max_steps)
        except GatewayRateLimited as exc:
            return self._fail(BrainStatus.RATE_LIMITED, str(exc))
        except GatewayTimeout as exc:
            return self._fail(BrainStatus.TIMEOUT, str(exc))
        except GatewayUnavailable as exc:
            return self._fail(BrainStatus.UNAVAILABLE, str(exc))
        except GatewayBadResponse as exc:
            return self._fail(BrainStatus.ERROR, str(exc))
        except InterpretError as exc:
            return self._fail(BrainStatus.REJECTED, str(exc))
        except GatewayError as exc:
            return self._fail(BrainStatus.ERROR, str(exc))
        except Exception as exc:  # never let the Planner crash EVA
            log.exception("unexpected planner error")
            return self._fail(BrainStatus.ERROR, f"unexpected: {type(exc).__name__}")

        log.info("plan ok kind=%s steps=%s", kind, [s.capability for s in steps])
        return PlanResult(BrainStatus.OK, kind=kind, reply=reply, steps=steps,
                          needs_confirmation=needs_conf)

    @staticmethod
    def _fail(status: BrainStatus, detail: str) -> PlanResult:
        log.warning("planner %s: %s", status.value, detail)
        detail_low = (detail or "").lower()
        if status == BrainStatus.TIMEOUT or "timeout" in detail_low or "timed out" in detail_low or "no internet" in detail_low or "cannot reach" in detail_low:
            reply = "Sorry, I can't reach my brain right now."
        elif "model not found" in detail_low or "rejected request" in detail_low or "404" in detail_low or "400" in detail_low or "403" in detail_low:
            reply = "Sorry, my brain has a problem. Please check the settings."
        else:
            reply = _SAY.get(status, "Sorry, I can't reach my brain right now.")
        return PlanResult(status, kind="unknown", reply=reply, detail=detail)
