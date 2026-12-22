"""Gmail replies -> job timeline, with privacy limits built in.

What the Gmail workflow can see and what is kept:

    Google permission   gmail.metadata: sender, subject, date. Email bodies are
                        technically unreadable with this scope.
    n8n                 drops every message whose sender domain is not on the
                        watch list before calling this API; execution data is
                        not saved.
    this module         turns the subject into a category with local rules,
                        then forgets it. Stored: a hash of the Gmail id (for
                        de-duplication), the sender domain, the category, the date.
    Discord             receives company, category and job number only.

A reply never changes a job's status by itself. It resets the follow-up clock
and tells the user, who decides what it means.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import time_utils
from app.models import EmailReceipt, EmailWatch, Job, JobEvent

# Personal mailbox providers and job boards: watching them would match far more
# than one company's recruiters.
BLOCKED_DOMAINS = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "yahoo.com",
        "yahoo.com.tw",
        "hotmail.com",
        "outlook.com",
        "live.com",
        "msn.com",
        "icloud.com",
        "me.com",
        "proton.me",
        "protonmail.com",
        "104.com.tw",
        "1111.com.tw",
        "linkedin.com",
        "cakeresume.com",
        "yourator.co",
    }
)
_DOMAIN = re.compile(r"^(?=.{4,120}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")

REPLY_STATUSES = ("applied", "interviewing")

# Checked in order: "未錄取" must be a rejection before "錄取" can be an offer.
CATEGORY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "rejection",
        (
            "未錄取",
            "遺憾",
            "未能",
            "不適合",
            "婉拒",
            "unfortunately",
            "regret",
            "not moving forward",
        ),
    ),
    ("offer", ("錄取", "錄用", "offer")),
    ("interview", ("面試", "面談", "約談", "interview")),
    ("assessment", ("測評", "測驗", "筆試", "作業", "assessment", "coding test", "online test")),
    (
        "received",
        ("已收到", "收到您的", "應徵確認", "received your application", "thank you for applying"),
    ),
)
CATEGORY_LABELS = {
    "rejection": "可能是未錄取通知",
    "offer": "可能是錄取通知",
    "interview": "可能是面試邀約",
    "assessment": "可能是測評或筆試",
    "received": "可能是應徵確認信",
    "other": "無法判斷類型",
}
_STATUS_HINT = {
    "interview": "確認後可以把狀態改成「面試中」",
    "offer": "確認後可以把狀態改成「錄取」",
    "rejection": "確認後可以把狀態改成「未錄取」",
}


class EmailWatchError(ValueError):
    pass


def normalize_domain(raw: str) -> str:
    domain = raw.strip().lower().lstrip("@").rstrip(".")
    if domain.startswith("www."):
        domain = domain[4:]
    if not _DOMAIN.match(domain):
        raise EmailWatchError(f"「{raw}」不是有效的網域，例如 phison.com")
    if domain in BLOCKED_DOMAINS:
        raise EmailWatchError(
            f"不能追蹤 {domain}：這是個人信箱或求職平台的網域，會比對到大量無關的信件"
        )
    return domain


def classify_subject(subject: str | None) -> str:
    text = (subject or "").lower()
    for category, keywords in CATEGORY_RULES:
        if any(k in text for k in keywords):
            return category
    return "other"


def list_watch(session: Session) -> list[EmailWatch]:
    return list(session.scalars(select(EmailWatch).order_by(EmailWatch.domain)))


def replace_watch(
    session: Session, entries: list[dict[str, str]], now: datetime | None = None
) -> list[EmailWatch]:
    now = now or time_utils.now()
    cleaned: dict[str, str] = {}
    for entry in entries:
        keyword = entry["company"].strip()
        if not keyword:
            raise EmailWatchError("公司關鍵字不能是空的")
        cleaned[normalize_domain(entry["domain"])] = keyword
    session.execute(delete(EmailWatch))
    session.add_all(
        EmailWatch(domain=d, company_keyword=k, created_at=now) for d, k in cleaned.items()
    )
    session.flush()
    return list_watch(session)


def _watch_for(domain: str, watch: list[EmailWatch]) -> EmailWatch | None:
    """hr.phison.com matches phison.com; evilphison.com does not."""
    return next((w for w in watch if domain == w.domain or domain.endswith("." + w.domain)), None)


def _id_hash(message_id: str) -> str:
    return hashlib.sha256(message_id.encode()).hexdigest()


def process_receipts(
    session: Session, messages: list[dict[str, Any]], now: datetime | None = None
) -> dict[str, Any]:
    now = now or time_utils.now()
    watch = list_watch(session)
    lines: list[str] = []
    counts = {"matched": 0, "needs_review": 0, "duplicate": 0, "ignored": 0}

    for message in messages:
        domain = message["from_domain"].strip().lower()
        entry = _watch_for(domain, watch)
        if entry is None:
            # Defence in depth: n8n should already have dropped it. Not stored.
            counts["ignored"] += 1
            continue
        id_hash = _id_hash(message["message_id"])
        if session.get(EmailReceipt, id_hash) is not None:
            counts["duplicate"] += 1
            continue

        category = classify_subject(message.get("subject"))  # the subject stops here
        received_at = message["received_at"]
        label = CATEGORY_LABELS[category]
        candidates = list(
            session.scalars(
                select(Job)
                .where(Job.status.in_(REPLY_STATUSES))
                .where(Job.company.icontains(entry.company_keyword, autoescape=True))
                .order_by(Job.id)
            )
        )

        job_id = None
        if len(candidates) == 1:
            job = candidates[0]
            job_id = job.id
            job.events.append(
                JobEvent(
                    kind="email", note=f"收到 {domain} 來信（{label}）", created_at=received_at
                )
            )
            job.last_activity_at = max(job.last_activity_at, received_at)
            hint = _STATUS_HINT.get(category)
            lines.append(
                f"• #{job.id} {job.company}｜{job.title}：收到來信（{label}）"
                + (f"，{hint}" if hint else "")
            )
            counts["matched"] += 1
        else:
            reason = (
                f"有 {len(candidates)} 個已投遞的職缺可能相關"
                if candidates
                else "沒有對應的已投遞職缺"
            )
            lines.append(
                f"• 收到 {entry.company_keyword}（{domain}）來信（{label}），{reason}，請手動更新"
            )
            counts["needs_review"] += 1

        session.add(
            EmailReceipt(
                id_hash=id_hash,
                job_id=job_id,
                from_domain=domain,
                category=category,
                received_at=received_at,
                created_at=now,
            )
        )
        session.flush()

    content = ""
    if lines:
        content = (
            f"📬 求職信件（{time_utils.local_date(now):%m/%d}）共 {len(lines)} 封\n"
            + "\n".join(lines)
        )
    return {"has_items": bool(lines), "count": len(lines), "content": content, **counts}
