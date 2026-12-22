"""Skill dictionary: turns free-form skill mentions into canonical names.

Used three ways:
1. Rule-based extraction when the LLM is unavailable.
2. Normalising LLM output ("python3", "Python 開發" -> "Python").
3. Grounding: a dictionary skill the LLM reports must really appear in the JD.
"""

from __future__ import annotations

import re

# canonical name -> aliases (case-insensitive). Latin aliases match on word
# boundaries so "Java" never fires inside "JavaScript".
SKILL_ALIASES: dict[str, tuple[str, ...]] = {
    "Python": ("python",),
    "FastAPI": ("fastapi",),
    "FastMCP": ("fastmcp",),
    "MCP": ("mcp", "model context protocol"),
    "Node.js": ("node.js", "nodejs", "node js"),
    "JavaScript": ("javascript",),
    "TypeScript": ("typescript",),
    "Java": ("java",),
    "SQL": ("sql", "mysql", "postgresql", "postgres", "sqlite"),
    "n8n": ("n8n",),
    "Dify": ("dify",),
    "Zapier": ("zapier",),
    "LangChain": ("langchain",),
    "LLM": ("llm", "large language model", "大型語言模型", "生成式 ai", "生成式ai", "genai"),
    "RAG": ("rag", "retrieval-augmented", "檢索增強"),
    "Prompt Engineering": (
        "prompt engineering",
        "prompt design",
        "提示詞",
        "提示工程",
        "prompt 設計",
    ),
    "Context Management": ("context window", "上下文視窗", "上下文窗口", "上下文管理"),
    "REST API": (
        "rest api",
        "restful",
        "api 串接",
        "api串接",
        "api 整合",
        "api整合",
        "api integration",
    ),
    "Docker": ("docker", "容器化"),
    "Kubernetes": ("kubernetes", "k8s"),
    "CI/CD": ("ci/cd", "cicd", "github actions", "gitlab ci", "jenkins", "持續整合"),
    "Git": ("git", "github", "gitlab"),
    "Linux": ("linux",),
    "AWS": ("aws",),
    "GCP": ("gcp", "google cloud"),
    "Azure": ("azure",),
    "React": ("react",),
    "Business Analysis": ("business analysis", "商務分析", "需求分析", "需求訪談"),
    "Process Reengineering": (
        "流程再造",
        "流程優化",
        "process reengineering",
        "process improvement",
    ),
    "Communication": ("溝通", "communication"),
    "Data Analysis": ("data analysis", "數據分析", "資料分析", "pandas"),
}

# "Make" (Make.com) is an ordinary English word, so it only counts when it sits
# in a tool list: "n8n, Make, 或 Dify", "Make.com", "Make/Zapier".
_CASE_SENSITIVE_PATTERNS: dict[str, tuple[str, ...]] = {
    "Make": (r"(?<![A-Za-z])Make(?=\s*(?:[,、/，)）]|\.com|或|和|及|與|$))",),
}

# Having the key skill implies the value skill when matching a profile.
IMPLIED_SKILLS: dict[str, tuple[str, ...]] = {
    "FastMCP": ("MCP", "Python"),
    "FastAPI": ("Python", "REST API"),
    "LangChain": ("LLM",),
    "RAG": ("LLM",),
    "Kubernetes": ("Docker",),
}

_CJK = re.compile(r"[\u3400-\u9fff]")


def _compile(alias: str) -> re.Pattern[str]:
    if _CJK.search(alias):
        return re.compile(re.escape(alias), re.IGNORECASE)
    # optional plural or version suffix: "LLMs", "Python3", "Java 17" is fine as-is
    return re.compile(
        rf"(?<![a-z0-9]){re.escape(alias)}(?:s|\d+(?:\.\d+)*)?(?![a-z0-9])", re.IGNORECASE
    )


_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    canonical: tuple(_compile(a) for a in aliases) for canonical, aliases in SKILL_ALIASES.items()
}
for _canonical, _raw_patterns in _CASE_SENSITIVE_PATTERNS.items():
    _PATTERNS[_canonical] = tuple(re.compile(p) for p in _raw_patterns)

CANONICAL_SKILLS: frozenset[str] = frozenset(_PATTERNS)
_CANONICAL_BY_LOWER = {name.lower(): name for name in CANONICAL_SKILLS}


def find_skills(text: str) -> list[str]:
    """Canonical skills mentioned in text, ordered by first appearance."""
    hits: list[tuple[int, str]] = []
    for canonical, patterns in _PATTERNS.items():
        positions = [m.start() for p in patterns if (m := p.search(text))]
        if positions:
            hits.append((min(positions), canonical))
    return [name for _, name in sorted(hits)]


def normalize_skill(raw: str) -> list[str]:
    """Map one free-form skill string to canonical names.

    Unknown skills are kept as written (trimmed) so we don't lose information
    that simply isn't in the dictionary yet.
    """
    cleaned = raw.strip().strip("•-*·").strip()
    if not cleaned:
        return []
    if cleaned.lower() in _CANONICAL_BY_LOWER:
        return [_CANONICAL_BY_LOWER[cleaned.lower()]]
    hits = find_skills(cleaned)
    if hits:
        return hits
    # "Airflow 排程" / "Tableau 視覺化": keep the tool name, drop the CJK description.
    latin = re.fullmatch(r"([A-Za-z][\w.+#/ -]*?)\s*[\u3400-\u9fff].*", cleaned)
    return [latin.group(1).strip()] if latin else [cleaned]


def expand_with_implied(skills: list[str]) -> set[str]:
    result: set[str] = set()
    for raw in skills:
        for skill in normalize_skill(raw):
            result.add(skill)
            result.update(IMPLIED_SKILLS.get(skill, ()))
    return result
