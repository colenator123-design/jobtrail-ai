"""FastMCP server: lets an AI agent (Claude Desktop, Claude Code, Dify, ...)
operate the job tracker through typed tools.

Design choices:
- Tools call the same service layer as the REST API, so rules (status
  transitions, grounding, follow-up thresholds) can't be bypassed.
- Tools return compact summaries, not full JDs, to keep the agent's context
  window small. Full text is opt-in and truncated.

Run:
    uv run python -m app.mcp_server                 # stdio (Claude Desktop / Claude Code)
    JOBTRAIL_MCP_TRANSPORT=http uv run python -m app.mcp_server   # streamable HTTP :8001
"""

from __future__ import annotations

import functools
import os
from typing import Annotated, Any, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field, ValidationError

from app import digest, service, time_utils
from app.db import session_scope
from app.llm import get_llm_client
from app.models import Job
from app.schemas import JobCreate, ProfileIn

JD_PREVIEW_CHARS = 1500

Status = Literal["saved", "applied", "interviewing", "offer", "rejected", "withdrawn"]

mcp = FastMCP(
    "JobTrail",
    instructions=(
        "求職投遞追蹤工具。先用 list_jobs 或 followups_due 取得概況，需要細節再用 get_job。"
        "狀態只能依規則前進（saved→applied→interviewing→offer），不合法的變更會被拒絕。"
        "技能符合度由程式計算，請引用工具回傳的數字，不要自行估算。"
    ),
)


def _summary(job: Job) -> dict[str, Any]:
    analysis = job.latest_analysis
    gap = analysis.gap if analysis else {}
    return {
        "id": job.id,
        "company": job.company,
        "title": job.title,
        "status": job.status,
        "match_score": gap.get("score"),
        "missing_required": gap.get("missing_required", []),
        "days_since_activity": time_utils.days_between(job.last_activity_at, time_utils.now()),
    }


def _guard(func):
    """Turn domain errors into ToolError so the agent sees a readable message."""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except (service.NotFoundError, service.InvalidTransitionError) as exc:
            raise ToolError(str(exc)) from exc
        except ValidationError as exc:
            raise ToolError(f"輸入格式錯誤：{exc.errors()[0]['msg']}") from exc

    return wrapper


@mcp.tool
@_guard
def add_job(
    jd_text: Annotated[str, Field(description="完整的職缺內容（貼上的文字）")],
    company: str | None = None,
    title: str | None = None,
    url: str | None = None,
    applied: Annotated[bool, Field(description="是否已經投遞")] = False,
) -> dict[str, Any]:
    """收錄一個職缺並自動分析：抽取技能、計算與個人技能的符合度、產生面試準備題目。"""
    data = JobCreate(
        jd_text=jd_text,
        company=company,
        title=title,
        url=url,
        source="mcp",
        status="applied" if applied else "saved",
    )
    with session_scope() as session:
        job = service.create_job(session, data, get_llm_client())
        analysis = job.latest_analysis
        return {
            **_summary(job),
            "matched_required": analysis.gap["matched_required"] if analysis else [],
            "interview_questions": analysis.interview_prep["questions"] if analysis else [],
            "warnings": analysis.warnings if analysis else [],
        }


@mcp.tool
@_guard
def list_jobs(
    status: Status | None = None,
    limit: Annotated[int, Field(ge=1, le=50)] = 20,
) -> list[dict[str, Any]]:
    """列出職缺摘要（不含完整職缺內容），依最近活動排序。"""
    with session_scope() as session:
        return [_summary(job) for job in service.list_jobs(session, status, limit)]


@mcp.tool
@_guard
def get_job(job_id: int, include_jd: bool = False) -> dict[str, Any]:
    """取得單一職缺的分析結果與時間軸；include_jd=True 才附上（截斷後的）職缺原文。"""
    with session_scope() as session:
        job = service.get_job(session, job_id)
        analysis = job.latest_analysis
        result: dict[str, Any] = {
            **_summary(job),
            "url": job.url,
            "extraction": analysis.extraction if analysis else None,
            "gap": analysis.gap if analysis else None,
            "interview_prep": analysis.interview_prep if analysis else None,
            "timeline": [
                {
                    "at": e.created_at.isoformat(),
                    "kind": e.kind,
                    "to_status": e.to_status,
                    "note": e.note,
                }
                for e in job.events[-10:]
            ],
        }
        if include_jd:
            result["jd_text"] = job.jd_text[:JD_PREVIEW_CHARS]
            result["jd_truncated"] = len(job.jd_text) > JD_PREVIEW_CHARS
        return result


@mcp.tool
@_guard
def update_status(job_id: int, status: Status, note: str | None = None) -> dict[str, Any]:
    """變更投遞狀態，例如收到面試通知時改成 interviewing。不合法的跳轉會被拒絕。"""
    with session_scope() as session:
        return _summary(service.change_status(session, job_id, status, note))


@mcp.tool
@_guard
def add_note(
    job_id: int,
    note: str,
    kind: Literal["note", "followup"] = "note",
) -> dict[str, Any]:
    """在職缺時間軸加上一筆紀錄；寄出追蹤信時用 kind='followup'，會重新計算追蹤天數。"""
    with session_scope() as session:
        return _summary(service.add_note(session, job_id, note, kind))


@mcp.tool
@_guard
def followups_due() -> list[dict[str, Any]]:
    """今天該追蹤的職缺與建議動作（依固定規則計算）。"""
    with session_scope() as session:
        return service.due_followups(session)


@mcp.tool
@_guard
def pipeline_stats() -> dict[str, Any]:
    """求職漏斗統計：各狀態數量、回覆率、平均回覆天數、最常缺少的技能。"""
    with session_scope() as session:
        return service.pipeline_stats(session)


@mcp.tool
@_guard
def update_profile(
    skills: Annotated[list[str], Field(description="你具備的技能，例如 Python、FastAPI、n8n")],
    years_experience: int | None = None,
) -> dict[str, Any]:
    """更新個人技能清單，之後新增或重新分析的職缺會用它計算符合度。"""
    with session_scope() as session:
        current = service.get_profile(session)
        profile = service.update_profile(
            session,
            ProfileIn(
                display_name=current.display_name,
                skills=skills,
                years_experience=years_experience,
            ),
        )
        return {"skills": profile.skills, "years_experience": profile.years_experience}


@mcp.prompt
def interview_prep(job_id: int) -> str:
    """針對一個職缺產生模擬面試的開場指令（只帶結構化摘要，不帶整份職缺）。"""
    with session_scope() as session:
        job = service.get_job(session, job_id)
        card = digest.job_card(job)["content"]
    return (
        "你是嚴格但友善的面試官。以下是職缺摘要與我的技能比對結果：\n\n"
        f"{card}\n\n"
        "請一次只問一題，從我缺少的技能開始；我回答後給出具體改進建議，再問下一題。"
    )


def main() -> None:
    transport = os.environ.get("JOBTRAIL_MCP_TRANSPORT", "stdio")
    if transport == "http":
        mcp.run(
            transport="http",
            host=os.environ.get("JOBTRAIL_MCP_HOST", "127.0.0.1"),
            port=int(os.environ.get("JOBTRAIL_MCP_PORT", "8001")),
        )
    else:
        mcp.run()


if __name__ == "__main__":
    main()
