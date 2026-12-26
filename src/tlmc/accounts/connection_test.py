"""Live API connection probing and /models discovery for API providers and accounts."""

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

_SUPPORTED_PROTOCOLS: tuple[str, ...] = (
    "openai_chat",
    "openai_responses",
    "anthropic_messages",
    "gemini",
)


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


def _clean_custom_headers(custom_headers: dict[str, str] | None) -> dict[str, str]:
    if not custom_headers:
        return {}
    return {str(k).strip(): str(v) for k, v in custom_headers.items() if str(k).strip()}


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
    if base.lower().endswith("/models"):
        return "GET", base
    return "GET", f"{base}/models"


def _anthropic_models_url(base: str) -> str:
    low = base.lower()
    if low.endswith("/v1/models") or low.endswith("/models"):
        return base
    if low.endswith("/v1"):
        return f"{base}/models"
    return f"{base}/v1/models"


def _anthropic_messages_url(base: str) -> str:
    low = base.lower()
    if low.endswith("/v1/messages") or low.endswith("/messages"):
        return base
    if low.endswith("/v1"):
        return f"{base}/messages"
    return f"{base}/v1/messages"


def _gemini_models_url(base: str) -> str:
    low = base.lower()
    if low.endswith("/models"):
        return base
    return f"{base}/models"


def discover_provider_models(
    protocol: str,
    base_url: str,
    api_key: str,
    custom_headers: dict[str, str] | None = None,
    client: httpx.Client | None = None,
    timeout_s: float = 15.0,
) -> list[str]:
    """Query an upstream provider's models listing endpoint and return deduplicated model IDs."""
    proto = (protocol or "").strip()
    if proto not in _SUPPORTED_PROTOCOLS:
        raise ValueError(f"Unsupported protocol {protocol!r}; expected one of {_SUPPORTED_PROTOCOLS}")
    base = (base_url or "").strip().rstrip("/")
    if not base:
        raise ValueError("base_url is required for model discovery")
    key = (api_key or "").strip()
    if not key:
        raise ValueError("api_key is required for model discovery")

    headers: dict[str, str] = {"Accept": "application/json", **_clean_custom_headers(custom_headers)}
    if proto in ("openai_chat", "openai_responses"):
        headers["Authorization"] = f"Bearer {key}"
        _, url = _openai_endpoint(base, "responses" if proto == "openai_responses" else "chat_completions", False)
    elif proto == "anthropic_messages":
        headers["x-api-key"] = key
        headers["anthropic-version"] = "2023-06-01"
        url = _anthropic_models_url(base)
    else:
        headers["x-goog-api-key"] = key
        url = _gemini_models_url(base)

    try:
        if client is not None:
            resp = client.get(url, headers=headers)
        else:
            with httpx.Client(timeout=timeout_s, follow_redirects=True) as owned:
                resp = owned.get(url, headers=headers)
    except httpx.TimeoutException as exc:
        raise RuntimeError(f"Model discovery timed out after {int(timeout_s)}s.") from exc
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(_scrub(f"{type(exc).__name__}: {exc}", key)[:300]) from exc

    if not (200 <= resp.status_code < 300):
        detail = _extract_error_detail(resp, key)
        raise RuntimeError(f"HTTP {resp.status_code}: {detail}")

    try:
        body = resp.json()
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("Upstream /models response was not valid JSON.") from exc

    raw_items: Any = None
    if isinstance(body, dict):
        raw_items = body.get("data") if isinstance(body.get("data"), list) else body.get("models")
    elif isinstance(body, list):
        raw_items = body

    if not isinstance(raw_items, list):
        return []

    found: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        mid = ""
        if isinstance(item, dict):
            raw_id = item.get("id") or item.get("name")
            if isinstance(raw_id, str):
                mid = raw_id.strip()
        elif isinstance(item, str):
            mid = item.strip()
        if proto == "gemini" and mid.startswith("models/"):
            mid = mid[len("models/") :]
        if mid and mid not in seen:
            seen.add(mid)
            found.append(mid)
    return found


def _infer_protocol(provider: str, wire_api: str | None) -> str | None:
    if provider in ("openai_compat", "zai", "minimax"):
        return "openai_responses" if wire_api == "responses" else "openai_chat"
    if provider == "anthropic_compat":
        return "anthropic_messages"
    if provider == "gemini_api":
        return "gemini"
    return None


def probe_api_connection(
    provider: str,
    api_key: str,
    *,
    protocol: str | None = None,
    base_url: str | None = None,
    custom_headers: dict[str, str] | None = None,
    wire_api: str | None = None,
    region: str | None = None,
    models: list[str] | None = None,
    timeout_s: float = 15.0,
    client: httpx.Client | None = None,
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

    eff_protocol = (protocol or "").strip() or _infer_protocol(provider, wire_api)
    if eff_protocol not in _SUPPORTED_PROTOCOLS:
        return {
            "ok": False,
            "status_code": None,
            "latency_ms": 0,
            "endpoint": "",
            "model": None,
            "message": f"Provider {provider!r} does not support API key testing.",
        }

    base = _resolve_base_url(provider, base_url, region)
    if not base:
        return {
            "ok": False,
            "status_code": None,
            "latency_ms": 0,
            "endpoint": "",
            "model": None,
            "message": f"base_url is required to test provider {provider!r}.",
        }

    clean_models = [str(m).strip() for m in (models or []) if isinstance(m, str) and m.strip()]
    first_model = clean_models[0] if clean_models else None

    method = "GET"
    url = base
    headers: dict[str, str] = {"Accept": "application/json", **_clean_custom_headers(custom_headers)}
    payload: dict[str, Any] | None = None

    if eff_protocol in ("openai_chat", "openai_responses"):
        headers["Authorization"] = f"Bearer {key}"
        eff_wire = "responses" if eff_protocol == "openai_responses" else "chat_completions"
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
    elif eff_protocol == "anthropic_messages":
        headers["x-api-key"] = key
        headers["anthropic-version"] = "2023-06-01"
        headers["Content-Type"] = "application/json"
        method = "POST"
        url = _anthropic_messages_url(base)
        probe_model = first_model or "claude-3-5-haiku-latest"
        first_model = probe_model
        payload = {
            "model": probe_model,
            "max_tokens": 16,
            "messages": [{"role": "user", "content": "ping"}],
        }
    elif eff_protocol == "gemini":
        headers["x-goog-api-key"] = key
        has_version = any(seg in base.lower() for seg in ("/v1beta", "/v1"))
        prefix = base if has_version else f"{base}/v1beta"
        if first_model:
            method = "POST"
            headers["Content-Type"] = "application/json"
            url = f"{prefix}/models/{first_model}:generateContent"
            payload = {
                "contents": [{"parts": [{"text": "ping"}]}],
                "generationConfig": {"maxOutputTokens": 16},
            }
        else:
            method = "GET"
            url = _gemini_models_url(prefix)

    t0 = time.monotonic()
    try:
        if client is not None:
            resp = client.post(url, headers=headers, json=payload) if method == "POST" else client.get(url, headers=headers)
        else:
            with httpx.Client(timeout=timeout_s, follow_redirects=True) as owned:
                resp = owned.post(url, headers=headers, json=payload) if method == "POST" else owned.get(url, headers=headers)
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
