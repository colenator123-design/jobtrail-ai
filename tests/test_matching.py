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
