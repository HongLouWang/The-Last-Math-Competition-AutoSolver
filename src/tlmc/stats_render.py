"""Rich rendering of the statistics payload for `tlmc stats`."""

from __future__ import annotations

from typing import Any

from rich.console import Console
from rich.markup import escape
from rich.table import Table

_CLASSES = ("proved", "disproved", "unprovable", "no_conclusion", "in_progress")
_USAGE_COLS = (
    "runs",
    "total_tokens",
    "input_tokens",
    "output_tokens",
    "cache_hit_tokens",
    "cache_miss_tokens",
    "cache_write_30m_tokens",
    "cache_write_12h_tokens",
    "cost_usd",
    "llm_calls",
    "tool_calls",
)


def _pct(v: float | None) -> str:
    return "-" if v is None else f"{v * 100:.1f}%"


def _kv_table(title: str, rows: list[tuple[str, Any]]) -> Table:
    t = Table(title=title, show_header=False)
    t.add_column("metric")
    t.add_column("value", justify="right")
    for k, v in rows:
        t.add_row(escape(str(k)), "-" if v is None else escape(str(v)))
    return t


def render_stats(payload: dict[str, Any], console: Console | None = None) -> None:
    con = console or Console()
    o, u, w = payload["outcomes"], payload["usage"], payload["window"]
    con.print(
        escape(
            f"Generated at {payload['generated_at']}  window={w['range']} "
            f"since={w['since']} until={w['until']} tz={w['tz']}"
        )
    )

    t = Table(title="Problem outcomes (full snapshot)")
    t.add_column("class")
    t.add_column("problems", justify="right")
    t.add_column("tasks", justify="right")
    for c in _CLASSES:
        t.add_row(c, str(o["by_problem"][c]), str(o["by_task"][c]))
    con.print(t)
    con.print(_kv_table("Unprovable by category", list(o["by_problem"]["unprovable_by_category"].items())))
    con.print(
        _kv_table(
            "Problems",
            [
                ("total", o["problems_total"]),
                ("attempted", o["problems_attempted"]),
                ("never attempted", o["problems_never_attempted"]),
            ],
        )
    )
    tri = o["triage"]
    con.print(
        _kv_table(
            "Triage",
            [
                ("scored", tri["scored"]),
                ("missing", tri["missing"]),
                ("untriaged", tri["untriaged"]),
                ("batches", tri["batches"]),
                ("failed batches", tri["failed_batches"]),
            ]
            + [(f"score {b['lo']:.1f}-{b['hi']:.1f}", b["count"]) for b in tri["histogram"]],
        )
    )
    rv = o["review"]
    con.print(
        _kv_table(
            "Review",
            [
                ("round pass rate", _pct(rv["round_pass_rate"])),
                ("task pass rate", _pct(rv["task_pass_rate"])),
                ("avg rounds to accept", rv["avg_rounds_to_accept"]),
                ("avg rounds (completed)", rv["avg_rounds_all"]),
            ],
        )
    )
    con.print(_kv_table("Pull requests", list(o["prs"].items())))
    for label, rows in (
        ("Prover success by model", o["success"]["by_model"]),
        ("Prover success by agent", o["success"]["by_agent"]),
    ):
        st = Table(title=label)
        for col in ("key", "tasks", "proved", "disproved", "unprovable", "no_conclusion", "success"):
            st.add_column(col, justify="left" if col == "key" else "right")
        for r in rows:
            st.add_row(
                escape(r["key"]),
                str(r["tasks"]),
                str(r["proved"]),
                str(r["disproved"]),
                str(r["unprovable"]),
                str(r["no_conclusion"]),
                _pct(r["success_rate"]),
            )
        con.print(st)

    con.print(_kv_table(f"Usage ({w['range']})", list(u["totals"].items()) + list(u["per_task"].items())))
    for dim, rows in u["breakdowns"].items():
        bt = Table(title=f"Usage by {dim}")
        bt.add_column(dim)
        for col in _USAGE_COLS:
            bt.add_column(col, justify="right")
        for r in rows:
            bt.add_row(escape(r["key"]), *(str(r[c]) for c in _USAGE_COLS))
        con.print(bt)
