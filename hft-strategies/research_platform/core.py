"""Deterministic candle research, imports, and report generation."""
from __future__ import annotations

import csv
import hashlib
import html
import json
import math
from pathlib import Path
from typing import Any

import pandas as pd


REQUIRED = {"timestamp", "open", "high", "low", "close", "volume"}


def load_candles(path: str | Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    raw = pd.read_parquet(path) if path.suffix.lower() in {".parquet", ".pq"} else pd.read_csv(path)
    original = list(raw.columns)
    raw.columns = [str(c).strip().lower().replace(" ", "_") for c in raw.columns]
    aliases = {"date": "timestamp", "datetime": "timestamp", "time": "timestamp",
               "adj_close": "close", "adj_close_": "close"}
    raw = raw.rename(columns={c: aliases.get(c, c) for c in raw.columns})
    missing = sorted(REQUIRED - set(raw.columns))
    if missing:
        raise ValueError(f"Missing required candle fields: {', '.join(missing)}")
    raw["timestamp"] = pd.to_datetime(raw["timestamp"], errors="coerce", utc=True)
    for col in REQUIRED - {"timestamp"}:
        raw[col] = pd.to_numeric(raw[col], errors="coerce")
    invalid = raw[list(REQUIRED)].isna().any(axis=1)
    if invalid.any():
        raise ValueError(f"Found {int(invalid.sum())} rows with missing/invalid required values")
    if (raw[["open", "high", "low", "close"]] <= 0).any().any() or (raw.volume < 0).any():
        raise ValueError("Prices must be positive and volume cannot be negative")
    if (raw.high < raw[["open", "close", "low"]].max(axis=1)).any() or (raw.low > raw[["open", "close", "high"]].min(axis=1)).any():
        raise ValueError("OHLC bounds are inconsistent")
    duplicate_count = int(raw.duplicated("timestamp").sum())
    raw = raw.sort_values("timestamp", kind="stable").drop_duplicates("timestamp", keep="last").reset_index(drop=True)
    if len(raw) < 2:
        raise ValueError("At least two unique candles are required")
    gaps = []
    if len(raw) > 2:
        deltas = raw.timestamp.diff().dropna()
        typical = deltas.median()
        if typical > pd.Timedelta(0):
            gaps = [raw.timestamp.iloc[i].isoformat() for i, d in enumerate(deltas, 1) if d > typical * 1.5]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    provenance_path = path.with_suffix(path.suffix + ".provenance.json")
    recorded = {}
    if provenance_path.is_file():
        try:
            candidate = json.loads(provenance_path.read_text(encoding="utf-8"))
            if candidate.get("sha256") == digest:
                recorded = candidate
            else:
                recorded = {"kind": "local_import", "provenance_warning": "sidecar hash does not match current data"}
        except (OSError, json.JSONDecodeError):
            recorded = {"kind": "local_import", "provenance_warning": "invalid provenance sidecar"}
    return raw, {**{"kind": "local_import", "path": str(path.resolve()), "sha256": digest,
                   "original_columns": original, "rows": len(raw), "duplicates_removed": duplicate_count,
                   "date_range_utc": [raw.timestamp.iloc[0].isoformat(), raw.timestamp.iloc[-1].isoformat()],
                   "large_time_gap_starts_utc": gaps, "timestamp_timezone": "normalized to UTC"}, **recorded}


def _signals(df: pd.DataFrame, name: str, params: dict[str, Any]) -> list[int]:
    close = df.close
    out = [0] * len(df)
    if name == "buy-and-hold":
        # Buy after the first completed candle and hold through the final candle.
        # This uses the same next-bar execution and cost model as the strategies.
        out = [1] * len(df)
    elif name == "ma-crossover":
        fast, slow = int(params.get("fast", 20)), int(params.get("slow", 50))
        if fast < 1 or slow <= fast:
            raise ValueError("MA crossover requires 1 <= fast < slow")
        f, s = close.rolling(fast, min_periods=fast).mean(), close.rolling(slow, min_periods=slow).mean()
        out = [1 if pd.notna(fv) and pd.notna(sv) and fv > sv else 0 for fv, sv in zip(f, s)]
    elif name == "mean-reversion":
        window, deviations = int(params.get("window", 20)), float(params.get("deviations", 2.0))
        if window < 2 or deviations <= 0:
            raise ValueError("Mean reversion requires window >= 2 and deviations > 0")
        mean, std = close.rolling(window, min_periods=window).mean(), close.rolling(window, min_periods=window).std(ddof=0)
        # Long-only baseline: buy below lower band, hold until close reaches rolling mean.
        held = 0
        for i, (p, m, sd) in enumerate(zip(close, mean, std)):
            if pd.isna(m) or pd.isna(sd):
                continue
            if held == 0 and p <= m - deviations * sd:
                held = 1
            elif held == 1 and p >= m:
                held = 0
            out[i] = held
    elif name == "tsmom":
        lookback = int(params.get("lookback", 20))
        if lookback < 1:
            raise ValueError("TSMOM lookback must be positive")
        momentum = close.pct_change(lookback)
        out = [1 if pd.notna(v) and v > 0 else (-1 if pd.notna(v) and v < 0 else 0) for v in momentum]
    else:
        raise ValueError(f"Unknown candle strategy: {name}")
    return out


def backtest(df: pd.DataFrame, strategy: str, params: dict[str, Any], *, symbol: str,
             initial_cash: float = 100_000, fee_bps: float = 10, slippage_bps: float = 5,
             source: dict[str, Any] | None = None, run_kind: str = "candle_backtest",
             data_validation: dict[str, Any] | None = None,
             corporate_actions: dict[str, Any] | None = None) -> dict[str, Any]:
    if initial_cash <= 0 or fee_bps < 0 or slippage_bps < 0:
        raise ValueError("Capital must be positive and fees/slippage cannot be negative")
    positions = _signals(df, strategy, params)
    cash, shares = float(initial_cash), 0.0
    pending: int | None = None
    trades: list[dict[str, Any]] = []
    equity: list[dict[str, Any]] = []
    entry: dict[str, Any] | None = None
    for i, row in df.iterrows():
        # A signal from the previous completed candle fills at this candle's open.
        if pending is not None and pending != (1 if shares > 0 else (-1 if shares < 0 else 0)):
            target = pending
            fill = float(row.open) * (1 + slippage_bps / 10_000 * (1 if target > (1 if shares > 0 else -1 if shares < 0 else 0) else -1))
            if shares:
                side = "SELL" if shares > 0 else "BUY_TO_COVER"
                fee = abs(shares * fill) * fee_bps / 10_000
                cash += shares * fill - fee
                trade = {"side": side, "timestamp": row.timestamp.isoformat(), "price": round(fill, 8),
                         "quantity": abs(shares), "fee": round(fee, 8), "entry_timestamp": entry["timestamp"] if entry else None,
                         "entry_price": entry["price"] if entry else None}
                trades.append(trade)
                shares = 0.0
                entry = None
            if target:
                qty = math.floor(cash / (fill * (1 + fee_bps / 10_000)))
                if qty:
                    fee = qty * fill * fee_bps / 10_000
                    side = "BUY" if target > 0 else "SHORT"
                    cash -= target * qty * fill + fee
                    shares = float(target * qty)
                    entry = {"timestamp": row.timestamp.isoformat(), "price": round(fill, 8)}
                    trades.append({"side": side, "timestamp": row.timestamp.isoformat(), "price": round(fill, 8),
                                   "quantity": qty, "fee": round(fee, 8), "signal_timestamp": df.timestamp.iloc[i-1].isoformat()})
        mark = float(row.close)
        equity.append({"timestamp": row.timestamp.isoformat(), "equity": round(cash + shares * mark, 8),
                       "cash": round(cash, 8), "shares": shares, "close": mark})
        pending = positions[i]
    # Liquidate at final close using adverse slippage; report explicit end-of-data fill.
    if shares:
        row = df.iloc[-1]
        fill = float(row.close) * (1 - slippage_bps / 10_000 * (1 if shares > 0 else -1))
        fee = abs(shares * fill) * fee_bps / 10_000
        cash += shares * fill - fee
        trades.append({"side": "END_OF_DATA_EXIT", "timestamp": row.timestamp.isoformat(), "price": round(fill, 8),
                       "quantity": abs(shares), "fee": round(fee, 8), "entry_timestamp": entry["timestamp"] if entry else None,
                       "entry_price": entry["price"] if entry else None, "reason": "end_of_data"})
        shares = 0.0
        equity[-1]["equity"] = round(cash, 8)
        equity[-1]["cash"] = round(cash, 8)
        equity[-1]["shares"] = 0.0
    peak, max_dd = float(initial_cash), 0.0
    for point in equity:
        peak = max(peak, point["equity"])
        dd = (point["equity"] / peak - 1) if peak else 0
        point["drawdown"] = round(dd, 8)
        max_dd = min(max_dd, dd)
    final = equity[-1]["equity"]
    return {"schema_version": 1, "kind": run_kind, "symbol": symbol.upper(), "strategy": strategy,
            "parameters": params, "data_source": source or {"kind": "unspecified"},
            "data_validation": data_validation,
            "corporate_actions": corporate_actions or {"method": "none", "status": "raw_prices_unadjusted"},
            "assumptions": {"signal_on_completed_close": True, "fill_at_next_candle_open": True,
                            "sizing": "all available equity; integer shares", "shorting": strategy == "tsmom",
                            "short_margin_model": "not modeled; research ledger only" if strategy == "tsmom" else "not applicable",
                            "end_of_data": "force liquidate at final close", "quote_feed_used": False},
            "costs": {"fee_bps_per_side": fee_bps, "slippage_bps_per_side": slippage_bps},
            "metrics": {"initial_equity": initial_cash, "final_equity": round(final, 8),
                        "total_return_pct": round((final / initial_cash - 1) * 100, 6),
                        "max_drawdown_pct": round(max_dd * 100, 6), "trade_fills": len(trades)},
            "trades": trades, "equity_curve": equity}


def write_report(record: dict[str, Any], out_dir: str | Path, *,
                 registry_path: str | Path | None = None) -> tuple[Path, Path]:
    from research_platform.registry import append_experiment, prepare_experiment

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    identity = prepare_experiment(record)
    record = {**record, "experiment": {"id": identity["experiment_id"], "manifest": identity["manifest"]}}
    stable = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    run_id = hashlib.sha256(stable.encode("utf-8")).hexdigest()[:16]
    record = {**record, "run_id": run_id}
    json_path, html_path = out / f"{run_id}.json", out / f"{run_id}.html"
    json_path.write_text(json.dumps(record, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    report_trades = list(record.get("trades", []))
    for result in record.get("results", []):
        report_trades.extend(result.get("fills", []))
    shown_trades = report_trades[:300]
    rows = "".join(f"<tr><td>{html.escape(str(t.get('timestamp','')))}</td><td>{html.escape(str(t.get('side','')))}</td><td>{t.get('quantity',t.get('lots',''))}</td><td>{t.get('price','')}</td><td>{t.get('fee',t.get('commission',''))}</td></tr>" for t in shown_trades)
    curve_sets = []
    if record.get("equity_curve"):
        curve_sets.append((record.get("strategy", "equity"), record["equity_curve"]))
    curve_sets.extend((result.get("strategy", "strategy"), result.get("equity_curve", [])) for result in record.get("results", []))
    colors = ["#2563eb", "#dc2626", "#059669", "#7c3aed"]
    svg_lines = []
    prepared_curves = []
    for curve_index, (curve_name, curve) in enumerate(curve_sets):
        if not curve:
            continue
        step = max(1, math.ceil(len(curve) / 400))
        sampled = curve[::step]
        if sampled[-1] is not curve[-1]:
            sampled = sampled + [curve[-1]]
        values = [float(point["equity"]) for point in sampled]
        prepared_curves.append((curve_index, curve_name, values))
    all_values = [value for _, _, values in prepared_curves for value in values]
    lo, hi = (min(all_values), max(all_values)) if all_values else (0.0, 1.0)
    span = hi - lo or 1.0
    for curve_index, curve_name, values in prepared_curves:
        coordinates = [f"{40 + i * 820 / max(1, len(values)-1):.1f},{220 - (value-lo) * 190 / span:.1f}" for i, value in enumerate(values)]
        color = colors[curve_index % len(colors)]
        svg_lines.append(f"<polyline fill='none' stroke='{color}' stroke-width='2' points='{' '.join(coordinates)}'/><text x='45' y='{18 + curve_index*18}' fill='{color}'>{html.escape(curve_name)}</text>")
    chart = "<svg viewBox='0 0 900 250' role='img' aria-label='Equity curve' style='width:100%;height:auto;background:#fafafa;border:1px solid #ddd'><path d='M40 30V220H860' fill='none' stroke='#777'/>" + "".join(svg_lines) + "</svg>" if svg_lines else "<p>No equity curve available.</p>"
    trade_note = f"<p>Showing first 300 of {len(report_trades)} fills; full list is in JSON.</p>" if len(report_trades) > 300 else ""
    metric_data = record.get("metrics")
    if metric_data is None:
        metric_data = [{key: value for key, value in result.items() if key not in {"equity_curve", "fills"}}
                       for result in record.get("results", [])]
    table = "<table><thead><tr><th>Timestamp</th><th>Side</th><th>Qty</th><th>Price</th><th>Fee</th></tr></thead><tbody>" + rows + "</tbody></table>"
    doc = "<!doctype html><meta charset='utf-8'><title>Research report " + run_id + "</title><style>body{font:15px system-ui;max-width:1100px;margin:40px auto;padding:0 20px;color:#17202a}pre{white-space:pre-wrap;background:#f4f6f7;padding:16px}table{border-collapse:collapse;width:100%}td,th{padding:8px;border-bottom:1px solid #ddd;text-align:left}</style>"
    doc += f"<h1>{html.escape(record.get('strategy', ' / '.join(record.get('strategies', [])) or 'Research run'))} — {html.escape(record.get('symbol',''))}</h1><p>Run {run_id}</p><p>Experiment SHA-256: {identity['experiment_id']}</p><h2>Data integrity review</h2><pre>{html.escape(json.dumps(record.get('data_validation'),indent=2))}</pre><h2>Corporate-action adjustment</h2><pre>{html.escape(json.dumps(record.get('corporate_actions'),indent=2))}</pre><h2>Metrics and replay results</h2><pre>{html.escape(json.dumps(metric_data,indent=2))}</pre><h2>Data provenance</h2><pre>{html.escape(json.dumps(record.get('data_source',{}),indent=2))}</pre><h2>Assumptions and costs</h2><pre>{html.escape(json.dumps({'assumptions':record.get('assumptions',{}),'costs':record.get('costs',{})},indent=2))}</pre><h2>Trades and fills</h2>{trade_note}{table}<h2>Equity curve</h2>{chart}"
    html_path.write_text(doc, encoding="utf-8")
    if registry_path is not None:
        append_experiment(identity, json_path, registry_path)
    return json_path, html_path


def import_candles(source: str | Path, destination: str | Path, symbol: str) -> dict[str, Any]:
    df, provenance = load_candles(source)
    df.insert(0, "symbol", symbol.upper())
    dest = Path(destination)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.suffix.lower() in {".parquet", ".pq"}:
        df.to_parquet(dest, index=False)
    else:
        df.to_csv(dest, index=False)
    result = {**provenance, "source_path": provenance.get("path", str(Path(source).resolve())),
              "path": str(dest.resolve()), "destination": str(dest.resolve()),
              "symbol": symbol.upper(), "rows": len(df), "sha256": hashlib.sha256(dest.read_bytes()).hexdigest()}
    dest.with_suffix(dest.suffix + ".provenance.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return result
