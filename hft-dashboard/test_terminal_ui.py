from __future__ import annotations

import io
import json
import os
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from rich.console import Console

from terminal_artifacts import ArtifactRepository
from terminal_auth import AccountError, AccountStore
from terminal_theme import TerminalCapabilities, detect_capabilities, make_console
from terminal_ui import AppState, handle_key, percent, render


def report_entry(run_id: str = "sample-run") -> dict:
    now = datetime.now().astimezone()
    curve = [
        {"timestamp": f"2026-10-{index + 1:02d}T00:00:00+00:00",
         "equity": 100000 + index * 10, "drawdown": -index / 100,
         "close": 2500 + index, "shares": 1, "cash": 97500}
        for index in range(52)
    ]
    record = {
        "symbol": "RELIANCE",
        "strategy": "tsmom",
        "metrics": {"total_return_pct": -0.573333, "max_drawdown_pct": -9.709341,
                    "trade_fills": 4, "initial_equity": 100000, "final_equity": 99426.6674},
        "equity_curve": curve,
        "data_source": {"evaluation_date_range_utc": ["2026-10-05T00:00:00+00:00", "2026-12-18T00:00:00+00:00"],
                        "path": "", "sha256": ""},
        "data_validation": {"status": "approved_with_findings"},
        "parameters": {"lookback": 20},
        "costs": {"fee_bps_per_side": 10, "slippage_bps_per_side": 5},
    }
    return {"run_id": run_id, "record": record, "metrics": record["metrics"],
            "timestamp": now, "json_path": Path(f"{run_id}.json"),
            "html_path": Path(f"{run_id}.html"), "input_integrity": "input hash matches",
            "status": "JSON + HTML", "mtime": now.timestamp()}


class TerminalAuthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = AccountStore(Path(self.temp.name) / "accounts.json")

    def tearDown(self):
        self.temp.cleanup()

    def test_username_and_password_validation(self):
        for username in ("ab", "x" * 33, "bad name", "bad!", "\x1b[31mred"):
            with self.subTest(username=username), self.assertRaises(AccountError):
                self.store.register(username, "a long password 123", "a long password 123")
        with self.assertRaises(AccountError):
            self.store.register("valid_user", "short", "short")
        with self.assertRaises(AccountError):
            self.store.register("valid_user", "long password 123", "different password")

    def test_password_hash_is_salted_and_login_works(self):
        self.store.register("vishy", "correct horse 123", "correct horse 123")
        saved = json.loads(self.store.path.read_text(encoding="utf-8"))["vishy"]
        self.assertNotEqual(saved["password_hash"], "correct horse 123")
        self.assertEqual(self.store.authenticate("VISHY", "correct horse 123"), "vishy")
        with self.assertRaises(AccountError):
            self.store.authenticate("vishy", "incorrect password")

    def test_q_is_text_inside_login_modal(self):
        state = AppState(mode="login", fields=["", ""])
        handle_key(state, "q", self.store)
        handle_key(state, "Q", self.store)
        self.assertEqual(state.fields[0], "qQ")
        self.assertTrue(state.running)


    def test_form_limits_and_rejects_control_input(self):
        state = AppState(mode="register", fields=["", "", ""])
        for _ in range(40):
            handle_key(state, "q", self.store)
        handle_key(state, " ", self.store)
        self.assertEqual(len(state.fields[0]), 32)
        self.assertNotIn(" ", state.fields[0])
        state.focus = 1
        for _ in range(140):
            handle_key(state, "x", self.store)
        self.assertEqual(len(state.fields[1]), 128)

    def test_register_modal_escape_wipes_secret_fields(self):
        state = AppState(mode="register", fields=["", "secret password", "secret password"])
        handle_key(state, "q", self.store)
        self.assertEqual(state.fields[0], "q")
        handle_key(state, "ESC", self.store)
        self.assertEqual(state.mode, "dashboard")
        self.assertEqual(state.fields, [])
        self.assertTrue(state.running)

    def test_registration_and_login_submit_from_modal(self):
        state = AppState(mode="register", fields=["", "", ""])
        for char in "vishy":
            handle_key(state, char, self.store)
        handle_key(state, "TAB", self.store)
        for char in "correct horse 123":
            handle_key(state, char, self.store)
        handle_key(state, "TAB", self.store)
        for char in "correct horse 123":
            handle_key(state, char, self.store)
        handle_key(state, "ENTER", self.store)
        self.assertEqual(state.username, "vishy")
        self.assertEqual(state.fields, [])

        state.username = None
        state.mode = "login"
        state.prior_mode = "dashboard"
        state.fields = ["", ""]
        for char in "vishy":
            handle_key(state, char, self.store)
        handle_key(state, "TAB", self.store)
        for char in "correct horse 123":
            handle_key(state, char, self.store)
        handle_key(state, "ENTER", self.store)
        self.assertEqual(state.username, "vishy")

    def test_logged_in_footer_hides_auth_actions(self):
        state = AppState(username="vishy")
        console = make_console(file=io.StringIO(), width=120, height=30, record=True,
                               capabilities=TerminalCapabilities(None, "monochrome", True))
        console.print(render(state, console))
        footer = console.export_text()
        self.assertIn("Logout", footer)
        self.assertNotIn("Register", footer)
        self.assertNotIn("Login", footer)


