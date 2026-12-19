"""Explicit, reproducible backward price adjustment for splits and dividends."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pandas as pd


def adjust_candles(df: pd.DataFrame, actions_path: str | Path | None, symbol: str) -> tuple[pd.DataFrame, dict[str, Any]]:
    if actions_path is None:
        return df.copy(), {"method": "none", "status": "raw_prices_unadjusted", "actions": [], "sha256": None}

    path = Path(actions_path)
    if not path.is_file():
        raise FileNotFoundError(path)
    raw_bytes = path.read_bytes()
    actions = pd.read_csv(path)
    actions.columns = [str(column).strip().lower().replace(" ", "_") for column in actions.columns]
    required = {"ex_date", "type", "value"}
    missing = sorted(required - set(actions.columns))
    if missing:
        raise ValueError("Corporate-action file is missing required fields: " + ", ".join(missing))
    if "symbol" in actions.columns:
        actions["symbol"] = actions["symbol"].astype(str).str.strip().str.upper()
        actions = actions[actions["symbol"] == symbol.upper()].copy()
    actions["ex_date"] = pd.to_datetime(actions["ex_date"], errors="coerce").dt.date
    actions["type"] = actions["type"].astype(str).str.strip().str.lower()
    actions["value"] = pd.to_numeric(actions["value"], errors="coerce")
    if actions[["ex_date", "type", "value"]].isna().any().any():
        raise ValueError("Corporate-action file contains an invalid ex_date, type, or value")
    if actions.duplicated(["ex_date", "type"]).any():
        raise ValueError("Corporate-action file has duplicate ex_date/type rows for this symbol")
    if (actions["value"] <= 0).any():
        raise ValueError("Corporate-action values must be positive")
    if not set(actions["type"]).issubset({"split", "bonus", "dividend"}):
        raise ValueError("Corporate-action type must be split, bonus, or dividend")

    adjusted = df.copy(deep=True).reset_index(drop=True)
    adjusted[["open", "high", "low", "close", "volume"]] = adjusted[
        ["open", "high", "low", "close", "volume"]
    ].astype(float)
    row_dates = [stamp.tz_convert("Asia/Kolkata").date() for stamp in adjusted["timestamp"]]
    canonical: list[dict[str, Any]] = []
    normalized = actions.sort_values(["ex_date", "type"], kind="stable")
    for _, action in normalized.iterrows():
        ex_date, kind, value = action["ex_date"], action["type"], float(action["value"])
        prior_rows = [index for index, row_date in enumerate(row_dates) if row_date < ex_date]
        factor = 1.0
        if prior_rows and kind in {"split", "bonus"}:
            # value is new shares per old share; prior prices are rescaled and volume is restated.
            factor = 1.0 / value
            adjusted.loc[prior_rows, ["open", "high", "low", "close"]] *= factor
            adjusted.loc[prior_rows, "volume"] *= value
        elif prior_rows and kind == "dividend":
            last_prior = prior_rows[-1]
            previous_close = float(adjusted.iloc[last_prior]["close"])
            if value >= previous_close:
                raise ValueError(f"Dividend on {ex_date} must be less than the prior close")
            factor = (previous_close - value) / previous_close
            adjusted.loc[prior_rows, ["open", "high", "low", "close"]] *= factor
        canonical.append({
            "ex_date": ex_date.isoformat(), "type": kind, "value": value,
            "price_factor_applied_to_prior_bars": round(factor, 12),
            "symbol": symbol.upper(),
        })

    if (adjusted[["open", "high", "low", "close"]] <= 0).any().any():
        raise ValueError("Corporate-action adjustment produced a non-positive price")
    info = {
        "method": "backward_adjusted_ohlc",
        "status": "adjusted" if canonical else "no_matching_actions",
        "input_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "input_path": str(path.resolve()),
        "actions": canonical,
        "raw_input_preserved": True,
        "price_adjustment": "split/bonus: prior OHLC divided by new-shares-per-old-share; dividend: prior OHLC multiplied by (prior close - dividend) / prior close",
        "volume_adjustment": "split/bonus: prior volume multiplied by new-shares-per-old-share; dividends do not change volume",
    }
    return adjusted, info
