"""Live API connection probing for API-key accounts before saving."""

from __future__ import annotations

import time
from typing import Any

import httpx

_DEFAULT_BASE_URLS: dict[str, str] = {
    "openai_compat": "https://api.openai.com/v1",
    "anthropic_compat": "https://api.anthropic.com",
    "gemini_api": "https://generativelanguage.googleapis.com",
    "zai": "https://api.z.ai/api/paas/v4",
    "minimax": "https://api.minimax.io/v1",
}

_ZAI_CN_BASE_URL = "https://open.bigmodel.cn/api/paas/v4"
_MINIMAX_CN_BASE_URL = "https://api.minimaxi.com/v1"


def _scrub(text: str, api_key: str) -> str:
    if api_key and api_key in text:
        return text.replace(api_key, "[REDACTED]")
    return text


def _extract_error_detail(resp: httpx.Response, api_key: str) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict):
                msg = err.get("message") or err.get("detail") or err.get("type")
                if msg:
                    return _scrub(str(msg), api_key)[:300]
            elif isinstance(err, str) and err:
                return _scrub(err, api_key)[:300]
            msg = data.get("message") or data.get("detail")
            if msg:
                return _scrub(str(msg), api_key)[:300]
    except Exception:  # noqa: BLE001
        pass
    body = (resp.text or "").strip()
    if body:
        return _scrub(body, api_key)[:300]
    return f"HTTP {resp.status_code}"


def _resolve_base_url(provider: str, base_url: str | None, region: str | None) -> str:
    cleaned = (base_url or "").strip().rstrip("/")
    if cleaned:
        return cleaned
    if provider == "zai" and region == "cn":
        return _ZAI_CN_BASE_URL
    if provider == "minimax" and region == "cn":
        return _MINIMAX_CN_BASE_URL
    return _DEFAULT_BASE_URLS.get(provider, "")


def _openai_endpoint(base: str, wire_api: str, has_model: bool) -> tuple[str, str]:
    low = base.lower()
    if has_model:
        if wire_api == "responses":
            if low.endswith("/responses"):
                return "POST", base
            return "POST", f"{base}/responses"
        if low.endswith("/chat/completions"):
            return "POST", base
        return "POST", f"{base}/chat/completions"
    # No model provided: probe /models
    for suffix in ("/chat/completions", "/responses"):
        if low.endswith(suffix):
            base = base[: -len(suffix)]
            break
    return "GET", f"{base}/models"


def probe_api_connection(
    provider: str,
    api_key: str,
    *,
    base_url: str | None = None,
    wire_api: str | None = None,
    region: str | None = None,
    models: list[str] | None = None,
    timeout_s: float = 15.0,
) -> dict[str, Any]:
    """Send a lightweight, non-persisted probe request to verify API key & endpoint connectivity."""
    key = (api_key or "").strip()
    if not key:
        return {
            "ok": False,
            "status_code": None,
            "latency_ms": 0,
            "endpoint": "",
            "model": None,
            "message": "API key is required.",
        }
    if provider not in _DEFAULT_BASE_URLS:
        return {
            "ok": False,
            "status_code": None,
            "latency_ms": 0,
            "endpoint": "",
            "model": None,
            "message": f"Provider {provider!r} does not support API key testing.",
        }

    base = _resolve_base_url(provider, base_url, region)
    clean_models = [str(m).strip() for m in (models or []) if isinstance(m, str) and m.strip()]
    first_model = clean_models[0] if clean_models else None
    eff_wire = wire_api or "chat_completions"

    method = "GET"
    url = base
    headers: dict[str, str] = {"Accept": "application/json"}
    payload: dict[str, Any] | None = None

    if provider in ("openai_compat", "zai", "minimax"):
        headers["Authorization"] = f"Bearer {key}"
        method, url = _openai_endpoint(base, eff_wire, has_model=bool(first_model))
        if method == "POST":
            headers["Content-Type"] = "application/json"
            if eff_wire == "responses" or url.lower().endswith("/responses"):
                payload = {"model": first_model, "input": "ping", "max_output_tokens": 16}
            else:
                payload = {
                    "model": first_model,
                    "messages": [{"role": "user", "content": "ping"}],
                    "max_tokens": 16,
                }
    elif provider == "anthropic_compat":
        headers["x-api-key"] = key
        headers["anthropic-version"] = "2023-06-01"
        headers["Content-Type"] = "application/json"
        method = "POST"
        low = base.lower()
        if low.endswith("/v1/messages") or low.endswith("/messages"):
            url = base
        elif low.endswith("/v1"):
            url = f"{base}/messages"
        else:
            url = f"{base}/v1/messages"
        probe_model = first_model or "claude-3-5-haiku-latest"
        first_model = probe_model
        payload = {
            "model": probe_model,
            "max_tokens": 16,
            "messages": [{"role": "user", "content": "ping"}],
        }
    elif provider == "gemini_api":
        headers["x-goog-api-key"] = key
        if first_model:
            method = "POST"
            headers["Content-Type"] = "application/json"
            url = f"{base}/v1beta/models/{first_model}:generateContent"
            payload = {
                "contents": [{"parts": [{"text": "ping"}]}],
                "generationConfig": {"maxOutputTokens": 16},
            }
        else:
            method = "GET"
            url = f"{base}/v1beta/models"

    t0 = time.monotonic()
    try:
        with httpx.Client(timeout=timeout_s, follow_redirects=True) as client:
            if method == "POST":
                resp = client.post(url, headers=headers, json=payload)
            else:
                resp = client.get(url, headers=headers)
        latency_ms = int((time.monotonic() - t0) * 1000)
    except httpx.TimeoutException:
        return {
            "ok": False,
            "status_code": None,
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "endpoint": url,
            "model": first_model,
            "message": f"Request timed out after {int(timeout_s)}s.",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "status_code": None,
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "endpoint": url,
            "model": first_model,
            "message": _scrub(f"{type(exc).__name__}: {exc}", key)[:300],
        }

    if 200 <= resp.status_code < 300:
        msg = f"HTTP {resp.status_code} OK ({latency_ms} ms)"
        if first_model:
            msg += f" · model={first_model}"
        else:
            try:
                body = resp.json()
                items = body.get("data") or body.get("models")
                if isinstance(items, list) and items:
                    msg += f" · {len(items)} models listed"
            except Exception:  # noqa: BLE001
                pass
        return {
            "ok": True,
            "status_code": resp.status_code,
            "latency_ms": latency_ms,
            "endpoint": url,
            "model": first_model,
            "message": msg,
        }

    detail = _extract_error_detail(resp, key)
    return {
        "ok": False,
        "status_code": resp.status_code,
        "latency_ms": latency_ms,
        "endpoint": url,
        "model": first_model,
        "message": f"HTTP {resp.status_code}: {detail}",
    }
