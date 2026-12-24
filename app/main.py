"""FastAPI entry point. Routes only translate HTTP <-> service calls."""

from __future__ import annotations

import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app import db, digest, email_inbox, service
from app.config import get_settings
from app.llm import LLMClient, get_llm_client
from app.schemas import (
    EmailReceiptsIn,
    EmailWatchIn,
    EmailWatchOut,
    FollowUp,
    JobCreate,
    JobDetailOut,
    JobOut,
    JobStatus,
    NoteIn,
    ProfileIn,
    ProfileOut,
    SkillsEditIn,
    SkillsEditOut,
    StatusChange,
    TextMessage,
)

app = FastAPI(
    title="JobTrail AI",
    version="0.1.0",
    description="求職投遞追蹤助理：職缺分析、技能比對、追蹤提醒。",
)


@app.exception_handler(service.NotFoundError)
async def _not_found(_: Request, exc: service.NotFoundError) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.exception_handler(email_inbox.EmailWatchError)
async def _bad_watch(_: Request, exc: email_inbox.EmailWatchError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.exception_handler(service.InvalidTransitionError)
async def _invalid_transition(_: Request, exc: service.InvalidTransitionError) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(exc)})


def require_api_key(x_api_key: Annotated[str | None, Header()] = None) -> None:
    expected = get_settings().api_key
    if expected is None:
        return
    if x_api_key is None or not secrets.compare_digest(x_api_key, expected):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid or missing X-API-Key")


def get_llm() -> LLMClient | None:
    return get_llm_client()


SessionDep = Annotated[Session, Depends(db.get_session)]
LLMDep = Annotated[LLMClient | None, Depends(get_llm)]


@app.get("/health", tags=["ops"])
def health() -> dict[str, str]:
    """Liveness: the process is up. No API key, so probes can call it."""
    return {"status": "ok"}


@app.get("/ready", tags=["ops"])
def ready() -> JSONResponse:
    """Readiness: the database is reachable."""
    if db.ping():
        return JSONResponse({"status": "ready", "database": "ok"})
    return JSONResponse({"status": "not_ready", "database": "unreachable"}, status_code=503)


api = APIRouter(prefix="/api", dependencies=[Depends(require_api_key)])


@api.get("/profile", response_model=ProfileOut, tags=["profile"])
def read_profile(session: SessionDep):
    return service.get_profile(session)


@api.put("/profile", response_model=ProfileOut, tags=["profile"])
def write_profile(data: ProfileIn, session: SessionDep):
    return service.update_profile(session, data)


@api.patch("/profile/skills", response_model=SkillsEditOut, tags=["profile"])
def edit_skills(data: SkillsEditIn, session: SessionDep):
    """Add/remove skills (no need to resend the whole list) and rescore every job."""
    result = service.edit_skills(
        session,
        data.add,
        data.remove,
        years_experience=data.years_experience,
        set_years="years_experience" in data.model_fields_set,
    )
    return {**result, "message": digest.skills_update_message(result)}


@api.post("/jobs", response_model=JobOut, status_code=201, tags=["jobs"])
def create_job(data: JobCreate, session: SessionDep, llm: LLMDep):
    return service.create_job(session, data, llm)


@api.get("/jobs", response_model=list[JobOut], tags=["jobs"])
def list_jobs(
    session: SessionDep,
    status_filter: Annotated[JobStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
):
    return service.list_jobs(session, status_filter, limit)


@api.get("/jobs/{job_id}", response_model=JobDetailOut, tags=["jobs"])
def read_job(job_id: int, session: SessionDep):
    return service.get_job(session, job_id)


@api.post("/jobs/{job_id}/analyze", response_model=JobOut, tags=["jobs"])
def reanalyze_job(job_id: int, session: SessionDep, llm: LLMDep):
    """Run the analysis again, e.g. after updating the profile or the prompt."""
    job = service.get_job(session, job_id, for_update=True)
    service.analyze_job(session, job, llm)
    return job


@api.post("/jobs/{job_id}/status", response_model=JobOut, tags=["jobs"])
def change_status(job_id: int, data: StatusChange, session: SessionDep):
    return service.change_status(session, job_id, data.status, data.note)


@api.post("/jobs/{job_id}/notes", response_model=JobDetailOut, tags=["jobs"])
def add_note(job_id: int, data: NoteIn, session: SessionDep):
    return service.add_note(session, job_id, data.note, data.kind)


@api.delete("/jobs/{job_id}", status_code=204, tags=["jobs"])
def delete_job(job_id: int, session: SessionDep) -> None:
    service.delete_job(session, job_id)


@api.get("/jobs/{job_id}/card", response_model=TextMessage, tags=["automation"])
def job_card(job_id: int, session: SessionDep):
    """Notification text for a newly added job (used by the n8n intake workflow)."""
    return digest.job_card(service.get_job(session, job_id))


@api.get("/followups/due", response_model=list[FollowUp], tags=["automation"])
def followups_due(session: SessionDep):
    return service.due_followups(session)


@api.get("/digest/daily", response_model=TextMessage, tags=["automation"])
def daily_digest(session: SessionDep):
    return digest.daily_followups(session)


@api.get("/digest/weekly", response_model=TextMessage, tags=["automation"])
def weekly_digest(session: SessionDep):
    return digest.weekly_report(session)


@api.get("/stats", tags=["automation"])
def stats(session: SessionDep) -> dict:
    return service.pipeline_stats(session)


def _watch_out(session: Session) -> EmailWatchOut:
    entries = email_inbox.list_watch(session)
    return EmailWatchOut(
        domains=[w.domain for w in entries],
        entries=[{"domain": w.domain, "company": w.company_keyword} for w in entries],
        company_keywords=email_inbox.active_company_keywords(session),
        skip_domains=sorted(email_inbox.PERSONAL_DOMAINS),
    )


@api.get("/email/watch", response_model=EmailWatchOut, tags=["email"])
def read_email_watch(session: SessionDep):
    """Sender domains the Gmail workflow is allowed to report, plus the company
    names it may look for in mail from other senders."""
    return _watch_out(session)


@api.put("/email/watch", response_model=EmailWatchOut, tags=["email"])
def write_email_watch(data: EmailWatchIn, session: SessionDep):
    """Replace the watch list. Personal mailbox and job-board domains are refused."""
    email_inbox.replace_watch(session, [e.model_dump() for e in data.entries])
    return _watch_out(session)


@api.post("/email/receipts", tags=["email"])
def email_receipts(data: EmailReceiptsIn, session: SessionDep) -> dict:
    """Called by n8n with sender domain, subject and date of watched mail, or of
    mail that names a company in progress (company_hint). A company's own domain
    is then added to the watch list. The subject is only classified, never stored."""
    return email_inbox.process_receipts(session, [m.model_dump() for m in data.messages])


app.include_router(api)
