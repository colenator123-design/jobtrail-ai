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
    "C++": ("c++",),
    "PyTorch": ("pytorch",),
    "TensorFlow": ("tensorflow",),
    "vLLM": ("vllm",),
    "Ollama": ("ollama",),
    "Playwright": ("playwright",),
    "Selenium": ("selenium",),
    "Business Analysis": ("business analysis", "商務分析", "需求分析", "需求訪談"),
    "Process Reengineering": (
        "流程再造",
        "流程優化",
        "process reengineering",
        "process improvement",
    ),
    "Communication": ("溝通", "communication"),
    "Data Analysis": ("data analysis", "數據分析", "資料分析", "pandas"),
    # Computer science / hardware basics: common in IC, firmware and SoC jobs.
    "Data Structures": ("資料結構", "數據結構", "data structure"),
    "Algorithms": ("演算法", "算法", "algorithm"),
    "Computer Architecture": ("計算機結構", "計算機組織", "computer architecture"),
    "Embedded Systems": ("嵌入式", "embedded"),
    "Verilog": ("verilog", "systemverilog"),
    "VHDL": ("vhdl",),
    "EDA": ("eda", "electronic design automation"),
    "SoC": ("soc",),
    "MCU": ("mcu", "微控制器", "microcontroller"),
    "Firmware": ("韌體開發", "firmware"),
}

# "Make" (Make.com) is an ordinary English word, so it only counts when it sits
# in a tool list: "n8n, Make, 或 Dify", "Make.com", "Make/Zapier".
_CASE_SENSITIVE_PATTERNS: dict[str, tuple[str, ...]] = {
    "Make": (r"(?<![A-Za-z])Make(?=\s*(?:[,、/，)）]|\.com|或|和|及|與|$))",),
    # The CPU architecture, not the English word "arm".
    "ARM": (r"(?<![A-Za-z])ARM(?![A-Za-z])",),
}

# Having the key skill implies the value skill when matching a profile.
IMPLIED_SKILLS: dict[str, tuple[str, ...]] = {
    "FastMCP": ("MCP", "Python"),
    "FastAPI": ("Python", "REST API"),
    "LangChain": ("LLM",),
    "RAG": ("LLM",),
    "Kubernetes": ("Docker",),
}

# Real requirements, but a skill list can't prove them: shown to the user as
# "prepare a story", not counted in the match score.
SOFT_SKILLS: frozenset[str] = frozenset(
    {"Communication", "Business Analysis", "Process Reengineering"}
)

# Words a small model returns as "skills" that don't name anything checkable.
GENERIC_TERMS: frozenset[str] = frozenset(
    {"ai", "人工智慧", "programming", "程式語言", "軟體開發", "software development", "系統開發"}
)
_GENERIC_SUFFIXES = ("工具", "技術", "能力", "經驗")
_MAX_CJK_SKILL = 6  # "幻覺偵測", "回歸測試" pass; "前端圖表呈現與使用介面" doesn't

_CJK = re.compile(r"[\u3400-\u9fff]")
_EXAMPLE_LIST = re.compile(r"[（(]\s*(?:如|例如|e\.g\.,?|such as)\s*(.+?)\s*(?:等)?\s*[)）]", re.I)
_LIST_SEPARATORS = re.compile(r"\s*(?:[、,，;；]|或|\bor\b)\s*", re.I)
_SLASH = re.compile(r"\s*[/／]\s*")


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


def skill_spans(skill: str, text: str) -> list[tuple[int, int]]:
    """Where a skill (canonical or free-form) is mentioned in text."""
    if skill in _PATTERNS:
        return [m.span() for p in _PATTERNS[skill] for m in p.finditer(text)]
    lowered, needle = text.lower(), skill.lower()
    spans, start = [], lowered.find(needle)
    while start != -1:
        spans.append((start, start + len(needle)))
        start = lowered.find(needle, start + 1)
    return spans


def split_skill_item(raw: str) -> list[str]:
    """Split one model-returned "skill" into the names it actually contains.

    "推論框架（如vLLM、TensorRT 等）" -> ["vLLM", "TensorRT"]
    "MLOps／LLMOps 技術"            -> ["MLOps", "LLMOps"]
    "Tensor / Pipeline Parallelism" -> ["Tensor Parallelism", "Pipeline Parallelism"]
    """
    text = raw.strip().strip("•-*·").strip()
    if not text or text.lower() in _CANONICAL_BY_LOWER:
        return [text] if text else []
    example = _EXAMPLE_LIST.search(text)
    if example:
        # The category word in front of "(如 …)" is not a skill; the examples are.
        text = example.group(1)
    result: list[str] = []
    for part in _LIST_SEPARATORS.split(text):
        part = re.sub(r"\s*(?:技術|等)$", "", part).strip()
        if not part:
            continue
        joined = _split_cjk_pair(part)
        if joined:
            result.extend(joined)
            continue
        pieces = [_strip_unbalanced(p) for p in _SLASH.split(part) if p]
        part = _strip_unbalanced(part)
        if part.lower() in _CANONICAL_BY_LOWER or len(pieces) < 2 or min(map(len, pieces)) < 2:
            result.append(part)
            continue
        # "Tensor / Pipeline Parallelism": the shared tail word belongs to every piece.
        tail = pieces[-1].split()[1:]
        if tail and all(len(p.split()) == 1 for p in pieces[:-1]):
            pieces = [f"{p} {' '.join(tail)}" for p in pieces[:-1]] + [pieces[-1]]
        result.extend(pieces)
    return result


_CJK_AND = re.compile(r"[與和及]")


def _split_cjk_pair(text: str) -> list[str] | None:
    """ "影像處理與訊號分析" -> ["影像處理", "訊號分析"]. Only for short, purely Chinese
    pieces, so names that merely contain 和/與 are left alone."""
    if re.search(r"[A-Za-z]", text) or not _CJK_AND.search(text):
        return None
    pieces = [p.strip() for p in _CJK_AND.split(text)]
    # Up to 4 characters each ("影像處理", "訊號分析"); longer halves are usually a task
    # description ("前端圖表呈現與使用介面") and should stay one item, dropped as a sentence.
    if len(pieces) < 2 or any(not 2 <= len(p) <= 4 for p in pieces):
        return None
    return pieces


def _strip_unbalanced(text: str) -> str:
    """Pieces cut out of "除錯(RESTful API/JSON/HTTP)": "除錯(RESTful API" -> "RESTful API",
    "HTTP)" -> "HTTP". Balanced text such as "JMP Scripting Language (JSL)" stays."""
    opened = text.count("(") + text.count("（")
    closed = text.count(")") + text.count("）")
    if opened > closed:
        text = re.split(r"[（(]", text)[-1]
    elif closed > opened:
        text = re.split(r"[)）]", text)[0]
    return text.strip()


def is_skill_like(name: str) -> bool:
    """False for sentences, task descriptions and generic words a model listed as skills."""
    if name in CANONICAL_SKILLS:
        return True
    if name.lower() in GENERIC_TERMS or len(name) > 40 or re.search(r"[，。；：！？]", name):
        return False
    cjk = len(_CJK.findall(name))
    if cjk and not re.search(r"[A-Za-z]", name):
        return cjk <= _MAX_CJK_SKILL and not name.endswith(_GENERIC_SUFFIXES)
    return True
