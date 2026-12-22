"""Gemini quota via `agy usage --json`."""

from __future__ import annotations

import json
from datetime import datetime

from tlmc.proc import Runner, run_cmd
from tlmc.quota.base import QuotaProbeError, QuotaReading


def parse_agy_usage(payload: dict, group: str = "Gemini Models") -> list[QuotaReading]:
    groups = payload["command"]["data"]["groups"]
    g = next((x for x in groups if x.get("name") == group), None)
    if g is None:
        raise QuotaProbeError(f"usage group {group!r} not found")
    out = []
    for b in g.get("buckets", []):
        if b.get("window") not in ("5h", "weekly"):
            continue
        reset = b.get("reset_time")
        out.append(QuotaReading("gemini", b["window"], float(b["remaining_fraction"]),
                                datetime.fromisoformat(reset.replace("Z", "+00:00")) if reset else None))
    return out


class GeminiQuotaProbe:
    provider = "gemini"

    def __init__(self, runner: Runner = run_cmd):
        self._run = runner

    def probe(self) -> list[QuotaReading]:
        r = self._run(["agy", "usage", "--json"], timeout_s=90)
        if r.returncode != 0:
            raise QuotaProbeError(f"agy usage failed: {r.stderr.strip()[:300]}")
        try:
            return parse_agy_usage(json.loads(r.stdout))
        except (ValueError, KeyError) as exc:
            raise QuotaProbeError(f"cannot parse agy usage: {exc}") from exc
