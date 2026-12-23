from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app import digest, service
from app.schemas import JobCreate

TPE = ZoneInfo("Asia/Taipei")
NOW = datetime(2026, 12, 22, 9, 0, tzinfo=TPE)


def _job(session, sample_jd, status="saved", days_ago=0, company="A 公司"):
    created = NOW - timedelta(days=days_ago)
    data = JobCreate(
        jd_text=sample_jd,
        company=company,
        title="工程師",
        status=status if status in ("saved", "applied") else "applied",
    )
    job = service.create_job(session, data, llm=None, now=created)
    if status not in ("saved", "applied"):
        service.change_status(session, job.id, status, now=created)
    return job


def test_followup_rules_per_status(session, sample_jd):
    _job(session, sample_jd, "applied", days_ago=8, company="久未回覆")
    _job(session, sample_jd, "applied", days_ago=3, company="剛投遞")
    _job(session, sample_jd, "saved", days_ago=3, company="收藏未投")
    _job(session, sample_jd, "interviewing", days_ago=5, company="面試等待")
    _job(session, sample_jd, "rejected", days_ago=30, company="已結案")

    due = service.due_followups(session, now=NOW)

    assert {d["company"] for d in due} == {"久未回覆", "收藏未投", "面試等待"}
    by_company = {d["company"]: d for d in due}
    assert by_company["久未回覆"]["days_idle"] == 8
    assert by_company["久未回覆"]["reason"] == "投遞 8 天沒有回音"
    assert "詢問信" in by_company["久未回覆"]["suggestion"]


def test_followup_resets_after_a_note(session, sample_jd):
    job = _job(session, sample_jd, "applied", days_ago=10)
    service.add_note(
        session, job.id, "已寄進度詢問信", kind="followup", now=NOW - timedelta(days=1)
    )
    assert service.due_followups(session, now=NOW) == []


def test_days_are_counted_in_taipei_time(session, sample_jd):
    # 23:30 on Dec 1 in Taipei is still Dec 1 15:30 UTC. Seven Taipei days
    # later at 00:30 is only six UTC days: a UTC-based count would miss it.
    last = datetime(2026, 12, 1, 23, 30, tzinfo=TPE)
    now = datetime(2026, 12, 8, 0, 30, tzinfo=TPE)
    service.create_job(
        session,
        JobCreate(jd_text=sample_jd, company="跨日", title="工程師", status="applied"),
        llm=None,
        now=last,
    )
    assert [d["days_idle"] for d in service.due_followups(session, now=now)] == [7]


def test_pipeline_stats(session, sample_jd):
    responded = _job(session, sample_jd, "applied", days_ago=10)
    service.change_status(session, responded.id, "interviewing", now=NOW - timedelta(days=6))
    _job(session, sample_jd, "applied", days_ago=2)
    _job(session, sample_jd, "saved")

    stats = service.pipeline_stats(session)

    assert stats["total"] == 3
    assert stats["applied_total"] == 2
    assert stats["response_rate"] == 0.5
    assert stats["avg_days_to_response"] == 4.0
    assert stats["by_status"]["interviewing"] == 1
    assert stats["ai_fallback_rate"] == 0.0
    assert stats["top_missing_skills"][0]["jobs"] == 3


def test_daily_digest(session, sample_jd):
    assert digest.daily_followups(session, now=NOW)["has_items"] is False
    _job(session, sample_jd, "applied", days_ago=9, company="待追蹤公司")
    message = digest.daily_followups(session, now=NOW)
    assert message["has_items"] and message["count"] == 1
    assert "待追蹤公司" in message["content"]
    assert "詢問信" not in message["content"]  # the reminder lists reasons only


def test_weekly_report(session, sample_jd):
    _job(session, sample_jd, "applied", days_ago=2)
    report = digest.weekly_report(session, now=NOW)
    assert "本週新增 1 個職缺" in report["content"]
    assert "最常缺少的必備技能" in report["content"]


def test_weekly_report_shows_same_day_reply_as_zero_days(session, sample_jd):
    _job(session, sample_jd, "interviewing", days_ago=1)  # applied and replied the same day
    report = digest.weekly_report(session, now=NOW)
    assert "平均 0 天收到回覆" in report["content"]


def test_weekly_report_without_replies_shows_dash(session, sample_jd):
    _job(session, sample_jd, "applied", days_ago=1)
    report = digest.weekly_report(session, now=NOW)
    assert "平均 — 天收到回覆" in report["content"]


def test_digest_respects_discord_length_limit(session, sample_jd):
    for i in range(60):
        _job(session, sample_jd, "applied", days_ago=10, company=f"一間名字很長很長的公司{i:02d}")
    content = digest.daily_followups(session, now=NOW)["content"]
    assert len(content) <= digest.DISCORD_LIMIT
    assert content.endswith("已截斷）")
