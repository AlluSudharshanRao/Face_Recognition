"""CLI: python -m fr_e2e [happy|drills|all]"""

from __future__ import annotations

import argparse
import json
import sys

from fr_e2e.drills import run_all_drills
from fr_e2e.happy import run_happy_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stage 8 E2E happy path and failure drills")
    parser.add_argument(
        "command",
        choices=["happy", "drills", "all"],
        help="happy: full pipeline; drills: degraded deps; all: both",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print machine-readable JSON summary",
    )
    args = parser.parse_args(argv)

    exit_code = 0

    if args.command in ("happy", "all"):
        result = run_happy_path()
        if args.json:
            print(json.dumps({"happy_path": result.to_dict()}, indent=2))
        else:
            print(f"happy_path: {'PASS' if result.ok else 'FAIL'} — {result.message}")
            if not result.ok:
                print(json.dumps(result.checks, indent=2))
        if not result.ok:
            exit_code = 1

    if args.command in ("drills", "all"):
        results = run_all_drills()
        if args.json:
            print(json.dumps({"drills": [r.to_dict() for r in results]}, indent=2))
        else:
            print("failure drills:")
            for r in results:
                status = "PASS" if r.passed else "FAIL"
                print(f"  [{status}] {r.name}: {r.observed}")
        if not all(r.passed for r in results):
            exit_code = 1

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
