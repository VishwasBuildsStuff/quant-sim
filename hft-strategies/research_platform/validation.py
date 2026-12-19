"""NSE session calendar and robust price/volume data checks."""
from __future__ import annotations

import hashlib
import json
import math
import statistics
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd


DEFAULT_CALENDAR = Path(__file__).with_name("data") / "nse_cm_calendar.json"
ANOMALY_WINDOW = 60
MIN_BASELINE = 20
ROBUST_Z_LIMIT = 4.0


def _read_calendar(path: str | Path | None = None) -> tuple[dict[str, Any], str, str]:
    calendar_path = Path(path) if path else DEFAULT_CALENDAR
    raw = calendar_path.read_bytes()
    config = json.loads(raw.decode("utf-8"))
    if not isinstance(config, dict):
        raise ValueError("Calendar file must contain a JSON object")
    return config, hashlib.sha256(raw).hexdigest(), str(calendar_path.resolve())


def _parse_date_list(values: Any, label: str) -> set[date]:
    if not isinstance(values, list):
        raise ValueError(f"Calendar {label} must be a list of ISO dates")
    parsed: set[date] = set()
    for value in values:
        try:
            parsed.add(date.fromisoformat(str(value)))
        except ValueError as exc:
            raise ValueError(f"Invalid date in calendar {label}: {value}") from exc
    return parsed


def _calendar_sets(config: dict[str, Any]) -> tuple[set[int], set[date], set[date], set[date]]:
    custom_closed = _parse_date_list(config.get("closed_dates", []), "closed_dates")
    custom_special = _parse_date_list(config.get("special_sessions", []), "special_sessions")
    half_days = _parse_date_list(config.get("half_days", []), "half_days")

    replace_years = {int(year) for year in config.get("replace_years", [])}
    defaults, _, _ = _read_calendar()
    default_coverage = {int(year) for year in defaults.get("coverage_years", [])}
    coverage = (default_coverage - replace_years) | {int(year) for year in config.get("coverage_years", [])}
    default_closed = _parse_date_list(defaults["closed_dates"], "built-in closed_dates")
    default_special = _parse_date_list(defaults["special_sessions"], "built-in special_sessions")
    closed = {d for d in default_closed if d.year not in replace_years} | custom_closed
    special = {d for d in default_special if d.year not in replace_years} | custom_special
    special.difference_update(closed)
    closed.difference_update(special)
    return coverage, closed, special, half_days


def _is_session(day: date, closed: set[date], special: set[date]) -> bool:
    if day in special:
        return True
    if day in closed:
        return False
    return day.weekday() < 5


def _robust_anomalies(df: pd.DataFrame, window: int, min_baseline: int, z_limit: float) -> list[dict[str, Any]]:
    anomalies: list[dict[str, Any]] = []
    close = [float(value) for value in df["close"]]
    volume = [float(value) for value in df["volume"]]
    timestamps = df["timestamp"]
    log_returns: list[float | None] = [None]
    log_volumes = [math.log1p(value) for value in volume]
    for i in range(1, len(close)):
        log_returns.append(math.log(close[i] / close[i - 1]))

    checks = (("price_return", log_returns, 0.05), ("volume", log_volumes, math.log(2)))
    for kind, values, degenerate_floor in checks:
        for i in range(1, len(values)):
            current = values[i]
            if current is None:
                continue
            history = [float(v) for v in values[max(0, i - window):i] if v is not None]
            if len(history) < min_baseline:
                continue
            center = statistics.median(history)
            mad = statistics.median(abs(v - center) for v in history)
            if mad <= 1e-12:
                deviation = abs(float(current) - center)
                if deviation < degenerate_floor:
                    continue
                robust_z = None
            else:
                robust_z = abs(float(current) - center) / (1.4826 * mad)
                if robust_z <= z_limit:
                    continue
            anomalies.append({
                "code": "extreme_price_return" if kind == "price_return" else "extreme_volume",
                "field": kind,
                "timestamp": timestamps.iloc[i].isoformat(),
                "observed": round(float(current), 8),
                "baseline_median": round(center, 8),
                "robust_z_score": round(robust_z, 4) if robust_z is not None else None,
                "severity": "review",
                "requires_review": True,
                "message": ("Price return exceeds the rolling robust threshold" if kind == "price_return"
                            else "Volume exceeds the rolling robust threshold"),
            })
    return anomalies


