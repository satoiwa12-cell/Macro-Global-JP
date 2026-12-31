#!/usr/bin/env python3
"""Build global/jp macro JSON envelopes from FRED (primary) with fallback.
Standard library only (runs on GitHub Actions and Android Pydroid 3).
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

JST = timezone(timedelta(hours=9))


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def is_finite_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def diff_calendar_days(base_ymd: str | None, target_ymd: str | None) -> float:
    if not base_ymd or not target_ymd:
        return math.inf
    try:
        d1 = datetime.strptime(base_ymd[:10], "%Y-%m-%d").date()
        d2 = datetime.strptime(target_ymd[:10], "%Y-%m-%d").date()
        return float((d1 - d2).days)
    except ValueError:
        return math.inf


def eval_freshness(date_str: str | None, now_jst: datetime, stale_hours: float) -> str:
    if not date_str:
        return "stale"
    try:
        d = datetime.strptime(date_str[:10], "%Y-%m-%d").replace(tzinfo=JST)
        diff_h = (now_jst - d).total_seconds() / 3600.0
        return "stale" if diff_h > stale_hours else "ok"
    except ValueError:
        return "stale"


def http_get_text(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "macro-global-actions/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def fetch_fred_series(series_id: str, api_key: str, now_jst: datetime, stale_hours: float) -> dict[str, Any]:
    points: list[dict[str, Any]] = []
    err: str | None = None

    if api_key:
        start_date = (now_jst - timedelta(days=450)).strftime("%Y-%m-%d")
        qs = urllib.parse.urlencode({
            "series_id": series_id,
            "api_key": api_key,
            "file_type": "json",
            "observation_start": start_date,
        })
        try:
            body = json.loads(http_get_text(f"https://api.stlouisfed.org/fred/series/observations?{qs}"))
            for obs in body.get("observations", []):
                d = str(obs.get("date", "")).strip()
                raw = str(obs.get("value", "")).strip()
                if not d or raw in ("", "."):
                    continue
                val = float(raw)
                if math.isfinite(val):
                    points.append({"date": d, "value": val})
        except Exception as exc:
            err = f"FRED_API:{exc}"

    if not points:
        try:
            csv_url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={urllib.parse.quote(series_id)}"
            reader = csv.reader(io.StringIO(http_get_text(csv_url)))
            next(reader, None)
            for row in reader:
                if len(row) < 2:
                    continue
                d, raw = row[0].strip(), row[1].strip()
                if not d or raw in ("", "."):
                    continue
                val = float(raw)
                if math.isfinite(val):
                    points.append({"date": d, "value": val})
            err = None
        except Exception as exc:
            err = f"{err};FRED_CSV:{exc}" if err else f"FRED_CSV:{exc}"

    points = sorted(points, key=lambda p: p["date"])[-300:]
    if not points:
        return {"points": [], "status": "missing", "asOf": None, "error": err or "empty"}

    as_of = points[-1]["date"]
    status = eval_freshness(as_of, now_jst, stale_hours)
    return {"points": points, "status": status, "asOf": as_of, "error": err}


def calc_z_score(values: list[float], window: int = 60) -> float | None:
    valid = [v for v in values if is_finite_num(v)]
    if len(valid) < min(20, window):
        return None
    sl = valid[-window:]
    mean = sum(sl) / len(sl)
    var = sum((v - mean) ** 2 for v in sl) / len(sl)
    sd = math.sqrt(var)
    if sd == 0.0 or not math.isfinite(sd):
        return None
    return (sl[-1] - mean) / sd


def to_diff1(points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    s = sorted(
        [p for p in points if is_finite_num(p.get("value"))],
        key=lambda p: str(p["date"]),
    )
    return [
        {"date": s[i]["date"], "value": s[i]["value"] - s[i - 1]["value"]}
        for i in range(1, len(s))
    ]


def calc_pearson(pairs: list[tuple[float, float]]) -> float | None:
    n = len(pairs)
    if n < 10:
        return None
    ma = sum(a for a, _ in pairs) / n
    mb = sum(b for _, b in pairs) / n
    num = sum((a - ma) * (b - mb) for a, b in pairs)
    da = sum((a - ma) ** 2 for a, _ in pairs)
    db = sum((b - mb) ** 2 for _, b in pairs)
    den = math.sqrt(da * db)
    return (num / den) if den else None


def build_derived_global(series_map: dict[str, dict[str, Any]]) -> None:
    y10 = series_map.get("g_us10y", {}).get("points", [])
    y2 = series_map.get("g_us2y", {}).get("points", [])
    m2 = {p["date"]: p["value"] for p in y2}
    curve = [{"date": p["date"], "value": p["value"] - m2[p["date"]]} for p in y10 if p["date"] in m2]
    if curve:
        st10 = series_map.get("g_us10y", {}).get("status")
        st2 = series_map.get("g_us2y", {}).get("status")
        series_map["g_curve_10_2"] = {
            "points": curve[-300:],
            "status": "ok" if st10 == "ok" and st2 == "ok" else "stale",
            "asOf": curve[-1]["date"],
            "error": None,
        }
    else:
        series_map["g_curve_10_2"] = {"points": [], "status": "missing", "asOf": None, "error": "curve inputs missing"}


def build_derived_jp(series_map: dict[str, dict[str, Any]]) -> None:
    us10 = series_map.get("g_us10y", {}).get("points", [])
    jp10 = sorted(series_map.get("j_jp10y", {}).get("points", []), key=lambda p: p["date"])
    diff: list[dict[str, Any]] = []
    if us10 and jp10:
        jp_map = {p["date"]: p["value"] for p in jp10}
        idx = 0
        latest_jp: float | None = None
        for p in sorted(us10, key=lambda x: x["date"]):
            d = p["date"]
            if d in jp_map:
                diff.append({"date": d, "value": p["value"] - jp_map[d]})
                continue
            while idx < len(jp10) and jp10[idx]["date"] <= d:
                latest_jp = jp10[idx]["value"]
                idx += 1
            if latest_jp is not None:
                diff.append({"date": d, "value": p["value"] - latest_jp})
    if diff:
        ok = series_map.get("g_us10y", {}).get("status") == "ok" and series_map.get("j_jp10y", {}).get("status") != "missing"
        series_map["j_rate_diff_10y"] = {
            "points": diff[-300:],
            "status": "ok" if ok else "stale",
            "asOf": diff[-1]["date"],
            "error": None,
        }
    else:
        series_map["j_rate_diff_10y"] = {"points": [], "status": "missing", "asOf": None, "error": "rate_diff inputs missing"}

    wti = series_map.get("j_wti_usd", {}).get("points", [])
    fx = series_map.get("j_usdjpy", {}).get("points", [])
    fx_map = {p["date"]: p["value"] for p in fx}
    wti_jpy = [
        {"date": p["date"], "value": round(p["value"] * fx_map[p["date"]] * 100) / 100}
        for p in wti
        if p["date"] in fx_map
    ]
    if wti_jpy:
        st_w = series_map.get("j_wti_usd", {}).get("status", "missing")
        st_f = series_map.get("j_usdjpy", {}).get("status", "missing")
        ok = st_w != "missing" and st_f != "missing" and ("ok" in (st_w, st_f))
        series_map["j_wti_jpy"] = {
            "points": wti_jpy[-300:],
            "status": "ok" if ok else "stale",
            "asOf": wti_jpy[-1]["date"],
            "error": None,
        }
    else:
        series_map["j_wti_jpy"] = {"points": [], "status": "missing", "asOf": None, "error": "wti_jpy inputs missing"}


def build_view_envelope(
    view: str,
    cfg: dict[str, Any],
    prev_env: dict[str, Any] | None,
    api_key: str,
    now_jst: datetime,
) -> dict[str, Any]:
    vcfg = cfg["views"][view]
    z_th = float(cfg.get("z_alert_threshold", 1.5))
    twist_th = float(cfg.get("twist_delta_threshold", 0.35))
    rules = cfg.get("correlation_rules", {})
    short_min = int(rules.get("short_min_samples", 10))
    base_min = int(rules.get("base_min_samples", 20))

    prev_metrics = {
        m["id"]: m
        for m in (prev_env or {}).get("metrics", [])
        if isinstance(m, dict) and m.get("id")
    }
    series_map: dict[str, dict[str, Any]] = {}
    errors: list[dict[str, str]] = []

    for mid, fred_id in vcfg.get("fred_series", {}).items():
        stale_h = 1200.0 if mid == "j_jp10y" else (240.0 if mid == "ref_net_liq" else 216.0 if view == "jp" else 168.0)
        entry = fetch_fred_series(fred_id, api_key, now_jst, stale_h)
        if entry["error"]:
            errors.append({"source": f"FRED:{fred_id}", "code": "FETCH_WARN", "message": entry["error"]})
        if not entry["points"] and mid in prev_metrics and is_finite_num(prev_metrics[mid].get("value")):
            pm = prev_metrics[mid]
            entry = {
                "points": [{"date": pm.get("as_of") or "1970-01-01", "value": pm["value"]}],
                "status": "stale",
                "asOf": pm.get("as_of"),
                "error": "fallback_prev_envelope",
            }
        series_map[mid] = entry

    if view == "global":
        build_derived_global(series_map)
        metric_specs = [
            ("g_us2y", "米2年金利", 0, "abs"),
            ("g_us10y", "米10年金利", 0, "abs"),
            ("g_us30y", "米30年金利", 0, "abs"),
            ("g_tips10y", "米10年実質金利", 0, "up"),
            ("g_bei10y", "米期待インフレ", 0, "abs"),
            ("g_curve_10_2", "10Y-2Y 傾き", 0, "down"),
            ("g_hy_oas", "HY債スプレッド", 2, "up"),
            ("g_cu_au", "銅/金レシオ", 2, "down"),
            ("g_vix_ts", "VIX期間構造", 2, "up"),
        ]
        corr_specs = [
            ("c_eq_bond", "株式 × 債券", "g_eq_ret", "g_bond_ret"),
            ("c_tips_gold", "実質金利 × 金", "g_tips10y", "g_gold_ret"),
        ]
    else:
        build_derived_jp(series_map)
        metric_specs = [
            ("j_usdjpy", "ドル円", 1, "abs"),
            ("j_jp10y", "日本10年金利", 1, "abs"),
            ("j_rate_diff_10y", "日米10Y金利差", 1, "abs"),
            ("j_wti_jpy", "円建て原油", 2, "up"),
            ("j_nt_ratio", "NT倍率", 3, "abs"),
            ("j_fut_gap", "夜間先物ギャップ(%)", 4, "abs"),
            ("j_co_crash_20d", "同時安カウンター(20d)", 4, "up"),
        ]
        corr_specs = [
            ("c_usdjpy_eq", "ドル円 × 日本株", "j_usdjpy", "j_tp_ret"),
            ("c_eq_bond", "日本株 × JGB先物", "j_tp_ret", "j_jgb_ret"),
        ]

    stale_set: set[str] = set()
    missing_set: set[str] = set()
    metrics: list[dict[str, Any]] = []

    for mid, label, tier, stress_dir in metric_specs:
        entry = series_map.get(mid, {"points": [], "status": "missing", "asOf": None})
        pts = entry.get("points", [])
        val = pts[-1]["value"] if pts and is_finite_num(pts[-1].get("value")) else None
        chg_5d = (val - pts[-6]["value"]) if (val is not None and len(pts) >= 6 and is_finite_num(pts[-6].get("value"))) else None
        z_60 = calc_z_score([p["value"] for p in pts], 60) if len(pts) >= 20 else None
        status = entry.get("status") or ("missing" if val is None else "ok")
        if val is None:
            status = "missing"
            missing_set.add(mid)
        elif status == "stale":
            stale_set.add(mid)

        is_alert = False
        if mid == "j_co_crash_20d":
            is_alert = val is not None and val >= 5
        elif mid == "j_fut_gap":
            is_alert = val is not None and abs(val) >= 1.5
        elif z_60 is not None:
            is_alert = (z_60 >= z_th) if stress_dir == "up" else ((-z_60) >= z_th) if stress_dir == "down" else (abs(z_60) >= z_th)

        metrics.append({
            "id": mid,
            "label": label,
            "tier": tier,
            "value": val,
            "chg_5d": chg_5d,
            "z_60": z_60,
            "status": status,
            "as_of": pts[-1]["date"] if pts else entry.get("asOf"),
            "is_alert": is_alert,
        })

    as_of_date = max((m["as_of"] for m in metrics if m.get("as_of")), default="-")

    if view == "jp" and as_of_date != "-":
        days_lag = int(vcfg.get("wti_jpy_stale_calendar_days", 3))
        for m in metrics:
            if m["id"] == "j_wti_jpy" and m["value"] is not None and diff_calendar_days(as_of_date, m.get("as_of")) >= days_lag:
                m["status"] = "stale"
                stale_set.add("j_wti_jpy")

    by_id = {m["id"]: m for m in metrics}
    breadth_targets = [
        by_id[i]
        for i in vcfg.get("breadth_ids", [])
        if i in by_id and by_id[i]["status"] != "missing" and by_id[i]["value"] is not None
    ]
    breadth = (sum(1 for m in breadth_targets if m["is_alert"]) / len(breadth_targets)) if breadth_targets else None

    core_degraded = any(
        (i not in by_id) or by_id[i]["status"] in ("missing", "stale")
        for i in vcfg.get("core_ids", [])
    )

    correlations: list[dict[str, Any]] = []
    for pid, label, left_id, right_id in corr_specs:
        e_a = series_map.get(left_id, {"points": [], "status": "missing"})
        e_b = series_map.get(right_id, {"points": [], "status": "missing"})
        s_a = e_a.get("points", []) if left_id.endswith("_ret") else to_diff1(e_a.get("points", []))
        s_b = e_b.get("points", []) if right_id.endswith("_ret") else to_diff1(e_b.get("points", []))
        map_b = {p["date"]: p["value"] for p in s_b if is_finite_num(p.get("value"))}
        aligned = [(p["value"], map_b[p["date"]]) for p in s_a if p["date"] in map_b and is_finite_num(p.get("value"))]
        c_short = calc_pearson(aligned[-20:]) if len(aligned) >= short_min else None
        c_base = calc_pearson(aligned[-60:]) if len(aligned) >= base_min else None
        if c_short is not None and c_base is not None:
            delta = c_short - c_base
            st = "stale" if "stale" in (e_a.get("status"), e_b.get("status")) else "ok"
            reason = "stale_input" if st == "stale" else "ok"
            is_twist = abs(delta) >= twist_th
        else:
            delta = None
            st = "missing"
            reason = "stub_missing"
            is_twist = False
        correlations.append({
            "pair_id": pid,
            "label": label,
            "scope": "individual",
            "corr_short": c_short,
            "corr_base": c_base,
            "delta_corr": delta,
            "is_twist": is_twist,
            "status": st,
            "reason": reason,
            "sample_size": {"aligned": len(aligned), "short": min(len(aligned), 20), "base": min(len(aligned), 60)},
            "windows": {"short": 20, "base": 60},
        })

    twist_cnt = sum(1 for c in correlations if c["is_twist"])
    raw_score = 50 if breadth is None else max(0, min(100, round(100 - breadth * 65 - twist_cnt * 10)))
    score = min(raw_score, 55) if core_degraded else raw_score
    regime = "degraded" if core_degraded else ("caution" if score < 55 else "normal")
    alert_level = "amber" if (core_degraded or score < 70) else "ok"

    ref_metrics = []
    for r in vcfg.get("ref_metrics", []):
        entry = series_map.get(r["id"], {})
        pts = entry.get("points", [])
        ref_metrics.append({
            "id": r["id"],
            "label": r["label"],
            "value": pts[-1]["value"] if pts else None,
            "unit": r.get("unit", ""),
            "as_of": pts[-1]["date"] if pts else None,
            "status": "stale_ref",
        })

    return {
        "meta": {
            "schema_version": cfg.get("schema_version", "1.0.0-hybrid"),
            "view": view,
            "as_of_date": as_of_date,
            "generated_at": now_jst.isoformat(timespec="seconds"),
            "stale_keys": sorted(stale_set),
            "missing_keys": sorted(missing_set),
            "errors": errors,
        },
        "summary": {
            "regime": regime,
            "score": score,
            "propagation_breadth": breadth,
            "alert_level": alert_level,
            "degraded": core_degraded or bool(missing_set) or bool(stale_set),
        },
        "metrics": metrics,
        "correlations": correlations,
        "ref_metrics": ref_metrics,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--view", choices=["global", "jp", "all"], default="all")
    parser.add_argument("--config", default="config/macro_config.json")
    parser.add_argument("--out-dir", default="data")
    args = parser.parse_args()

    cfg = load_json(Path(args.config))
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    api_key = os.environ.get("FRED_API_KEY", "").strip()
    now_jst = datetime.now(JST)

    views = ["global", "jp"] if args.view == "all" else [args.view]
    for v in views:
        out_path = out_dir / f"{v}.json"
        prev_env = load_json(out_path) if out_path.exists() else None
        env = build_view_envelope(v, cfg, prev_env, api_key, now_jst)
        out_path.write_text(json.dumps(env, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
