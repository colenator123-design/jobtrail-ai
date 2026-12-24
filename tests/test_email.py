from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, text

from app import email_inbox, service
from app.models import EmailReceipt, JobEvent
from app.schemas import JobCreate

TPE = ZoneInfo("Asia/Taipei")
NOW = datetime(2026, 12, 22, 9, 0, tzinfo=TPE)


def _job(
    session, sample_jd, company="群聯電子", status="applied", days_ago=20, title="AI 應用工程師"
):
    data = JobCreate(jd_text=sample_jd, company=company, title=title, status=status)
    return service.create_job(session, data, llm=None, now=NOW - timedelta(days=days_ago))


def _mail(message_id="m1", domain="hr.phison.com", subject="面試邀約通知", hours_ago=1, hint=None):
    return {
        "message_id": message_id,
        "from_domain": domain,
        "subject": subject,
        "received_at": NOW - timedelta(hours=hours_ago),
        "company_hint": hint,
    }


@pytest.mark.parametrize(
    ("subject", "category"),
    [
        ("【群聯】面試邀約通知", "interview"),
        ("Interview invitation", "interview"),
        ("感謝您的應徵，很遺憾未能進入下一階段", "rejection"),
        ("未錄取通知", "rejection"),
        ("錄取通知", "offer"),
        ("線上測評邀請", "assessment"),
        ("我們已收到您的履歷", "received"),
        ("群聯電子 已讀取您的履歷", "viewed"),
        ("電子報", "other"),
        (None, "other"),
    ],
)
def test_subject_categories(subject, category):
    assert email_inbox.classify_subject(subject) == category


@pytest.mark.parametrize(
    "domain", ["gmail.com", "@Yahoo.com.tw", "104.com.tw", "mail.104.com.tw", "myworkday.com"]
)
def test_personal_and_job_board_domains_are_refused(session, domain):
    with pytest.raises(email_inbox.EmailWatchError):
        email_inbox.replace_watch(session, [{"domain": domain, "company": "X"}])


def test_watch_list_is_normalised(session):
    watch = email_inbox.replace_watch(session, [{"domain": " @WWW.Phison.com ", "company": "群聯"}])
    assert [(w.domain, w.company_keyword) for w in watch] == [("phison.com", "群聯")]


def test_reply_resets_followup_but_never_changes_status(session, sample_jd):
    job = _job(session, sample_jd)
    email_inbox.replace_watch(session, [{"domain": "phison.com", "company": "群聯"}])
    assert [d["job_id"] for d in service.due_followups(session, now=NOW)] == [job.id]

    result = email_inbox.process_receipts(session, [_mail()], now=NOW)

    assert result["matched"] == 1 and result["has_items"]
    assert "可能是面試邀約" in result["content"] and "面試中" in result["content"]
    assert job.status == "applied"  # the user decides what the mail means
    assert service.due_followups(session, now=NOW) == []
    assert job.events[-1].kind == "email"


def test_subject_and_address_are_not_stored(session, sample_jd):
    _job(session, sample_jd)
    email_inbox.replace_watch(session, [{"domain": "phison.com", "company": "群聯"}])
    email_inbox.process_receipts(session, [_mail(subject="面試通知：王小明 12/30 14:00")], now=NOW)

    receipt = session.scalars(select(EmailReceipt)).one()
    assert receipt.id_hash != "m1" and len(receipt.id_hash) == 64
    assert (receipt.from_domain, receipt.category) == ("hr.phison.com", "interview")
    dump = session.execute(
        text("SELECT string_agg(note, ' ') FROM job_events WHERE kind = 'email'")
    ).scalar()
    assert "王小明" not in dump and "14:00" not in dump


def test_unwatched_and_lookalike_domains_are_dropped(session, sample_jd):
    _job(session, sample_jd)
    email_inbox.replace_watch(session, [{"domain": "phison.com", "company": "群聯"}])
    result = email_inbox.process_receipts(
        session, [_mail("a", "evilphison.com"), _mail("b", "gmail.com")], now=NOW
    )
    assert result["ignored"] == 2 and not result["has_items"]
    assert session.scalars(select(EmailReceipt)).all() == []


