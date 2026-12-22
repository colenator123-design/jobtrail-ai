"""Skill-gap matching and interview preparation.

The match score is computed by code, never by the LLM: same input, same score,
and it can be unit-tested. The LLM is only used to phrase interview questions,
and those are validated against the job's own skill list.
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from app.extraction import JobExtraction, strip_wrappers
from app.llm import LLMClient, LLMUnavailableError, llm_schema
from app.prompts import QUESTIONS_PROMPT_VERSION, build_questions_messages
from app.skills import expand_with_implied

REQUIRED_WEIGHT = 2
NICE_WEIGHT = 1


def compute_gap(
    extraction: JobExtraction, profile_skills: list[str], profile_years: int | None
) -> dict[str, Any]:
    have = {s.lower() for s in expand_with_implied(profile_skills)}

    def split(skills: list[str]) -> tuple[list[str], list[str]]:
        matched = [s for s in skills if s.lower() in have]
        missing = [s for s in skills if s.lower() not in have]
        return matched, missing

    matched_req, missing_req = split(extraction.required_skills)
    matched_nice, missing_nice = split(extraction.nice_to_have_skills)

    total = REQUIRED_WEIGHT * len(extraction.required_skills) + NICE_WEIGHT * len(
        extraction.nice_to_have_skills
    )
    score = None
    if total:
        earned = REQUIRED_WEIGHT * len(matched_req) + NICE_WEIGHT * len(matched_nice)
        score = round(100 * earned / total)

    required_years = extraction.min_years_experience
    experience_ok = None
    if required_years is not None and profile_years is not None:
        experience_ok = profile_years >= required_years

    return {
        "score": score,
        "matched_required": matched_req,
        "missing_required": missing_req,
        "matched_nice_to_have": matched_nice,
        "missing_nice_to_have": missing_nice,
        "experience": {
            "required_years": required_years,
            "profile_years": profile_years,
            "meets_requirement": experience_ok,
        },
    }


class InterviewQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=4, max_length=150)]
    related_skill: Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)]
    why: Annotated[str, StringConstraints(strip_whitespace=True, max_length=150)] = ""


class InterviewQuestions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    questions: list[InterviewQuestion] = Field(default_factory=list, max_length=8)


QUESTIONS_SCHEMA = llm_schema(InterviewQuestions)


def build_checklist(gap: dict[str, Any]) -> list[str]:
    items = [
        f"準備一個實際用過 {s} 的專案例子（情境、做法、結果）" for s in gap["matched_required"][:4]
    ]
    items += [
        f"補強 {s}：做一個小練習，面試時說明你的學習計畫" for s in gap["missing_required"][:4]
    ]
    if gap["experience"]["meets_requirement"] is False:
        items.append("年資不足：準備用專案成果和學習速度說明你能勝任")
    return items


def template_questions(gap: dict[str, Any]) -> list[dict[str, str]]:
    questions = [
        {
            "question": f"這個職缺需要 {s}，你目前經驗較少，會怎麼在短時間內補上？",
            "related_skill": s,
            "why": "確認你面對技能缺口的態度與學習方法",
        }
        for s in gap["missing_required"][:2]
    ]
    questions += [
        {
            "question": f"請分享一次你用 {s} 解決實際問題的經驗。",
            "related_skill": s,
            "why": "用具體經驗驗證履歷上的技能",
        }
        for s in gap["matched_required"][: 5 - len(questions)]
    ]
    return questions


def build_interview_prep(
    extraction: JobExtraction, gap: dict[str, Any], client: LLMClient | None
) -> dict[str, Any]:
    allowed = extraction.required_skills + extraction.nice_to_have_skills
    prep: dict[str, Any] = {
        "checklist": build_checklist(gap),
        "questions": template_questions(gap),
        "source": "template",
        "prompt_version": None,
    }
    if client is None or not allowed:
        return prep

    messages = build_questions_messages(
        extraction.title or "",
        extraction.summary,
        extraction.responsibilities,
        gap,
        allowed,
    )
    try:
        raw = client.chat_json(messages, QUESTIONS_SCHEMA)
        parsed = InterviewQuestions.model_validate_json(strip_wrappers(raw))
    except (LLMUnavailableError, ValidationError):
        return prep

    allowed_lower = {s.lower(): s for s in allowed}
    grounded = [
        {**q.model_dump(), "related_skill": allowed_lower[q.related_skill.lower()]}
        for q in parsed.questions
        if q.related_skill.lower() in allowed_lower
    ][:5]
    if grounded:
        prep.update(questions=grounded, source=client.name, prompt_version=QUESTIONS_PROMPT_VERSION)
    return prep
