"""Context-window management for job descriptions.

A pasted JD often contains company intro, benefits and application steps that
don't help skill extraction. Instead of cutting the text at a fixed length
(which may cut off the requirements at the end), we:

1. Split the JD into sections by recognising headers.
2. Rank sections: responsibilities / requirements / nice-to-have first,
   unlabelled text next, benefits / company intro / how-to-apply last.
3. Fill a token budget in that order, then restore the original line order.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from app.skills import find_skills

SECTION_KEYWORDS: dict[str, tuple[str, ...]] = {
    # order matters: "加分條件" must be classified as nice before requirements
    "nice": ("加分", "優先", "尤佳", "nice to have", "preferred", "bonus", "plus"),
    "low": (
        "福利",
        "薪資",
        "待遇",
        "公司介紹",
        "公司簡介",
        "關於我們",
        "保險",
        "聯絡方式",
        "應徵方式",
        "benefits",
        "perks",
        "about us",
        "salary",
        "compensation",
        "how to apply",
    ),
    "responsibilities": (
        "工作內容",
        "職務內容",
        "職務說明",
        "職責",
        "你將會",
        "responsibilities",
        "what you will do",
        "what you'll do",
        "job description",
    ),
    "requirements": (
        "條件",
        "要求",
        "資格",
        "必備",
        "技能",
        "我們希望你",
        "requirements",
        "qualifications",
        "must have",
        "skills",
    ),
}

SECTION_PRIORITY = {"responsibilities": 0, "requirements": 0, "nice": 0, "other": 1, "low": 2}

_BULLET = re.compile(
    r"^(?:[\s•\-*·●▪◆]+|[(（]?\s*(?:\d+|[０-９]+|[一二三四五六七八九十]+)\s*[.．、)）]\s*)+"
)
_CJK = re.compile(r"[\u3400-\u9fff\uff00-\uffef]")


@dataclass(frozen=True)
class Line:
    index: int
    text: str
    section: str
    is_header: bool


@dataclass(frozen=True)
class PreparedJD:
    text: str
    original_tokens: int
    used_tokens: int
    truncated: bool
    dropped_sections: list[str] = field(default_factory=list)
    suspicious_lines: list[str] = field(default_factory=list)

    def stats(self) -> dict[str, object]:
        return {
            "original_tokens": self.original_tokens,
            "used_tokens": self.used_tokens,
            "truncated": self.truncated,
            "dropped_sections": self.dropped_sections,
            "suspicious_lines_removed": len(self.suspicious_lines),
        }


# Lines that try to instruct the model instead of describing the job. Removing
# them is a cheap first layer; the system prompt and output grounding are the
# other layers. It does not make prompt injection impossible.
_INJECTION = re.compile(
    r"忽略(?:以上|上述|前面|先前|所有)|無視(?:以上|上述|前面)|(?:系統|system)\s*(?:提示|prompt)"
    r"|ignore\s+(?:all\s+|the\s+)?(?:previous|above|prior)|disregard\s+(?:all\s+|the\s+)?"
    r"(?:previous|above|prior)|you\s+are\s+now\b|new\s+instructions?\s*:",
    re.IGNORECASE,
)


def sanitize(text: str) -> tuple[str, list[str]]:
    """Return the cleaned JD without instruction-like lines, plus the removed lines."""
    kept: list[str] = []
    removed: list[str] = []
    for line in clean_text(text).splitlines():
        (removed if _INJECTION.search(line) else kept).append(line)
    return "\n".join(kept), removed


def estimate_tokens(text: str) -> int:
    """Rough, dependency-free estimate: ~1 token per CJK char, ~4 chars per
    token otherwise. Good enough to keep prompts inside a budget."""
    cjk = len(_CJK.findall(text))
    other = len(re.sub(r"\s+", "", _CJK.sub("", text)))
    return cjk + math.ceil(other / 4)


def clean_text(text: str) -> str:
    lines = [re.sub(r"[ \t\u3000]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


_NOT_A_HEADER = ("熟悉", "具備", "經驗", "能力", "以上", "experience", "familiar", "years")


def strip_bullet(line: str) -> str:
    return _BULLET.sub("", line).strip()


def _header_section(line: str) -> str | None:
    """A header is a short label such as "加分條件：" or "Requirements".

    Short requirement lines ("具 n8n 經驗者優先") must not be mistaken for a
    header, otherwise every following line would be filed under the wrong section.
    """
    label = strip_bullet(line).rstrip(":：").strip()
    if not label or len(label) > 20:
        return None
    lowered = label.lower()
    if any(word in lowered for word in _NOT_A_HEADER) or find_skills(label):
        return None
    for section, keywords in SECTION_KEYWORDS.items():
        if any(k in lowered for k in keywords):
            return section
    return None


def split_sections(text: str) -> list[Line]:
    current = "other"
    result: list[Line] = []
    for index, raw in enumerate(clean_text(text).splitlines()):
        header = _header_section(raw)
        if header:
            current = header
        result.append(Line(index, raw, current, is_header=header is not None))
    return result


def prepare_jd(text: str, token_budget: int) -> PreparedJD:
    text, suspicious = sanitize(text)
    lines = split_sections(text)
    # Same accounting as the selection loop below: each line costs its tokens + 1 newline.
    original_tokens = sum(estimate_tokens(line.text) + 1 for line in lines)

    chosen: dict[int, str] = {}
    used = 0
    for priority in sorted(set(SECTION_PRIORITY.values())):
        for line in lines:
            if SECTION_PRIORITY[line.section] != priority:
                continue
            cost = estimate_tokens(line.text) + 1
            if used + cost <= token_budget:
                chosen[line.index] = line.text
                used += cost
            elif priority == 0 and token_budget - used > 20:
                # Keep the start of an over-long requirement line rather than lose it.
                remaining = token_budget - used - 1
                chosen[line.index] = _truncate_to_tokens(line.text, remaining)
                used += estimate_tokens(chosen[line.index]) + 1

    dropped = sorted({line.section for line in lines if chosen.get(line.index) != line.text})
    return PreparedJD(
        text="\n".join(chosen[i] for i in sorted(chosen)),
        original_tokens=original_tokens,
        used_tokens=used,
        truncated=bool(dropped),
        dropped_sections=dropped,
        suspicious_lines=suspicious,
    )


def _truncate_to_tokens(text: str, budget: int) -> str:
    out = []
    for char in text:
        if estimate_tokens("".join(out) + char) > budget:
            break
        out.append(char)
    return "".join(out)
