"""Idempotent migrator from legacy config.json to PostgreSQL routing tables + slimmed config.json."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from tlmc.agents.spec import BUILTIN_PROPRIETARY_LOCKS, agy_model_has_tier_suffix
from tlmc.config import Settings
from tlmc.db.models import Account, AgentProfile, ProfileAccount, Provider, ProviderModel, RoleRoute, RoleRouteStep
from tlmc.db.session import session_scope
from tlmc.routing.presets import seed_builtin_routing

_LEGACY_TOP_LEVEL_KEYS: frozenset[str] = frozenset(
    {"agent_profiles", "prover", "reviewer", "quota", "github_id", "fork_repo"}
)
_LEGACY_TRIAGE_KEYS: frozenset[str] = frozenset(
    {
        "enabled",
        "profile",
        "cli",
        "account_provider",
        "model",
        "thinking_effort",
        "disable_thinking_effort",
        "reasoning_level",
        "effort",
        "accounts",
        "selection_policy",
        "fallbacks",
    }
)
_LEGACY_REVIEW_KEYS: frozenset[str] = frozenset({"require_distinct_provider"})
_LEGACY_ACCOUNTS_KEYS: frozenset[str] = frozenset({"selection_policy", "github_min_remaining"})
_LEGACY_REWORK_KEYS: frozenset[str] = frozenset({"enabled"})

_LEGACY_PROVIDER_MAP: dict[str, str] = {
    "zai": "zai_sub",
    "zcode": "zai_sub",
    "minimax": "minimax_sub",
    "mcode": "minimax_sub",
    "codex": "codex_sub",
    "claudecode": "claude_sub",
    "agy": "agy",
    "claude_sub": "claude_sub",
    "codex_sub": "codex_sub",
    "zai_sub": "zai_sub",
    "minimax_sub": "minimax_sub",
}

_CLI_DEFAULT_PROVIDER: dict[str, str] = {
    "zcode": "zai_sub",
    "mcode": "minimax_sub",
    "agy": "agy",
    "codex": "codex_sub",
    "claudecode": "claude_sub",
    "opencode": "openai_compat",
}

_METERED_LEGACY_PROTOCOLS: dict[str, tuple[str, str]] = {
    "openai_compat": ("OpenAI-Compatible API", "openai_chat"),
    "anthropic_compat": ("Anthropic-Compatible API", "anthropic_messages"),
    "gemini_api": ("Google Gemini API", "gemini"),
}

_DEFAULT_ROLE_TIMEOUTS: dict[str, float] = {
    "triage": 0.25,
    "prover": 48.0,
    "reviewer": 6.0,
    "rework": 0.25,
}


def is_legacy_config(raw: dict[str, Any]) -> bool:
    """Return True if ``raw`` contains any pre-v2 routing, quota, or GitHub keys."""
    if _LEGACY_TOP_LEVEL_KEYS & raw.keys():
        return True
    triage = raw.get("triage")
    if isinstance(triage, dict) and (_LEGACY_TRIAGE_KEYS & triage.keys()):
        return True
    review = raw.get("review")
    if isinstance(review, dict) and (_LEGACY_REVIEW_KEYS & review.keys()):
        return True
    accounts = raw.get("accounts")
    if isinstance(accounts, dict) and (_LEGACY_ACCOUNTS_KEYS & accounts.keys()):
        return True
    rework = raw.get("rework")
    if isinstance(rework, dict) and (_LEGACY_REWORK_KEYS & rework.keys()):
        return True
    return False


def _map_provider_id(coding_agent: str, raw_provider: str | None) -> str:
    if coding_agent in BUILTIN_PROPRIETARY_LOCKS:
        return BUILTIN_PROPRIETARY_LOCKS[coding_agent]
    if raw_provider:
        cleaned = raw_provider.strip()
        if cleaned:
            return _LEGACY_PROVIDER_MAP.get(cleaned, cleaned)
    return _CLI_DEFAULT_PROVIDER.get(coding_agent, "zai_sub")


def _extract_thinking_effort(spec: dict[str, Any], coding_agent: str, model_id: str) -> str | None:
    if spec.get("disable_thinking_effort") is True:
        return None
    raw_effort = spec.get("thinking_effort")
    if raw_effort is None:
        raw_effort = spec.get("effort")
    if raw_effort is None:
        raw_effort = spec.get("reasoning_level")
    if isinstance(raw_effort, str):
        raw_effort = raw_effort.strip() or None
    else:
        raw_effort = None
    if coding_agent == "agy" and agy_model_has_tier_suffix(model_id):
        return None
    return raw_effort


def _ensure_provider(session: Session, provider_id: str) -> Provider:
    prov = session.get(Provider, provider_id)
    if prov is not None:
        return prov
    display_name, protocol = _METERED_LEGACY_PROTOCOLS.get(provider_id, (provider_id, "openai_chat"))
    prov = Provider(
        id=provider_id,
        display_name=display_name,
        kind="metered_api",
        is_builtin=False,
        protocol=protocol,
        base_url=None,
        custom_headers={},
        enabled=True,
    )
    session.add(prov)
    session.flush()
    return prov


def _ensure_provider_model(session: Session, provider_id: str, model_id: str) -> ProviderModel:
    _ensure_provider(session, provider_id)
    pm = session.get(ProviderModel, (provider_id, model_id))
    if pm is not None:
        return pm
    pm = ProviderModel(provider_id=provider_id, model_id=model_id, source="migrated")
    session.add(pm)
    session.flush()
    return pm


def _upsert_profile(
    session: Session,
    *,
    name: str,
    coding_agent: str,
    provider_id: str,
    model_id: str,
    thinking_effort: str | None,
    account_names: list[str] | None = None,
) -> AgentProfile:
    _ensure_provider_model(session, provider_id, model_id)
    prof = session.get(AgentProfile, name)
    if prof is None:
        prof = AgentProfile(
            name=name,
            coding_agent=coding_agent,
            provider_id=provider_id,
            model_id=model_id,
            thinking_effort=thinking_effort,
        )
        session.add(prof)
    else:
        prof.coding_agent = coding_agent
        prof.provider_id = provider_id
        prof.model_id = model_id
        prof.thinking_effort = thinking_effort
    session.flush()

    if account_names:
        cleaned = [a.strip() for a in account_names if isinstance(a, str) and a.strip()]
        if cleaned:
            accts = list(session.scalars(select(Account).where(Account.name.in_(cleaned))))
            for acct in accts:
                if session.get(ProfileAccount, (name, acct.id)) is None:
                    session.add(ProfileAccount(profile_name=name, account_id=acct.id))
            session.flush()
    return prof


def _migrate_to_database(engine: Engine, raw: dict[str, Any]) -> None:
    with session_scope(engine) as session:
        seed_builtin_routing(session)

        raw_profiles = raw.get("agent_profiles")
        if isinstance(raw_profiles, dict):
            for prof_name, pspec in raw_profiles.items():
                if not isinstance(pspec, dict):
                    continue
                coding_agent = str(pspec.get("coding_agent") or pspec.get("cli") or "zcode").strip()
                model_id = str(pspec.get("model") or "").strip()
                if not model_id:
                    continue
                provider_id = _map_provider_id(coding_agent, pspec.get("account_provider"))
                effort = _extract_thinking_effort(pspec, coding_agent, model_id)
                accounts = pspec.get("accounts") if isinstance(pspec.get("accounts"), list) else None
                _upsert_profile(
                    session,
                    name=str(prof_name).strip(),
                    coding_agent=coding_agent,
                    provider_id=provider_id,
                    model_id=model_id,
                    thinking_effort=effort,
                    account_names=accounts,
                )

        quota_raw = raw.get("quota") if isinstance(raw.get("quota"), dict) else {}
        accounts_raw = raw.get("accounts") if isinstance(raw.get("accounts"), dict) else {}
        global_policy = accounts_raw.get("selection_policy")
        global_weekly = quota_raw.get("weekly_min")
        global_five_h = quota_raw.get("five_hour_min")

        for role in ("triage", "prover", "reviewer"):
            role_raw = raw.get(role)
            if not isinstance(role_raw, dict):
                continue

            route = session.get(RoleRoute, role)
            if route is None:
                route = RoleRoute(
                    role=role,
                    enabled=True,
                    follow_role=None,
                    selection_policy="earliest_reset_balanced",
                    weekly_min=0.05,
                    five_hour_min=0.10,
                    timeout_hours=_DEFAULT_ROLE_TIMEOUTS[role],
                    extra_options={},
                )
                session.add(route)
                session.flush()

            if "enabled" in role_raw and isinstance(role_raw["enabled"], bool):
                route.enabled = role_raw["enabled"]
            if "timeout_hours" in role_raw and role_raw["timeout_hours"] is not None:
                route.timeout_hours = float(role_raw["timeout_hours"])

            role_policy = role_raw.get("selection_policy") or global_policy
            if isinstance(role_policy, str) and role_policy in {
                "earliest_reset_balanced",
                "most_headroom",
                "priority_drain",
            }:
                route.selection_policy = role_policy

            role_quota = quota_raw.get(role) if isinstance(quota_raw.get(role), dict) else {}
            eff_weekly = role_quota.get("weekly_min") if role_quota.get("weekly_min") is not None else global_weekly
            eff_five_h = role_quota.get("five_hour_min") if role_quota.get("five_hour_min") is not None else global_five_h
            if eff_weekly is not None:
                route.weekly_min = float(eff_weekly)
            if eff_five_h is not None:
                route.five_hour_min = float(eff_five_h)

            extra = dict(route.extra_options or {})
            if role == "prover" and "session_db_per_task" in role_raw:
                extra["session_db_per_task"] = bool(role_raw["session_db_per_task"])
            if role == "reviewer" and "isolated_project" in role_raw:
                extra["isolated_project"] = bool(role_raw["isolated_project"])
            route.extra_options = extra

            step_names: list[str] = []
            has_step_spec = False

            prof_ref = role_raw.get("profile")
            if isinstance(prof_ref, str) and prof_ref.strip():
                has_step_spec = True
                ref_name = prof_ref.strip()
                if session.get(AgentProfile, ref_name) is not None:
                    step_names.append(ref_name)
            elif any(k in role_raw for k in ("cli", "coding_agent", "model")):
                has_step_spec = True
                coding_agent = str(role_raw.get("coding_agent") or role_raw.get("cli") or "zcode").strip()
                default_model = "gemini-4-carbon-high" if coding_agent == "agy" else "GLM-5.4"
                model_id = str(role_raw.get("model") or default_model).strip()
                provider_id = _map_provider_id(coding_agent, role_raw.get("account_provider"))
                effort = _extract_thinking_effort(role_raw, coding_agent, model_id)
                accounts = role_raw.get("accounts") if isinstance(role_raw.get("accounts"), list) else None
                inline_name = f"migrated-{role}-primary"
                _upsert_profile(
                    session,
                    name=inline_name,
                    coding_agent=coding_agent,
                    provider_id=provider_id,
                    model_id=model_id,
                    thinking_effort=effort,
                    account_names=accounts,
                )
                step_names.append(inline_name)

            fallbacks = role_raw.get("fallbacks")
            if isinstance(fallbacks, list) and fallbacks:
                has_step_spec = True
                for idx, fb in enumerate(fallbacks, start=1):
                    if isinstance(fb, str) and fb.strip():
                        fb_name = fb.strip()
                        if session.get(AgentProfile, fb_name) is not None and fb_name not in step_names:
                            step_names.append(fb_name)
                    elif isinstance(fb, dict):
                        fb_agent = str(fb.get("coding_agent") or fb.get("cli") or "zcode").strip()
                        fb_model = str(fb.get("model") or "").strip()
                        if not fb_model:
                            continue
                        fb_provider = _map_provider_id(fb_agent, fb.get("account_provider"))
                        fb_effort = _extract_thinking_effort(fb, fb_agent, fb_model)
                        fb_accounts = fb.get("accounts") if isinstance(fb.get("accounts"), list) else None
                        fb_name = f"migrated-{role}-fallback-{idx}"
                        _upsert_profile(
                            session,
                            name=fb_name,
                            coding_agent=fb_agent,
                            provider_id=fb_provider,
                            model_id=fb_model,
                            thinking_effort=fb_effort,
                            account_names=fb_accounts,
                        )
                        if fb_name not in step_names:
                            step_names.append(fb_name)

            if has_step_spec and step_names:
                session.execute(delete(RoleRouteStep).where(RoleRouteStep.role == role))
                session.flush()
                for idx, pname in enumerate(step_names):
                    session.add(RoleRouteStep(role=role, step_idx=idx, profile_name=pname))

        # Ensure rework role exists and follows triage by default
        rework_raw = raw.get("rework") if isinstance(raw.get("rework"), dict) else {}
        rework_route = session.get(RoleRoute, "rework")
        if rework_route is None:
            rework_route = RoleRoute(
                role="rework",
                enabled=bool(rework_raw.get("enabled", True)),
                follow_role="triage",
                selection_policy="earliest_reset_balanced",
                weekly_min=float(global_weekly) if global_weekly is not None else 0.05,
                five_hour_min=float(global_five_h) if global_five_h is not None else 0.10,
                timeout_hours=_DEFAULT_ROLE_TIMEOUTS["rework"],
                extra_options={},
            )
            session.add(rework_route)
        else:
            if not rework_route.follow_role:
                rework_route.follow_role = "triage"
            if "enabled" in rework_raw and isinstance(rework_raw["enabled"], bool):
                rework_route.enabled = rework_raw["enabled"]
        session.flush()


def _build_slim_config_dict(raw: dict[str, Any]) -> dict[str, Any]:
    slim: dict[str, Any] = {}

    for key in (
        "max_parallel",
        "adaptive_concurrency",
        "pause",
        "dry_run",
        "upstream_repo",
        "lean",
        "submit",
        "pr_tracker",
        "control",
        "resumer",
        "isolation",
    ):
        if key in raw:
            slim[key] = raw[key]

    triage_raw = raw.get("triage")
    if isinstance(triage_raw, dict) and "batch_size" in triage_raw:
        slim["triage"] = {"batch_size": triage_raw["batch_size"]}

    review_raw = raw.get("review")
    if isinstance(review_raw, dict):
        review_slim: dict[str, Any] = {}
        for k in ("mode", "max_rounds", "independence"):
            if k in review_raw:
                review_slim[k] = review_raw[k]
        if "independence" not in review_slim and "require_distinct_provider" in review_raw:
            review_slim["independence"] = "distinct_provider" if review_raw["require_distinct_provider"] else "none"
        if review_slim:
            slim["review"] = review_slim

    rework_raw = raw.get("rework")
    if isinstance(rework_raw, dict):
        rework_slim = {
            k: rework_raw[k]
            for k in ("mode", "detect", "resubmit_strategy", "max_submissions_per_problem", "poll_minutes")
            if k in rework_raw
        }
        if rework_slim:
            slim["rework"] = rework_slim

    accounts_raw = raw.get("accounts") if isinstance(raw.get("accounts"), dict) else {}
    quota_raw = raw.get("quota") if isinstance(raw.get("quota"), dict) else {}
    accounts_slim = {
        k: accounts_raw[k]
        for k in (
            "quota_cache_seconds",
            "refresh_interval_seconds",
            "refresh_lead_seconds",
            "rate_limit_cooldown_seconds",
            "rate_limit_max_cooldown_seconds",
        )
        if k in accounts_raw
    }
    if "quota_cache_seconds" not in accounts_slim and "cache_seconds" in quota_raw:
        accounts_slim["quota_cache_seconds"] = quota_raw["cache_seconds"]
    if accounts_slim:
        slim["accounts"] = accounts_slim

    return slim


def _atomic_write_text(path: Path, content: str) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def migrate_legacy_config_if_needed(engine: Engine | None, config_path: Path) -> bool:
    """Detect legacy keys in ``config_path``, migrate routing to PostgreSQL, and rewrite slimmed JSON.

    Returns ``True`` if a migration was performed, or ``False`` if the file was already slimmed or absent.
    """
    if not config_path.is_file():
        return False

    original_text = config_path.read_text(encoding="utf-8")
    raw = json.loads(original_text)
    if not isinstance(raw, dict) or not is_legacy_config(raw):
        return False

    if engine is not None:
        _migrate_to_database(engine, raw)

    slim_dict = _build_slim_config_dict(raw)
    validated = Settings.model_validate(slim_dict)

    backup_path = config_path.with_name(f"{config_path.name}.pre-v2.bak")
    if not backup_path.exists():
        _atomic_write_text(backup_path, original_text)

    rendered = json.dumps(validated.model_dump(mode="json"), indent=2) + "\n"
    _atomic_write_text(config_path, rendered)
    return True