def test_same_message_is_processed_once(session, sample_jd):
    _job(session, sample_jd)
    email_inbox.replace_watch(session, [{"domain": "phison.com", "company": "群聯"}])
    email_inbox.process_receipts(session, [_mail(), _mail()], now=NOW)
    again = email_inbox.process_receipts(session, [_mail()], now=NOW)
    assert again["duplicate"] == 1 and not again["has_items"]
    assert len(session.scalars(select(JobEvent).where(JobEvent.kind == "email")).all()) == 1


def test_ambiguous_company_asks_the_user(session, sample_jd):
    _job(session, sample_jd)
    _job(session, sample_jd)
    _job(session, sample_jd, status="saved")  # not applied yet: never a candidate
    email_inbox.replace_watch(session, [{"domain": "phison.com", "company": "群聯"}])
    result = email_inbox.process_receipts(session, [_mail()], now=NOW)
    assert result["needs_review"] == 1
    assert "有 2 個進行中的職缺，主旨沒有寫是哪一個" in result["content"]
    assert len(service.due_followups(session, now=NOW)) == 3  # nothing was reset


@pytest.mark.parametrize(
    ("company", "keys"),
    [
        ("群聯電子", ["群聯電子", "群聯"]),
        ("台積電", ["台積電"]),
        (
            "Phison Electronics Corp_群聯電子股份有限公司",
            ["phisonelectronics", "phison", "群聯電子", "群聯"],
        ),
        ("大同", ["大同"]),
        ("ABC Technology", ["abctechnology"]),  # "abc" alone would match too much
    ],
)
def test_company_keywords(company, keys):
    assert email_inbox.company_keywords(company) == keys


def test_keywords_only_cover_companies_in_progress(session, sample_jd):
    _job(session, sample_jd, company="群聯電子").status = "interviewing"
    _job(session, sample_jd, company="台積電", status="saved")
    _job(session, sample_jd, company="聯發科").status = "rejected"
    assert email_inbox.active_company_keywords(session) == ["群聯電子", "台積電", "群聯"]


def test_company_domain_is_discovered_from_first_reply(session, sample_jd):
    job = _job(session, sample_jd, company="台積電")
    mail = _mail(domain="tsmc.com", subject="台積電 應徵確認通知", hint="台積電")

    result = email_inbox.process_receipts(session, [mail], now=NOW)

    assert result["auto_watched"] == 1 and result["matched"] == 1
    assert "🆕 自動加入追蹤：tsmc.com（台積電）" in result["content"]
    assert "判斷依據：信裡提到的公司" in result["content"]
    assert [(w.domain, w.company_keyword) for w in email_inbox.list_watch(session)] == [
        ("tsmc.com", "台積電")
    ]
    assert job.events[-1].kind == "email"

    # The next mail from that domain needs no company name at all.
    later = email_inbox.process_receipts(
        session, [_mail("m2", "tsmc.com", "Interview schedule")], now=NOW
    )
    assert later["matched"] == 1 and later["auto_watched"] == 0
    assert "自動加入" not in later["content"]


def test_job_board_mail_is_matched_but_never_watched(session, sample_jd):
    job = _job(session, sample_jd)
    mail = _mail(
        domain="mail.104.com.tw",
        subject="【104】群聯電子股份有限公司 已讀取您的履歷",
        hint="群聯電子",
    )

    result = email_inbox.process_receipts(session, [mail], now=NOW)

    assert result["matched"] == 1 and result["auto_watched"] == 0
    assert "可能是履歷已讀通知）（透過 mail.104.com.tw）" in result["content"]
    assert email_inbox.list_watch(session) == []
    assert service.due_followups(session, now=NOW) == []  # the reply reset the clock
    assert job.status == "applied"


@pytest.mark.parametrize(
    ("mail", "why"),
    [
        (_mail(domain="shop.com", subject="群聯電子 職缺推薦", hint="群聯電子"), "not a reply"),
        (_mail(domain="gmail.com", subject="群聯面試加油", hint="群聯"), "personal mailbox"),
        (_mail(domain="tsmc.com", subject="台積電 面試邀約", hint="台積電"), "no such job"),
        (_mail(domain="evil.com", subject="面試邀約", hint=None), "no company named"),
    ],
)
def test_discovery_refuses_unrelated_mail(session, sample_jd, mail, why):
    _job(session, sample_jd)
    result = email_inbox.process_receipts(session, [mail], now=NOW)
    assert result["ignored"] == 1 and not result["has_items"], why
    assert email_inbox.list_watch(session) == []
    assert session.scalars(select(EmailReceipt)).all() == []


