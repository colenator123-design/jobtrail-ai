"""Measure JD extraction quality on a labelled dataset.

    uv run python scripts/run_eval.py --provider rules --min-f1 0.8   # CI gate
    uv run python scripts/run_eval.py --provider ollama               # local, real model

Metrics
- skill precision / recall / F1: did we find the right skills (required + nice)?
- level accuracy: of the skills found, how many are in the right bucket?
- years accuracy: exact match on minimum years of experience.
- fallback rate / latency: how often the model failed and how slow it was.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.extraction import extract_job  # noqa: E402
from app.llm import LLMClient, OllamaClient  # noqa: E402

DEFAULT_CASES = ROOT / "evals" / "jd_cases.json"


@dataclass
class CaseResult:
    id: str
    true_positive: int
    false_positive: int
    false_negative: int
    level_correct: int
    years_correct: bool
    fallback_used: bool
    seconds: float
    missed: list[str]
    extra: list[str]


def _lower(items: list[str]) -> set[str]:
    return {s.lower() for s in items}


def evaluate(cases: list[dict], client: LLMClient | None, token_budget: int) -> dict:
    results = []
    for case in cases:
        started = time.perf_counter()
        outcome = extract_job(case["jd"], client=client, token_budget=token_budget)
        seconds = time.perf_counter() - started

        exp_req, exp_nice = _lower(case["expected"]["required"]), _lower(case["expected"]["nice"])
        got_req = _lower(outcome.extraction.required_skills)
        got_nice = _lower(outcome.extraction.nice_to_have_skills)
        expected, got = exp_req | exp_nice, got_req | got_nice
        found = expected & got
        level_correct = len(found & ((exp_req & got_req) | (exp_nice & got_nice)))

        results.append(
            CaseResult(
                id=case["id"],
                true_positive=len(found),
                false_positive=len(got - expected),
                false_negative=len(expected - got),
                level_correct=level_correct,
                years_correct=outcome.extraction.min_years_experience
                == case["expected"]["min_years"],
                fallback_used=outcome.fallback_used,
                seconds=round(seconds, 2),
                missed=sorted(expected - got),
                extra=sorted(got - expected),
            )
        )

    tp = sum(r.true_positive for r in results)
    fp = sum(r.false_positive for r in results)
    fn = sum(r.false_negative for r in results)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "cases": len(results),
        "precision": round(precision, 3),
        "recall": round(recall, 3),
        "f1": round(f1, 3),
        "level_accuracy": round(sum(r.level_correct for r in results) / tp, 3) if tp else 0.0,
        "years_accuracy": round(sum(r.years_correct for r in results) / len(results), 3),
        "fallback_rate": round(sum(r.fallback_used for r in results) / len(results), 3),
        "avg_seconds": round(sum(r.seconds for r in results) / len(results), 2),
        "details": [asdict(r) for r in results],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--provider", choices=["rules", "ollama"], default="rules")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--min-f1", type=float, default=None, help="exit 1 if F1 is lower")
    parser.add_argument("--out", type=Path, default=None, help="write the JSON report here")
    args = parser.parse_args(argv)

    settings = get_settings()
    client = None
    if args.provider == "ollama":
        client = OllamaClient(
            settings.ollama_url, settings.ollama_model, settings.llm_timeout_seconds
        )

    report = evaluate(json.loads(args.cases.read_text()), client, settings.jd_token_budget)
    report["provider"] = client.name if client else "rules"

    print(f"provider={report['provider']}  cases={report['cases']}")
    print(
        f"F1={report['f1']}  precision={report['precision']}  recall={report['recall']}  "
        f"level_acc={report['level_accuracy']}  years_acc={report['years_accuracy']}  "
        f"fallback={report['fallback_rate']}  avg={report['avg_seconds']}s"
    )
    for detail in report["details"]:
        flags = []
        if detail["missed"]:
            flags.append(f"missed={detail['missed']}")
        if detail["extra"]:
            flags.append(f"extra={detail['extra']}")
        print(f"  {detail['id']:<26} {' '.join(flags) or 'ok'}")

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2))

    if args.min_f1 is not None and report["f1"] < args.min_f1:
        print(f"FAIL: F1 {report['f1']} < {args.min_f1}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
