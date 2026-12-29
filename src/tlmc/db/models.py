"""ORM models (unified AI routing spec §3). All tables live in schema `tlmc`."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Computed,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

SCHEMA = "tlmc"
JsonB = JSONB().with_variant(JSON(), "sqlite")
TS = DateTime(timezone=True)
UuidCol = UUID(as_uuid=True).with_variant(Uuid(as_uuid=True), "sqlite")
BigIntPK = BigInteger().with_variant(Integer(), "sqlite")
TsvCol = TSVECTOR().with_variant(Text(), "sqlite")

_COMPLETED_SQL = "state NOT IN ('SUBMITTED','UNPROVABLE','FAILED_BUDGET','FAILED_CRASH','ABORTED')"


@compiles(Computed, "sqlite")
def _compile_computed_sqlite(element: Computed, compiler: Any, **kw: Any) -> str:
    return "GENERATED ALWAYS AS (coalesce(content, '')) STORED"


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA)


class Provider(Base):
    __tablename__ = "providers"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(24), index=True)
    is_builtin: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    protocol: Mapped[str] = mapped_column(String(32))
    base_url: Mapped[str | None] = mapped_column(Text)
    custom_headers: Mapped[dict] = mapped_column(JsonB, default=dict, server_default=text("'{}'"))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now(), onupdate=func.now())


class ProviderModel(Base):
    __tablename__ = "provider_models"

    provider_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("providers.id", ondelete="CASCADE", onupdate="CASCADE"),
        primary_key=True,
    )
    model_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    display_name: Mapped[str | None] = mapped_column(String(128))
    input_per_1m_usd: Mapped[float | None] = mapped_column(Float)
    output_per_1m_usd: Mapped[float | None] = mapped_column(Float)
    cache_hit_per_1m_usd: Mapped[float | None] = mapped_column(Float)
    cache_miss_per_1m_usd: Mapped[float | None] = mapped_column(Float)
    cache_write_30m_per_1m_usd: Mapped[float | None] = mapped_column(Float)
    cache_write_12h_per_1m_usd: Mapped[float | None] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(24), default="manual", server_default=text("'manual'"))
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now(), onupdate=func.now())


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[uuid.UUID] = mapped_column(UuidCol, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    provider_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("providers.id", ondelete="RESTRICT", onupdate="CASCADE"),
        index=True,
    )
    auth_method: Mapped[str] = mapped_column(String(24))
    region: Mapped[str | None] = mapped_column(String(16))
    subject: Mapped[str | None] = mapped_column(String(128))
    priority: Mapped[int] = mapped_column(Integer, default=100)
    status: Mapped[str] = mapped_column(String(24), default="active", index=True)
    status_reason: Mapped[str | None] = mapped_column(Text)
    cooldown_until: Mapped[datetime | None] = mapped_column(TS)
    consecutive_rate_limits: Mapped[int] = mapped_column(Integer, default=0)
    max_concurrent: Mapped[int] = mapped_column(Integer, default=2)
    weekly_min: Mapped[float | None] = mapped_column(Float)
    five_hour_min: Mapped[float | None] = mapped_column(Float)
    daily_token_limit: Mapped[int | None] = mapped_column(BigInteger)
    weekly_token_limit: Mapped[int | None] = mapped_column(BigInteger)
    daily_budget_usd: Mapped[float | None] = mapped_column(Float)
    weekly_budget_usd: Mapped[float | None] = mapped_column(Float)
    daily_request_limit: Mapped[int | None] = mapped_column(Integer)
    encrypted_credentials: Mapped[str] = mapped_column(Text)
    credentials_sha256: Mapped[str] = mapped_column(String(64))
    credentials_version: Mapped[int] = mapped_column(Integer, default=1)
    token_expires_at: Mapped[datetime | None] = mapped_column(TS)
    last_refreshed_at: Mapped[datetime | None] = mapped_column(TS)
    last_quota_at: Mapped[datetime | None] = mapped_column(TS)
    last_used_at: Mapped[datetime | None] = mapped_column(TS)
    metadata_json: Mapped[dict] = mapped_column(JsonB, default=dict, server_default=text("'{}'"))
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now(), onupdate=func.now())


class AgentProfile(Base):
    __tablename__ = "agent_profiles"
    __table_args__ = (
        ForeignKeyConstraint(
            ["provider_id", "model_id"],
            [f"{SCHEMA}.provider_models.provider_id", f"{SCHEMA}.provider_models.model_id"],
            ondelete="RESTRICT",
            onupdate="CASCADE",
            name="fk_agent_profiles_provider_model",
        ),
    )

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    coding_agent: Mapped[str] = mapped_column(String(16))
    provider_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("providers.id", ondelete="RESTRICT", onupdate="CASCADE"),
        index=True,
    )
    model_id: Mapped[str] = mapped_column(String(128))
    thinking_effort: Mapped[str | None] = mapped_column(String(24))
    description: Mapped[str | None] = mapped_column(String(256))
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now(), onupdate=func.now())


class ProfileAccount(Base):
    __tablename__ = "profile_accounts"

    profile_name: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("agent_profiles.name", ondelete="CASCADE", onupdate="CASCADE"),
        primary_key=True,
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        UuidCol,
        ForeignKey("accounts.id", ondelete="RESTRICT"),
        primary_key=True,
    )


class RoleRoute(Base):
    __tablename__ = "role_routes"

    role: Mapped[str] = mapped_column(String(16), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    follow_role: Mapped[str | None] = mapped_column(String(16), ForeignKey("role_routes.role"))
    selection_policy: Mapped[str] = mapped_column(
        String(32),
        default="earliest_reset_balanced",
        server_default=text("'earliest_reset_balanced'"),
    )
    weekly_min: Mapped[float] = mapped_column(Float, default=0.05, server_default=text("0.05"))
    five_hour_min: Mapped[float] = mapped_column(Float, default=0.10, server_default=text("0.10"))
    timeout_hours: Mapped[float] = mapped_column(Float)
    extra_options: Mapped[dict] = mapped_column(JsonB, default=dict, server_default=text("'{}'"))
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now(), onupdate=func.now())


class RoleRouteStep(Base):
    __tablename__ = "role_route_steps"

    role: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("role_routes.role", ondelete="CASCADE"),
        primary_key=True,
    )
    step_idx: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_name: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("agent_profiles.name", ondelete="RESTRICT", onupdate="CASCADE"),
    )


class GitHubAccount(Base):
    __tablename__ = "github_accounts"

    id: Mapped[uuid.UUID] = mapped_column(UuidCol, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    github_id: Mapped[str] = mapped_column(String(128))
    fork_repo: Mapped[str | None] = mapped_column(String(200))
    can_sync: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    can_submit: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    priority: Mapped[int] = mapped_column(Integer, default=100)
    max_concurrent: Mapped[int] = mapped_column(Integer, default=8)
    min_remaining_ratio: Mapped[float] = mapped_column(Float, default=0.05, server_default=text("0.05"))
    status: Mapped[str] = mapped_column(String(24), default="active", index=True)
    status_reason: Mapped[str | None] = mapped_column(Text)
    cooldown_until: Mapped[datetime | None] = mapped_column(TS)
    rate_limit_remaining: Mapped[int | None] = mapped_column(Integer)
    rate_limit_limit: Mapped[int | None] = mapped_column(Integer)
    rate_limit_reset_at: Mapped[datetime | None] = mapped_column(TS)
    encrypted_token: Mapped[str] = mapped_column(Text)
    token_sha256: Mapped[str] = mapped_column(String(64))
    credentials_version: Mapped[int] = mapped_column(Integer, default=1)
    last_checked_at: Mapped[datetime | None] = mapped_column(TS)
    last_used_at: Mapped[datetime | None] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now(), onupdate=func.now())


class RoutingRevision(Base):
    __tablename__ = "routing_revisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    actor: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(Text)
    diff: Mapped[dict] = mapped_column(JsonB, default=dict, server_default=text("'{}'"))
    snapshot: Mapped[dict] = mapped_column(JsonB, default=dict, server_default=text("'{}'"))


class Problem(Base):
    __tablename__ = "problems"

    id: Mapped[str] = mapped_column(String(11), primary_key=True)
    statement_md: Mapped[str] = mapped_column(Text)
    statement_sha256: Mapped[str] = mapped_column(String(64))
    upstream_status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    first_solver: Mapped[str | None] = mapped_column(String(100))
    foreign_open_prs: Mapped[list] = mapped_column(JsonB, default=list, server_default=text("'[]'"))
    local_status: Mapped[str] = mapped_column(String(24), default="available", index=True)
    unprovable_category: Mapped[str | None] = mapped_column(String(40))
    unprovable_report_path: Mapped[str | None] = mapped_column(Text)
    triage_score: Mapped[float | None] = mapped_column(Float)
    triage_notes: Mapped[dict | None] = mapped_column(JsonB)
    rework_max_submissions: Mapped[int | None] = mapped_column(Integer)
    last_synced_at: Mapped[datetime] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now(), onupdate=func.now())


class SyncRun(Base):
    __tablename__ = "sync_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(TS)
    finished_at: Mapped[datetime | None] = mapped_column(TS)
    upstream_sha: Mapped[str | None] = mapped_column(String(40))
    new_problems: Mapped[int] = mapped_column(Integer, default=0)
    newly_solved: Mapped[int] = mapped_column(Integer, default=0)
    statement_changed: Mapped[int] = mapped_column(Integer, default=0)
    foreign_pr_problems: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)


class Task(Base):
    __tablename__ = "tasks"
    __table_args__ = (
        Index(
            "uq_open_task_per_problem",
            "problem_id",
            unique=True,
            postgresql_where=text(_COMPLETED_SQL),
            sqlite_where=text(_COMPLETED_SQL),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UuidCol, primary_key=True, default=uuid.uuid4)
    problem_id: Mapped[str] = mapped_column(ForeignKey("problems.id"), index=True)
    state: Mapped[str] = mapped_column(String(24), index=True)
    resume_stage: Mapped[str | None] = mapped_column(String(24))
    outcome: Mapped[str | None] = mapped_column(String(16))
    round: Mapped[int] = mapped_column(Integer, default=1)
    affinity_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UuidCol,
        ForeignKey("accounts.id", ondelete="SET NULL"),
        index=True,
    )
    affinity_provider_id: Mapped[str | None] = mapped_column(String(64))
    affinity_coding_agent: Mapped[str | None] = mapped_column(String(16))
    affinity_session_id: Mapped[str | None] = mapped_column(String(64))
    pinned_profile_name: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("agent_profiles.name", ondelete="SET NULL"),
    )
    pinned_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UuidCol,
        ForeignKey("accounts.id", ondelete="SET NULL"),
    )
    last_prover_provider_id: Mapped[str | None] = mapped_column(String(64))
    last_prover_coding_agent: Mapped[str | None] = mapped_column(String(16))
    last_prover_model: Mapped[str | None] = mapped_column(String(128))
    workspace_path: Mapped[str | None] = mapped_column(Text)
    pid: Mapped[int | None] = mapped_column(Integer)
    crash_count: Mapped[int] = mapped_column(Integer, default=0)
    pause_reason: Mapped[str | None] = mapped_column(Text)
    resume_after: Mapped[datetime | None] = mapped_column(TS)
    submit_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    last_feedback: Mapped[str | None] = mapped_column(Text)
    rework_of_submission_id: Mapped[int | None] = mapped_column(Integer)
    rework_context: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now(), onupdate=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(TS)


class Round(Base):
    __tablename__ = "rounds"
    __table_args__ = (UniqueConstraint("task_id", "n"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[uuid.UUID] = mapped_column(UuidCol, ForeignKey("tasks.id"), index=True)
    n: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24), default="proving")
    check_result: Mapped[dict | None] = mapped_column(JsonB)
    gemini_conversation_id: Mapped[str | None] = mapped_column(String(64))
    reviewer_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UuidCol,
        ForeignKey("accounts.id", ondelete="SET NULL"),
    )
    reviewer_account_name_snapshot: Mapped[str | None] = mapped_column(String(64))
    reviewer_agent_profile: Mapped[str | None] = mapped_column(String(64))
    reviewer_coding_agent: Mapped[str | None] = mapped_column(String(16))
    reviewer_provider: Mapped[str | None] = mapped_column(String(64))
    reviewer_model: Mapped[str | None] = mapped_column(String(128))
    reviewer_thinking_effort: Mapped[str | None] = mapped_column(String(24))
    reviewer_session_id: Mapped[str | None] = mapped_column(String(64))
    review_verdict: Mapped[dict | None] = mapped_column(JsonB)
    review_report_path: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(TS)


class AgentRun(Base):
    __tablename__ = "agent_runs"
    __table_args__ = (
        Index("ix_agent_runs_account_started_at", "account_id", "started_at"),
        Index("ix_agent_runs_started_at", "started_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[uuid.UUID | None] = mapped_column(UuidCol, ForeignKey("tasks.id"), index=True)
    round_n: Mapped[int | None] = mapped_column(Integer)
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        UuidCol,
        ForeignKey("accounts.id", ondelete="SET NULL"),
        index=True,
    )
    account_name_snapshot: Mapped[str | None] = mapped_column(String(64))
    provider_id: Mapped[str | None] = mapped_column(String(64))
    agent: Mapped[str] = mapped_column(String(16))
    agent_profile: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(128))
    thinking_effort: Mapped[str | None] = mapped_column(String(24))
    role: Mapped[str] = mapped_column(String(16))
    session_id: Mapped[str | None] = mapped_column(String(64), index=True)
    command: Mapped[list] = mapped_column(JsonB)
    cwd: Mapped[str | None] = mapped_column(Text)
    exit_code: Mapped[int | None] = mapped_column(Integer)
    timed_out: Mapped[bool] = mapped_column(Boolean, default=False)
    failure_kind: Mapped[str | None] = mapped_column(String(24))
    failure_code: Mapped[str | None] = mapped_column(String(64))
    input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cache_hit_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cache_miss_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cache_write_30m_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cache_write_12h_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, server_default=text("0.0"))
    # Assistant turns / tool-call steps recorded by the archiver; NULL means unknown, 0 is a real zero.
    llm_calls: Mapped[int | None] = mapped_column(Integer)
    tool_calls: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(TS)
    ended_at: Mapped[datetime | None] = mapped_column(TS)
    archive_path: Mapped[str | None] = mapped_column(Text)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)


class Artifact(Base):
    __tablename__ = "artifacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[uuid.UUID | None] = mapped_column(UuidCol, ForeignKey("tasks.id"), index=True)
    agent_run_id: Mapped[int | None] = mapped_column(ForeignKey("agent_runs.id"), index=True)
    kind: Mapped[str] = mapped_column(String(32), index=True)
    path: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    bytes: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())


class AgentStep(Base):
    __tablename__ = "agent_steps"
    __table_args__ = (
        Index("ix_agent_steps_tsv", "tsv", postgresql_using="gin"),
        Index("ix_agent_steps_run_idx", "agent_run_id", "step_idx"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True)
    agent_run_id: Mapped[int] = mapped_column(ForeignKey("agent_runs.id"))
    step_idx: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    ts: Mapped[datetime | None] = mapped_column(TS)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cache_hit_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cache_miss_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cache_write_30m_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cache_write_12h_tokens: Mapped[int | None] = mapped_column(BigInteger)
    tsv: Mapped[str] = mapped_column(
        TsvCol, Computed("to_tsvector('simple', coalesce(content, ''))", persisted=True)
    )


class QuotaSnapshot(Base):
    __tablename__ = "quota_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        UuidCol,
        ForeignKey("accounts.id", ondelete="SET NULL"),
        index=True,
    )
    provider: Mapped[str] = mapped_column(String(64))
    window: Mapped[str] = mapped_column(String(16))
    remaining_fraction: Mapped[float] = mapped_column(Float)
    reset_at: Mapped[datetime | None] = mapped_column(TS)
    taken_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())


class Submission(Base):
    __tablename__ = "submissions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[uuid.UUID] = mapped_column(UuidCol, ForeignKey("tasks.id"), unique=True)
    problem_id: Mapped[str] = mapped_column(ForeignKey("problems.id"), index=True)
    github_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UuidCol,
        ForeignKey("github_accounts.id", ondelete="SET NULL"),
        index=True,
    )
    github_account_name_snapshot: Mapped[str | None] = mapped_column(String(64))
    branch: Mapped[str] = mapped_column(String(100))
    submission_dir: Mapped[str] = mapped_column(Text)
    commit_sha: Mapped[str | None] = mapped_column(String(40))
    pr_number: Mapped[int | None] = mapped_column(Integer)
    pr_url: Mapped[str | None] = mapped_column(Text)
    pr_state: Mapped[str] = mapped_column(String(16), default="open", index=True)
    pr_comments: Mapped[list] = mapped_column(JsonB, default=list)
    last_polled_at: Mapped[datetime | None] = mapped_column(TS)
    merged_at: Mapped[datetime | None] = mapped_column(TS)
    closed_at: Mapped[datetime | None] = mapped_column(TS)
    attempt_no: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    rework_of_submission_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())


class Rejection(Base):
    __tablename__ = "rejections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    submission_id: Mapped[int] = mapped_column(ForeignKey("submissions.id"), unique=True)
    problem_id: Mapped[str] = mapped_column(ForeignKey("problems.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    raw: Mapped[dict] = mapped_column(JsonB, default=dict)
    category: Mapped[str | None] = mapped_column(String(32))
    summary: Mapped[str | None] = mapped_column(Text)
    action_items: Mapped[list] = mapped_column(JsonB, default=list, server_default=text("'[]'"))
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    detected_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())


class ConfigRevision(Base):
    __tablename__ = "config_revisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    actor: Mapped[str] = mapped_column(String(64))
    diff: Mapped[dict] = mapped_column(JsonB, default=dict)
    snapshot: Mapped[dict] = mapped_column(JsonB, default=dict)


class Event(Base):
    __tablename__ = "events"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True)
    task_id: Mapped[uuid.UUID | None] = mapped_column(UuidCol, ForeignKey("tasks.id"), index=True)
    problem_id: Mapped[str | None] = mapped_column(String(11), index=True)
    type: Mapped[str] = mapped_column(String(48), index=True)
    payload: Mapped[dict] = mapped_column(JsonB, default=dict)
    ts: Mapped[datetime] = mapped_column(TS, server_default=func.now())
