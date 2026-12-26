"""ORM models (spec §4). All tables live in schema `tlmc`."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Computed,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

SCHEMA = "tlmc"
JsonB = JSONB().with_variant(JSON(), "sqlite")
TS = DateTime(timezone=True)

_COMPLETED_SQL = "state NOT IN ('SUBMITTED','UNPROVABLE','FAILED_BUDGET','FAILED_CRASH','ABORTED')"


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA)


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    provider: Mapped[str] = mapped_column(String(32), index=True)
    subject: Mapped[str | None] = mapped_column(String(128))
    roles: Mapped[list] = mapped_column(JsonB, default=list, server_default=text("'[]'::jsonb"))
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
    daily_request_limit: Mapped[int | None] = mapped_column(Integer)
    encrypted_credentials: Mapped[str] = mapped_column(Text)
    credentials_sha256: Mapped[str] = mapped_column(String(64))
    credentials_version: Mapped[int] = mapped_column(Integer, default=1)
    token_expires_at: Mapped[datetime | None] = mapped_column(TS)
    last_refreshed_at: Mapped[datetime | None] = mapped_column(TS)
    last_quota_at: Mapped[datetime | None] = mapped_column(TS)
    last_used_at: Mapped[datetime | None] = mapped_column(TS)
    metadata_json: Mapped[dict] = mapped_column(JsonB, default=dict, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now(), onupdate=func.now())


class Problem(Base):
    __tablename__ = "problems"

    id: Mapped[str] = mapped_column(String(11), primary_key=True)
    statement_md: Mapped[str] = mapped_column(Text)
    statement_sha256: Mapped[str] = mapped_column(String(64))
    upstream_status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    first_solver: Mapped[str | None] = mapped_column(String(100))
    foreign_open_prs: Mapped[list] = mapped_column(JsonB, default=list, server_default=text("'[]'::jsonb"))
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
        Index("uq_open_task_per_problem", "problem_id", unique=True, postgresql_where=text(_COMPLETED_SQL)),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    problem_id: Mapped[str] = mapped_column(ForeignKey("problems.id"), index=True)
    state: Mapped[str] = mapped_column(String(24), index=True)
    resume_stage: Mapped[str | None] = mapped_column(String(24))
    outcome: Mapped[str | None] = mapped_column(String(16))
    round: Mapped[int] = mapped_column(Integer, default=1)
    zcode_session_id: Mapped[str | None] = mapped_column(String(64))
    prover_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"), index=True)
    prover_agent_profile: Mapped[str | None] = mapped_column(String(64))
    prover_coding_agent: Mapped[str | None] = mapped_column(String(16))
    prover_provider: Mapped[str | None] = mapped_column(String(32))
    prover_model: Mapped[str | None] = mapped_column(String(128))
    prover_thinking_effort: Mapped[str | None] = mapped_column(String(24))
    prover_session_id: Mapped[str | None] = mapped_column(String(64))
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
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id"), index=True)
    n: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24), default="proving")
    check_result: Mapped[dict | None] = mapped_column(JsonB)
    gemini_conversation_id: Mapped[str | None] = mapped_column(String(64))
    reviewer_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    reviewer_agent_profile: Mapped[str | None] = mapped_column(String(64))
    reviewer_coding_agent: Mapped[str | None] = mapped_column(String(16))
    reviewer_provider: Mapped[str | None] = mapped_column(String(32))
    reviewer_model: Mapped[str | None] = mapped_column(String(128))
    reviewer_thinking_effort: Mapped[str | None] = mapped_column(String(24))
    reviewer_session_id: Mapped[str | None] = mapped_column(String(64))
    review_verdict: Mapped[dict | None] = mapped_column(JsonB)
    review_report_path: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(TS)


class AgentRun(Base):
    __tablename__ = "agent_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tasks.id"), index=True)
    round_n: Mapped[int | None] = mapped_column(Integer)
    account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"), index=True)
    account_provider: Mapped[str | None] = mapped_column(String(32))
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
    failure_code: Mapped[str | None] = mapped_column(String(16))
    input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cache_hit_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cache_miss_tokens: Mapped[int | None] = mapped_column(BigInteger)
    started_at: Mapped[datetime] = mapped_column(TS)
    ended_at: Mapped[datetime | None] = mapped_column(TS)
    archive_path: Mapped[str | None] = mapped_column(Text)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)


class Artifact(Base):
    __tablename__ = "artifacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tasks.id"), index=True)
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

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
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
    tsv: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('simple', coalesce(content, ''))", persisted=True)
    )


class QuotaSnapshot(Base):
    __tablename__ = "quota_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"), index=True)
    provider: Mapped[str] = mapped_column(String(32))
    window: Mapped[str] = mapped_column(String(16))
    remaining_fraction: Mapped[float] = mapped_column(Float)
    reset_at: Mapped[datetime | None] = mapped_column(TS)
    taken_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())


class Submission(Base):
    __tablename__ = "submissions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id"), unique=True)
    problem_id: Mapped[str] = mapped_column(ForeignKey("problems.id"), index=True)
    account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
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
    action_items: Mapped[list] = mapped_column(JsonB, default=list, server_default=text("'[]'::jsonb"))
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

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    task_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tasks.id"), index=True)
    problem_id: Mapped[str | None] = mapped_column(String(11), index=True)
    type: Mapped[str] = mapped_column(String(48), index=True)
    payload: Mapped[dict] = mapped_column(JsonB, default=dict)
    ts: Mapped[datetime] = mapped_column(TS, server_default=func.now())
