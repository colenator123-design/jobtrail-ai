from app.extraction import JobExtraction
from app.llm import LLMUnavailableError
from app.matching import build_interview_prep, compute_gap
from tests.conftest import FakeLLM

JOB = JobExtraction(
    title="後端工程師",
    required_skills=["Python", "MCP", "Docker"],
    nice_to_have_skills=["Kubernetes", "n8n"],
    min_years_experience=2,
    summary="維護 API",
)


def test_score_weights_required_skills_double():
    gap = compute_gap(JOB, ["python", "FastMCP", "n8n"], profile_years=1)
    # required: Python + MCP (implied by FastMCP) = 2*2; nice: n8n = 1 -> 5 / (2*3 + 2)
    assert gap["score"] == round(100 * 5 / 8)
    assert gap["matched_required"] == ["Python", "MCP"]
    assert gap["missing_required"] == ["Docker"]
    assert gap["missing_nice_to_have"] == ["Kubernetes"]
    assert gap["experience"]["meets_requirement"] is False


def test_no_skills_means_no_score():
    gap = compute_gap(JobExtraction(), ["Python"], None)
    assert gap["score"] is None
    assert gap["experience"]["meets_requirement"] is None


def test_template_prep_targets_gaps_first():
    gap = compute_gap(JOB, ["Python"], None)
    prep = build_interview_prep(JOB, gap, client=None)
    assert prep["source"] == "template"
    assert prep["questions"][0]["related_skill"] == "MCP"
    assert any("Python" in item for item in prep["checklist"])


def test_llm_questions_must_reference_job_skills():
    gap = compute_gap(JOB, ["Python"], None)
    llm = FakeLLM(
        {
            "questions": [
                {
                    "question": "說明 Docker 映像檔分層的好處？",
                    "related_skill": "docker",
                    "why": "部署",
                },
                {"question": "你會 Rust 嗎？", "related_skill": "Rust", "why": "不相關"},
            ]
        }
    )
    prep = build_interview_prep(JOB, gap, llm)
    assert prep["source"] == "fake:test-model"
    assert [q["related_skill"] for q in prep["questions"]] == ["Docker"]
    # only the compact summary is sent, never the raw JD
    assert "allowed_skills" in llm.calls[0][-1]["content"]


def test_llm_failure_keeps_template_questions():
    gap = compute_gap(JOB, [], None)
    prep = build_interview_prep(JOB, gap, FakeLLM(LLMUnavailableError("timeout")))
    assert prep["source"] == "template"
    assert prep["questions"]


ALT_JD = """條件要求：
1. 熟悉 n8n, Make, 或 Dify 等工作流自動化工具
2. 熟悉容器化技術（如 Docker、Kubernetes）
3. 有 Git、Linux 開發經驗
4. 具備流程再造能力與優秀的溝通能力
"""
ALT_JOB = JobExtraction(
    required_skills=[
        "n8n",
        "Make",
        "Dify",
        "Docker",
        "Kubernetes",
        "Git",
        "Linux",
        "Process Reengineering",
        "Communication",
    ]
)


def test_alternatives_count_as_one_requirement():
    gap = compute_gap(ALT_JOB, ["n8n", "Git", "Linux"], None, jd_text=ALT_JD)
    # units: [n8n|Make|Dify] ✓, [Docker|Kubernetes] ✗, Git ✓, Linux ✓ -> 3 / 4
    assert gap["score"] == 75
    assert gap["missing_required"] == ["Docker／Kubernetes（擇一）"]
    assert "Dify" not in gap["missing_required"]
    assert gap["soft_skills"] == ["Process Reengineering", "Communication"]


def test_comma_list_without_or_stays_all_required():
    from app.matching import find_alternative_groups

    jd = "- 有 Docker、Kubernetes 部署經驗\n- 熟悉 FastMCP、FastAPI、Node.js 或 Python"
    groups = find_alternative_groups(
        jd, ["Docker", "Kubernetes", "FastMCP", "FastAPI", "Node.js", "Python"]
    )
    assert groups == [["FastMCP", "FastAPI", "Node.js", "Python"]]


def test_without_jd_text_every_skill_is_scored_separately():
    gap = compute_gap(ALT_JOB, ["n8n"], None)
    assert gap["score"] == round(100 * 1 / 7)
    assert gap["alternative_groups"] == []


def test_soft_skills_become_story_prompts_not_gaps():
    gap = compute_gap(ALT_JOB, [], None, jd_text=ALT_JD)
    checklist = build_interview_prep(ALT_JOB, gap, None)["checklist"]
    assert any("流程再造" in item and "經驗故事" in item for item in checklist)
