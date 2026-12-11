#!/usr/bin/env python3
"""Generate a conservative JSON inventory of SINTU feature source/configuration.

Usage:
  python scripts/feature_readiness.py
  python scripts/feature_readiness.py --strict
  python scripts/feature_readiness.py --output reports/feature-readiness.json

This is an inventory only. It never claims runtime or device completion.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.feature_readiness import build_readiness_report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Optional JSON output path")
    parser.add_argument("--strict", action="store_true",
                        help="Exit nonzero when any registered source/configuration is missing")
    args = parser.parse_args()
    report = build_readiness_report(ROOT)
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        destination = args.output.expanduser()
        if not destination.is_absolute():
            destination = ROOT / destination
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(rendered + "\\n", encoding="utf-8")
        print(f"Feature inventory written: {destination.relative_to(ROOT) if destination.is_relative_to(ROOT) else destination}")
    else:
        print(rendered)
    incomplete = any(row["status"] != "source_and_configuration_present"
                     for row in report["features"])
    print("\\nNOTE: source/configuration presence is not runtime verification.", file=sys.stderr)
    return 1 if args.strict and incomplete else 0


if __name__ == "__main__":
    raise SystemExit(main())
