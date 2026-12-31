#!/usr/bin/env python3
"""Fetch lagged J-Quants free-tier (>=12 weeks old) history into an isolated file."""

from __future__ import annotations

import argparse
import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="data/history_jquants.json")
    parser.add_argument("--lag-weeks", type=int, default=12)
    args = parser.parse_args()

    now_jst = datetime.now(JST)
    cutoff_date = (now_jst - timedelta(weeks=args.lag_weeks)).strftime("%Y-%m-%d")
    api_key = os.environ.get("JQUANTS_API_KEY", "").strip()
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    payload = {
        "meta": {
            "source": "jquants_v2_free_lagged",
            "isolated_from_daily_score": True,
            "lag_weeks_min": args.lag_weeks,
            "cutoff_date": cutoff_date,
            "generated_at": now_jst.isoformat(timespec="seconds"),
            "status": "stub_or_pending",
        },
        "series": {},
    }

    if api_key:
        # J-Quants API v2 過去日次取得（対象コード・日付範囲は無料枠の遅延上限内に限定）
        codes = ["1306", "1321", "1540", "7011"]
        for code in codes:
            qs = urllib.parse.urlencode({"code": code, "to": cutoff_date})
            url = f"https://api.jquants.com/v2/equities/bars/daily?{qs}"
            req = urllib.request.Request(url, headers={"x-api-key": api_key})
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                rows = body.get("data", []) if isinstance(body, dict) else []
                payload["series"][code] = rows[-250:]
                payload["meta"]["status"] = "ok"
            except Exception as exc:
                payload["series"][code] = []
                payload["meta"]["error"] = str(exc)

    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

