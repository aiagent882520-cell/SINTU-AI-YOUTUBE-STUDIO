#!/usr/bin/env python3
"""Generate a conservative JSON inventory of SINTU feature source paths."""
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
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit nonzero when any registered source path is missing",
    )
    args = parser.parse_args()
    report = build_readiness_report(ROOT)
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        destination = args.output.expanduser()
        if not destination.is_absolute():
            destination = ROOT / destination
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(rendered + "\\n", encoding="utf-8")
        print(f"Feature inventory written: {destination}")
    else:
        print(rendered)

    missing = [row for row in report["features"] if not row["source_present"]]
    print(
        "\\nNOTE: source presence is not runtime or device verification.",
        file=sys.stderr,
    )
    return 1 if args.strict and missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
