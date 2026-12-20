"""Command line for the local-first NSE research platform."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from research_platform.core import backtest, import_candles, load_candles, write_report
from research_platform.corporate_actions import adjust_candles
from research_platform.nse_mcp import (NSE_HISTORY_ENDPOINT, NSEMCP, NSEMCPError,
                                       arguments_for, quote_freshness, select_tool)
from research_platform.orderbook import run_orderbook
from research_platform.registry import list_experiments, verify_registry
from research_platform.strategies import (create_rule_strategy, import_python_strategy,
                                          list_strategies, strategy_info, write_python_template)
from research_platform.validation import validate_market_data


def _rows(value):
    if isinstance(value, list):
        if value and all(isinstance(x, dict) for x in value):
            return value
        for item in value:
            found = _rows(item)
            if found:
                return found
    if isinstance(value, dict):
        for key in ("data", "history", "records", "quotes", "result", "items"):
            if key in value:
                found = _rows(value[key])
                if found:
                    return found
    return []


def _normalize_nse(rows):
    frame = pd.DataFrame(rows)
    aliases = {}
    for col in frame.columns:
        low = str(col).strip().lower().replace(" ", "_")
        if low in {"date", "timestamp", "datetime", "trading_date", "ch_timestamp"}: aliases[col] = "timestamp"
        elif low in {"open", "open_price", "ch_opening_price"}: aliases[col] = "open"
        elif low in {"high", "high_price", "ch_trade_high_price"}: aliases[col] = "high"
        elif low in {"low", "low_price", "ch_trade_low_price"}: aliases[col] = "low"
        elif low in {"close", "close_price", "last_price", "ch_closing_price"}: aliases[col] = "close"
        elif low in {"volume", "total_traded_quantity", "quantity_traded", "ch_tot_traded_qty"}: aliases[col] = "volume"
    return frame.rename(columns=aliases)


def _prepare_candle_data(path, symbol, *, calendar_path=None, corporate_actions_path=None,
                         approve_data_hash=None, approve_validation_hash=None,
                         approval_note=None, enforce_review=True):
    frame, source = load_candles(path)
    adjusted, actions = adjust_candles(frame, corporate_actions_path, symbol)
    validation = validate_market_data(adjusted, source, calendar_path=calendar_path,
                                      corporate_actions=actions)
    review_context = {
        "dataset_sha256": source.get("sha256"),
        "calendar_sha256": validation["calendar"]["calendar_sha256"],
        "corporate_actions_sha256": actions.get("input_sha256"),
        "anomaly_detector": validation["anomaly_detector"],
        "findings": validation["findings"],
    }
    validation["review_context_sha256"] = hashlib.sha256(
        json.dumps(review_context, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    if validation["requires_review"] and enforce_review:
        if (approve_data_hash and approve_data_hash.lower() == source.get("sha256", "").lower()
                and approve_validation_hash
                and approve_validation_hash.lower() == validation["review_context_sha256"]
                and approval_note and approval_note.strip()):
            validation["approval"] = {
                "approved_dataset_sha256": source["sha256"],
                "approved_review_context_sha256": validation["review_context_sha256"],
                "note": approval_note.strip(),
            }
        else:
            preview = json.dumps(validation["findings"], indent=2)
            raise ValueError(
                "Data review is required before this run. Inspect findings with the validate command, then rerun "
                "with --approve-data-hash and --approve-validation-hash matching the validate output, plus a non-empty --approval-note.\n"
                f"Dataset SHA-256: {source.get('sha256')}\n"
                f"Review context SHA-256: {validation['review_context_sha256']}\nFindings:\n{preview}"
            )
    return adjusted, source, validation, actions


def main(argv=None):
    parser = argparse.ArgumentParser(prog="exchequer", description="Local-first NSE research and replay CLI")
    sub = parser.add_subparsers(dest="command", required=True)
    q = sub.add_parser("quote", help="Fetch and display an NSE delayed quote")
    q.add_argument("symbol"); q.add_argument("--poll", type=int, default=0, help="Poll interval seconds (minimum 60)")
    h = sub.add_parser("history", help="Fetch daily history from NSE MCP")
    h.add_argument("symbol"); h.add_argument("--months", type=int, default=3); h.add_argument("--end-date"); h.add_argument("--out", required=True)
    imp = sub.add_parser("import", help="Validate and normalize local OHLCV CSV/Parquet")
    imp.add_argument("path"); imp.add_argument("--symbol", required=True); imp.add_argument("--out", required=True)
    validate = sub.add_parser("validate", help="Check OHLCV data against the NSE calendar and anomaly rules")
    validate.add_argument("path"); validate.add_argument("--symbol", required=True)
    validate.add_argument("--calendar", help="Reviewed JSON session calendar override")
    validate.add_argument("--corporate-actions", help="CSV of split, bonus, and dividend actions")
    bt = sub.add_parser("backtest", help="Run a candle strategy using next-bar fills")
    bt.add_argument("path"); bt.add_argument("--symbol", required=True); bt.add_argument("--strategy", required=True,
                    help="Built-in strategy name or a strategy ID from the strategy list command")
    bt.add_argument("--params", default="{}"); bt.add_argument("--capital", type=float, default=100000); bt.add_argument("--fee-bps", type=float, default=10); bt.add_argument("--slippage-bps", type=float, default=5); bt.add_argument("--out-dir", default="research_runs")
    bt.add_argument("--registry", help="SQLite experiment ledger (default: <out-dir>/registry.sqlite3)")
    bt.add_argument("--calendar"); bt.add_argument("--corporate-actions")
    bt.add_argument("--approve-data-hash"); bt.add_argument("--approve-validation-hash"); bt.add_argument("--approval-note")
    comp = sub.add_parser("compare", help="Compare baseline candle strategies with buy-and-hold")
    comp.add_argument("path"); comp.add_argument("--symbol", required=True); comp.add_argument("--capital", type=float, default=100000); comp.add_argument("--fee-bps", type=float, default=10); comp.add_argument("--slippage-bps", type=float, default=5); comp.add_argument("--out-dir", default="research_runs")
    comp.add_argument("--split-date", help="Also report in-sample (through date) and out-of-sample (after date) results")
    comp.add_argument("--registry", help="SQLite experiment ledger (default: <out-dir>/registry.sqlite3)")
    comp.add_argument("--calendar"); comp.add_argument("--corporate-actions")
    comp.add_argument("--approve-data-hash"); comp.add_argument("--approve-validation-hash"); comp.add_argument("--approval-note")
    paper = sub.add_parser("paper-replay", help="Paper-replay a candle strategy over local historical data")
    paper.add_argument("path"); paper.add_argument("--symbol", required=True); paper.add_argument("--strategy", required=True,
                       help="Built-in strategy name or a registered custom strategy ID")
    paper.add_argument("--params", default="{}"); paper.add_argument("--capital", type=float, default=100000); paper.add_argument("--fee-bps", type=float, default=10); paper.add_argument("--slippage-bps", type=float, default=5); paper.add_argument("--out-dir", default="research_runs")
    paper.add_argument("--registry", help="SQLite experiment ledger (default: <out-dir>/registry.sqlite3)")
    paper.add_argument("--calendar"); paper.add_argument("--corporate-actions")
    paper.add_argument("--approve-data-hash"); paper.add_argument("--approve-validation-hash"); paper.add_argument("--approval-note")
    ob = sub.add_parser("orderbook-replay", help="Replay explicit local order-book-shaped CSV/Parquet data")
    ob.add_argument("path"); ob.add_argument("--symbol", required=True); ob.add_argument("--strategies", nargs="+", choices=["LES", "VTDL", "RCP"], default=["LES", "VTDL", "RCP"])
    ob.add_argument("--provenance", choices=["unknown", "synthetic", "recorded"], default="unknown"); ob.add_argument("--capital", type=float, default=1000000); ob.add_argument("--commission-per-lot", type=float, default=4); ob.add_argument("--slippage-ticks", type=float, default=.5); ob.add_argument("--out-dir", default="research_runs")
    ob.add_argument("--registry", help="SQLite experiment ledger (default: <out-dir>/registry.sqlite3)")
    registry = sub.add_parser("registry", help="Inspect or verify the append-only experiment ledger")
    registry.add_argument("action", choices=["list", "verify"])
    registry.add_argument("--path", default="research_runs/registry.sqlite3")
    registry.add_argument("--limit", type=int, default=50)
    strategy = sub.add_parser("strategy", help="List, import, validate, or create local strategies")
    strategy_action = strategy.add_subparsers(dest="strategy_action", required=True)
    strategy_action.add_parser("list", help="List built-in and custom strategies")
    strategy_import = strategy_action.add_parser("import", help="Import a trusted local Python strategy file")
    strategy_import.add_argument("path"); strategy_import.add_argument("--name")
    strategy_validate = strategy_action.add_parser("validate", help="Check a registered Python strategy interface")
    strategy_validate.add_argument("strategy_id")
    strategy_template = strategy_action.add_parser("template", help="Write a Python strategy starter file")
    strategy_template.add_argument("--out", required=True)
    strategy_create = strategy_action.add_parser("create", help="Save a rule strategy from a JSON definition")
    strategy_create.add_argument("--definition", required=True, help="JSON object with name, indicator, period, entry/exit operators and values")
    args = parser.parse_args(argv)

    if args.command == "strategy":
        if args.strategy_action == "list":
            print(json.dumps(list_strategies(), indent=2))
            return 0
        if args.strategy_action == "import":
            print(json.dumps(import_python_strategy(args.path, args.name), indent=2))
            return 0
        if args.strategy_action == "create":
            definition = json.loads(args.definition)
            print(json.dumps(create_rule_strategy(definition), indent=2))
            return 0
        if args.strategy_action == "template":
            print(json.dumps({"saved_to": str(write_python_template(args.out))}, indent=2))
            return 0
        info = strategy_info(args.strategy_id)
        if info["kind"] != "python":
            parser.error("strategy validate currently checks imported Python strategy interfaces")
        from research_platform.strategies import _load_plugin
        _load_plugin(Path(info["path"]))
        print(json.dumps({**info, "valid": True}, indent=2))
        return 0
    if args.command == "registry":
        if args.action == "list":
            print(json.dumps(list_experiments(args.path, args.limit), indent=2))
            return 0
        result = verify_registry(args.path)
        print(json.dumps(result, indent=2))
        return 0 if result["valid"] else 1

    if args.command == "quote":
        import time
        if args.poll and args.poll < 60: parser.error("--poll minimum is 60 seconds")
        client = NSEMCP(); client.connect(); tools = client.tools()
        tool = select_tool(tools, ("quote", "stock"))
        while True:
            value = client.call(tool["name"], arguments_for(tool, symbol=args.symbol))
            payload = {"symbol": args.symbol.upper(), "provider": "NSE MCP", "informational_delay_seconds": "approximately 60–180",
                       "quote": value, "freshness": quote_freshness(value)}
            print(json.dumps(payload, indent=2, default=str))
            if not args.poll: break
            time.sleep(args.poll)
        return 0
    if args.command == "history":
        if not 1 <= args.months <= 3: parser.error("NSE MCP stock history supports at most 3 months per request")
        client = NSEMCP(endpoint=NSE_HISTORY_ENDPOINT); client.connect(); tools = client.tools()
        tool = select_tool(tools, ("stock", "history"))
        history_args = arguments_for(tool, symbol=args.symbol, months=args.months, end_date=args.end_date)
        value = client.call(tool["name"], history_args)
        rows = _rows(value)
        frame = _normalize_nse(rows)
        provenance = {"kind": "official_nse_daily_history", "provider": "NSE MCP", "tool": tool["name"], "symbol": args.symbol.upper(), "months_requested": args.months,
                      "end_date": next((v for k, v in history_args.items() if "end" in k.lower() and "date" in k.lower()), args.end_date)}
        if frame.empty: raise NSEMCPError("History response contained no tabular rows; inspect NSE MCP tool schema/response")
        required = {"timestamp", "open", "high", "low", "close", "volume"}
        missing = required - set(frame.columns)
        if missing: raise NSEMCPError("NSE history is missing OHLCV fields: " + ", ".join(sorted(missing)))
        frame = frame[["timestamp", "open", "high", "low", "close", "volume"]].copy()
        frame["timestamp"] = pd.to_datetime(frame.timestamp, errors="coerce", utc=True)
        for col in required - {"timestamp"}: frame[col] = pd.to_numeric(frame[col], errors="coerce")
        if frame[list(required)].isna().any().any(): raise NSEMCPError("NSE history contains invalid or missing candle values")
        if (frame.high < frame[["open", "close", "low"]].max(axis=1)).any() or (frame.low > frame[["open", "close", "high"]].min(axis=1)).any():
            raise NSEMCPError("NSE history returned inconsistent OHLC bounds")
        frame = frame.sort_values("timestamp", kind="stable").drop_duplicates("timestamp", keep="last").reset_index(drop=True)
        dest = Path(args.out); dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.suffix.lower() in {".parquet", ".pq"}: frame.to_parquet(dest, index=False)
        else: frame.to_csv(dest, index=False)
        provenance["sha256"] = hashlib.sha256(dest.read_bytes()).hexdigest()
        dest.with_suffix(dest.suffix + ".provenance.json").write_text(json.dumps(provenance, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(json.dumps({**provenance, "rows": len(frame), "saved_to": str(dest.resolve())}, indent=2))
        return 0
    if args.command == "import":
        print(json.dumps(import_candles(args.path, args.out, args.symbol), indent=2)); return 0
    if args.command == "validate":
        frame, source, validation, actions = _prepare_candle_data(
            args.path, args.symbol, calendar_path=args.calendar,
            corporate_actions_path=args.corporate_actions,
            enforce_review=False,
        )
        print(json.dumps({"source": source, "corporate_actions": actions, "validation": validation}, indent=2))
        return 1 if validation["requires_review"] else 0
    if args.command in {"backtest", "compare", "paper-replay"}:
        df, source, validation, corporate_actions = _prepare_candle_data(
            args.path, args.symbol, calendar_path=args.calendar,
            corporate_actions_path=args.corporate_actions,
            approve_data_hash=args.approve_data_hash,
            approve_validation_hash=args.approve_validation_hash,
            approval_note=args.approval_note,
        )
        source.setdefault("kind", "local_import")
        source["usage_note"] = "NSE quote feed is not used as a strategy input"
        strategies = ([(args.strategy, json.loads(args.params))] if args.command != "compare"
                      else [(s, {}) for s in ("buy-and-hold", "ma-crossover", "mean-reversion", "tsmom")])
        evaluations = [(None, df)]
        if args.command == "compare" and args.split_date:
            split = pd.to_datetime(args.split_date, errors="coerce", utc=True)
            if pd.isna(split):
                parser.error("--split-date must be a valid date, such as 2026-10-01")
            in_sample = df[df.timestamp <= split].reset_index(drop=True)
            out_sample = df[df.timestamp > split].reset_index(drop=True)
            if len(in_sample) < 2 or len(out_sample) < 2:
                parser.error("--split-date must leave at least two observations in each period")
            evaluations = [("in_sample", in_sample), ("out_of_sample", out_sample)]
        written = []
        for period_name, period_df in evaluations:
            period_source = dict(source)
            period_source["evaluation_date_range_utc"] = [period_df.timestamp.iloc[0].isoformat(), period_df.timestamp.iloc[-1].isoformat()]
            period_source["evaluation_rows"] = len(period_df)
            if period_name:
                period_source["evaluation_period"] = period_name
                period_source["split_date"] = args.split_date
            for strategy, params in strategies:
                report = backtest(period_df, strategy, params, symbol=args.symbol, initial_cash=args.capital,
                                  fee_bps=args.fee_bps, slippage_bps=args.slippage_bps, source=period_source,
                                  run_kind="historical_paper_replay" if args.command == "paper-replay" else "candle_backtest",
                                  data_validation=validation, corporate_actions=corporate_actions)
                registry_path = args.registry or str(Path(args.out_dir) / "registry.sqlite3")
                written.append([str(p) for p in write_report(report, args.out_dir, registry_path=registry_path)])
        print(json.dumps({"reports": written}, indent=2)); return 0
    if args.command == "orderbook-replay":
        report = run_orderbook(args.path, args.strategies, args.symbol, provenance=args.provenance,
                               capital=args.capital, commission_per_lot=args.commission_per_lot,
                               slippage_ticks=args.slippage_ticks)
        registry_path = args.registry or str(Path(args.out_dir) / "registry.sqlite3")
        written = write_report(report, args.out_dir, registry_path=registry_path)
        print(json.dumps({"reports": [str(p) for p in written], "data_classification": report["data_source"]["kind"]}, indent=2)); return 0
    return 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        raise SystemExit(130)
    except (ValueError, FileNotFoundError, NSEMCPError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2)
