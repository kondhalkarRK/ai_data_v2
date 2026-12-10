#!/usr/bin/env python
"""Nightly AI Chat check: known answers must stay right.

Runs the golden set (``scripts/chat_golden_eval.py``) against a running API, saves the
result under ``reports/nightly/<date>.json`` and compares it with the previous night:
a case that passed before and fails now is a regression (a model, prompt or pack change
broke a known answer). Exit code 1 when there is any regression, so a scheduler or CI
can alert.

Usage (API running, AUTH_BYPASS=true on that test server):
    apps/api/.venv/Scripts/python.exe scripts/nightly_chat_check.py
    ... --only growth,variance        # a smaller set to save AI calls
    ... --pause 6                     # free-tier rate limits

Every golden question is one chat request (about one AI call each in primary mode).
Nothing is written to the database.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports" / "nightly"
EVAL = ROOT / "scripts" / "chat_golden_eval.py"


def _load(path: Path) -> dict[str, bool]:
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(r.get("id")): bool(r.get("passed")) for r in rows if isinstance(r, dict)}


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--only", default="")
    parser.add_argument("--pause", default="0")
    args = parser.parse_args()

    REPORTS.mkdir(parents=True, exist_ok=True)
    today = REPORTS / f"{date.today().isoformat()}.json"
    previous = sorted(
        p for p in REPORTS.glob("*.json")
        if p.name != today.name and not p.name.endswith(".summary.json")
    )
    command = [
        sys.executable, str(EVAL), "--api", args.api, "--report", str(today), "--pause", args.pause,
    ]
    if args.only:
        command += ["--only", args.only]
    run = subprocess.run(command, check=False)  # noqa: S603 (our own script, fixed arguments)
    now = _load(today)
    if not now:
        print(f"nightly_chat_check: no results written (eval exit code {run.returncode})")
        return 1

    before = _load(previous[-1]) if previous else {}
    regressions = sorted(case for case, ok in now.items() if before.get(case) and not ok)
    fixed = sorted(case for case, ok in now.items() if ok and case in before and not before[case])
    passed = sum(now.values())
    summary = {
        "date": date.today().isoformat(),
        "passed": passed,
        "total": len(now),
        "comparedWith": previous[-1].name if previous else None,
        "regressions": regressions,
        "fixed": fixed,
    }
    (REPORTS / f"{date.today().isoformat()}.summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, indent=2))
    return 1 if regressions else 0


if __name__ == "__main__":
    raise SystemExit(main())