def test_email_api_roundtrip(client, sample_jd):
    client.post(
        "/api/jobs",
        json={"jd_text": sample_jd, "company": "群聯電子", "status": "applied", "analyze": False},
    )
    bad = client.put(
        "/api/email/watch", json={"entries": [{"domain": "gmail.com", "company": "X"}]}
    )
    assert bad.status_code == 422 and "個人信箱" in bad.json()["detail"]

    ok = client.put(
        "/api/email/watch", json={"entries": [{"domain": "phison.com", "company": "群聯"}]}
    )
    assert ok.json()["domains"] == ["phison.com"]

    payload = {
        "messages": [
            {
                "message_id": "abc",
                "from_domain": "phison.com",
                "subject": "Interview",
                "received_at": "2026-12-22T08:00:00+08:00",
            }
        ]
    }
    result = client.post("/api/email/receipts", json=payload).json()
    assert result["matched"] == 1
    naive = {"messages": [{**payload["messages"][0], "received_at": "2026-12-22T08:00:00"}]}
    assert client.post("/api/email/receipts", json=naive).status_code == 422


def test_title_in_subject_beats_the_only_applied_job(session, sample_jd):
    """Real case: the interview was for a saved job, but G104 was the only 'applied' one."""
    g104 = _job(session, sample_jd, title="AI賦能應用工程師 (AI-enabled Application Engineer) G104")
    fde = _job(session, sample_jd, status="saved", title="AI 應用解決方案工程師（中階／資深）")
    email_inbox.replace_watch(session, [{"domain": "phison.com", "company": "群聯"}])

    result = email_inbox.process_receipts(
        session, [_mail(subject="【群聯電子】面試邀約通知－AI應用解決方案工程師")], now=NOW
    )

    assert result["matched"] == 1
    assert f"#{fde.id} " in result["content"]
    assert "判斷依據：主旨的職稱" in result["content"]
    assert "系統裡還是「收藏」" in result["content"]
    assert [e.kind for e in fde.events][-1] == "email"
    assert all(e.kind != "email" for e in g104.events)
    assert fde.status == "saved"  # never changed automatically


def test_domain_fallback_says_it_is_a_guess(session, sample_jd):
    job = _job(session, sample_jd)
    email_inbox.replace_watch(session, [{"domain": "phison.com", "company": "群聯"}])
    result = email_inbox.process_receipts(session, [_mail(subject="面試邀約通知")], now=NOW)
    assert f"#{job.id} " in result["content"]
    assert "判斷依據：寄件網域（主旨沒有寫職稱" in result["content"]


def test_subject_matching_several_titles_asks_the_user(session, sample_jd):
    a = _job(session, sample_jd, title="AI 應用工程師（台北）")
    b = _job(session, sample_jd, title="AI 應用工程師（新竹）")
    email_inbox.replace_watch(session, [{"domain": "phison.com", "company": "群聯"}])
    result = email_inbox.process_receipts(
        session, [_mail(subject="AI 應用工程師 面試邀約")], now=NOW
    )
    assert result["needs_review"] == 1
    assert f"主旨符合多個職缺：#{a.id}、#{b.id}" in result["content"]


def test_closed_jobs_are_not_matched(session, sample_jd):
    job = _job(session, sample_jd, title="AI 系統驗證工程師 0509")
    service.change_status(session, job.id, "rejected", now=NOW)
    email_inbox.replace_watch(session, [{"domain": "phison.com", "company": "群聯"}])
    result = email_inbox.process_receipts(
        session, [_mail(subject="AI系統驗證工程師 面試通知")], now=NOW
    )
    assert result["needs_review"] == 1
    assert "沒有對應的職缺" in result["content"]


@pytest.mark.parametrize(
    ("title", "keys"),
    [
        ("AI 應用解決方案工程師（中階／資深）", ["ai應用解決方案工程師"]),
        ("AI系統架構師/AI應用工程師", ["ai系統架構師", "ai應用工程師"]),
        (
            "AI賦能應用工程師 (AI-enabled Application Engineer) G104",
            ["ai賦能應用工程師", "aienabledapplicationengineer"],
        ),
        ("AI 系統驗證工程師 0509", ["ai系統驗證工程師"]),
    ],
)
def test_title_keys(title, keys):
    assert email_inbox.title_keys(title) == keys
