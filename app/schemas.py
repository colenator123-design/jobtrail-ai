"""API request/response shapes (Pydantic). Invalid input is rejected with 422
before it reaches the service layer."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl, field_validator

JobStatus = Literal["saved", "applied", "interviewing", "offer", "rejected", "withdrawn"]


class ProfileIn(BaseModel):
    display_name: str = Field(default="我", min_length=1, max_length=80)
    skills: list[str] = Field(default_factory=list, max_length=100)
    years_experience: int | None = Field(default=None, ge=0, le=60)

    @field_validator("skills")
    @classmethod
    def _clean_skills(cls, skills: list[str]) -> list[str]:
        cleaned = [s.strip() for s in skills if s.strip()]
        if any(len(s) > 60 for s in cleaned):
            raise ValueError("each skill must be at most 60 characters")
        return list(dict.fromkeys(cleaned))


class ProfileOut(ProfileIn):
    model_config = ConfigDict(from_attributes=True)

    updated_at: datetime | None = None


class SkillsEditIn(BaseModel):
    """Partial edit used by the n8n form: no need to resend the whole list."""

    add: list[str] = Field(default_factory=list, max_length=50)
    remove: list[str] = Field(default_factory=list, max_length=100)
    years_experience: int | None = Field(
        default=None, ge=0, le=60, description="Leave out to keep the current value"
    )

    @field_validator("add", "remove")
    @classmethod
    def _limit_length(cls, names: list[str]) -> list[str]:
        if any(len(n.strip()) > 60 for n in names):
            raise ValueError("each skill must be at most 60 characters")
        return names


class RescoredJob(BaseModel):
    job_id: int
    company: str
    title: str
    old_score: int | None
    new_score: int | None


class SkillsEditOut(BaseModel):
    profile: ProfileOut
    added: list[str]
    removed: list[str]
    not_found: list[str]
    rescored: list[RescoredJob]
    message: str


class JobCreate(BaseModel):
    jd_text: str = Field(min_length=20, max_length=30_000, description="Pasted job description")
    company: str | None = Field(default=None, max_length=120)
    title: str | None = Field(default=None, max_length=160)
    url: HttpUrl | None = None
    source: str | None = Field(
        default=None, max_length=40, examples=["104", "linkedin", "n8n-form"]
    )
    status: Literal["saved", "applied"] = "saved"
    analyze: bool = True

    @field_validator("company", "title", "source")
    @classmethod
    def _blank_to_none(cls, value: str | None) -> str | None:
        return value.strip() or None if value is not None else None


class StatusChange(BaseModel):
    status: JobStatus
    note: str | None = Field(default=None, max_length=2000)


class NoteIn(BaseModel):
    note: str = Field(min_length=1, max_length=2000)
    kind: Literal["note", "followup"] = "note"


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    from_status: str | None
    to_status: str | None
    note: str | None
    created_at: datetime


class AnalysisOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    extraction: dict[str, Any]
    gap: dict[str, Any]
    interview_prep: dict[str, Any]
    provider: str
    prompt_version: str
    fallback_used: bool
    warnings: list[str]
    context_stats: dict[str, Any]
    created_at: datetime


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company: str
    title: str
    url: str | None
    source: str | None
    status: JobStatus
    created_at: datetime
    applied_at: datetime | None
    last_activity_at: datetime
    latest_analysis: AnalysisOut | None = None


class JobDetailOut(JobOut):
    jd_text: str
    events: list[EventOut] = []


class FollowUp(BaseModel):
    job_id: int
    company: str
    title: str
    status: JobStatus
    days_idle: int
    action: str


class TextMessage(BaseModel):
    """Ready-to-send text for n8n -> Discord/Slack/LINE."""

    has_items: bool
    count: int
    content: str


class EmailWatchEntry(BaseModel):
    domain: str = Field(min_length=4, max_length=120, examples=["phison.com"])
    company: str = Field(
        min_length=1, max_length=120, description="比對職缺公司名稱的關鍵字", examples=["群聯"]
    )


class EmailWatchIn(BaseModel):
    entries: list[EmailWatchEntry] = Field(default_factory=list, max_length=50)


class EmailWatchOut(BaseModel):
    domains: list[str]
    entries: list[EmailWatchEntry]
    company_keywords: list[str] = Field(
        default_factory=list,
        description="進行中職缺的公司名稱：寄件者不在名單上時，n8n 用它認出求職相關的信",
    )
    skip_domains: list[str] = Field(
        default_factory=list, description="個人信箱網域：就算提到公司名稱也不轉送"
    )


class EmailMessageIn(BaseModel):
    """Only what the n8n workflow forwards: never the body or the full address."""

    message_id: str = Field(min_length=1, max_length=200)
    from_domain: str = Field(min_length=3, max_length=255)
    subject: str | None = Field(default=None, max_length=500, description="只用來分類，不會儲存")
    received_at: AwareDatetime
    company_hint: str | None = Field(
        default=None,
        max_length=120,
        description="寄件者不在名單上時，n8n 在主旨或寄件者名稱裡找到的公司關鍵字（不含寄件者姓名）",
    )


class EmailReceiptsIn(BaseModel):
    messages: list[EmailMessageIn] = Field(max_length=100)
