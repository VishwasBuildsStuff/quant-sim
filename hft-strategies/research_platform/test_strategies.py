"""Tests for built-in and custom candle strategy contracts."""
from __future__ import annotations

import json
from contextlib import redirect_stdout
from io import StringIO
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

import research_platform.strategies as strategies
from research_platform.core import backtest, write_report
from research_cli import main as cli_main


class StrategyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.python_root = root / "python"
        self.rule_root = root / "rules"
        self.patches = [patch.object(strategies, "PYTHON_ROOT", self.python_root),
                        patch.object(strategies, "RULE_ROOT", self.rule_root)]
        for active in self.patches:
            active.start()
        self.addCleanup(self.cleanup)
        self.frame = pd.DataFrame({
            "timestamp": pd.date_range("2024-01-01", periods=40, freq="B", tz="UTC"),
            "open": [float(x + 10) for x in range(40)],
            "high": [float(x + 11) for x in range(40)],
            "low": [float(x + 9) for x in range(40)],
            "close": [float(x + 10) for x in range(40)],
            "volume": [1000] * 40,
        })

    def cleanup(self):
        for active in reversed(self.patches):
            active.stop()
        self.temp.cleanup()

    def test_builtin_signal_contract_and_rule_builder_save_reload(self):
        values, _ = strategies.generate_signals(self.frame, "ma-crossover", {"fast": 3, "slow": 6})
        self.assertEqual(len(values), len(self.frame))
        definition = {"name": "RSI dip", "indicator": "rsi", "period": 5,
                      "entry_operator": "<", "entry_value": 35,
                      "exit_operator": ">", "exit_value": 60}
        created = strategies.create_rule_strategy(definition)
        loaded = strategies.strategy_info(created["id"])
        self.assertEqual(loaded["sha256"], created["sha256"])
        positions, info = strategies.generate_signals(self.frame, created["id"], {})
        self.assertEqual(len(positions), len(self.frame))
        self.assertEqual(info["kind"], "rules")

    def test_python_import_checks_interface_and_backtest_records_hash(self):
        plugin = Path(self.temp.name) / "momentum_plugin.py"
        plugin.write_text("def generate_positions(candles, params):\n    return [0] * len(candles)\n", encoding="utf-8")
        registered = strategies.import_python_strategy(plugin, "flat test")
        record = backtest(self.frame, registered["id"], {}, symbol="TEST")
        self.assertEqual(record["strategy_definition"]["sha256"], registered["sha256"])
        json_path, _ = write_report(record, Path(self.temp.name) / "reports")
        saved = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["strategy_definition"]["id"], registered["id"])
        self.assertEqual(saved["experiment"]["manifest"]["strategy_definition"]["sha256"], registered["sha256"])

    def test_cli_backtest_accepts_registered_python_strategy(self):
        plugin = Path(self.temp.name) / "flat_plugin.py"
        plugin.write_text("def generate_positions(candles, params):\n    return [0] * len(candles)\n", encoding="utf-8")
        registered = strategies.import_python_strategy(plugin)
        output_dir = Path(self.temp.name) / "cli-custom-run"
        source = {"kind": "local_import", "sha256": "a" * 64}
        validation = {"status": "valid", "requires_review": False}
        actions = {"method": "none", "status": "raw_prices_unadjusted"}
        with patch("research_cli._prepare_candle_data", return_value=(self.frame, source, validation, actions)):
            with redirect_stdout(StringIO()):
                result = cli_main(["backtest", str(self.temp.name), "--symbol", "TEST", "--strategy",
                                   registered["id"], "--out-dir", str(output_dir)])
        self.assertEqual(result, 0)
        report = json.loads(next(output_dir.glob("*.json")).read_text(encoding="utf-8"))
        self.assertEqual(report["strategy_definition"]["sha256"], registered["sha256"])

    def test_python_file_with_wrong_interface_is_rejected(self):
        plugin = Path(self.temp.name) / "bad_plugin.py"
        plugin.write_text("def run(candles):\n    return []\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "generate_positions"):
            strategies.import_python_strategy(plugin)
        plugin.write_text("def generate_positions(candles):\n    return []\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "accept candles and params"):
            strategies.import_python_strategy(plugin, "bad signature")

    def test_invalid_position_values_and_lengths_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "only be -1, 0, or 1"):
            strategies.validate_positions([0, 2], 2)
        with self.assertRaisesRegex(ValueError, "2 signals for 3 candles"):
            strategies.validate_positions([0, 0], 3)

    def test_python_strategy_invalid_outputs_are_rejected_by_backtest(self):
        invalid = Path(self.temp.name) / "invalid.py"
        invalid.write_text("def generate_positions(candles, params):\n    return [3] * len(candles)\n", encoding="utf-8")
        registered = strategies.import_python_strategy(invalid)
        with self.assertRaisesRegex(ValueError, "only be -1, 0, or 1"):
            backtest(self.frame, registered["id"], {}, symbol="TEST")
        short = Path(self.temp.name) / "short.py"
        short.write_text("def generate_positions(candles, params):\n    return [0]\n", encoding="utf-8")
        registered = strategies.import_python_strategy(short)
        with self.assertRaisesRegex(ValueError, "1 signals for 40 candles"):
            backtest(self.frame, registered["id"], {}, symbol="TEST")

    def test_cli_strategy_template_create_and_list(self):
        template = Path(self.temp.name) / "starter.py"
        with redirect_stdout(StringIO()):
            self.assertEqual(cli_main(["strategy", "template", "--out", str(template)]), 0)
        self.assertIn("generate_positions", template.read_text(encoding="utf-8"))
        definition = {"name": "CLI RSI", "indicator": "rsi", "period": 8,
                      "entry_operator": "<", "entry_value": 30,
                      "exit_operator": ">", "exit_value": 60}
        with redirect_stdout(StringIO()):
            self.assertEqual(cli_main(["strategy", "create", "--definition", json.dumps(definition)]), 0)
            listing = StringIO()
            with redirect_stdout(listing):
                self.assertEqual(cli_main(["strategy", "list"]), 0)
        self.assertIn("custom-rules-cli-rsi", listing.getvalue())

    def test_rule_builder_rejects_invalid_indicator_and_operator(self):
        with self.assertRaisesRegex(ValueError, "Indicator must be"):
            strategies.create_rule_strategy({"name": "bad", "indicator": "unknown", "period": 5,
                                             "entry_operator": ">", "entry_value": 1,
                                             "exit_operator": "<", "exit_value": 0})
        with self.assertRaisesRegex(ValueError, "operators"):
            strategies.create_rule_strategy({"name": "bad op", "indicator": "sma", "period": 5,
                                             "entry_operator": "==", "entry_value": 1,
                                             "exit_operator": "<", "exit_value": 0})


if __name__ == "__main__":
    unittest.main()
