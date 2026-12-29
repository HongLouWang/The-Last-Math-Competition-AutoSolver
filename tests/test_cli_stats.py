from __future__ import annotations

import json
from types import SimpleNamespace

from sqlalchemy import create_engine
from typer.testing import CliRunner

import tlmc.cli as cli
from tlmc.db.models import Base


def _patch(monkeypatch):
    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    Base.metadata.create_all(eng)
    monkeypatch.setattr(cli, "build_context", lambda: SimpleNamespace(engine=eng))


def test_stats_json(monkeypatch):
    _patch(monkeypatch)
    res = CliRunner().invoke(cli.app, ["stats", "--range", "7d", "--tz", "Asia/Shanghai", "--json"])
    assert res.exit_code == 0, res.output
    payload = json.loads(res.stdout)
    assert payload["window"]["range"] == "7d" and payload["window"]["tz"] == "Asia/Shanghai"
    assert set(payload) == {"generated_at", "cached", "window", "outcomes", "usage"}
    assert payload["cached"] is False


def test_stats_since_implies_custom(monkeypatch):
    _patch(monkeypatch)
    res = CliRunner().invoke(
        cli.app, ["stats", "--since", "2026-12-01T00:00:00Z", "--until", "2026-12-02T00:00:00Z", "--json"]
    )
    assert res.exit_code == 0, res.output
    window = json.loads(res.stdout)["window"]
    assert window == {
        "range": "custom",
        "since": "2026-12-01T00:00:00Z",
        "until": "2026-12-02T00:00:00Z",
        "tz": "UTC",
    }


def test_stats_table_output_and_errors(monkeypatch):
    _patch(monkeypatch)
    res = CliRunner().invoke(cli.app, ["stats"])
    assert res.exit_code == 0, res.output
    assert "Problem outcomes" in res.output and "Usage" in res.output
    bad = CliRunner().invoke(cli.app, ["stats", "--tz", "Mars/Base"])
    assert bad.exit_code == 2 and "invalid_tz" in bad.output
    bad_range = CliRunner().invoke(cli.app, ["stats", "--range", "1y"])
    assert bad_range.exit_code == 2 and "invalid_range" in bad_range.output
    bad_dt = CliRunner().invoke(cli.app, ["stats", "--since", "yesterday"])
    assert bad_dt.exit_code == 2
