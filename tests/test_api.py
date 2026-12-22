from sqlalchemy import func, select

from app import db
from app.main import app, get_llm
from app.models import JobAnalysis, JobEvent
from tests.conftest import FakeLLM

PROFILE = {
    "display_name": "測試者",
    "skills": ["Python", "FastAPI", "n8n", "Docker"],
    "years_experience": 1,
}


def _create(client, jd, **extra):
    response = client.post(
        "/api/jobs", json={"jd_text": jd, "company": "測試公司", "title": "AI 工程師", **extra}
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_health_and_ready(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/ready").json()["database"] == "ok"


def test_profile_roundtrip_and_validation(client):
    response = client.put("/api/profile", json={**PROFILE, "skills": ["Python", " Python ", "n8n"]})
    assert response.status_code == 200
    assert response.json()["skills"] == ["Python", "n8n"]
    assert client.get("/api/profile").json()["display_name"] == "測試者"
    assert client.put("/api/profile", json={"years_experience": -1}).status_code == 422


def test_create_job_runs_analysis_against_profile(client, sample_jd):
    client.put("/api/profile", json=PROFILE)
    job = _create(client, sample_jd, url="https://example.com/jobs/1")

    analysis = job["latest_analysis"]
    assert job["status"] == "saved"
    assert analysis["provider"] == "rules"
    assert {"Python", "FastAPI", "n8n"} <= set(analysis["gap"]["matched_required"])
    # "n8n, Make, 或 Dify" is one requirement and n8n covers it
    assert "Dify" not in analysis["gap"]["missing_required"]
    assert {"options": ["n8n", "Make", "Dify"], "matched": ["n8n"], "level": "required"} in (
        analysis["gap"]["alternative_groups"]
    )
    assert "Communication" in analysis["gap"]["soft_skills"]
    assert "Communication" not in analysis["gap"]["missing_required"]
    assert 0 < analysis["gap"]["score"] < 100
    assert analysis["gap"]["experience"]["meets_requirement"] is False
    assert analysis["interview_prep"]["questions"]


def test_job_input_validation(client):
    assert client.post("/api/jobs", json={"jd_text": "太短"}).status_code == 422
    bad_url = {"jd_text": "x" * 30, "url": "not a url"}
    assert client.post("/api/jobs", json=bad_url).status_code == 422


def test_placeholders_are_used_when_company_missing(client, sample_jd):
    job = client.post("/api/jobs", json={"jd_text": sample_jd}).json()
    assert job["company"] == "未填公司"


def test_status_flow_and_rules(client, sample_jd):
    job_id = _create(client, sample_jd)["id"]

    applied = client.post(f"/api/jobs/{job_id}/status", json={"status": "applied"}).json()
    assert applied["status"] == "applied"
    assert applied["applied_at"] is not None

    skip = client.post(f"/api/jobs/{job_id}/status", json={"status": "saved"})
    assert skip.status_code == 409
    assert "允許" in skip.json()["detail"]

    for status in ("interviewing", "interviewing", "rejected"):
        assert client.post(f"/api/jobs/{job_id}/status", json={"status": status}).status_code == 200
    closed = client.post(f"/api/jobs/{job_id}/status", json={"status": "offer"})
    assert closed.status_code == 409

    detail = client.get(f"/api/jobs/{job_id}").json()
    assert [e["to_status"] for e in detail["events"]] == [
        "saved",
        "applied",
        "interviewing",
        "interviewing",
        "rejected",
    ]


def test_unknown_job_is_404(client):
    assert client.get("/api/jobs/999").status_code == 404
    assert client.post("/api/jobs/999/status", json={"status": "applied"}).status_code == 404


def test_list_filter_and_notes(client, sample_jd):
    first = _create(client, sample_jd)
    _create(client, sample_jd, status="applied")
    assert len(client.get("/api/jobs").json()) == 2
    assert [j["status"] for j in client.get("/api/jobs?status=applied").json()] == ["applied"]

    noted = client.post(
        f"/api/jobs/{first['id']}/notes", json={"note": "寄出詢問信", "kind": "followup"}
    )
    assert noted.status_code == 200
    assert noted.json()["last_activity_at"] > first["last_activity_at"]


def test_reanalyze_after_profile_update(client, sample_jd):
    job = _create(client, sample_jd)
    before = job["latest_analysis"]["gap"]["score"]

    client.put(
        "/api/profile", json={**PROFILE, "skills": [*PROFILE["skills"], "Dify", "Make", "FastMCP"]}
    )
    after = client.post(f"/api/jobs/{job['id']}/analyze").json()

    assert after["latest_analysis"]["id"] != job["latest_analysis"]["id"]
    assert after["latest_analysis"]["gap"]["score"] > before


def test_delete_cascades(client, sample_jd):
    job_id = _create(client, sample_jd)["id"]
    assert client.delete(f"/api/jobs/{job_id}").status_code == 204
    with db.session_scope() as s:
        assert s.scalar(select(func.count()).select_from(JobEvent)) == 0
        assert s.scalar(select(func.count()).select_from(JobAnalysis)) == 0


def test_llm_provider_is_recorded(client, sample_jd):
    fake = FakeLLM(
        {"required_skills": ["n8n", "Python"], "summary": "流程自動化"},
        {
            "questions": [
                {"question": "如何設計 n8n 錯誤重試？", "related_skill": "n8n", "why": "核心工作"}
            ]
        },
    )
    app.dependency_overrides[get_llm] = lambda: fake
    job = _create(client, sample_jd)

    analysis = job["latest_analysis"]
    assert analysis["provider"] == "fake:test-model"
    assert analysis["prompt_version"] == "jd-extract-v2"
    assert analysis["interview_prep"]["source"] == "fake:test-model"


def test_card_message(client, sample_jd):
    client.put("/api/profile", json=PROFILE)
    job = _create(client, sample_jd, url="https://example.com/jobs/1")
    card = client.get(f"/api/jobs/{job['id']}/card").json()
    assert card["has_items"]
    assert "測試公司" in card["content"]
    assert "缺少" in card["content"]
    assert "➕ 加分技能：Docker" in card["content"]
    assert "https://example.com/jobs/1" in card["content"]


def test_api_key_protects_api_but_not_probes(client, monkeypatch):
    monkeypatch.setenv("JOBTRAIL_API_KEY", "s3cret")
    assert client.get("/api/jobs").status_code == 401
    assert client.get("/api/jobs", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/api/jobs", headers={"X-API-Key": "s3cret"}).status_code == 200
    assert client.get("/health").status_code == 200


def test_edit_skills_adds_removes_and_rescores_without_llm(client, sample_jd):
    client.put("/api/profile", json=PROFILE)
    job = _create(client, sample_jd)
    before = job["latest_analysis"]

    response = client.patch(
        "/api/profile/skills",
        json={"add": ["Dify", "FastMCP", "python"], "remove": ["docker", "Rust"]},
    )
    assert response.status_code == 200, response.text
    body = response.json()

    # "python" is already there (case-insensitive), "docker" removes "Docker".
    assert body["added"] == ["Dify", "FastMCP"]
    assert body["removed"] == ["Docker"]
    assert body["not_found"] == ["Rust"]
    assert body["profile"]["skills"] == ["Python", "FastAPI", "n8n", "Dify", "FastMCP"]
    assert body["profile"]["years_experience"] == 1  # left out -> unchanged

    [rescored] = body["rescored"]
    assert rescored["old_score"] == before["gap"]["score"]
    assert rescored["new_score"] > rescored["old_score"]
    assert "新增：Dify、FastMCP" in body["message"]
    assert "找不到，未刪除：Rust" in body["message"]
    assert f"{rescored['old_score']} → {rescored['new_score']} 分" in body["message"]

    latest = client.get(f"/api/jobs/{job['id']}").json()["latest_analysis"]
    assert latest["id"] != before["id"]  # history kept as a new analysis row
    assert latest["extraction"] == before["extraction"]  # no new LLM extraction
    assert latest["interview_prep"] == before["interview_prep"]
    assert any("重新計分" in w for w in latest["warnings"])


def test_edit_skills_years_and_validation(client):
    client.put("/api/profile", json=PROFILE)
    body = client.patch("/api/profile/skills", json={"years_experience": 0}).json()
    assert body["profile"]["years_experience"] == 0
    assert body["rescored"] == []
    assert "技能清單沒有變動" in body["message"]

    cleared = client.patch("/api/profile/skills", json={"years_experience": None}).json()
    assert cleared["profile"]["years_experience"] is None

    assert client.patch("/api/profile/skills", json={"add": ["x" * 61]}).status_code == 422
    assert client.patch("/api/profile/skills", json={"years_experience": -1}).status_code == 422


def test_invalid_transition_message_is_readable(client, sample_jd):
    job = _create(client, sample_jd)  # saved
    response = client.post(f"/api/jobs/{job['id']}/status", json={"status": "offer"})
    assert response.status_code == 409
    assert response.json()["detail"] == "不能從「收藏」改成「錄取」；目前允許：已投遞、放棄"
