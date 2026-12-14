"""Agent loop with a scripted fake Claude client (no API calls)."""
from types import SimpleNamespace as NS

import pytest

from journey_agent.agent.agent import JourneyAgent
from journey_agent.agent.tools import Toolbox, ToolError


class FakeClient:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        self.beta = NS(messages=NS(create=self.create))

    def create(self, **kw):
        self.calls.append(kw)
        return self.script.pop(0)


def tool_use(i, name, inp):
    return NS(type="tool_use", id=f"tu_{i}", name=name, input=inp)


def text(t):
    return NS(type="text", text=t)


def test_loop_runs_tools_and_answers(demo_ctx):
    script = [
        NS(stop_reason="tool_use", content=[
            tool_use(1, "run_analysis", {"name": "kpi_breakdown", "params": {"dimensions": ["channel"]}}),
            tool_use(2, "run_analysis", {"name": "nope"}),
        ]),
        NS(stop_reason="end_turn", content=[text("Paid Search leads.")]),
    ]
    client = FakeClient(script)
    agent = JourneyAgent(demo_ctx, client=client)
    out = agent.ask("Which channel converts best?")
    assert out.text == "Paid Search leads."
    assert [c["ok"] for c in out.tool_calls] == [True, False]
    # both results returned in one user message, the bad one flagged as an error
    results = agent.messages[2]["content"]
    assert len(results) == 2 and results[1]["is_error"] is True
    assert "result_id: r" in results[0]["content"]
    kw = client.calls[0]
    assert kw["model"] == "claude-opus-5-5"
    assert kw["fallbacks"] == "default"
    assert kw["thinking"] == {"type": "adaptive"}
    assert "web to form %" in kw["system"][0]["text"]


def test_refusal_is_handled(demo_ctx):
    client = FakeClient([NS(stop_reason="refusal", content=[])])
    out = JourneyAgent(demo_ctx, client=client).ask("x")
    assert out.stop_reason == "refusal"


def test_run_sql_guards(demo_ctx):
    tb = Toolbox(demo_ctx)
    assert "result_id" in tb.call("run_sql", {"sql": "SELECT channel, COUNT(*) n FROM sessions GROUP BY 1"})
    for bad in ["DELETE FROM sessions WHERE TRUE",
                "SELECT * FROM ga4_events",
                "SELECT 1; DROP TABLE sessions",
                "WITH x AS (SELECT 1) SELECT * FROM x JOIN secret_table USING (a)"]:
        with pytest.raises(ToolError):
            tb.call("run_sql", {"sql": bad})


def test_chart_and_report(demo_ctx, tmp_path):
    tb = Toolbox(demo_ctx)
    tb.reports_dir = tmp_path
    out = tb.call("run_analysis", {"name": "kpi_breakdown", "params": {"dimensions": ["channel"]}})
    rid = out.split("\n")[0].split(": ")[1]
    link = tb.call("make_chart", {"result_id": rid, "kind": "barh", "x": "channel", "y": ["submit_rate"],
                                  "title": "Submit rate by channel"})
    assert link.startswith("![") and (tmp_path / "charts").exists()
    saved = tb.call("save_report", {"title": "Test", "markdown": "hello " + link})
    assert saved.startswith("saved:")
