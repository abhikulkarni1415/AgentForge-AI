"""Phase 2 accounting: per-call Claude cost on resume (T1), normalised token fields (T2), honest totals (T3)."""

import json

from conftest import make_config

from agentforge.adapters import ClaudeAdapter, FakeAdapter, FakeStep
from agentforge.adapters.openai_compat import OpenAICompatAdapter
from agentforge.console import chat, usage_summary
from agentforge.ledger import Ledger
from agentforge.usage import Usage, from_openai_style


class CumulativeClaude(FakeAdapter):
    """Reports cost the way Claude Code does: a resumed run carries the whole conversation's total."""

    capabilities = {**FakeAdapter.capabilities, "cumulative_cost_on_resume": True}

    def __init__(self, totals):
        super().__init__()
        self.totals = list(totals)

    def run(self, req):
        res = super().run(req)
        res.usage = Usage(10, 2, 100, 50, None, self.totals.pop(0))
        res.session_id = "sess-1"  # Claude keeps the session id on --resume
        return res


def test_claude_cumulative_cost_is_recorded_per_call(repo):
    cfg, led = make_config(repo)
    ad = {"author": CumulativeClaude([0.05, 0.07, 0.10])}
    first = chat(cfg, led, ad, "hi", provider="author", session="s")
    second = chat(cfg, led, ad, "more", provider="author", session="s", resume=first["session_id"])
    third = chat(cfg, led, ad, "again", provider="author", session="s", resume=second["session_id"])
    assert first["usage"]["cost_usd"] == 0.05
    assert round(second["usage"]["cost_usd"], 6) == 0.02 and second["usage"]["reported_cost_usd"] == 0.07
    assert round(third["usage"]["cost_usd"], 6) == 0.03
    assert round(usage_summary(led)["total"]["cost_usd"], 6) == 0.10  # not 0.22
    # tokens are per run (seen in the owner's benchmark), so they are never differenced
    assert usage_summary(led)["total"]["input_tokens"] == 30


def test_resume_without_a_known_earlier_cost_stays_unknown(repo):
    cfg, led = make_config(repo)
    res = chat(cfg, led, {"author": CumulativeClaude([0.4])}, "hi", provider="author", session="s", resume="elsewhere")
    assert res["usage"]["cost_usd"] is None and res["usage"]["reported_cost_usd"] == 0.4


def test_normalised_fields_keep_raw_usage(tmp_path):
    claude = ClaudeAdapter().parse(
        json.dumps(
            {
                "type": "result",
                "result": "hi",
                "session_id": "s",
                "total_cost_usd": 0.05,
                "usage": {
                    "input_tokens": 2,
                    "cache_read_input_tokens": 17970,
                    "cache_creation_input_tokens": 13322,
                    "output_tokens": 88,
                },
            }
        ),
        "",
        0,
    )
    u = claude.usage
    assert (u.input_tokens, u.cache_read_tokens, u.cache_write_tokens, u.output_tokens) == (2, 17970, 13322, 88)
    assert claude.usage_raw["cache_creation_input_tokens"] == 13322
    oa = OpenAICompatAdapter().parse_body(
        json.dumps(
            {
                "choices": [{"message": {"content": "x"}}],
                "usage": {
                    "prompt_tokens": 120,
                    "completion_tokens": 30,
                    "prompt_tokens_details": {"cached_tokens": 100},
                    "completion_tokens_details": {"reasoning_tokens": 12},
                },
            }
        )
    )
    u = oa.usage
    assert (u.input_tokens, u.cache_read_tokens, u.output_tokens, u.reasoning_tokens) == (20, 100, 30, 12)
    assert oa.usage_raw["prompt_tokens"] == 120
    # a provider that reports no cache figure keeps its input as is, and nothing invented
    plain = from_openai_style({"prompt_tokens": 5, "completion_tokens": 1})
    assert (plain.input_tokens, plain.cache_read_tokens, plain.reasoning_tokens) == (5, None, None)


def test_totals_are_marked_partial_when_some_runs_reported_nothing(repo):
    cfg, led = make_config(repo)
    unknown = FakeAdapter(script=[FakeStep(usage=Usage())])
    chat(cfg, led, {"author": FakeAdapter()}, "hi", provider="author", session="a")
    chat(cfg, led, {"author": unknown}, "hi", provider="author", session="b")
    total = usage_summary(led)["total"]
    assert total["partial"] is True and total["unmeasured_runs"] == 1
    assert total["input_tokens"] == 100  # a lower bound, flagged as partial; the unknown run is not a zero
    assert total["processed_tokens"] == 120 and "cache_write_tokens" in total


def test_old_ledgers_are_migrated(tmp_path):
    import sqlite3

    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.execute(
        "CREATE TABLE usage(id INTEGER PRIMARY KEY, task_id TEXT NOT NULL, step_id INTEGER, provider TEXT, model "
        "TEXT, input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER, cache_write_tokens INTEGER, "
        "reasoning_tokens INTEGER, cost_usd REAL, measured INTEGER, raw TEXT, ts REAL)"
    )
    con.execute("INSERT INTO usage(task_id, provider, input_tokens, measured) VALUES('t', 'codex', 300, 1)")
    con.commit()
    con.close()
    led = Ledger(db)
    total = usage_summary(led)["total"]
    assert total["legacy_rows"] == 1 and total["input_tokens"] == 300
