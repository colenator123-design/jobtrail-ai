"""Business rules. FastAPI routes, the FastMCP server and n8n (via the API)
all go through these functions, so there is exactly one implementation of
each rule."""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import time_utils
from app.config import Settings, get_settings
from app.context import sanitize
from app.extraction import JobExtraction, extract_job
from app.llm import LLMClient
from app.matching import build_interview_prep, compute_gap
from app.models import Job, JobAnalysis, JobEvent, Profile
from app.schemas import JobCreate, ProfileIn
from app.skills import normalize_skill

# Which status changes are allowed. Anything else is a 409, so a typo in n8n or
# an over-eager AI agent can't jump an application from "saved" to "offer".
TRANSITIONS: dict[str, frozenset[str]] = {
    "saved": frozenset({"applied", "withdrawn"}),
    "applied": frozenset({"interviewing", "offer", "rejected", "withdrawn"}),
    "interviewing": frozenset({"interviewing", "offer", "rejected", "withdrawn"}),
    "offer": frozenset({"withdrawn"}),
    "rejected": frozenset(),
    "withdrawn": frozenset(),
}
STATUS_LABELS = {
    "saved": "收藏",
    "applied": "已投遞",
    "interviewing": "面試中",
    "offer": "錄取",
    "rejected": "未錄取",
    "withdrawn": "放棄",
}
ACTIVE_STATUSES = ("saved", "applied", "interviewing")
RESPONDED_STATUSES = ("interviewing", "offer", "rejected")


class NotFoundError(LookupError):
    pass


class InvalidTransitionError(ValueError):
    pass


# --- profile -----------------------------------------------------------------


def get_profile(session: Session) -> Profile:
    profile = session.get(Profile, 1)
    if profile is None:
        profile = Profile(id=1, display_name="我", skills=[], years_experience=None)
        session.add(profile)
        session.flush()
    return profile


def update_profile(session: Session, data: ProfileIn, now: datetime | None = None) -> Profile:
    profile = get_profile(session)
    profile.display_name = data.display_name
    profile.skills = data.skills
    profile.years_experience = data.years_experience
    profile.updated_at = now or time_utils.now()
    session.flush()
    return profile


def _skill_key(name: str) -> str:
    canonical = normalize_skill(name)
    return (canonical[0] if canonical else name.strip()).casefold()


