"""Offline acceptance checks for the local research platform (python -m unittest discover)."""
import tempfile
import unittest
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from contextlib import redirect_stdout
from io import StringIO

from research_platform.core import backtest, import_candles, load_candles, write_report
from research_platform.corporate_actions import adjust_candles
from research_platform.nse_mcp import NSEMCP, arguments_for, find_observed_at, freshness, quote_freshness
from research_platform.nse_mcp import NSE_HISTORY_ENDPOINT, NSE_QUOTE_ENDPOINT
from research_platform.orderbook import run_orderbook
from research_platform.registry import list_experiments, verify_registry
from research_platform.validation import validate_market_data
from research_cli import main as cli_main


class OfflineResearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.df = pd.DataFrame({
            "timestamp": pd.date_range("2024-01-01", periods=6, freq="B", tz="UTC"),
            "open": [100, 100, 100, 100, 100, 100], "high": [106] * 6,
            "low": [98] * 6, "close": [100, 99, 98, 101, 103, 104], "volume": [1000] * 6,
        })
        self.path = self.root / "bars.csv"
        self.df.to_csv(self.path, index=False)

    def tearDown(self):
        self.temp.cleanup()

    def test_csv_load_reports_duplicates_and_gaps(self):
        df = pd.concat([self.df.iloc[:2], self.df.iloc[[1]], self.df.iloc[2:]])
        df.to_csv(self.path, index=False)
        loaded, info = load_candles(self.path)
        self.assertEqual(len(loaded), 6)
        self.assertEqual(info["duplicates_removed"], 1)
        self.df.drop(index=2).to_csv(self.path, index=False)
        _, gap_info = load_candles(self.path)
        self.assertTrue(gap_info["large_time_gap_starts_utc"])

    def test_verified_provenance_survives_import_and_hash_mismatch_downgrades(self):
        import json
        digest = __import__("hashlib").sha256(self.path.read_bytes()).hexdigest()
        self.path.with_suffix(".csv.provenance.json").write_text(json.dumps({"kind": "official_nse_daily_history", "sha256": digest}))
        imported = self.root / "normalized.csv"
        import_candles(self.path, imported, "TEST")
        _, provenance = load_candles(imported)
        self.assertEqual(provenance["kind"], "official_nse_daily_history")
        with imported.open("a", encoding="utf-8") as handle:
            handle.write("\n")
        _, changed = load_candles(imported)
        self.assertEqual(changed["kind"], "local_import")
        self.assertIn("hash", changed["provenance_warning"])

    def test_missing_field_and_bad_ohlc_are_rejected(self):
        self.df.drop(columns=["volume"]).to_csv(self.path, index=False)
        with self.assertRaisesRegex(ValueError, "Missing required"):
            load_candles(self.path)
        self.df.loc[0, "high"] = 50
        self.df.to_csv(self.path, index=False)
        with self.assertRaisesRegex(ValueError, "OHLC bounds"):
            load_candles(self.path)

    def test_next_bar_fill_and_costs_are_recorded(self):
        df = self.df.copy()
        df["close"] = [100, 100, 90, 100, 100, 100]
        params = {"window": 3, "deviations": 0.5}
        result = backtest(df, "mean-reversion", params, symbol="TEST", fee_bps=10, slippage_bps=5)
        entries = [t for t in result["trades"] if t["side"] == "BUY"]
        if entries:
            self.assertGreater(pd.Timestamp(entries[0]["timestamp"]), pd.Timestamp(entries[0]["signal_timestamp"]))
            self.assertIn("signal_timestamp", entries[0])
            self.assertGreater(entries[0]["fee"], 0)
        self.assertTrue(result["assumptions"]["fill_at_next_candle_open"])

    def test_end_of_data_liquidation_is_explicit(self):
        df = self.df.iloc[:4].copy()
        df["close"] = [100, 101, 102, 103]
        result = backtest(df, "tsmom", {"lookback": 1}, symbol="TEST")
        exits = [trade for trade in result["trades"] if trade["side"] == "END_OF_DATA_EXIT"]
        self.assertEqual(len(exits), 1)
        self.assertEqual(exits[0]["reason"], "end_of_data")
        self.assertEqual(result["equity_curve"][-1]["shares"], 0)

    def test_runs_and_reports_are_deterministic(self):
        a = backtest(self.df, "tsmom", {"lookback": 1}, symbol="TEST")
        b = backtest(self.df, "tsmom", {"lookback": 1}, symbol="TEST")
        paths_a = write_report(a, self.root / "a")
        paths_b = write_report(b, self.root / "b")
        self.assertEqual(paths_a[0].read_bytes(), paths_b[0].read_bytes())
        self.assertEqual(paths_a[1].read_bytes(), paths_b[1].read_bytes())

    def test_cli_backtest_writes_reports_to_requested_directory(self):
        output = self.root / "cli-runs"
        with redirect_stdout(StringIO()):
            code = cli_main(["backtest", str(self.path), "--symbol", "TEST", "--strategy", "tsmom",
                             "--params", '{"lookback":1}', "--out-dir", str(output)])
        self.assertEqual(code, 0)
        self.assertEqual(len(list(output.glob("*.json"))), 1)
        self.assertEqual(len(list(output.glob("*.html"))), 1)

    def test_cli_registers_hashed_experiment_and_detects_changed_inputs(self):
        import hashlib
        output = self.root / "registered-runs"
        with redirect_stdout(StringIO()):
            code = cli_main(["backtest", str(self.path), "--symbol", "TEST", "--strategy", "tsmom",
                             "--params", '{"lookback":1}', "--out-dir", str(output)])
        self.assertEqual(code, 0)

        report_path = next(output.glob("*.json"))
        record = json.loads(report_path.read_text(encoding="utf-8"))
        ledger_path = output / "registry.sqlite3"
        self.assertEqual(len(record["experiment"]["id"]), 64)
        self.assertEqual(record["experiment"]["manifest"]["data"]["sha256"],
                         hashlib.sha256(self.path.read_bytes()).hexdigest())
        entries = list_experiments(ledger_path)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["experiment_id"], record["experiment"]["id"])
        self.assertTrue(verify_registry(ledger_path)["valid"])

        connection = sqlite3.connect(ledger_path)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("UPDATE experiment_ledger SET report_sha256 = 'tampered'")
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("DELETE FROM experiment_ledger")
        finally:
            connection.close()

        with self.path.open("a", encoding="utf-8") as handle:
            handle.write("\n")
        verification = verify_registry(ledger_path)
        self.assertFalse(verification["valid"])
        self.assertIn("source data hash mismatch", " ".join(verification["problems"]))

    def test_calendar_ignores_exchange_closures_but_flags_missing_sessions(self):
        days = pd.to_datetime(["2024-01-24", "2024-01-25", "2024-01-29", "2024-01-30"], utc=True)
        frame = pd.DataFrame({"timestamp": days, "open": [100] * 4, "high": [101] * 4,
                              "low": [99] * 4, "close": [100] * 4, "volume": [1000] * 4})
        source = {"sha256": "a" * 64, "duplicates_removed": 0}
        result = validate_market_data(frame, source)
        self.assertFalse(result["requires_review"], result["findings"])

        missing = frame[frame.timestamp.dt.day != 29].reset_index(drop=True)
        result = validate_market_data(missing, source)
        finding = next(item for item in result["findings"] if item["code"] == "missing_trading_sessions")
        self.assertEqual(finding["dates"], ["2024-01-29"])

        holiday = pd.concat([frame, pd.DataFrame({"timestamp": [pd.Timestamp("2024-01-26", tz="UTC")],
            "open": [100], "high": [101], "low": [99], "close": [100], "volume": [1000]})], ignore_index=True)
        result = validate_market_data(holiday, source)
        self.assertIn("observation_on_closed_session", [item["code"] for item in result["findings"]])

    def test_robust_detector_flags_flash_move_and_volume_spike(self):
        timestamps = pd.DatetimeIndex([d for d in pd.date_range("2024-02-01", periods=26, freq="B", tz="UTC")
                                       if d.date().isoformat() != "2024-02-26"][:25])
        closes = [100.0] * 24 + [90.0]
        frame = pd.DataFrame({"timestamp": timestamps, "open": closes, "high": closes,
                              "low": closes, "close": closes, "volume": [1000] * 24 + [10000]})
        result = validate_market_data(frame, {"sha256": "b" * 64, "duplicates_removed": 0})
        codes = {item["code"] for item in result["findings"]}
        self.assertIn("extreme_price_return", codes)
        self.assertIn("extreme_volume", codes)
        self.assertTrue(result["requires_review"])

    def test_corporate_actions_adjust_prices_and_share_volume_without_mutating_raw(self):
        import json
        raw = self.df.copy()
        action_file = self.root / "actions.csv"
        pd.DataFrame([{"symbol": "TEST", "ex_date": "2024-01-04", "type": "split", "value": 2}]).to_csv(action_file, index=False)
        adjusted, info = adjust_candles(raw, action_file, "TEST")
        self.assertEqual(adjusted.close.iloc[0], raw.close.iloc[0] / 2)
        self.assertEqual(adjusted.volume.iloc[0], raw.volume.iloc[0] * 2)
        self.assertEqual(adjusted.close.iloc[-1], raw.close.iloc[-1])
        self.assertEqual(raw.close.iloc[0], self.df.close.iloc[0])
        self.assertEqual(info["status"], "adjusted")
        validation = validate_market_data(adjusted, {"sha256": "c" * 64, "duplicates_removed": 0},
                                          corporate_actions=info)
        self.assertEqual(validation["status"], "passed")

    def test_registry_records_and_checks_corporate_action_input_hash(self):
        import hashlib
        action_file = self.root / "actions.csv"
        pd.DataFrame([{"symbol": "TEST", "ex_date": "2024-01-04", "type": "split", "value": 2}]).to_csv(action_file, index=False)
        output = self.root / "adjusted-runs"
        with redirect_stdout(StringIO()):
            code = cli_main(["backtest", str(self.path), "--symbol", "TEST", "--strategy", "tsmom",
                             "--params", '{"lookback":1}', "--corporate-actions", str(action_file),
                             "--out-dir", str(output)])
        self.assertEqual(code, 0)
        record = json.loads(next(output.glob("*.json")).read_text(encoding="utf-8"))
        self.assertEqual(record["corporate_actions"]["input_sha256"], hashlib.sha256(action_file.read_bytes()).hexdigest())
        ledger = output / "registry.sqlite3"
        self.assertTrue(verify_registry(ledger)["valid"])
        action_file.write_text(action_file.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        result = verify_registry(ledger)
        self.assertFalse(result["valid"])
        self.assertIn("corporate-action file hash mismatch", " ".join(result["problems"]))

    def test_cli_blocks_flagged_data_until_same_hash_is_approved(self):
        import hashlib
        timestamps = pd.DatetimeIndex([d for d in pd.date_range("2024-02-01", periods=26, freq="B", tz="UTC")
                                       if d.date().isoformat() != "2024-02-26"][:25])
        closes = [100.0] * 24 + [90.0]
        flagged = self.root / "flash.csv"
        pd.DataFrame({"timestamp": timestamps, "open": closes, "high": closes,
                      "low": closes, "close": closes, "volume": [1000] * 24 + [10000]}).to_csv(flagged, index=False)
        digest = hashlib.sha256(flagged.read_bytes()).hexdigest()
        output = self.root / "approved-runs"
        with redirect_stdout(StringIO()) as validation_output:
            self.assertEqual(cli_main(["validate", str(flagged), "--symbol", "TEST"]), 1)
        validation_record = json.loads(validation_output.getvalue())
        review_hash = validation_record["validation"]["review_context_sha256"]
        command = ["backtest", str(flagged), "--symbol", "TEST", "--strategy", "tsmom",
                   "--params", '{"lookback":1}', "--out-dir", str(output)]
        with self.assertRaisesRegex(ValueError, "Data review is required"):
            cli_main(command)
        with redirect_stdout(StringIO()):
            self.assertEqual(cli_main(command + ["--approve-data-hash", digest,
                                                  "--approve-validation-hash", review_hash,
                                                  "--approval-note", "Reviewed synthetic test shock"]), 0)
        record = json.loads(next(output.glob("*.json")).read_text(encoding="utf-8"))
        self.assertEqual(record["data_validation"]["approval"]["approved_dataset_sha256"], digest)
        self.assertEqual(record["data_validation"]["approval"]["approved_review_context_sha256"], review_hash)
        self.assertIn("extreme_price_return", [f["code"] for f in record["data_validation"]["findings"]])

    def test_quote_freshness_never_fabricates_timestamp(self):
        self.assertEqual(freshness(None)["status"], "unavailable")
        self.assertEqual(find_observed_at({"quote": {"lastUpdated": "2024-01-01T00:00:00Z"}}), "2024-01-01T00:00:00+00:00")
        sample = {"updatedAt": "2026-12-15T01:22:27.290947785Z",
                  "stock": {"latestTimestamp": "2026-12-14 16:00:27"}}
        result = quote_freshness(sample)
        self.assertEqual(result["market_data"]["observed_at_utc"], "2026-12-14T10:30:27+00:00")
        self.assertEqual(result["market_data"]["status"], "stale")
        self.assertIn("response", result)

    def test_mcp_tool_arguments_follow_discovered_schema(self):
        tool = {"name": "history", "inputSchema": {"properties": {"symbol": {}, "months": {}, "endDate": {}}, "required": ["symbol"]}}
        self.assertEqual(arguments_for(tool, symbol="SBIN", months=2, end_date="2024-01-01"),
                         {"symbol": "SBIN", "months": 2, "endDate": "2024-01-01"})
        required_end = {"name": "get_stock_history", "inputSchema": {"properties": {"symbol": {}, "months": {}, "endDate": {}}, "required": ["symbol", "months", "endDate"]}}
        args = arguments_for(required_end, symbol="RELIANCE", months=1)
        self.assertRegex(args["endDate"], r"^\d{4}-\d{2}-\d{2}$")

    def test_mcp_http_transport_handshake_and_tool_call_offline(self):
        import research_platform.nse_mcp as module
        responses = [
            (b'{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2024-11-05"}}', {"MCP-Session-Id": "offline-session"}),
            (b"", {}),
            (b'{"jsonrpc":"2.0","id":2,"result":{"tools":[{"name":"cm_get_stock_quote","inputSchema":{"properties":{"symbol":{"type":"string"}},"required":["symbol"]}}]}}', {}),
            (b'{"jsonrpc":"2.0","id":3,"result":{"content":[{"type":"text","text":"{\\"lastPrice\\":100}"}]}}', {}),
        ]
        seen = []

        class Response:
            def __init__(self, body, headers): self.body, self.headers = body, headers
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def read(self): return self.body

        def fake_urlopen(request, timeout):
            seen.append(request)
            body, headers = responses.pop(0)
            return Response(body, headers)

        client = NSEMCP()
        with patch.object(module.urllib.request, "urlopen", side_effect=fake_urlopen):
            client.connect()
            tool_list = client.tools()
            quote = client.call("cm_get_stock_quote", {"symbol": "SBIN"})
        self.assertEqual(tool_list[0]["name"], "cm_get_stock_quote")
        self.assertEqual(quote, {"lastPrice": 100})
        self.assertEqual(seen[2].get_header("Mcp-protocol-version"), "2024-11-05")
        self.assertEqual(seen[2].get_header("Mcp-session-id"), "offline-session")

    def test_quote_and_history_cli_paths_with_offline_provider_fixture(self):
        import research_cli
        class FakeProvider:
            endpoint_used = None
            def __init__(self, endpoint=NSE_QUOTE_ENDPOINT): self.endpoint = endpoint; FakeProvider.endpoint_used = endpoint
            def connect(self): pass
            def tools(self):
                return [
                    {"name": "cm_get_stock_quote", "description": "stock quote", "inputSchema": {"properties": {"symbol": {}}, "required": ["symbol"]}},
                    {"name": "get_stock_history", "description": "stock history", "inputSchema": {"properties": {"symbol": {}, "months": {}}, "required": ["symbol", "months"]}},
                ]
            def call(self, name, args):
                if "quote" in name:
                    return {"updatedAt": datetime.now(timezone.utc).isoformat(), "lastPrice": 100}
                return [
                    {"CH_TIMESTAMP": "2024-01-01", "CH_OPENING_PRICE": 100, "CH_TRADE_HIGH_PRICE": 102,
                     "CH_TRADE_LOW_PRICE": 98, "CH_CLOSING_PRICE": 101, "CH_TOT_TRADED_QTY": 500},
                    {"CH_TIMESTAMP": "2024-01-02", "CH_OPENING_PRICE": 101, "CH_TRADE_HIGH_PRICE": 103,
                     "CH_TRADE_LOW_PRICE": 100, "CH_CLOSING_PRICE": 102, "CH_TOT_TRADED_QTY": 700},
                ]
        with patch.object(research_cli, "NSEMCP", FakeProvider):
            with redirect_stdout(StringIO()) as quote_output:
                self.assertEqual(research_cli.main(["quote", "TEST"]), 0)
            self.assertIn('"status": "available"', quote_output.getvalue())
            self.assertEqual(FakeProvider.endpoint_used, NSE_QUOTE_ENDPOINT)
            history_path = self.root / "nse.csv"
            with redirect_stdout(StringIO()):
                self.assertEqual(research_cli.main(["history", "TEST", "--out", str(history_path)]), 0)
            self.assertEqual(FakeProvider.endpoint_used, NSE_HISTORY_ENDPOINT)
        history, provenance = load_candles(history_path)
        self.assertEqual(len(history), 2)
        self.assertEqual(provenance["kind"], "official_nse_daily_history")

    def test_synthetic_orderbook_is_labeled_and_requires_explicit_file(self):
        ob_path = self.root / "depth.csv"
        pd.DataFrame({"timestamp": pd.date_range("2024-01-01", periods=4, freq="s"),
                      "bid": [100] * 4, "ask": [100.05] * 4, "bid_size_l0": [100] * 4,
                      "ask_size_l0": [100] * 4, "trade_price": [100] * 4,
                      "trade_size": [10] * 4, "volume": [10] * 4, "regime": ["real_data"] * 4}).to_csv(ob_path, index=False)
        result = run_orderbook(ob_path, ["LES"], "TEST", provenance="unknown")
        self.assertEqual(result["data_source"]["kind"], "synthetic_orderbook_shaped")
        self.assertTrue(result["results"][0]["equity_curve"])
        with self.assertRaises(FileNotFoundError):
            run_orderbook(self.root / "missing.parquet", ["RCP"], "TEST", provenance="unknown")


if __name__ == "__main__":
    unittest.main()