class CustomStrategyTerminalTests(unittest.TestCase):
    def test_strategy_menu_renders_import_and_builder_actions(self):
        state = AppState(mode="research_strategy", dataset_path=Path("bars.csv"),
                         research_symbol="TEST")
        console = make_console(file=io.StringIO(), width=100, height=30,
                               capabilities=TerminalCapabilities(None, "monochrome", True))
        console.print(render(state, console))
        text = console.file.getvalue()
        self.assertIn("trusted Python", text)
        self.assertIn("builds rules", text)

    def test_strategy_import_can_be_cancelled(self):
        state = AppState(mode="strategy_import_path", fields=["draft.py"])
        handle_key(state, "ESC", AccountStore(Path(tempfile.gettempdir()) / "unused-accounts.json"))
        self.assertEqual(state.mode, "research_strategy")
        self.assertEqual(state.fields, [])

    def test_strategy_import_error_keeps_prompt_open(self):
        state = AppState(mode="strategy_import_path", fields=["missing.py"])
        with patch("terminal_ui._run_research_cli", return_value=(2, "Choose an existing Python .py strategy file")):
            handle_key(state, "ENTER", AccountStore(Path(tempfile.gettempdir()) / "unused-accounts.json"))
        self.assertEqual(state.mode, "strategy_import_path")
        self.assertIn("existing Python", state.status)

    def test_strategy_import_success_selects_registered_plugin(self):
        state = AppState(mode="strategy_import_path", fields=["C:\\mine\\strategy.py"])
        responses = [(0, json.dumps({"id": "custom-python-strategy", "name": "strategy"})), (0, "[]")]
        with patch("terminal_ui._run_research_cli", side_effect=responses):
            handle_key(state, "ENTER", AccountStore(Path(tempfile.gettempdir()) / "unused-accounts.json"))
        self.assertEqual(state.mode, "research_strategy")
        self.assertEqual(state.research_strategy, "custom-python-strategy")

    def test_builder_cancellation_returns_to_strategy_menu(self):
        state = AppState(mode="strategy_builder", builder_fields=["my", "sma", "14", "<", "30", ">", "50"])
        handle_key(state, "ESC", AccountStore(Path(tempfile.gettempdir()) / "unused-accounts.json"))
        self.assertEqual(state.mode, "research_strategy")
        self.assertEqual(state.builder_fields, [])

    def test_builder_finishes_and_selects_saved_strategy(self):
        state = AppState(mode="strategy_builder", builder_fields=["my-rsi", "rsi", "14", "<", "30", ">", "50"])
        responses = [(0, json.dumps({"id": "custom-rules-my-rsi", "name": "my-rsi"})), (0, "[]")]
        with patch("terminal_ui._run_research_cli", side_effect=responses):
            for _ in range(7):
                handle_key(state, "ENTER", AccountStore(Path(tempfile.gettempdir()) / "unused-accounts.json"))
        self.assertEqual(state.mode, "research_strategy")
        self.assertEqual(state.research_strategy, "custom-rules-my-rsi")
        self.assertEqual(state.status_kind, "positive")

    def test_arrow_keys_select_custom_strategy(self):
        state = AppState(mode="research_strategy", strategy_menu=[{"id": "custom-rules-user", "name": "user", "kind": "rules"}])
        handle_key(state, "DOWN", AccountStore(Path(tempfile.gettempdir()) / "unused-accounts.json"))
        self.assertEqual(state.research_strategy, "custom-rules-user")
        handle_key(state, "UP", AccountStore(Path(tempfile.gettempdir()) / "unused-accounts.json"))
        self.assertEqual(state.research_strategy, "tsmom")