def edit_skills(
    session: Session,
    add: list[str],
    remove: list[str],
    *,
    years_experience: int | None = None,
    set_years: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Add/remove skills without retyping the whole list, then rescore every job.

    Used by the n8n "更新技能" form. Names match case-insensitively and through
    the skill dictionary, so removing "fastapi" removes "FastAPI".
    """
    now = now or time_utils.now()
    profile = get_profile(session)
    remove_keys = {_skill_key(r) for r in remove if r.strip()}
    current_keys = {_skill_key(s) for s in profile.skills}
    skills = [s for s in profile.skills if _skill_key(s) not in remove_keys]
    kept_keys = {_skill_key(s) for s in skills}
    added: list[str] = []
    for raw in add:
        name = raw.strip()
        if name and _skill_key(name) not in kept_keys:
            skills.append(name)
            kept_keys.add(_skill_key(name))
            added.append(name)
    removed = [s for s in profile.skills if _skill_key(s) in remove_keys]
    not_found = [r.strip() for r in remove if r.strip() and _skill_key(r) not in current_keys]

    data = ProfileIn(
        display_name=profile.display_name,
        skills=skills,
        years_experience=years_experience if set_years else profile.years_experience,
    )
    profile = update_profile(session, data, now=now)
    rescored = [rescore_job(session, job, now=now) for job in list_jobs(session, limit=500)]
    return {
        "profile": profile,
        "added": added,
        "removed": removed,
        "not_found": not_found,
        "rescored": [r for r in rescored if r is not None],
    }


RESCORE_NOTE = "依更新後的技能重新計分（沿用上次的抽取結果，沒有重新呼叫模型）"


def rescore_job(session: Session, job: Job, now: datetime | None = None) -> dict[str, Any] | None:
    """Recompute the match score from the last extraction. Cheap: no LLM call.

    A new JobAnalysis row is added (history is kept); interview questions are
    carried over because they depend on the JD, not on the profile.
    """
    latest = job.latest_analysis
    if latest is None:
        return None
    profile = get_profile(session)
    extraction = JobExtraction.model_validate(latest.extraction)
    gap = compute_gap(
        extraction, profile.skills, profile.years_experience, jd_text=sanitize(job.jd_text)[0]
    )
    old_score = latest.gap.get("score")
    job.analyses.append(
        JobAnalysis(
            extraction=latest.extraction,
            gap=gap,
            interview_prep=latest.interview_prep,
            provider=latest.provider,
            prompt_version=latest.prompt_version,
            fallback_used=latest.fallback_used,
            warnings=[w for w in latest.warnings if w != RESCORE_NOTE] + [RESCORE_NOTE],
            context_stats=latest.context_stats,
            created_at=now or time_utils.now(),
        )
    )
    session.flush()
    return {
        "job_id": job.id,
        "company": job.company,
        "title": job.title,
        "old_score": old_score,
        "new_score": gap.get("score"),
    }


def allowed_next_labels(status: str) -> str:
    """Next statuses in display order, e.g. 「面試中、錄取、未錄取、放棄」."""
    allowed = [label for s, label in STATUS_LABELS.items() if s in TRANSITIONS[status]]
    return "、".join(allowed) or "（已結案，不能再變更）"


# --- jobs --------------------------------------------------------------------


def _job_query():
    return select(Job).options(selectinload(Job.analyses), selectinload(Job.events))


def get_job(session: Session, job_id: int, *, for_update: bool = False) -> Job:
    query = _job_query().where(Job.id == job_id)
    if for_update:
        # Row lock: the API, the MCP server and n8n may update the same job at once.
        query = query.with_for_update(of=Job)
    job = session.scalars(query).first()
    if job is None:
        raise NotFoundError(f"job {job_id} not found")
    return job


def list_jobs(session: Session, status: str | None = None, limit: int = 100) -> list[Job]:
    query = _job_query().order_by(Job.last_activity_at.desc()).limit(limit)
    if status:
        query = query.where(Job.status == status)
    return list(session.scalars(query))


def create_job(
    session: Session,
    data: JobCreate,
    llm: LLMClient | None,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> Job:
    settings = settings or get_settings()
    now = now or time_utils.now()
    job = Job(
        company=data.company or "未填公司",
        title=data.title or "未填職稱",
        url=str(data.url) if data.url else None,
        source=data.source,
        jd_text=data.jd_text.strip(),
        status=data.status,
        created_at=now,
        applied_at=now if data.status == "applied" else None,
        last_activity_at=now,
    )
    job.events.append(
        JobEvent(kind="created", to_status=data.status, note=data.source, created_at=now)
    )
    session.add(job)
    session.flush()
    if data.analyze:
        analyze_job(
            session, job, llm, settings, now, company_hint=data.company, title_hint=data.title
        )
    return job


def analyze_job(
    session: Session,
    job: Job,
    llm: LLMClient | None,
    settings: Settings | None = None,
    now: datetime | None = None,
    *,
    company_hint: str | None = None,
    title_hint: str | None = None,
) -> JobAnalysis:
    settings = settings or get_settings()
    now = now or time_utils.now()
    outcome = extract_job(
        job.jd_text,
        client=llm,
        token_budget=settings.jd_token_budget,
        company_hint=company_hint,
        title_hint=title_hint,
    )
    extraction = outcome.extraction

    # Fill placeholders with what the model found, never overwrite user input.
    if job.company == "未填公司" and extraction.company:
        job.company = extraction.company
    if job.title == "未填職稱" and extraction.title:
        job.title = extraction.title

    profile = get_profile(session)
    gap = compute_gap(
        extraction, profile.skills, profile.years_experience, jd_text=sanitize(job.jd_text)[0]
    )
    # If extraction already fell back to rules, don't wait on the model a second time.
    prep_client = None if outcome.fallback_used else llm
    prep = build_interview_prep(extraction, gap, prep_client)

    analysis = JobAnalysis(
        extraction=extraction.model_dump(),
        gap=gap,
        interview_prep=prep,
        provider=outcome.provider,
        prompt_version=outcome.prompt_version,
        fallback_used=outcome.fallback_used,
        warnings=outcome.warnings,
        context_stats=outcome.context,
        created_at=now,
    )
    job.analyses.append(analysis)
    session.flush()
    return analysis


def change_status(
    session: Session,
    job_id: int,
    to_status: str,
    note: str | None = None,
    now: datetime | None = None,
) -> Job:
    now = now or time_utils.now()
    job = get_job(session, job_id, for_update=True)
    if to_status not in TRANSITIONS[job.status]:
        raise InvalidTransitionError(
            f"不能從「{STATUS_LABELS[job.status]}」改成「{STATUS_LABELS[to_status]}」；"
            f"目前允許：{allowed_next_labels(job.status)}"
        )
    job.events.append(
        JobEvent(
            kind="status", from_status=job.status, to_status=to_status, note=note, created_at=now
        )
    )
    if to_status == "applied" and job.applied_at is None:
        job.applied_at = now
    job.status = to_status
    job.last_activity_at = now
    session.flush()
    return job


def add_note(
    session: Session, job_id: int, note: str, kind: str = "note", now: datetime | None = None
) -> Job:
    now = now or time_utils.now()
    job = get_job(session, job_id, for_update=True)
    job.events.append(JobEvent(kind=kind, note=note, created_at=now))
    job.last_activity_at = now
    session.flush()
    return job


def delete_job(session: Session, job_id: int) -> None:
    session.delete(get_job(session, job_id))
    session.flush()


# --- automation rules --------------------------------------------------------


def due_followups(
    session: Session, now: datetime | None = None, settings: Settings | None = None
) -> list[dict[str, Any]]:
    """Deterministic follow-up rules; n8n turns the result into a reminder."""
    settings = settings or get_settings()
    now = now or time_utils.now()
    # (days, reason shown in the reminder, suggestion kept in the data for Claude / MCP)
    rules = {
        "saved": (settings.followup_days_saved, "收藏 {d} 天還沒投遞", "決定要投，或改成放棄"),
        "applied": (
            settings.followup_days_applied,
            "投遞 {d} 天沒有回音",
            "寄一封禮貌的進度詢問信",
        ),
        "interviewing": (
            settings.followup_days_interviewing,
            "面試後 {d} 天沒有消息",
            "寄感謝信並詢問後續時程",
        ),
    }
    jobs = session.scalars(
        select(Job).where(Job.status.in_(ACTIVE_STATUSES)).order_by(Job.last_activity_at)
    )
    due = []
    for job in jobs:
        threshold, reason, suggestion = rules[job.status]
        idle = time_utils.days_between(job.last_activity_at, now)
        if idle >= threshold:
            due.append(
                {
                    "job_id": job.id,
                    "company": job.company,
                    "title": job.title,
                    "status": job.status,
                    "days_idle": idle,
                    "reason": reason.format(d=idle),
                    "suggestion": suggestion,
                }
            )
    return due


def pipeline_stats(session: Session) -> dict[str, Any]:
    """Funnel metrics: the numbers used to evaluate the reengineered process."""
    jobs = list(session.scalars(_job_query()))
    counts = Counter(job.status for job in jobs)
    applied = [job for job in jobs if job.applied_at is not None]

    response_days = []
    responded = 0
    for job in applied:
        first = next(
            (e for e in job.events if e.kind == "status" and e.to_status in RESPONDED_STATUSES),
            None,
        )
        if first is not None:
            responded += 1
            response_days.append(time_utils.days_between(job.applied_at, first.created_at))

    scores = [
        job.latest_analysis.gap.get("score")
        for job in applied
        if job.latest_analysis and job.latest_analysis.gap.get("score") is not None
    ]
    analyses = [a for job in jobs for a in job.analyses]
    missing = Counter(
        skill
        for job in jobs
        if job.latest_analysis and job.status in ACTIVE_STATUSES
        for skill in job.latest_analysis.gap.get("missing_required", [])
    )
    return {
        "total": len(jobs),
        "by_status": {status: counts.get(status, 0) for status in TRANSITIONS},
        "applied_total": len(applied),
        "response_rate": round(responded / len(applied), 3) if applied else None,
        "avg_days_to_response": (
            round(sum(response_days) / len(response_days), 1) if response_days else None
        ),
        "avg_match_score_applied": round(sum(scores) / len(scores), 1) if scores else None,
        "ai_fallback_rate": (
            round(sum(a.fallback_used for a in analyses) / len(analyses), 3) if analyses else None
        ),
        "top_missing_skills": [{"skill": skill, "jobs": n} for skill, n in missing.most_common(5)],
    }
