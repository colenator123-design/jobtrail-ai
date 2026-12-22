"""Database tables. Schema changes must go through an Alembic migration;
CI runs `alembic check` to catch models that drift from migrations."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

JOB_STATUSES = ("saved", "applied", "interviewing", "offer", "rejected", "withdrawn")
EVENT_KINDS = ("created", "status", "note", "followup", "email")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({quoted})"


class Profile(Base):
    """The job seeker's own skills. Single row (id = 1) for this personal tool."""

    __tablename__ = "profile"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    display_name: Mapped[str] = mapped_column(String(80), default="我")
    skills: Mapped[list[str]] = mapped_column(JSONB, default=list)
    years_experience: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (CheckConstraint(_in_list("status", JOB_STATUSES), name="status_valid"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company: Mapped[str] = mapped_column(String(120))
    title: Mapped[str] = mapped_column(String(160))
    url: Mapped[str | None] = mapped_column(String(500))
    source: Mapped[str | None] = mapped_column(String(40))
    jd_text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="saved", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    analyses: Mapped[list[JobAnalysis]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="JobAnalysis.id",
    )
    events: Mapped[list[JobEvent]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="JobEvent.id",
    )

    @property
    def latest_analysis(self) -> JobAnalysis | None:
        return self.analyses[-1] if self.analyses else None


class JobAnalysis(Base):
    """One AI analysis run. Kept as history so prompt/model changes are traceable."""

    __tablename__ = "job_analyses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    extraction: Mapped[dict[str, Any]] = mapped_column(JSONB)
    gap: Mapped[dict[str, Any]] = mapped_column(JSONB)
    interview_prep: Mapped[dict[str, Any]] = mapped_column(JSONB)
    provider: Mapped[str] = mapped_column(String(80))
    prompt_version: Mapped[str] = mapped_column(String(40))
    fallback_used: Mapped[bool] = mapped_column(Boolean, default=False)
    warnings: Mapped[list[str]] = mapped_column(JSONB, default=list)
    context_stats: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    job: Mapped[Job] = relationship(back_populates="analyses")


class JobEvent(Base):
    """Timeline of everything that happened to an application."""

    __tablename__ = "job_events"
    __table_args__ = (
        CheckConstraint(_in_list("kind", EVENT_KINDS), name="kind_valid"),
        Index("ix_job_events_job_id_created_at", "job_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))
    from_status: Mapped[str | None] = mapped_column(String(20))
    to_status: Mapped[str | None] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    job: Mapped[Job] = relationship(back_populates="events")


class EmailWatch(Base):
    """Sender domains the Gmail workflow may report. Mail from any other domain
    is dropped inside n8n and never reaches the API."""

    __tablename__ = "email_watch"

    domain: Mapped[str] = mapped_column(String(120), primary_key=True)
    company_keyword: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class EmailReceipt(Base):
    """One processed message, for de-duplication. Stores a hash of the Gmail id
    and a category, never the subject, body or full sender address."""

    __tablename__ = "email_receipts"

    id_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))
    from_domain: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(20))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