class ArtifactTests(unittest.TestCase):
    def test_pair_sort_corrupt_and_html_only(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "run_a.html").write_text("<html/>", encoding="utf-8")
            (folder / "run_a.json").write_text(json.dumps({"symbol": "RIL", "strategy": "tsmom",
                "metrics": {"total_return_pct": -0.57, "max_drawdown_pct": -9.7, "trade_fills": 4}}), encoding="utf-8")
            (folder / "run_b.html").write_text("<html/>", encoding="utf-8")
            (folder / "run_c.json").write_text("not json", encoding="utf-8")
            runs = ArtifactRepository(folder).scan()
            by_id = {item["run_id"]: item for item in runs}
            self.assertEqual(by_id["run_a"]["status"], "JSON + HTML")
            self.assertEqual(by_id["run_b"]["status"], "HTML only")
            self.assertEqual(by_id["run_c"]["status"], "parse error")

    def test_artifacts_sort_by_second_level_timestamp(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            for run_id, seconds in (("older", 1), ("newer", 5)):
                path = folder / f"{run_id}.json"
                path.write_text(json.dumps({"metrics": {}}), encoding="utf-8")
                stamp = time.time() - 20 + seconds
                os.utime(path, (stamp, stamp))
            runs = ArtifactRepository(folder).scan()
            self.assertEqual([run["run_id"] for run in runs], ["newer", "older"])

    def test_viewport_layouts_and_too_small_terminal(self):
        state = AppState(artifacts=[report_entry()], known_run_ids={"sample-run"})
        for width, height in ((80, 24), (120, 30), (160, 40), (50, 15)):
            with self.subTest(size=(width, height)):
                output = io.StringIO()
                console = make_console(file=output, width=width, height=height,
                                      capabilities=TerminalCapabilities(None, "monochrome", True))
                console.print(render(state, console))
                text = output.getvalue()
                self.assertTrue(text)
                self.assertLessEqual(len(text.splitlines()), height)
                self.assertIn("EXCHEQUER", text)
                if (width, height) == (50, 15):
                    self.assertIn("Resize terminal", text)
                else:
                    self.assertIn("-0.57%", text)
                    self.assertIn("RISK & EQUITY TELEMETRY", text)

    def test_history_inspector_and_about_layouts_render(self):
        for mode in ("history", "about"):
            state = AppState(mode=mode, artifacts=[report_entry()])
            output = io.StringIO()
            console = make_console(file=output, width=80, height=24,
                                   capabilities=TerminalCapabilities(None, "monochrome", True))
            console.print(render(state, console))
            self.assertIn("EXCHEQUER", output.getvalue())
            self.assertNotIn("Traceback", output.getvalue())
            self.assertLessEqual(len(output.getvalue().splitlines()), 24)

    def test_malformed_optional_report_fields_do_not_crash_dashboard(self):
        entry = report_entry("malformed")
        entry["record"] = {"metrics": "invalid", "equity_curve": [None, {"equity": "NaN"}],
                           "data_source": [], "data_validation": []}
        entry["metrics"] = "invalid"
        state = AppState(artifacts=[entry])
        output = io.StringIO()
        console = make_console(file=output, width=80, height=24,
                               capabilities=TerminalCapabilities(None, "monochrome", True))
        console.print(render(state, console))
        self.assertIn("LATEST RUN", output.getvalue())
        self.assertIn("No time-series data", output.getvalue())

    def test_password_is_not_rendered_in_modal(self):
        state = AppState(mode="login", fields=["vishy", "do not display this"], focus=1)
        output = io.StringIO()
        console = make_console(file=output, width=80, height=24,
                               capabilities=TerminalCapabilities(None, "monochrome", True))
        console.print(render(state, console))
        self.assertNotIn("do not display this", output.getvalue())
        self.assertIn("chars", output.getvalue())

    def test_percent_rounding(self):
        self.assertEqual(percent(-0.573333), "-0.57%")
        self.assertEqual(percent(-9.709341), "-9.71%")
        self.assertEqual(percent(1.234), "+1.23%")
        self.assertEqual(percent(None), "—")


class ThemeTests(unittest.TestCase):
    def test_detects_no_color_truecolor_and_256_color(self):
        self.assertTrue(detect_capabilities({"NO_COLOR": "1", "WT_SESSION": "x"}, True).no_color)
        self.assertEqual(detect_capabilities({"WT_SESSION": "x"}, True).color_system, "truecolor")
        self.assertEqual(detect_capabilities({"TERM": "xterm-256color"}, True).color_system, "256")
        fallback = detect_capabilities({"TERM": "xterm"}, True).color_system
        self.assertEqual(fallback, "256" if os.name == "nt" else "standard")

    def test_no_color_console_emits_no_ansi_sequences(self):
        output = io.StringIO()
        console = make_console(file=output, force_terminal=True,
                               capabilities=TerminalCapabilities(None, "monochrome", True))
        console.print("[brand]EXCHEQUER[/] [warning.pill]OFFLINE[/]")
        self.assertNotIn("\x1b[", output.getvalue())

    def test_color_console_emits_ansi_sequences(self):
        output = io.StringIO()
        console = make_console(file=output, force_terminal=True,
                               capabilities=TerminalCapabilities("truecolor", "TrueColor", False))
        console.print("[brand]EXCHEQUER[/]")
        self.assertIn("\x1b[", output.getvalue())


if __name__ == "__main__":
    unittest.main()
