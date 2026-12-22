"""Human-readable messages for n8n to forward to Discord / Slack / LINE.

Formatting lives in the API (tested in Python) instead of n8n expressions, so
the workflows stay thin: fetch -> if has_items -> send.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import service, time_utils
from app.matching import SOFT_SKILL_LABELS
from app.models import Job

DISCORD_LIMIT = 1900
STATUS_LABELS = {
    "saved": "收藏",
    "applied": "已投遞",
    "interviewing": "面試中",
    "offer": "錄取",
    "rejected": "未錄取",
    "withdrawn": "放棄",
}


def _limit(text: str) -> str:
    return (
        text if len(text) <= DISCORD_LIMIT else text[: DISCORD_LIMIT - 20] + "\n…（內容過長已截斷）"
    )


def daily_followups(session: Session, now: datetime | None = None) -> dict[str, Any]:
    now = now or time_utils.now()
    due = service.due_followups(session, now)
    if not due:
        return {"has_items": False, "count": 0, "content": "今天沒有需要追蹤的職缺。"}
    lines = [f"📌 今日求職追蹤（{time_utils.local_date(now):%m/%d}）共 {len(due)} 件"]
    lines += [f"• #{d['job_id']} {d['company']}｜{d['title']} — {d['action']}" for d in due]
    return {"has_items": True, "count": len(due), "content": _limit("\n".join(lines))}


def weekly_report(session: Session, now: datetime | None = None) -> dict[str, Any]:
    now = now or time_utils.now()
    stats = service.pipeline_stats(session)
    week_ago = now - timedelta(days=7)
    new_jobs = list(
        session.scalars(select(Job).where(Job.created_at >= week_ago).order_by(Job.created_at))
    )
    due = service.due_followups(session, now)

    by_status = (
        "、".join(f"{STATUS_LABELS[s]} {n}" for s, n in stats["by_status"].items() if n)
        or "尚無資料"
    )
    rate = stats["response_rate"]
    lines = [
        f"📊 求職週報（{time_utils.local_date(now):%m/%d}）",
        f"本週新增 {len(new_jobs)} 個職缺｜累計：{by_status}",
        f"回覆率：{f'{rate:.0%}' if rate is not None else '—'}"
        f"｜平均 {stats['avg_days_to_response'] or '—'} 天收到回覆",
    ]
    if stats["top_missing_skills"]:
        skills = "、".join(f"{m['skill']}（{m['jobs']}）" for m in stats["top_missing_skills"])
        lines.append(f"最常缺少的必備技能：{skills}")
    if due:
        lines.append(f"待追蹤 {len(due)} 件，明早提醒會列出細節")
    return {"has_items": True, "count": len(new_jobs), "content": _limit("\n".join(lines))}


def job_card(job: Job) -> dict[str, Any]:
    analysis = job.latest_analysis
    lines = [f"🆕 已收錄 #{job.id} {job.company}｜{job.title}"]
    if analysis:
        gap = analysis.gap
        score = gap.get("score")
        lines.append(f"技能符合度：{score if score is not None else '—'} 分")
        if gap.get("matched_required"):
            lines.append(f"✅ 已具備：{'、'.join(gap['matched_required'])}")
        if gap.get("missing_required"):
            lines.append(f"⚠️ 缺少：{'、'.join(gap['missing_required'])}")
        if gap.get("matched_nice_to_have"):
            lines.append(f"➕ 加分技能：{'、'.join(gap['matched_nice_to_have'])}")
        if gap.get("soft_skills"):
            soft = "、".join(SOFT_SKILL_LABELS.get(s, s) for s in gap["soft_skills"])
            lines.append(f"💬 軟實力（不計分，準備實例）：{soft}")
        questions = analysis.interview_prep.get("questions", [])[:2]
        if questions:
            lines.append("面試準備：")
            lines += [f"  - {q['question']}" for q in questions]
        if analysis.fallback_used:
            lines.append("（AI 暫時無法使用，本次為規則分析結果）")
    if job.url:
        lines.append(job.url)
    return {"has_items": True, "count": 1, "content": _limit("\n".join(lines))}
