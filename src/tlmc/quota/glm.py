"""GLM Coding Plan quota: z.ai monitor API with ZCode-log fallback."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import httpx

from tlmc.quota.base import QuotaProbeError, QuotaReading

QUOTA_CODES = {"1308", "1310", "1005", "2056", "20097"}
RATE_CODES = {"1302", "1313"}
RESET_RE = re.compile(r"reset at (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")
CN_TZ = timezone(timedelta(hours=8))
QUOTA_PATH = "/api/monitor/usage/quota/limit"


def parse_glm_quota(payload: dict) -> list[QuotaReading]:
    if not payload.get("success"):
        raise QuotaProbeError(f"quota API error: {payload.get('msg')}")
    out: list[QuotaReading] = []
    for lim in payload["data"]["limits"]:
        if lim.get("type") not in ("TOKENS_LIMIT", "CREDIT_LIMIT"):  # spike S2: this account reports CREDIT_LIMIT
            continue
        if lim.get("unit") == 3:
            window = "5h"
        elif lim.get("unit") == 6:
            window = "weekly"
        else:
            continue
        reset = lim.get("nextResetTime")
        if lim.get("usage") and lim.get("remaining") is not None:  # exact fraction beats the rounded percentage
            remaining = max(0.0, min(1.0, lim["remaining"] / lim["usage"]))
        else:
            remaining = max(0.0, 100 - float(lim.get("percentage", 0))) / 100
        out.append(QuotaReading(
            "glm", window, remaining,
            datetime.fromtimestamp(reset / 1000, UTC) if reset else None,
        ))
    return out


def parse_reset_time(message: str) -> datetime | None:
    m = RESET_RE.search(message or "")
    if not m:
        return None
    return datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=CN_TZ).astimezone(UTC)


def failure_code(event: dict) -> str | None:
    return (((event.get("error") or {}).get("cause") or {}).get("context") or {}).get("providerCode")


def failure_message(event: dict) -> str:
    err = event.get("error") or {}
    return (err.get("cause") or {}).get("message") or err.get("message") or ""


def scan_zcode_failures(log_dir: Path, since: datetime, session_id: str | None = None) -> list[dict]:
    out: list[dict] = []
    day = since.astimezone(UTC).date()
    today = datetime.now(UTC).date()
    days = [day + timedelta(days=i) for i in range((max(today, day) - day).days + 1)]
    for d in days:
        f = log_dir / f"zcode-{d.isoformat()}.jsonl"
        if not f.exists():
            continue
        with f.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"turn.failed"' not in line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                ts = datetime.fromisoformat(ev["timestamp"].replace("Z", "+00:00"))
                if ts >= since and (session_id is None or ev.get("sessionId") == session_id):
                    out.append(ev)
    return out


def latest_quota_block(log_dir: Path, now: datetime) -> datetime | None:
    resets = [
        r for ev in scan_zcode_failures(log_dir, now - timedelta(days=8))
        if failure_code(ev) in QUOTA_CODES and (r := parse_reset_time(failure_message(ev))) and r > now
    ]
    return max(resets) if resets else None


class GlmQuotaProbe:
    provider = "glm"

    def __init__(self, token: str, auth_header: str, base_url: str, log_dir: Path,
                 client: httpx.Client | None = None):
        self._token = token
        self._auth = token if auth_header == "raw" else f"Bearer {token}"
        self._url = base_url.rstrip("/") + QUOTA_PATH
        self._log_dir = log_dir
        self._client = client or httpx.Client(timeout=20)

    def probe(self) -> list[QuotaReading]:
        try:
            resp = self._client.get(self._url, headers={"Authorization": self._auth,
                                                        "Content-Type": "application/json"})
            resp.raise_for_status()
            return parse_glm_quota(resp.json())
        except (httpx.HTTPError, ValueError, KeyError, QuotaProbeError) as exc:
            blocked = latest_quota_block(self._log_dir, datetime.now(UTC))
            if blocked:
                return [QuotaReading("glm", "5h", 0.0, blocked), QuotaReading("glm", "weekly", 0.0, blocked)]
            raise QuotaProbeError(f"GLM quota unavailable: {type(exc).__name__}") from exc
