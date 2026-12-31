#!/usr/bin/env python3
"""Validate generated macro envelope JSON before committing."""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path


def is_num(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("json_path")
    parser.add_argument("expected_view", choices=["global", "jp"])
    args = parser.parse_args()

    data = json.loads(Path(args.json_path).read_text(encoding="utf-8"))
    errors: list[str] = []

    meta = data.get("meta")
    if not isinstance(meta, dict) or meta.get("view") != args.expected_view:
        errors.append(f"meta.view mismatch: expected {args.expected_view}")

    metrics = data.get("metrics")
    if not isinstance(metrics, list) or not metrics:
        errors.append("metrics must be a non-empty list")
    else:
        for m in metrics:
            st = m.get("status")
            val = m.get("value")
            if st not in ("ok", "stale", "missing"):
                errors.append(f"invalid status on {m.get('id')}: {st}")
            if st == "missing" and val is not None:
                errors.append(f"missing metric must keep value=None (no zero-fill): {m.get('id')}")
            if val is not None and not is_num(val):
                errors.append(f"non-finite value on {m.get('id')}")

    for c in data.get("correlations", []):
        if c.get("status") == "missing" and c.get("is_twist") is True:
            errors.append(f"missing correlation cannot be is_twist=True: {c.get('pair_id')}")

    for r in data.get("ref_metrics", []):
        if r.get("status") != "stale_ref":
            errors.append(f"ref_metrics must have status=stale_ref: {r.get('id')}")

    if errors:
        for e in errors:
            print(f"[FAIL] {args.json_path}: {e}", file=sys.stderr)
        return 1

    print(f"[OK] {args.json_path} ({args.expected_view})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

