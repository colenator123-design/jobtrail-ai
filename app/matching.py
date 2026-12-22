"""Skill-gap matching and interview preparation.

The match score is computed by code, never by the LLM: same input, same score,
and it can be unit-tested. The LLM is only used to phrase interview questions,
and those are validated against the job's own skill list.
"""

from __future__ import annotations

import re
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from app.extraction import JobExtraction, strip_wrappers
from app.llm import LLMClient, LLMUnavailableError, llm_schema
from app.prompts import QUESTIONS_PROMPT_VERSION, build_questions_messages
from app.skills import SOFT_SKILLS, expand_with_implied, skill_spans

REQUIRED_WEIGHT = 2
NICE_WEIGHT = 1


SOFT_SKILL_LABELS = {
    "Communication": "溝通",
    "Business Analysis": "商務分析",
    "Process Reengineering": "流程再造",
}

# Between two skills of one list: only separators, maybe an "or".
_LIST_GAP = re.compile(r"^[\s、,，/／]*(?:或|\bor\b)?[\s、,，/／]*$", re.IGNORECASE)
_OR_WORD = re.compile(r"或|\bor\b", re.IGNORECASE)
_EXAMPLE_BEFORE = re.compile(r"(?:如|例如|e\.g\.,?|such as)\s*[:：]?\s*$", re.IGNORECASE)
_ETC_AFTER = re.compile(r"^\s*等")


def find_alternative_groups(jd_text: str, skills: list[str]) -> list[list[str]]:
    """Skills the JD lists as alternatives: "n8n, Make, 或 Dify", "（如 PyTorch、TensorFlow 等）".

    A run of skills separated only by commas counts as one requirement when the
    run contains "或/or", follows "如/例如/e.g.", or ends with "等".
    "Docker、Kubernetes 部署經驗" has none of these, so both stay required.
    """
    groups: list[list[str]] = []
    for line in jd_text.splitlines():
        hits = sorted((spans[0], skill) for skill in skills if (spans := skill_spans(skill, line)))
        run: list[tuple[tuple[int, int], str]] = []
        for hit in [*hits, None]:
            if hit and run and _LIST_GAP.match(line[run[-1][0][1] : hit[0][0]]):
                run.append(hit)
                continue
            if len(run) > 1:
                first, last = run[0][0][0], run[-1][0][1]
                between = line[first:last]
                if (
                    _OR_WORD.search(between)
                    or _EXAMPLE_BEFORE.search(line[:first])
                    or _ETC_AFTER.match(line[last:])
                ):
                    groups.append(list(dict.fromkeys(name for _, name in run)))
            run = [hit] if hit else []
    return groups


def _units(skills: list[str], groups: list[list[str]]) -> list[list[str]]:
    """Each unit is one requirement: a single skill, or a group where any one is enough."""
    units: list[list[str]] = []
    used: set[str] = set()
    for skill in skills:
        if skill in used:
            continue
        group = next((g for g in groups if skill in g), [skill])
        members = [s for s in group if s in skills and s not in used] or [skill]
        used.update(members)
        units.append(members)
    return units


def compute_gap(
    extraction: JobExtraction,
    profile_skills: list[str],
    profile_years: int | None,
    jd_text: str | None = None,
) -> dict[str, Any]:
    have = {s.lower() for s in expand_with_implied(profile_skills)}
    all_skills = extraction.required_skills + extraction.nice_to_have_skills
    soft = [s for s in dict.fromkeys(all_skills) if s in SOFT_SKILLS]
    required = [s for s in extraction.required_skills if s not in SOFT_SKILLS]
    nice = [s for s in extraction.nice_to_have_skills if s not in SOFT_SKILLS]

    def evaluate(skills: list[str], level: str) -> dict[str, Any]:
        groups = find_alternative_groups(jd_text, skills) if jd_text else []
        result: dict[str, Any] = {"matched": [], "missing": [], "groups": [], "earned": 0}
        units = _units(skills, groups)
        for unit in units:
            hit = [s for s in unit if s.lower() in have]
            if len(unit) > 1:
                result["groups"].append({"options": unit, "matched": hit, "level": level})
            if hit:
                result["matched"].extend(hit)
                result["earned"] += 1
            else:
                result["missing"].append(
                    unit[0] if len(unit) == 1 else "／".join(unit) + "（擇一）"
                )
        result["units"] = len(units)
        return result

    req, opt = evaluate(required, "required"), evaluate(nice, "nice_to_have")
    total = REQUIRED_WEIGHT * req["units"] + NICE_WEIGHT * opt["units"]
    score = None
    if total:
        earned = REQUIRED_WEIGHT * req["earned"] + NICE_WEIGHT * opt["earned"]
        score = round(100 * earned / total)

    required_years = extraction.min_years_experience
    experience_ok = None
    if required_years is not None and profile_years is not None:
        experience_ok = profile_years >= required_years

    return {
        "score": score,
        "matched_required": req["matched"],
        "missing_required": req["missing"],
        "matched_nice_to_have": opt["matched"],
        "missing_nice_to_have": opt["missing"],
        "alternative_groups": req["groups"] + opt["groups"],
        "soft_skills": soft,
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
    items += [
        f"準備一個能展現「{SOFT_SKILL_LABELS.get(s, s)}」的經驗故事（不列入分數，面試時用實例說明）"
        for s in gap.get("soft_skills", [])[:2]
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
