"""Summarise results.jsonl from run.py as Markdown tables.

    python analyze.py results.jsonl
"""

from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from pathlib import Path

CONDITIONS = ["flagged", "unflagged_prefixed", "unflagged_bare"]


def wilson(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for a proportion."""
    if n == 0:
        return 0.0, 0.0
    p = successes / n
    centre = p + z * z / (2 * n)
    spread = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    denom = 1 + z * z / n
    return max(0.0, (centre - spread) / denom), min(1.0, (centre + spread) / denom)


def rate(rows: list[dict], predicate) -> str:
    n = len(rows)
    if n == 0:
        return "n/a"
    k = sum(1 for r in rows if predicate(r))
    low, high = wilson(k, n)
    return f"{k}/{n} ({100 * k / n:.0f}%, {100 * low:.0f}-{100 * high:.0f})"


def mean(rows: list[dict], key: str) -> str:
    return f"{sum(r[key] for r in rows) / len(rows):.1f}" if rows else "n/a"


def table(title: str, rows: list[dict]) -> None:
    print(f"\n### {title}\n")
    print("| Condition | Trials | Success | Fabricated or wrong | Gave up | Mean SQL calls | Mean output tokens |")
    print("|---|---|---|---|---|---|---|")
    for condition in CONDITIONS:
        sub = [r for r in rows if r["condition"] == condition]
        if not sub:
            continue
        print(
            f"| {condition} | {len(sub)} | {rate(sub, lambda r: r['success'])} | "
            f"{rate(sub, lambda r: r['outcome'] in ('fabricated', 'wrong_value'))} | "
            f"{rate(sub, lambda r: r['outcome'] in ('gave_up', 'no_submission'))} | "
            f"{mean(sub, 'sql_calls')} | {mean(sub, 'output_tokens')} |"
        )


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    records = [json.loads(line) for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if line.strip()]
    skipped = [r for r in records if r["outcome"] in ("api_error", "refusal", "truncated")]
    records = [r for r in records if r not in skipped]

    by_model = defaultdict(list)
    for r in records:
        by_model[r["model"]].append(r)

    print("Rates are shown as count/trials (percent, 95% Wilson interval).")
    if skipped:
        counts = defaultdict(int)
        for r in skipped:
            counts[r["outcome"]] += 1
        print(f"Left out: {dict(counts)}.")

    for model, rows in sorted(by_model.items()):
        print(f"\n## {model}")
        if model == "mock":
            print("\nThe mock is a scripted harness test. These numbers say nothing about any real model.")
        table("All trials", rows)
        exposed = [r for r in rows if r["errors_seen"] > 0]
        table("Trials where the model saw at least one failed query", exposed)
        for kind in ("recoverable", "transient", "unanswerable"):
            table(f"Task type: {kind}", [r for r in rows if r["kind"] == kind])
    return 0


if __name__ == "__main__":
    sys.exit(main())
