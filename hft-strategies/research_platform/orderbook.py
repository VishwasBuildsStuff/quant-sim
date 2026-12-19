"""Explicit-file-only exploratory order-book-shaped replay."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd


def run_orderbook(path: str | Path, tactics: list[str], symbol: str, *, provenance: str,
                  capital: float = 1_000_000, commission_per_lot: float = 4.0,
                  slippage_ticks: float = 0.5) -> dict[str, Any]:
    from market_replay import MarketReplayEngine, Tick

    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    raw = pd.read_parquet(path) if path.suffix.lower() in {".parquet", ".pq"} else pd.read_csv(path)
    raw.columns = [str(c).strip().lower() for c in raw.columns]
    aliases = {"time": "timestamp", "datetime": "timestamp", "bid_size": "bid_size_l0", "ask_size": "ask_size_l0"}
    raw = raw.rename(columns={c: aliases.get(c, c) for c in raw.columns})
    required = {"timestamp", "bid", "ask", "bid_size_l0", "ask_size_l0", "trade_price", "trade_size", "volume"}
    missing = required - set(raw.columns)
    if missing:
        raise ValueError("Missing order-book replay fields: " + ", ".join(sorted(missing)))
    raw["timestamp"] = pd.to_datetime(raw.timestamp, errors="coerce", utc=True)
    for col in required - {"timestamp"}:
        raw[col] = pd.to_numeric(raw[col], errors="coerce")
    if raw[list(required)].isna().any().any():
        raise ValueError("Order-book file contains missing or invalid required values")
    if (raw.bid <= 0).any() or (raw.ask < raw.bid).any() or (raw.bid_size_l0 < 0).any() or (raw.ask_size_l0 < 0).any():
        raise ValueError("Order-book prices/depth are invalid")
    raw = raw.sort_values("timestamp", kind="stable").drop_duplicates("timestamp", keep="last").reset_index(drop=True)
    if raw.empty:
        raise ValueError("Order-book input contains no rows")
    ticks = []
    for _, r in raw.iterrows():
        ticks.append(Tick(timestamp=r.timestamp.to_pydatetime(), bid=float(r.bid), ask=float(r.ask),
                          bid_size=int(r.bid_size_l0), ask_size=int(r.ask_size_l0),
                          trade_price=float(r.trade_price), trade_size=int(r.trade_size),
                          trade_side=str(r.get("trade_side", "M")), volume=int(r.volume)))
    if not tactics or any(t not in {"LES", "VTDL", "RCP"} for t in tactics):
        raise ValueError("Order-book v1 tactics are LES, VTDL, RCP")
    sha = __import__("hashlib").sha256(path.read_bytes()).hexdigest()
    declared_synthetic = provenance == "synthetic" or ("regime" in raw and raw.regime.astype(str).str.contains("real_data|synthetic", case=False, regex=True).any())
    classification = "synthetic_orderbook_shaped" if declared_synthetic else ("recorded_depth" if provenance == "recorded" else "unverified_local_orderbook_shaped")
    runs = []
    for tactic in tactics:
        engine = MarketReplayEngine(symbol=symbol.upper(), capital=capital, tick_data=ticks, tactics=[tactic],
                                    commission_per_lot=commission_per_lot, slippage_ticks=slippage_ticks)
        equity_curve = []
        for i, tick in enumerate(ticks):
            engine.current_tick_idx = i
            engine._compute_indicators(tick)
            engine._execute_tactic(tactic, tick)
            state = engine.tactics[tactic]
            mark = engine.capital + (tick.bid * state.position * 75 if state.active else 0.0)
            equity_curve.append({"timestamp": tick.timestamp.isoformat(), "equity": round(mark, 4)})
        ts = engine.tactics[tactic]
        fills = [{"tactic": f.tactic, "side": f.side, "timestamp": f.timestamp.isoformat(), "price": f.price,
                  "lots": f.lots, "commission": f.commission, "realized_pnl": f.pnl} for f in ts.fills]
        unrealized = ((ticks[-1].bid - ts.avg_entry) * ts.position * 75) if ts.active else 0.0
        peak, max_dd = float(capital), 0.0
        for point in equity_curve:
            peak = max(peak, point["equity"])
            dd = point["equity"] / peak - 1 if peak else 0.0
            point["drawdown"] = round(dd, 8)
            max_dd = min(max_dd, dd)
        runs.append({"strategy": tactic, "realized_pnl": round(ts.realized_pnl, 4),
                     "unrealized_mark_to_bid": round(unrealized, 4), "open_position_lots": ts.position,
                     "completed_trades": ts.total_trades, "total_fees": round(sum(f["commission"] for f in fills), 4),
                     "max_drawdown_pct": round(max_dd * 100, 6), "equity_curve": equity_curve, "fills": fills})
    return {"schema_version": 1, "kind": "orderbook_replay", "symbol": symbol.upper(),
            "strategies": tactics, "data_source": {"kind": classification, "path": str(path.resolve()),
                "sha256": sha, "rows": len(ticks),
                "date_range_utc": [ticks[0].timestamp.isoformat(), ticks[-1].timestamp.isoformat()],
                "provenance_argument": provenance,
                "warning": "Synthetic or unverified depth is exploratory and is not validated market performance."},
            "assumptions": {"initial_capital": capital,
                            "fill_model": "existing local replay engine; buys pay ask plus adverse slippage, sells receive bid minus adverse slippage",
                            "lot_size_shares": 75, "tick_size_rupees": 0.05,
                            "end_of_data": "open positions marked to final bid, not force-closed",
                            "synthetic_data_can_validate_strategy": False,
                            "validation_status": "exploratory only; RCP and other results are not validated performance"},
            "costs": {"commission_per_lot": commission_per_lot, "slippage_ticks": slippage_ticks},
            "results": runs}
