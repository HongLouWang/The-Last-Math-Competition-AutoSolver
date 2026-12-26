"""Unified 4-layer AI routing schema, 6-rate model pricing, github_accounts, and soft session affinity.

Revision ID: 0008
Revises: 0007
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlparse

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

from tlmc.routing.presets import (
    BUILTIN_SUBSCRIPTION_PROVIDERS,
    DEFAULT_ROLE_ROUTES,
    DEFAULT_SEED_MODELS,
    DEFAULT_SEED_PROFILES,
)

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

SCHEMA = "tlmc"

_LEGACY_PROVIDER_REMAP: dict[str, str] = {
    "zai": "zai_sub",
    "zcode": "zai_sub",
    "minimax": "minimax_sub",
    "mcode": "minimax_sub",
    "codex": "codex_sub",
    "claudecode": "claude_sub",
}


def _is_postgres(bind) -> bool:
    return bind.dialect.name == "postgresql"


def _schema(bind) -> str | None:
    return SCHEMA if _is_postgres(bind) else None


def _tbl(bind, name: str) -> str:
    return f"{SCHEMA}.{name}" if _is_postgres(bind) else name


def _json_type(bind):
    return JSONB() if _is_postgres(bind) else sa.JSON()


def _uuid_type(bind):
    return UUID(as_uuid=True) if _is_postgres(bind) else sa.Uuid(as_uuid=True)


def _cols(bind, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(bind).get_columns(table, schema=_schema(bind))}


def _tables(bind) -> set[str]:
    return set(sa.inspect(bind).get_table_names(schema=_schema(bind)))


def _fks(bind, table: str) -> list[dict[str, Any]]:
    return sa.inspect(bind).get_foreign_keys(table, schema=_schema(bind))


def _indexes(bind, table: str) -> set[str]:
    return {ix["name"] for ix in sa.inspect(bind).get_indexes(table, schema=_schema(bind)) if ix.get("name")}


def _parse_json(raw: Any, default: Any) -> Any:
    if raw is None:
        return default
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except Exception:
            return default
    return default


def _has_nonzero_pricing(pricing: Any) -> bool:
    if not isinstance(pricing, dict):
        return False
    for val in pricing.values():
        try:
            if val is not None and float(val) > 0:
                return True
        except (TypeError, ValueError):
            continue
    return False


def _slug_from_base_url(protocol: str, base_url: str | None, existing: set[str]) -> str:
    candidate = ""
    if base_url:
        host = (urlparse(base_url).hostname or "").lower()
        host = re.sub(r"[^a-z0-9]+", "-", host).strip("-")
        if host and host[0].isalpha():
            candidate = host[:60]
        elif host:
            candidate = f"api-{host}"[:60]
    if not candidate:
        candidate = re.sub(r"[^a-z0-9_-]+", "-", protocol.lower()).strip("-") or "custom-api"
    slug = candidate
    idx = 2
    while slug in existing:
        suffix = f"-{idx}"
        slug = f"{candidate[:64 - len(suffix)]}{suffix}"
        idx += 1
    existing.add(slug)
    return slug


def _extract_model_pricing(pricing: Any) -> dict[str, float | None]:
    if not isinstance(pricing, dict):
        return {
            "input_per_1m_usd": None,
            "output_per_1m_usd": None,
            "cache_hit_per_1m_usd": None,
            "cache_miss_per_1m_usd": None,
            "cache_write_30m_per_1m_usd": None,
            "cache_write_12h_per_1m_usd": None,
        }

    def _f(*keys: str) -> float | None:
        for key in keys:
            if key in pricing and pricing[key] is not None:
                try:
                    return float(pricing[key])
                except (TypeError, ValueError):
                    return None
        return None

    return {
        "input_per_1m_usd": _f("input_per_1m_usd", "input_per_1m", "input"),
        "output_per_1m_usd": _f("output_per_1m_usd", "output_per_1m", "output"),
        "cache_hit_per_1m_usd": _f("cache_hit_per_1m_usd", "cache_hit_per_1m", "cache_hit"),
        "cache_miss_per_1m_usd": _f("cache_miss_per_1m_usd", "cache_miss_per_1m", "cache_miss"),
        "cache_write_30m_per_1m_usd": _f("cache_write_30m_per_1m_usd", "cache_write_30m"),
        "cache_write_12h_per_1m_usd": _f("cache_write_12h_per_1m_usd", "cache_write_12h"),
    }


def _create_new_tables(bind) -> None:
    schema = _schema(bind)
    existing = _tables(bind)
    jtype = _json_type(bind)
    utype = _uuid_type(bind)
    ts = sa.DateTime(timezone=True)
    ref_prefix = f"{SCHEMA}." if _is_postgres(bind) else ""

    if "providers" not in existing:
        op.create_table(
            "providers",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column("display_name", sa.String(128), nullable=False),
            sa.Column("kind", sa.String(24), nullable=False),
            sa.Column("is_builtin", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("protocol", sa.String(32), nullable=False),
            sa.Column("base_url", sa.Text(), nullable=True),
            sa.Column("custom_headers", jtype, nullable=False, server_default=sa.text("'{}'")),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("created_at", ts, nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", ts, nullable=False, server_default=sa.func.now()),
            schema=schema,
        )
        op.create_index("ix_tlmc_providers_kind", "providers", ["kind"], schema=schema)

    if "provider_models" not in existing:
        op.create_table(
            "provider_models",
            sa.Column(
                "provider_id",
                sa.String(64),
                sa.ForeignKey(f"{ref_prefix}providers.id", ondelete="CASCADE", onupdate="CASCADE"),
                primary_key=True,
            ),
            sa.Column("model_id", sa.String(128), primary_key=True),
            sa.Column("display_name", sa.String(128), nullable=True),
            sa.Column("input_per_1m_usd", sa.Float(), nullable=True),
            sa.Column("output_per_1m_usd", sa.Float(), nullable=True),
            sa.Column("cache_hit_per_1m_usd", sa.Float(), nullable=True),
            sa.Column("cache_miss_per_1m_usd", sa.Float(), nullable=True),
            sa.Column("cache_write_30m_per_1m_usd", sa.Float(), nullable=True),
            sa.Column("cache_write_12h_per_1m_usd", sa.Float(), nullable=True),
            sa.Column("source", sa.String(24), nullable=False, server_default=sa.text("'manual'")),
            sa.Column("created_at", ts, nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", ts, nullable=False, server_default=sa.func.now()),
            schema=schema,
        )

    if "agent_profiles" not in existing:
        op.create_table(
            "agent_profiles",
            sa.Column("name", sa.String(64), primary_key=True),
            sa.Column("coding_agent", sa.String(16), nullable=False),
            sa.Column(
                "provider_id",
                sa.String(64),
                sa.ForeignKey(f"{ref_prefix}providers.id", ondelete="RESTRICT", onupdate="CASCADE"),
                nullable=False,
            ),
            sa.Column("model_id", sa.String(128), nullable=False),
            sa.Column("thinking_effort", sa.String(24), nullable=True),
            sa.Column("description", sa.String(256), nullable=True),
            sa.Column("created_at", ts, nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", ts, nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(
                ["provider_id", "model_id"],
                [f"{ref_prefix}provider_models.provider_id", f"{ref_prefix}provider_models.model_id"],
                ondelete="RESTRICT",
                onupdate="CASCADE",
                name="fk_agent_profiles_provider_model",
            ),
            schema=schema,
        )
        op.create_index("ix_tlmc_agent_profiles_provider_id", "agent_profiles", ["provider_id"], schema=schema)

    if "profile_accounts" not in existing:
        op.create_table(
            "profile_accounts",
            sa.Column(
                "profile_name",
                sa.String(64),
                sa.ForeignKey(f"{ref_prefix}agent_profiles.name", ondelete="CASCADE", onupdate="CASCADE"),
                primary_key=True,
            ),
            sa.Column(
                "account_id",
                utype,
                sa.ForeignKey(f"{ref_prefix}accounts.id", ondelete="RESTRICT"),
                primary_key=True,
            ),
            schema=schema,
        )

    if "role_routes" not in existing:
        op.create_table(
            "role_routes",
            sa.Column("role", sa.String(16), primary_key=True),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("follow_role", sa.String(16), sa.ForeignKey(f"{ref_prefix}role_routes.role"), nullable=True),
            sa.Column(
                "selection_policy",
                sa.String(32),
                nullable=False,
                server_default=sa.text("'earliest_reset_balanced'"),
            ),
            sa.Column("weekly_min", sa.Float(), nullable=False, server_default=sa.text("0.05")),
            sa.Column("five_hour_min", sa.Float(), nullable=False, server_default=sa.text("0.10")),
            sa.Column("timeout_hours", sa.Float(), nullable=False),
            sa.Column("extra_options", jtype, nullable=False, server_default=sa.text("'{}'")),
            sa.Column("updated_at", ts, nullable=False, server_default=sa.func.now()),
            schema=schema,
        )

    if "role_route_steps" not in existing:
        op.create_table(
            "role_route_steps",
            sa.Column(
                "role",
                sa.String(16),
                sa.ForeignKey(f"{ref_prefix}role_routes.role", ondelete="CASCADE"),
                primary_key=True,
            ),
            sa.Column("step_idx", sa.Integer(), primary_key=True),
            sa.Column(
                "profile_name",
                sa.String(64),
                sa.ForeignKey(f"{ref_prefix}agent_profiles.name", ondelete="RESTRICT", onupdate="CASCADE"),
                nullable=False,
            ),
            schema=schema,
        )

    if "github_accounts" not in existing:
        op.create_table(
            "github_accounts",
            sa.Column("id", utype, primary_key=True),
            sa.Column("name", sa.String(64), nullable=False, unique=True),
            sa.Column("github_id", sa.String(128), nullable=False),
            sa.Column("fork_repo", sa.String(200), nullable=True),
            sa.Column("can_sync", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("can_submit", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("priority", sa.Integer(), nullable=False, server_default=sa.text("100")),
            sa.Column("max_concurrent", sa.Integer(), nullable=False, server_default=sa.text("8")),
            sa.Column("min_remaining_ratio", sa.Float(), nullable=False, server_default=sa.text("0.05")),
            sa.Column("status", sa.String(24), nullable=False, server_default=sa.text("'active'")),
            sa.Column("status_reason", sa.Text(), nullable=True),
            sa.Column("cooldown_until", ts, nullable=True),
            sa.Column("rate_limit_remaining", sa.Integer(), nullable=True),
            sa.Column("rate_limit_limit", sa.Integer(), nullable=True),
            sa.Column("rate_limit_reset_at", ts, nullable=True),
            sa.Column("encrypted_token", sa.Text(), nullable=False),
            sa.Column("token_sha256", sa.String(64), nullable=False),
            sa.Column("credentials_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
            sa.Column("last_checked_at", ts, nullable=True),
            sa.Column("last_used_at", ts, nullable=True),
            sa.Column("created_at", ts, nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", ts, nullable=False, server_default=sa.func.now()),
            schema=schema,
        )
        op.create_index("ix_tlmc_github_accounts_name", "github_accounts", ["name"], unique=True, schema=schema)
        op.create_index("ix_tlmc_github_accounts_status", "github_accounts", ["status"], schema=schema)

    if "routing_revisions" not in existing:
        op.create_table(
            "routing_revisions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("ts", ts, nullable=False, server_default=sa.func.now()),
            sa.Column("actor", sa.String(64), nullable=False),
            sa.Column("action", sa.String(64), nullable=False),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column("diff", jtype, nullable=False, server_default=sa.text("'{}'")),
            sa.Column("snapshot", jtype, nullable=False, server_default=sa.text("'{}'")),
            schema=schema,
        )


def _seed_defaults(bind) -> None:
    providers_t = _tbl(bind, "providers")
    models_t = _tbl(bind, "provider_models")
    profiles_t = _tbl(bind, "agent_profiles")
    roles_t = _tbl(bind, "role_routes")
    steps_t = _tbl(bind, "role_route_steps")

    for p in BUILTIN_SUBSCRIPTION_PROVIDERS:
        exists = bind.execute(sa.text(f"SELECT 1 FROM {providers_t} WHERE id = :id"), {"id": p["id"]}).first()
        if exists is None:
            bind.execute(
                sa.text(
                    f"INSERT INTO {providers_t} "
                    "(id, display_name, kind, is_builtin, protocol, base_url, custom_headers, enabled) "
                    "VALUES (:id, :display_name, :kind, :is_builtin, :protocol, :base_url, :custom_headers, :enabled)"
                ),
                {
                    "id": p["id"],
                    "display_name": p["display_name"],
                    "kind": p["kind"],
                    "is_builtin": p["is_builtin"],
                    "protocol": p["protocol"],
                    "base_url": p["base_url"],
                    "custom_headers": json.dumps(p["custom_headers"]),
                    "enabled": p["enabled"],
                },
            )

    for m in DEFAULT_SEED_MODELS:
        exists = bind.execute(
            sa.text(f"SELECT 1 FROM {models_t} WHERE provider_id = :pid AND model_id = :mid"),
            {"pid": m["provider_id"], "mid": m["model_id"]},
        ).first()
        if exists is None:
            bind.execute(
                sa.text(
                    f"INSERT INTO {models_t} (provider_id, model_id, display_name, source) "
                    "VALUES (:provider_id, :model_id, :display_name, :source)"
                ),
                m,
            )

    prof_count = bind.execute(sa.text(f"SELECT COUNT(*) FROM {profiles_t}")).scalar() or 0
    if prof_count == 0:
        for prof in DEFAULT_SEED_PROFILES:
            bind.execute(
                sa.text(
                    f"INSERT INTO {profiles_t} "
                    "(name, coding_agent, provider_id, model_id, thinking_effort, description) "
                    "VALUES (:name, :coding_agent, :provider_id, :model_id, :thinking_effort, :description)"
                ),
                prof,
            )

    role_count = bind.execute(sa.text(f"SELECT COUNT(*) FROM {roles_t}")).scalar() or 0
    if role_count == 0:
        for r in DEFAULT_ROLE_ROUTES:
            bind.execute(
                sa.text(
                    f"INSERT INTO {roles_t} "
                    "(role, enabled, follow_role, selection_policy, weekly_min, five_hour_min, timeout_hours, extra_options) "
                    "VALUES (:role, :enabled, :follow_role, :selection_policy, :weekly_min, :five_hour_min, :timeout_hours, :extra_options)"
                ),
                {
                    "role": r["role"],
                    "enabled": r["enabled"],
                    "follow_role": r["follow_role"],
                    "selection_policy": r["selection_policy"],
                    "weekly_min": r["weekly_min"],
                    "five_hour_min": r["five_hour_min"],
                    "timeout_hours": r["timeout_hours"],
                    "extra_options": json.dumps(r["extra_options"]),
                },
            )
            for idx, prof_name in enumerate(r["steps"]):
                bind.execute(
                    sa.text(
                        f"INSERT INTO {steps_t} (role, step_idx, profile_name) "
                        "VALUES (:role, :step_idx, :profile_name)"
                    ),
                    {"role": r["role"], "step_idx": idx, "profile_name": prof_name},
                )


def _add_execution_columns(bind) -> None:
    schema = _schema(bind)
    utype = _uuid_type(bind)

    acct_cols = _cols(bind, "accounts")
    for name, col in (
        ("provider_id", sa.Column("provider_id", sa.String(64), nullable=True)),
        ("auth_method", sa.Column("auth_method", sa.String(24), nullable=True)),
        ("region", sa.Column("region", sa.String(16), nullable=True)),
        ("daily_budget_usd", sa.Column("daily_budget_usd", sa.Float(), nullable=True)),
        ("weekly_budget_usd", sa.Column("weekly_budget_usd", sa.Float(), nullable=True)),
    ):
        if name not in acct_cols:
            op.add_column("accounts", col, schema=schema)

    task_cols = _cols(bind, "tasks")
    for name, col in (
        ("affinity_account_id", sa.Column("affinity_account_id", utype, nullable=True)),
        ("affinity_provider_id", sa.Column("affinity_provider_id", sa.String(64), nullable=True)),
        ("affinity_coding_agent", sa.Column("affinity_coding_agent", sa.String(16), nullable=True)),
        ("affinity_session_id", sa.Column("affinity_session_id", sa.String(64), nullable=True)),
        ("pinned_profile_name", sa.Column("pinned_profile_name", sa.String(64), nullable=True)),
        ("pinned_account_id", sa.Column("pinned_account_id", utype, nullable=True)),
        ("last_prover_provider_id", sa.Column("last_prover_provider_id", sa.String(64), nullable=True)),
        ("last_prover_coding_agent", sa.Column("last_prover_coding_agent", sa.String(16), nullable=True)),
        ("last_prover_model", sa.Column("last_prover_model", sa.String(128), nullable=True)),
    ):
        if name not in task_cols:
            op.add_column("tasks", col, schema=schema)

    round_cols = _cols(bind, "rounds")
    if "reviewer_account_name_snapshot" not in round_cols:
        op.add_column("rounds", sa.Column("reviewer_account_name_snapshot", sa.String(64), nullable=True), schema=schema)

    run_cols = _cols(bind, "agent_runs")
    for name, col in (
        ("account_name_snapshot", sa.Column("account_name_snapshot", sa.String(64), nullable=True)),
        ("provider_id", sa.Column("provider_id", sa.String(64), nullable=True)),
        ("cache_write_30m_tokens", sa.Column("cache_write_30m_tokens", sa.BigInteger(), nullable=True)),
        ("cache_write_12h_tokens", sa.Column("cache_write_12h_tokens", sa.BigInteger(), nullable=True)),
        ("cost_usd", sa.Column("cost_usd", sa.Float(), nullable=False, server_default=sa.text("0.0"))),
    ):
        if name not in run_cols:
            op.add_column("agent_runs", col, schema=schema)

    step_cols = _cols(bind, "agent_steps")
    for name, col in (
        ("cache_write_30m_tokens", sa.Column("cache_write_30m_tokens", sa.BigInteger(), nullable=True)),
        ("cache_write_12h_tokens", sa.Column("cache_write_12h_tokens", sa.BigInteger(), nullable=True)),
    ):
        if name not in step_cols:
            op.add_column("agent_steps", col, schema=schema)

    sub_cols = _cols(bind, "submissions")
    for name, col in (
        ("github_account_id", sa.Column("github_account_id", utype, nullable=True)),
        ("github_account_name_snapshot", sa.Column("github_account_name_snapshot", sa.String(64), nullable=True)),
    ):
        if name not in sub_cols:
            op.add_column("submissions", col, schema=schema)


def _ensure_metered_provider(
    bind,
    provider_id: str,
    display_name: str,
    protocol: str,
    base_url: str | None,
) -> None:
    providers_t = _tbl(bind, "providers")
    exists = bind.execute(sa.text(f"SELECT 1 FROM {providers_t} WHERE id = :id"), {"id": provider_id}).first()
    if exists is None:
        bind.execute(
            sa.text(
                f"INSERT INTO {providers_t} "
                "(id, display_name, kind, is_builtin, protocol, base_url, custom_headers, enabled) "
                "VALUES (:id, :display_name, 'metered_api', false, :protocol, :base_url, '{}', true)"
            ),
            {
                "id": provider_id,
                "display_name": display_name,
                "protocol": protocol,
                "base_url": base_url,
            },
        )


def _upsert_provider_model(bind, provider_id: str, model_id: str, pricing: dict[str, float | None]) -> None:
    models_t = _tbl(bind, "provider_models")
    exists = bind.execute(
        sa.text(f"SELECT 1 FROM {models_t} WHERE provider_id = :pid AND model_id = :mid"),
        {"pid": provider_id, "mid": model_id},
    ).first()
    if exists is None:
        bind.execute(
            sa.text(
                f"INSERT INTO {models_t} "
                "(provider_id, model_id, input_per_1m_usd, output_per_1m_usd, "
                "cache_hit_per_1m_usd, cache_miss_per_1m_usd, "
                "cache_write_30m_per_1m_usd, cache_write_12h_per_1m_usd, source) "
                "VALUES (:pid, :mid, :in_p, :out_p, :hit_p, :miss_p, :w30_p, :w12_p, 'manual')"
            ),
            {
                "pid": provider_id,
                "mid": model_id,
                "in_p": pricing["input_per_1m_usd"],
                "out_p": pricing["output_per_1m_usd"],
                "hit_p": pricing["cache_hit_per_1m_usd"],
                "miss_p": pricing["cache_miss_per_1m_usd"],
                "w30_p": pricing["cache_write_30m_per_1m_usd"],
                "w12_p": pricing["cache_write_12h_per_1m_usd"],
            },
        )


def _migrate_data(bind) -> None:
    accounts_t = _tbl(bind, "accounts")
    gh_t = _tbl(bind, "github_accounts")
    providers_t = _tbl(bind, "providers")
    tasks_t = _tbl(bind, "tasks")
    rounds_t = _tbl(bind, "rounds")
    runs_t = _tbl(bind, "agent_runs")
    subs_t = _tbl(bind, "submissions")
    qs_t = _tbl(bind, "quota_snapshots")

    acct_cols = _cols(bind, "accounts")
    if "provider" in acct_cols:
        existing_provider_ids = {
            row[0] for row in bind.execute(sa.text(f"SELECT id FROM {providers_t}")).fetchall()
        }
        metered_group_slugs: dict[tuple[str, str], str] = {}

        select_roles = "roles" if "roles" in acct_cols else "'[]'"
        rows = bind.execute(
            sa.text(
                f"SELECT id, name, provider, subject, {select_roles} AS roles, priority, status, "
                "status_reason, cooldown_until, max_concurrent, encrypted_credentials, "
                "credentials_sha256, credentials_version, last_used_at, metadata_json, "
                "created_at, updated_at "
                f"FROM {accounts_t}"
            )
        ).mappings().fetchall()

        github_ids: list[Any] = []
        for row in rows:
            prov = (row["provider"] or "").strip()
            meta = _parse_json(row["metadata_json"], {})
            if not isinstance(meta, dict):
                meta = {}
            roles = _parse_json(row["roles"], [])
            if not isinstance(roles, list):
                roles = []

            if prov == "github":
                github_ids.append(row["id"])
                gh_exists = bind.execute(
                    sa.text(f"SELECT 1 FROM {gh_t} WHERE id = :id"), {"id": row["id"]}
                ).first()
                if gh_exists is None:
                    github_login = str(meta.get("github_id") or row["subject"] or row["name"])
                    fork_repo = meta.get("fork_repo")
                    can_sync = ("sync" in roles) or (len(roles) == 0)
                    can_submit = "submit" in roles
                    bind.execute(
                        sa.text(
                            f"INSERT INTO {gh_t} "
                            "(id, name, github_id, fork_repo, can_sync, can_submit, priority, "
                            "max_concurrent, status, status_reason, cooldown_until, encrypted_token, "
                            "token_sha256, credentials_version, last_used_at, created_at, updated_at) "
                            "VALUES (:id, :name, :github_id, :fork_repo, :can_sync, :can_submit, :priority, "
                            ":max_concurrent, :status, :status_reason, :cooldown_until, :encrypted_token, "
                            ":token_sha256, :credentials_version, :last_used_at, :created_at, :updated_at)"
                        ),
                        {
                            "id": row["id"],
                            "name": row["name"],
                            "github_id": github_login,
                            "fork_repo": fork_repo,
                            "can_sync": can_sync,
                            "can_submit": can_submit,
                            "priority": row["priority"],
                            "max_concurrent": row["max_concurrent"],
                            "status": row["status"],
                            "status_reason": row["status_reason"],
                            "cooldown_until": row["cooldown_until"],
                            "encrypted_token": row["encrypted_credentials"],
                            "token_sha256": row["credentials_sha256"],
                            "credentials_version": row["credentials_version"],
                            "last_used_at": row["last_used_at"],
                            "created_at": row["created_at"],
                            "updated_at": row["updated_at"],
                        },
                    )
                continue

            region = meta.get("region")
            auth_mode = str(meta.get("auth_mode") or "").strip().lower()
            base_url = str(meta.get("base_url") or "").strip() or None
            pricing = _extract_model_pricing(meta.get("pricing"))
            models_raw = meta.get("models")
            models_list: list[str] = []
            if isinstance(models_raw, list):
                models_list = [str(m).strip() for m in models_raw if str(m).strip()]
            elif isinstance(models_raw, str):
                models_list = [m.strip() for m in models_raw.split(",") if m.strip()]

            if prov in ("agy", "claude_sub", "codex_sub"):
                new_provider_id = prov
                new_auth_method = "cli_oauth"
            elif prov in ("zai", "zcode", "minimax", "mcode"):
                is_zai = prov in ("zai", "zcode")
                is_api_key = auth_mode in ("api_key", "apikey")
                if is_api_key and (
                    (base_url and "/api/paas/v4" in base_url) or _has_nonzero_pricing(meta.get("pricing"))
                ):
                    new_provider_id = "zai_api" if is_zai else "minimax_api"
                    protocol = "openai_chat" if is_zai else "anthropic_messages"
                    default_url = (
                        "https://api.z.ai/api/paas/v4" if is_zai else "https://api.minimax.io/anthropic"
                    )
                    _ensure_metered_provider(
                        bind,
                        new_provider_id,
                        "Z.ai Open Platform" if is_zai else "MiniMax Open Platform",
                        protocol,
                        base_url or default_url,
                    )
                    existing_provider_ids.add(new_provider_id)
                    new_auth_method = "api_key"
                elif is_api_key:
                    new_provider_id = "zai_sub" if is_zai else "minimax_sub"
                    new_auth_method = "coding_plan_key"
                else:
                    new_provider_id = "zai_sub" if is_zai else "minimax_sub"
                    new_auth_method = "cli_oauth"
            elif prov in ("openai_compat", "anthropic_compat", "gemini_api"):
                wire = str(meta.get("wire_api") or "").strip().lower()
                if prov == "openai_compat":
                    protocol = "openai_responses" if wire == "responses" else "openai_chat"
                elif prov == "anthropic_compat":
                    protocol = "anthropic_messages"
                else:
                    protocol = "gemini"
                norm_url = (base_url or "").rstrip("/")
                group_key = (protocol, norm_url)
                if group_key not in metered_group_slugs:
                    slug = _slug_from_base_url(protocol, norm_url or None, existing_provider_ids)
                    _ensure_metered_provider(bind, slug, slug, protocol, norm_url or None)
                    metered_group_slugs[group_key] = slug
                new_provider_id = metered_group_slugs[group_key]
                new_auth_method = "api_key"
            else:
                new_provider_id = _LEGACY_PROVIDER_REMAP.get(prov, prov or "custom_api")
                if new_provider_id not in existing_provider_ids:
                    _ensure_metered_provider(bind, new_provider_id, new_provider_id, "openai_chat", base_url)
                    existing_provider_ids.add(new_provider_id)
                new_auth_method = "api_key"

            for model_id in models_list:
                _upsert_provider_model(bind, new_provider_id, model_id, pricing)

            bind.execute(
                sa.text(
                    f"UPDATE {accounts_t} "
                    "SET provider_id = :pid, auth_method = :am, region = :region "
                    "WHERE id = :id"
                ),
                {"pid": new_provider_id, "am": new_auth_method, "region": region, "id": row["id"]},
            )

        # Backfill submissions.github_account_id before deleting github rows from accounts
        sub_cols = _cols(bind, "submissions")
        if "account_id" in sub_cols:
            bind.execute(
                sa.text(
                    f"UPDATE {subs_t} "
                    "SET github_account_id = account_id "
                    f"WHERE github_account_id IS NULL AND account_id IN (SELECT id FROM {gh_t})"
                )
            )
        bind.execute(
            sa.text(
                f"UPDATE {subs_t} "
                f"SET github_account_name_snapshot = (SELECT name FROM {gh_t} g WHERE g.id = {subs_t}.github_account_id) "
                "WHERE github_account_id IS NOT NULL AND github_account_name_snapshot IS NULL"
            )
        )

        # Snapshot names on agent_runs and rounds before removing github rows
        bind.execute(
            sa.text(
                f"UPDATE {runs_t} "
                f"SET account_name_snapshot = (SELECT name FROM {accounts_t} a WHERE a.id = {runs_t}.account_id) "
                "WHERE account_id IS NOT NULL AND account_name_snapshot IS NULL"
            )
        )
        bind.execute(
            sa.text(
                f"UPDATE {rounds_t} "
                f"SET reviewer_account_name_snapshot = (SELECT name FROM {accounts_t} a WHERE a.id = {rounds_t}.reviewer_account_id) "
                "WHERE reviewer_account_id IS NOT NULL AND reviewer_account_name_snapshot IS NULL"
            )
        )

        if github_ids:
            for gid in github_ids:
                bind.execute(sa.text(f"UPDATE {runs_t} SET account_id = NULL WHERE account_id = :gid"), {"gid": gid})
                bind.execute(
                    sa.text(f"UPDATE {rounds_t} SET reviewer_account_id = NULL WHERE reviewer_account_id = :gid"),
                    {"gid": gid},
                )
                bind.execute(sa.text(f"UPDATE {qs_t} SET account_id = NULL WHERE account_id = :gid"), {"gid": gid})
                task_cols = _cols(bind, "tasks")
                if "prover_account_id" in task_cols:
                    bind.execute(
                        sa.text(f"UPDATE {tasks_t} SET prover_account_id = NULL WHERE prover_account_id = :gid"),
                        {"gid": gid},
                    )
                if "account_id" in sub_cols:
                    bind.execute(
                        sa.text(f"UPDATE {subs_t} SET account_id = NULL WHERE account_id = :gid"),
                        {"gid": gid},
                    )
                bind.execute(sa.text(f"DELETE FROM {accounts_t} WHERE id = :gid"), {"gid": gid})

    # Migrate tasks legacy prover_* columns -> affinity_* & last_prover_*
    task_cols = _cols(bind, "tasks")
    if "prover_account_id" in task_cols:
        bind.execute(
            sa.text(
                f"UPDATE {tasks_t} SET "
                "affinity_account_id = COALESCE(affinity_account_id, prover_account_id), "
                "affinity_provider_id = COALESCE(affinity_provider_id, prover_provider), "
                "affinity_coding_agent = COALESCE(affinity_coding_agent, prover_coding_agent), "
                "affinity_session_id = COALESCE(affinity_session_id, prover_session_id, zcode_session_id), "
                "last_prover_provider_id = COALESCE(last_prover_provider_id, prover_provider), "
                "last_prover_coding_agent = COALESCE(last_prover_coding_agent, prover_coding_agent), "
                "last_prover_model = COALESCE(last_prover_model, prover_model)"
            )
        )
        for old_p, new_p in _LEGACY_PROVIDER_REMAP.items():
            bind.execute(
                sa.text(f"UPDATE {tasks_t} SET affinity_provider_id = :new WHERE affinity_provider_id = :old"),
                {"old": old_p, "new": new_p},
            )
            bind.execute(
                sa.text(f"UPDATE {tasks_t} SET last_prover_provider_id = :new WHERE last_prover_provider_id = :old"),
                {"old": old_p, "new": new_p},
            )

    # Migrate agent_runs.account_provider -> provider_id
    run_cols = _cols(bind, "agent_runs")
    if "account_provider" in run_cols:
        bind.execute(
            sa.text(
                f"UPDATE {runs_t} SET provider_id = COALESCE(provider_id, account_provider) "
                "WHERE account_provider IS NOT NULL"
            )
        )
        for old_p, new_p in _LEGACY_PROVIDER_REMAP.items():
            bind.execute(
                sa.text(f"UPDATE {runs_t} SET provider_id = :new WHERE provider_id = :old"),
                {"old": old_p, "new": new_p},
            )


def _replace_fk(
    bind,
    table: str,
    column: str,
    ref_table: str,
    ref_col: str,
    ondelete: str,
    fk_name: str,
    *,
    onupdate: str | None = None,
) -> None:
    if not _is_postgres(bind):
        return
    schema = _schema(bind)
    for fk in _fks(bind, table):
        if fk.get("constrained_columns") == [column] and fk.get("name"):
            op.drop_constraint(fk["name"], table, type_="foreignkey", schema=schema)
    op.create_foreign_key(
        fk_name,
        table,
        ref_table,
        [column],
        [ref_col],
        source_schema=schema,
        referent_schema=schema,
        ondelete=ondelete,
        onupdate=onupdate,
    )


def _finalize_constraints_and_drop_legacy(bind) -> None:
    schema = _schema(bind)

    # Composite index for O(1) account USD budget aggregation
    if "ix_agent_runs_account_started_at" not in _indexes(bind, "agent_runs"):
        op.create_index("ix_agent_runs_account_started_at", "agent_runs", ["account_id", "started_at"], schema=schema)

    if _is_postgres(bind):
        op.alter_column("accounts", "provider_id", nullable=False, schema=schema)
        op.alter_column("accounts", "auth_method", nullable=False, schema=schema)
        op.alter_column("rounds", "reviewer_provider", type_=sa.String(64), schema=schema)
        op.alter_column("quota_snapshots", "provider", type_=sa.String(64), schema=schema)

        _replace_fk(
            bind,
            "accounts",
            "provider_id",
            "providers",
            "id",
            "RESTRICT",
            "fk_accounts_provider_id",
            onupdate="CASCADE",
        )
        if "ix_tlmc_accounts_provider_id" not in _indexes(bind, "accounts"):
            op.create_index("ix_tlmc_accounts_provider_id", "accounts", ["provider_id"], schema=schema)

        _replace_fk(bind, "tasks", "affinity_account_id", "accounts", "id", "SET NULL", "fk_tasks_affinity_account")
        _replace_fk(
            bind, "tasks", "pinned_profile_name", "agent_profiles", "name", "SET NULL", "fk_tasks_pinned_profile"
        )
        _replace_fk(bind, "tasks", "pinned_account_id", "accounts", "id", "SET NULL", "fk_tasks_pinned_account")
        _replace_fk(bind, "rounds", "reviewer_account_id", "accounts", "id", "SET NULL", "fk_rounds_reviewer_account")
        _replace_fk(bind, "agent_runs", "account_id", "accounts", "id", "SET NULL", "fk_agent_runs_account")
        _replace_fk(
            bind, "quota_snapshots", "account_id", "accounts", "id", "SET NULL", "fk_quota_snapshots_account"
        )
        _replace_fk(
            bind, "submissions", "github_account_id", "github_accounts", "id", "SET NULL", "fk_submissions_gh_account"
        )

        # Drop legacy columns on PostgreSQL
        for table, cols in (
            ("accounts", ("provider", "roles")),
            (
                "tasks",
                (
                    "zcode_session_id",
                    "prover_account_id",
                    "prover_agent_profile",
                    "prover_coding_agent",
                    "prover_provider",
                    "prover_model",
                    "prover_thinking_effort",
                    "prover_session_id",
                ),
            ),
            ("agent_runs", ("account_provider",)),
            ("submissions", ("account_id",)),
        ):
            existing = _cols(bind, table)
            for col in cols:
                if col in existing:
                    op.drop_column(table, col, schema=schema)


def upgrade() -> None:
    bind = op.get_bind()
    _create_new_tables(bind)
    _seed_defaults(bind)
    _add_execution_columns(bind)
    _migrate_data(bind)
    _finalize_constraints_and_drop_legacy(bind)


def downgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    utype = _uuid_type(bind)
    jtype = _json_type(bind)

    if _is_postgres(bind):
        acct_cols = _cols(bind, "accounts")
        if "provider" not in acct_cols:
            op.add_column(
                "accounts",
                sa.Column("provider", sa.String(32), nullable=False, server_default=sa.text("'zai'")),
                schema=schema,
            )
        if "roles" not in acct_cols:
            op.add_column(
                "accounts",
                sa.Column("roles", jtype, nullable=False, server_default=sa.text("'[]'")),
                schema=schema,
            )

        task_cols = _cols(bind, "tasks")
        for name, col in (
            ("zcode_session_id", sa.Column("zcode_session_id", sa.String(64), nullable=True)),
            ("prover_account_id", sa.Column("prover_account_id", utype, nullable=True)),
            ("prover_agent_profile", sa.Column("prover_agent_profile", sa.String(64), nullable=True)),
            ("prover_coding_agent", sa.Column("prover_coding_agent", sa.String(16), nullable=True)),
            ("prover_provider", sa.Column("prover_provider", sa.String(32), nullable=True)),
            ("prover_model", sa.Column("prover_model", sa.String(128), nullable=True)),
            ("prover_thinking_effort", sa.Column("prover_thinking_effort", sa.String(24), nullable=True)),
            ("prover_session_id", sa.Column("prover_session_id", sa.String(64), nullable=True)),
        ):
            if name not in task_cols:
                op.add_column("tasks", col, schema=schema)

        run_cols = _cols(bind, "agent_runs")
        if "account_provider" not in run_cols:
            op.add_column("agent_runs", sa.Column("account_provider", sa.String(32), nullable=True), schema=schema)

        sub_cols = _cols(bind, "submissions")
        if "account_id" not in sub_cols:
            op.add_column("submissions", sa.Column("account_id", utype, nullable=True), schema=schema)

        for table, cols in (
            ("submissions", ("github_account_id", "github_account_name_snapshot")),
            ("agent_steps", ("cache_write_30m_tokens", "cache_write_12h_tokens")),
            (
                "agent_runs",
                ("account_name_snapshot", "provider_id", "cache_write_30m_tokens", "cache_write_12h_tokens", "cost_usd"),
            ),
            ("rounds", ("reviewer_account_name_snapshot",)),
            (
                "tasks",
                (
                    "affinity_account_id",
                    "affinity_provider_id",
                    "affinity_coding_agent",
                    "affinity_session_id",
                    "pinned_profile_name",
                    "pinned_account_id",
                    "last_prover_provider_id",
                    "last_prover_coding_agent",
                    "last_prover_model",
                ),
            ),
            ("accounts", ("provider_id", "auth_method", "region", "daily_budget_usd", "weekly_budget_usd")),
        ):
            existing = _cols(bind, table)
            for col in cols:
                if col in existing:
                    op.drop_column(table, col, schema=schema)

    if "ix_agent_runs_account_started_at" in _indexes(bind, "agent_runs"):
        op.drop_index("ix_agent_runs_account_started_at", table_name="agent_runs", schema=schema)

    existing_tables = _tables(bind)
    for table in (
        "routing_revisions",
        "role_route_steps",
        "role_routes",
        "profile_accounts",
        "agent_profiles",
        "provider_models",
        "providers",
        "github_accounts",
    ):
        if table in existing_tables:
            op.drop_table(table, schema=schema)
