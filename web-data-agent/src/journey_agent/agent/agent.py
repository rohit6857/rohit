"""The journey agent: Claude (Anthropic SDK, Messages API) with a manual tool
loop. The loop runs on your machine or server, next to your BigQuery
credentials; only query results summarised as text are sent to Claude."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Callable

import anthropic

from ..analyses.base import Context
from .prompts import REPORT_PLAYBOOKS, SYSTEM_PROMPT
from .tools import Toolbox, ToolError, catalog_text

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass
class TurnResult:
    text: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    stop_reason: str | None = None


class JourneyAgent:
    def __init__(self, ctx: Context, client: anthropic.Anthropic | None = None,
                 on_event: Callable[[str, Any], None] | None = None):
        self.ctx = ctx
        s = ctx.settings
        self.client = client or anthropic.Anthropic()
        self.model = s.get("agent.model", "claude-opus-5-5")
        self.effort = s.get("agent.effort", "high")
        self.max_rounds = int(s.get("agent.max_tool_rounds", 25))
        self.toolbox = Toolbox(ctx)
        self.tools = self.toolbox.definitions()
        self.system = [{"type": "text", "text": self._system_prompt(),
                        "cache_control": {"type": "ephemeral"}}]
        self.messages: list[dict[str, Any]] = []
        self.on_event = on_event or (lambda kind, payload: None)

    def _system_prompt(self) -> str:
        s = self.ctx.settings
        unit = s.get("forms.traffic_unit", "users")
        page_re = s.get("forms.start_page_regex")
        return SYSTEM_PROMPT.format(
            traffic_unit=unit,
            form_page_note=f" or a view of a page matching {page_re}" if page_re else "",
            primary=s.primary_conversion,
            conversions=", ".join(f"{c['key']} (event {c['event_name']})" for c in s.conversions),
            channels=", ".join(s.channels),
            page_groups=", ".join(s.page_groups),
            funnels=", ".join(f["name"] for f in s.funnels) or "none",
            lookback=s.get("defaults.lookback_days", 90),
            min_base=s.get("defaults.min_sessions_for_rates", 100),
            catalog=catalog_text(self.ctx),
        )

    # ------------------------------------------------------------------ API
    def _create(self):
        # Messages API, Claude Opus 5.5, adaptive thinking (always on for this model), effort control,
        # and server-side fallback so a classifier refusal is retried on the recommended model.
        return self.client.beta.messages.create(
            model=self.model,
            max_tokens=16000,
            system=self.system,
            tools=self.tools,
            messages=self.messages,
            thinking={"type": "adaptive"},
            output_config={"effort": self.effort},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        )

    def ask(self, question: str) -> TurnResult:
        """One user turn; keeps the conversation so follow-ups have context."""
        self.messages.append({"role": "user", "content": question})
        calls: list[dict[str, Any]] = []
        for _ in range(self.max_rounds):
            response = self._create()
            # keep content blocks unchanged (thinking blocks must be passed back as-is)
            self.messages.append({"role": "assistant", "content": response.content})
            stop = response.stop_reason

            if stop == "refusal":
                return TurnResult("The request was declined by the model's safety system. Rephrase the question.",
                                  calls, stop)
            if stop == "pause_turn":
                continue
            tool_uses = [b for b in response.content if b.type == "tool_use"]
            if stop == "max_tokens" and tool_uses:
                # a cut-off tool call may have truncated input: ask the model to retry it
                self.messages.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": b.id, "is_error": True,
                     "content": "Output limit reached before this call finished. Retry with a shorter input."}
                    for b in tool_uses]})
                continue
            if stop != "tool_use" or not tool_uses:
                return TurnResult(self._text(response), calls, stop)

            results = []
            for b in tool_uses:
                self.on_event("tool_call", {"name": b.name, "input": b.input})
                try:
                    out = self.toolbox.call(b.name, b.input)
                    results.append({"type": "tool_result", "tool_use_id": b.id, "content": out})
                    calls.append({"name": b.name, "input": b.input, "ok": True})
                except ToolError as e:
                    results.append({"type": "tool_result", "tool_use_id": b.id, "content": str(e),
                                    "is_error": True})
                    calls.append({"name": b.name, "input": b.input, "ok": False, "error": str(e)})
                except Exception as e:  # unexpected failure: report it, keep the loop alive
                    log.exception("tool %s failed", b.name)
                    results.append({"type": "tool_result", "tool_use_id": b.id,
                                    "content": f"Internal error: {type(e).__name__}: {e}", "is_error": True})
                    calls.append({"name": b.name, "input": b.input, "ok": False, "error": str(e)})
                self.on_event("tool_result", calls[-1])
            # all results for this turn go back in one user message
            self.messages.append({"role": "user", "content": results})
        return TurnResult("Stopped after the maximum number of tool rounds (agent.max_tool_rounds).", calls,
                          "max_rounds")

    def report(self, kind: str = "monthly", start: str | None = None, end: str | None = None) -> TurnResult:
        import datetime as dt

        end_d = dt.date.fromisoformat(end) if end else self.ctx.latest_date()
        start_d = dt.date.fromisoformat(start) if start else end_d - dt.timedelta(days=29)
        if kind not in REPORT_PLAYBOOKS:
            raise ValueError(f"Unknown report {kind}. Options: {sorted(REPORT_PLAYBOOKS)}")
        return self.ask(REPORT_PLAYBOOKS[kind].format(start=start_d, end=end_d))

    @staticmethod
    def _text(response) -> str:
        return "\n".join(b.text for b in response.content if b.type == "text").strip()

    def transcript(self) -> str:
        def ser(c):
            if isinstance(c, str):
                return c
            return [b.model_dump() if hasattr(b, "model_dump") else b for b in c]

        return json.dumps([{"role": m["role"], "content": ser(m["content"])} for m in self.messages],
                          default=str, indent=1)
