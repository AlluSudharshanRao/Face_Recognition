"""Validate environment configuration (Stage 0 gate). Run: python -m fr_core.config_check"""

from __future__ import annotations

import json
import sys

from fr_core.settings import AppSettings


def main() -> None:
    """Load settings and print a redacted summary; exit 1 on validation error."""
    try:
        settings = AppSettings()
    except Exception as e:
        print("config_check: FAILED", file=sys.stderr)
        print(e, file=sys.stderr)
        raise SystemExit(1) from e

    print("config_check: OK")
    print(json.dumps(settings.redacted_summary(), indent=2))


if __name__ == "__main__":
    main()