def validate_market_data(df: pd.DataFrame, source: dict[str, Any], *,
                         calendar_path: str | Path | None = None,
                         corporate_actions: dict[str, Any] | None = None,
                         window: int = ANOMALY_WINDOW,
                         min_baseline: int = MIN_BASELINE,
                         z_limit: float = ROBUST_Z_LIMIT) -> dict[str, Any]:
    if df.empty:
        raise ValueError("Cannot validate an empty dataset")
    if window < 2 or min_baseline < 2 or min_baseline > window or z_limit <= 0:
        raise ValueError("Invalid anomaly detector settings")

    config, calendar_sha, calendar_file = _read_calendar(calendar_path)
    coverage, closed, special, half_days = _calendar_sets(config)
    local_dates = [stamp.tz_convert("Asia/Kolkata").date() for stamp in df["timestamp"]]
    start, end = min(local_dates), max(local_dates)
    findings: list[dict[str, Any]] = []

    unsupported_years = sorted({day.year for day in local_dates if day.year not in coverage})
    if unsupported_years:
        findings.append({
            "code": "calendar_year_unverified", "severity": "warning", "requires_review": True,
            "years": unsupported_years,
            "message": "No verified NSE Capital Market holiday calendar is bundled for these years; provide a reviewed calendar file.",
        })

    closed_observations = sorted({day.isoformat() for day in local_dates if not _is_session(day, closed, special)})
    if closed_observations:
        findings.append({
            "code": "observation_on_closed_session", "severity": "error", "requires_review": True,
            "dates": closed_observations[:100], "count": len(closed_observations),
            "message": "The input contains rows on weekends or dates marked closed in the selected calendar.",
        })

    if corporate_actions:
        for action in corporate_actions.get("actions", []):
            action_date = date.fromisoformat(action["ex_date"])
            if action_date.year in coverage and not _is_session(action_date, closed, special):
                findings.append({
                    "code": "corporate_action_on_closed_session", "severity": "review",
                    "requires_review": True, "date": action_date.isoformat(),
                    "message": "Corporate-action ex-date is not an NSE Capital Market session in the selected calendar.",
                })

    deltas = df["timestamp"].diff().dropna()
    is_daily = len(deltas) == 0 or deltas.median() >= pd.Timedelta(hours=18)
    missing_sessions: list[str] = []
    if is_daily:
        day_set = set(local_dates)
        current = start + timedelta(days=1)
        while current < end:
            if current.year in coverage and _is_session(current, closed, special) and current not in day_set:
                missing_sessions.append(current.isoformat())
            current += timedelta(days=1)
        if missing_sessions:
            findings.append({
                "code": "missing_trading_sessions", "severity": "review", "requires_review": True,
                "dates": missing_sessions[:100], "count": len(missing_sessions),
                "message": "Expected NSE sessions are missing between the first and last observations.",
            })

    duplicates = int(source.get("duplicates_removed", 0) or 0)
    if duplicates:
        findings.append({
            "code": "duplicate_timestamps", "severity": "review", "requires_review": True,
            "count": duplicates, "message": "Duplicate timestamps were removed during loading; inspect the source file.",
        })
    if source.get("provenance_warning"):
        findings.append({
            "code": "provenance_sidecar_invalid", "severity": "review", "requires_review": True,
            "message": str(source["provenance_warning"]),
        })

    findings.extend(_robust_anomalies(df, window, min_baseline, z_limit))
    requires_review = any(item.get("requires_review") for item in findings)
    return {
        "validator_version": 1,
        "status": "review_required" if requires_review else "passed",
        "requires_review": requires_review,
        "dataset_sha256": source.get("sha256"),
        "calendar": {
            "calendar_id": config.get("calendar_id", "custom"),
            "calendar_sha256": calendar_sha,
            "calendar_path": calendar_file,
            "source": config.get("sources", config.get("source")),
            "coverage_years": sorted(coverage),
            "half_days_in_range": sorted(d.isoformat() for d in half_days if start <= d <= end),
        },
        "frequency": "daily" if is_daily else "intraday_or_irregular",
        "date_range_local": [start.isoformat(), end.isoformat()],
        "anomaly_detector": {"method": "rolling_median_mad", "window": window,
                             "min_baseline": min_baseline, "robust_z_limit": z_limit},
        "findings": findings,
    }
