"""Treasury Obsidian terminal screens, state machine, and keyboard event loop."""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from rich import box
from rich.align import Align
from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from terminal_artifacts import ArtifactRepository
from terminal_auth import AccountError, AccountStore, USERNAME_RE, MAX_PASSWORD_LENGTH
from terminal_theme import CAPABILITIES, make_console

PROJECT_ROOT = Path(__file__).resolve().parents[1]
REPORTS_DIR = PROJECT_ROOT / "research_runs"
BAR = "━"
SPARK = "▁▂▃▄▅▆▇█"


@dataclass
class AppState:
    mode: str = "dashboard"
    prior_mode: str = "dashboard"
    username: str | None = None
    fields: list[str] = field(default_factory=list)
    focus: int = 0
    status: str = "Ready · local report watch (1s scan)"
    status_kind: str = "label"
    status_until: float = 0.0
    artifacts: list[dict] = field(default_factory=list)
    artifact_signature: tuple = ()
    known_run_ids: set[str] = field(default_factory=set)
    selection: int = 0
    last_scan: float = 0.0
    running: bool = True
    datasets: list[Path] = field(default_factory=list)
    dataset_index: int = 0
    dataset_path: Path | None = None
    research_symbol: str = ""
    research_validation: dict = field(default_factory=dict)
    research_action: str = "compare"
    research_strategy: str = "tsmom"
    research_params: str = '{"lookback":20}'
    strategy_menu: list[dict] = field(default_factory=list)
    research_output: str = ""
    research_success: bool = False
    research_return_mode: str = "research"
    builder_fields: list[str] = field(default_factory=list)

    @property
    def selection_id(self) -> str | None:
        if not self.artifacts:
            return None
        index = min(max(self.selection, 0), len(self.artifacts) - 1)
        return self.artifacts[index].get("run_id")


def notify(state: AppState, message: str, kind: str = "label", seconds: float = 4.5) -> None:
    state.status, state.status_kind = message, kind
    state.status_until = time.monotonic() + seconds if seconds else 0.0


def short_path(value: str, width: int) -> str:
    if len(value) <= width:
        return value
    left = max(5, (width - 1) // 2)
    return value[:left] + "…" + value[-max(4, width - left - 1):]


def as_mapping(value) -> dict:
    return value if isinstance(value, dict) else {}


def finite_number(value) -> float | None:
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def percent(value) -> str:
    number = finite_number(value)
    if number is None:
        return "—"
    return f"{number:+.2f}%" if number > 0 else f"{number:.2f}%"


# Kept as a descriptive alias for callers/tests that used the earlier name.
pretty_percent = percent


def semantic_style(value, drawdown: bool = False) -> str:
    number = finite_number(value)
    if number is None or number == 0:
        return "value"
    return "negative" if number < 0 or drawdown else "positive"


def frame(title: str, renderable, *, focused: bool = False, fill: str = "bg_surface") -> Panel:
    return Panel(renderable, title=Text(title, style="heading"), box=box.SQUARE,
                 border_style="border_focus" if focused else "border_subtle",
                 style=fill, padding=(0, 1))


def key_label(key: str, label: str, active: bool = False) -> Text:
    text = Text()
    text.append(f"[{key}]", style="brass.bold")
    text.append(f" {label}", style="accent_brass" if active else "text_secondary")
    return text


def header(state: AppState) -> Text:
    crumb = {"dashboard": "DASHBOARD", "history": "HISTORY", "about": "ABOUT"}.get(state.mode, "ACCOUNT")
    line = Text()
    line.append("EXCHEQUER ◆", style="brand")
    line.append(f"  QUANT RESEARCH TERMINAL · {crumb}", style="text_secondary")
    line.append("  ")
    line.append(state.username or "GUEST", style="text_primary")
    line.append("  ")
    line.append(" SIM • OFFLINE ", style="warning.pill")
    now = datetime.now().astimezone()
    zone = now.tzname() or "LOCAL"
    if zone == "India Standard Time":
        zone = "IST"
    line.append("  " + now.strftime("%a %d %b %Y · %H:%M ") + zone, style="text_secondary")
    return line


def compact_header(state: AppState) -> Text:
    crumb = {"dashboard": "DASHBOARD", "history": "HISTORY", "about": "ABOUT"}.get(state.mode, "ACCOUNT")
    line = Text()
    line.append("EXCHEQUER ◆", style="brand")
    line.append(f"  {crumb}  ·  {state.username or 'GUEST'}", style="text_primary")
    line.append("  OFFLINE", style="warning.pill")
    now = datetime.now().astimezone()
    zone = "IST" if now.tzname() == "India Standard Time" else (now.tzname() or "LOCAL")
    line.append("  " + now.strftime("%H:%M ") + zone, style="text_secondary")
    return line


def hero_kpis(entry: dict, compact: bool = False):
    record = as_mapping(entry.get("record"))
    metrics = as_mapping(record.get("metrics"))
    source = as_mapping(record.get("data_source"))
    dates = source.get("evaluation_date_range_utc") or source.get("date_range_utc") or []
    if not isinstance(dates, (list, tuple)):
        dates = []
    period, span = "—", ""
    if len(dates) == 2 and all(isinstance(date, str) for date in dates):
        period = f"{dates[0][:10]} → {dates[1][:10]}"
        try:
            span = f"{(datetime.fromisoformat(dates[1][:10]) - datetime.fromisoformat(dates[0][:10])).days} calendar days"
            if compact:
                start = datetime.fromisoformat(dates[0][:10]).strftime("%d %b")
                end = datetime.fromisoformat(dates[1][:10]).strftime("%d %b")
                period = f"{start}–{end}"
        except ValueError:
            pass
    cells = [
        ("RETURN", percent(metrics.get("total_return_pct")), semantic_style(metrics.get("total_return_pct")), "Net result"),
        ("MAX DRAWDOWN", percent(metrics.get("max_drawdown_pct")), "negative", "Peak to trough"),
        ("FILLS", str(metrics.get("trade_fills", "—")), "value", "Recorded fills"),
        ("DATA WINDOW", period, "value", span),
        ("ARTIFACT", entry["run_id"][:8], "brass", entry.get("status", "—")),
    ]
    if compact:
        cells = cells[:4]
    rows = []
    for key, style_index in (("label", 0), ("value", 1), ("muted", 3)):
        row = Table.grid(expand=True, padding=(0, 2))
        for _ in cells:
            row.add_column(ratio=1, overflow="ellipsis")
        if key == "label":
            row.add_row(*(Text(cell[style_index], style="text_muted") for cell in cells))
        elif key == "value":
            row.add_row(*(Text(cell[style_index], style=f"bold {cell[2]}") for cell in cells))
        else:
            row.add_row(*(Text(cell[style_index], style="text_secondary") for cell in cells))
        rows.append(row)
    return Group(*rows)


def sparkline(points: list[dict], field_name: str, initial: float | None = None,
              width: int = 48, show_range: bool = True) -> Text:
    values = []
    for point in points:
        if not isinstance(point, dict):
            continue
        try:
            value = finite_number(point[field_name])
            if value is not None:
                values.append(value)
        except (KeyError, TypeError, ValueError):
            continue
    if not values:
        return Text("No time-series data in this report.", style="text_secondary")
    width = max(1, width)
    if len(values) > width:
        stride = (len(values) - 1) / max(1, width - 1)
        values = [values[round(i * stride)] for i in range(width)]
    low, high = min(values), max(values)
    span = high - low
    line = Text()
    for value in values:
        index = round((value - low) / span * (len(SPARK) - 1)) if span else 0
        color = "positive" if initial is not None and value >= initial else "negative" if initial is not None else "status_info"
        line.append(SPARK[index], style=color)
    if show_range:
        line.append(f"  {low:,.2f} – {high:,.2f}", style="text_secondary")
    return line


def scalar_gauge(label: str, value: float, scale: float, centered: bool = False) -> Group:
    length = 28
    heading = Text(f"{label:<14}{percent(value)}", style="negative" if value < 0 else "positive" if value > 0 else "value")
    if centered:
        half = length // 2
        used = min(half, round(abs(value) / scale * half))
        left = half - used if value < 0 else half
        right = half if value < 0 else half + used
        bar = Text("━" * left + "│" + "━" * (length - left - 1), style="border_subtle")
        for i in range(left, right):
            bar.stylize("negative" if value < 0 else "positive", i, min(i + 1, len(bar)))
        note = f"scale −{scale:.0f}% to +{scale:.0f}%"
    else:
        used = min(length, round(abs(value) / scale * length))
        bar = Text("━" * used + "·" * (length - used), style="negative" if value < 0 else "positive")
        note = f"scale 0–{scale:.0f}%"
    return Group(heading, bar, Text(note, style="text_muted"))


def risk_telemetry(entry: dict, compact: bool = False):
    record = as_mapping(entry.get("record"))
    curve = record.get("equity_curve") or []
    if not isinstance(curve, list):
        curve = []
    if curve:
        metrics = as_mapping(record.get("metrics"))
        initial = finite_number(metrics.get("initial_equity"))
        equity = [point for point in curve if isinstance(point, dict) and finite_number(point.get("equity")) is not None]
        drawdown = [point for point in curve if isinstance(point, dict) and finite_number(point.get("drawdown")) is not None]
        chart_width = 42 if compact else 48
        return Group(Text(f"EQUITY · {len(equity)} observations", style="text_secondary"),
                     sparkline(equity, "equity", initial, chart_width, not compact),
                     Text(f"DRAWDOWN · {len(drawdown)} observations", style="text_secondary"),
                     sparkline(drawdown, "drawdown", 0, chart_width, not compact))
    metrics = as_mapping(record.get("metrics"))
    ret = finite_number(metrics.get("total_return_pct")) or 0
    dd = finite_number(metrics.get("max_drawdown_pct")) or 0
    return Group(scalar_gauge("Drawdown", dd, 25), scalar_gauge("Net return", ret, 25, centered=True),
                 Text("Gauge scales are shown explicitly; this report has summary metrics only.", style="text_muted"))


def activity_table(entries: list[dict], selected_id: str | None, width: int,
                   max_rows: int = 8, ultra_compact: bool = False) -> Table:
    compact = width < 100
    if ultra_compact:
        table = Table.grid(expand=True, padding=(0, 1))
        table.add_column(width=1, no_wrap=True)
        table.add_column(width=8, no_wrap=True, style="text_secondary")
        table.add_column(width=8, no_wrap=True, style="brand")
        table.add_column(ratio=1, no_wrap=True, overflow="ellipsis", style="text_primary")
        table.add_column(width=8, justify="right", no_wrap=True)
        table.add_column(width=8, justify="right", no_wrap=True)
        table.add_row("", Text("TIME", style="text_muted"), Text("RUN", style="text_muted"),
                      Text("SYMBOL / STRATEGY", style="text_muted"), Text("RETURN", style="text_muted"),
                      Text("MAX DD", style="text_muted"))
        if not entries:
            table.add_row("", "—", "—", "No reports indexed", "—", "—")
            return table
        for entry in entries[:max_rows]:
            record, metrics = as_mapping(entry.get("record")), as_mapping(entry.get("metrics"))
            stamp = entry["timestamp"].strftime("%H:%M:%S")
            marker = Text("▸", style="brass.bold") if entry["run_id"] == selected_id else " "
            description = f"{record.get('symbol', '—')} / {str(record.get('strategy', '—')).upper()}"
            table.add_row(marker, stamp, entry["run_id"][:8], description,
                          Text(percent(metrics.get("total_return_pct")),
                               style=semantic_style(metrics.get("total_return_pct"))),
                          Text(percent(metrics.get("max_drawdown_pct")),
                               style=semantic_style(metrics.get("max_drawdown_pct"), True)),
                          style="selected" if entry["run_id"] == selected_id else "")
        return table
    table = Table(box=box.SIMPLE, expand=True, show_header=True, header_style="text_muted", padding=(0, 1))
    table.add_column("", width=2, no_wrap=True)
    table.add_column("TIME", no_wrap=True, style="text_secondary", width=11 if ultra_compact else 14 if compact else 19)
    table.add_column("RUN", no_wrap=True, style="brand", width=8 if ultra_compact else 9)
    if ultra_compact:
        table.add_column("SYMBOL / STRATEGY", style="text_primary", overflow="ellipsis")
        table.add_column("RETURN", justify="right", width=9)
        table.add_column("MAX DD", justify="right", width=9)
    elif compact:
        table.add_column("SYMBOL / STRATEGY", style="text_primary", overflow="ellipsis")
        table.add_column("RETURN", justify="right", width=9)
        table.add_column("MAX DD", justify="right", width=9)
        table.add_column("FILES", no_wrap=True, width=10)
    else:
        table.add_column("SYMBOL", no_wrap=True, style="text_primary", width=12)
        table.add_column("STRATEGY", no_wrap=True, style="text_primary", width=12)
        table.add_column("RETURN", justify="right", width=9)
        table.add_column("MAX DD", justify="right", width=9)
        table.add_column("FILLS", justify="right", width=6)
        table.add_column("ARTIFACTS", no_wrap=True, width=12)
        table.add_column("STATUS", no_wrap=True, width=8)
    if not entries:
        values = (["", "—", "—", "No reports indexed", "—"] if ultra_compact else
                  ["", "—", "—", "No reports indexed", "—", "—", "—"] if compact else
                  ["", "—", "—", "—", "No reports indexed", "—", "—", "—", "—", "—"])
        table.add_row(*values)
        return table
    for entry in entries[:max_rows]:
        record, metrics = as_mapping(entry.get("record")), as_mapping(entry.get("metrics"))
        ret, dd = metrics.get("total_return_pct"), metrics.get("max_drawdown_pct")
        stamp = entry["timestamp"].strftime("%H:%M:%S" if entry["timestamp"].date() == datetime.now().astimezone().date() else "%m-%d %H:%M:%S")
        marker = Text("▸", style="brass.bold") if entry["run_id"] == selected_id else Text(" ")
        status = entry.get("status", "—")
        file_style = "negative" if status == "parse error" else "warning" if status == "HTML only" else "text_secondary"
        row = [marker, stamp, entry["run_id"][:8]]
        if ultra_compact:
            row.extend([f"{record.get('symbol', '—')} / {str(record.get('strategy', '—')).upper()}",
                        Text(percent(ret), style=semantic_style(ret)), Text(percent(dd), style=semantic_style(dd, True))])
        elif compact:
            row.extend([f"{record.get('symbol', '—')} / {str(record.get('strategy', '—')).upper()}",
                        Text(percent(ret), style=semantic_style(ret)), Text(percent(dd), style=semantic_style(dd, True)),
                        Text(status, style=file_style)])
        else:
            validation = as_mapping(record.get("data_validation")).get("status", "—")
            row.extend([record.get("symbol", "—"), str(record.get("strategy", "—")).upper(),
                        Text(percent(ret), style=semantic_style(ret)), Text(percent(dd), style=semantic_style(dd, True)),
                        str(metrics.get("trade_fills", "—")), Text(status, style=file_style), str(validation)])
        table.add_row(*row, style="selected" if entry["run_id"] == selected_id else "")
    return table


def dashboard_view(state: AppState, width: int, height: int):
    compact = width < 100 or height < 32
    latest = next((item for item in state.artifacts if item.get("record")), None)
    if latest:
        rec = latest["record"]
        hero = frame(f"LATEST RUN · {rec.get('symbol', '—')} / {str(rec.get('strategy', '—')).upper()}",
                     hero_kpis(latest, compact))
        telemetry = risk_telemetry(latest, compact)
        integrity = latest.get("input_integrity")
        if integrity:
            integrity_style = "positive" if integrity == "input hash matches" else "negative"
            telemetry = Group(telemetry, Text(f"INPUT · {integrity}", style=integrity_style))
        risk = frame("RISK & EQUITY TELEMETRY", telemetry)
    else:
        hero = frame("LATEST RUN", Text("No report data indexed.", style="text_secondary"))
        risk = frame("RISK & EQUITY TELEMETRY", Text("No time-series or summary metrics available.", style="text_secondary"))
    if compact:
        system_text = Text(
            f"WORKSPACE {short_path(str(PROJECT_ROOT), max(20, width - 52))}  ·  FEED OFFLINE  ·  SIMULATION  ·  {len(state.artifacts)} RUNS",
            style="text_secondary",
        )
        recent = frame("RECENT ACTIVITY", activity_table(
            state.artifacts, state.selection_id, width, max_rows=3 if height < 27 else 5, ultra_compact=True))
        return Group(hero, risk, system_text, recent)
    system_data = Table.grid(expand=True, padding=(0, 1))
    system_data.add_column(style="text_secondary", width=12)
    system_data.add_column(style="text_primary", ratio=1, overflow="ellipsis")
    zone = datetime.now().astimezone().tzname() or "LOCAL"
    if zone == "India Standard Time":
        zone = "IST"
    system_data.add_row("App", "EXCHEQUER research")
    system_data.add_row("Project", short_path(str(PROJECT_ROOT), max(18, width // 3)))
    system_data.add_row("Feed", Text("Disconnected · local replay", style="warning"))
    system_data.add_row("Execution", "Simulation only")
    system_data.add_row("Runs", str(len(state.artifacts)))
    system_data.add_row("Last scan", datetime.now().astimezone().strftime("%H:%M ") + zone)
    system = frame("SYSTEM & WORKSPACE", system_data)
    columns = Table.grid(expand=True, padding=(0, 1))
    columns.add_column(ratio=3)
    columns.add_column(ratio=2)
    columns.add_row(risk, system)
    return Group(hero, columns, frame("RECENT ACTIVITY", activity_table(state.artifacts, state.selection_id, width)))


def history_view(state: AppState, width: int, height: int):
    if not state.artifacts:
        return frame("RESEARCH HISTORY", Text("No report artifacts found in research_runs.", style="text_secondary"))
    state.selection = max(0, min(state.selection, len(state.artifacts) - 1))
    selected = state.artifacts[state.selection]
    compact = width < 100 or height < 32
    row_limit = 5 if compact else 10
    start = max(0, min(state.selection - row_limit // 2, max(0, len(state.artifacts) - row_limit)))
    ledger = frame("RUN LEDGER · ↑/↓ OR J/K", activity_table(
        state.artifacts[start:start + row_limit], selected["run_id"], width, row_limit, compact))
    record = as_mapping(selected.get("record"))
    metrics = as_mapping(record.get("metrics"))
    details = Table.grid(expand=True, padding=(0, 1))
    details.add_column(style="text_secondary", width=15)
    details.add_column(style="text_primary", ratio=1, overflow="ellipsis")
    details.add_row("Full run ID", selected["run_id"])
    details.add_row("Timestamp", selected["timestamp"].strftime("%Y-%m-%d %H:%M:%S %Z"))
    if not compact:
        details.add_row("JSON", short_path(str(selected["json_path"] or "—"), max(24, width // 2)))
        details.add_row("HTML", short_path(str(selected["html_path"] or "—"), max(24, width // 2)))
    details.add_row("Artifacts", selected.get("status", "—"))
    for label, key in (("Return", "total_return_pct"), ("Max drawdown", "max_drawdown_pct"),
                       ("Initial equity", "initial_equity"), ("Final equity", "final_equity"), ("Fills", "trade_fills")):
        if key in metrics:
            value = metrics[key]
            details.add_row(label, f"{value}%" if key.endswith("_pct") else str(value))
    if "parameters" in record and not compact:
        details.add_row("Parameters", json.dumps(record["parameters"], sort_keys=True))
    if not compact:
        costs = as_mapping(record.get("costs"))
        for title, field_name in (("Fees / side", "fee_bps_per_side"), ("Slippage / side", "slippage_bps_per_side")):
            if field_name in costs:
                details.add_row(title, f"{costs[field_name]} bps")
    validation = as_mapping(record.get("data_validation"))
    if validation.get("status"):
        details.add_row("Data review", str(validation["status"]))
    if selected.get("input_integrity"):
        details.add_row("Input hash", Text(selected["input_integrity"], style="positive" if selected["input_integrity"] == "input hash matches" else "negative"))
    inspector = frame("RUN INSPECTOR", details, fill="bg_elevated")
    if width >= 100 and height >= 32:
        row = Table.grid(expand=True, padding=(0, 1))
        row.add_column(ratio=58)
        row.add_column(ratio=42)
        row.add_row(ledger, inspector)
        return row
    return Group(ledger, inspector)


def about_view(state: AppState, width: int):
    specs = Table.grid(expand=True, padding=(0, 2))
    specs.add_column(style="text_secondary", width=21)
    specs.add_column(style="text_primary", ratio=1)
    for label, value in (("Version", "Terminal UI · Treasury Obsidian"),
                         ("Mode", "Local simulation · no broker routing"),
                         ("Workspace", str(PROJECT_ROOT)), ("Active user", state.username or "Guest"),
                         ("Rendering", CAPABILITIES.label), ("Market feed", "Disconnected · no live feed configured")):
        specs.add_row(label, value)
    shortcuts = Table.grid(expand=True, padding=(0, 1))
    shortcuts.add_column(ratio=1)
    shortcuts.add_column(ratio=1)
    shortcuts.add_row(key_label("D", "Dashboard"), key_label("H", "History"))
    shortcuts.add_row(key_label("A", "About"), key_label("R", "Refresh"))
    shortcuts.add_row(key_label("N", "Register"), key_label("L", "Login"))
    shortcuts.add_row(key_label("B", "Research"), key_label("Q", "Quit"))
    content = Group(Text("EXCHEQUER ◆", style="brand"),
                    Text("Systematic & Quantitative Research Terminal", style="text_secondary"),
                    Text("A local workspace for validating market data and reviewing reproducible research.", style="text_primary"),
                    Text("PROJECT SPECIFICATION", style="heading"), specs,
                    Text("KEYBOARD SHORTCUTS", style="heading"), shortcuts,
                    Text("Research and simulation only. No broker order routing.", style="text_muted"))
    return Align.center(frame("ABOUT EXCHEQUER", content), width=min(78, max(52, width - 4)))


def research_view(state: AppState, width: int):
    if state.mode == "research":
        table = Table.grid(expand=True, padding=(0, 1))
        table.add_column(width=3)
        table.add_column(ratio=1)
        table.add_column(width=14, justify="right")
        if not state.datasets:
            table.add_row("", Text("No CSV or Parquet datasets found in data/.", style="warning"), "")
        else:
            for index, path in enumerate(state.datasets):
                marker = Text("▸", style="brass.bold") if index == state.dataset_index else " "
                suffix = path.suffix.upper().lstrip(".")
                table.add_row(marker, path.name, suffix,
                              style="selected" if index == state.dataset_index else "")
        body = Group(Text("Select a local OHLCV file. ↑/↓ or J/K moves; Enter validates it.", style="text_secondary"),
                     table,
                     Text("No network request is made. Validation runs against the project’s NSE calendar.", style="text_muted"))
        return frame("RESEARCH WORKSPACE · DATASETS", body)
    if state.mode == "research_review":
        validation = as_mapping(state.research_validation.get("validation"))
        source = as_mapping(state.research_validation.get("source"))
        findings = validation.get("findings", [])
        summary = Table.grid(expand=True, padding=(0, 1))
        summary.add_column(width=21, style="text_secondary")
        summary.add_column(ratio=1, style="text_primary", overflow="ellipsis")
        summary.add_row("Dataset", str(state.dataset_path or "—"))
        summary.add_row("Symbol", state.research_symbol or "—")
        summary.add_row("Rows", str(source.get("rows", "—")))
        date_range = source.get("date_range_utc", [])
        if not isinstance(date_range, (list, tuple)):
            date_range = []
        summary.add_row("Period", " → ".join(str(x)[:10] for x in date_range))
        summary.add_row("Dataset SHA-256", str(source.get("sha256", "—"))[:16] + "…")
        summary.add_row("Validation", str(validation.get("status", "unknown")))
        summary.add_row("Review hash", str(validation.get("review_context_sha256", "—"))[:16] + "…")
        rows = Table(box=box.SIMPLE, expand=True, show_header=True, header_style="text_muted", padding=(0, 1))
        rows.add_column("FINDING", style="brand", no_wrap=True, width=25)
        rows.add_column("SEVERITY", no_wrap=True, width=10)
        rows.add_column("DETAIL", overflow="ellipsis")
        if not isinstance(findings, list) or not findings:
            rows.add_row("—", "clear", "No validation findings reported.")
        else:
            for finding in findings[:4 if width < 100 else 6]:
                finding = as_mapping(finding)
                timestamp = finding.get("timestamp", "")
                dates = finding.get("dates") or ([str(timestamp)[:10]] if timestamp else [])
                detail = str(finding.get("message", ""))
                if dates:
                    detail += " · " + ", ".join(str(date)[:10] for date in dates[:3])
                rows.add_row(str(finding.get("code", "unknown")), str(finding.get("severity", "—")), detail)
        controls = Text("[B] Backtest   [C] Compare baselines   [S] Change symbol   [Esc] Datasets",
                        style="text_secondary")
        if validation.get("requires_review"):
            controls = Text("REVIEW REQUIRED · inspect findings, then choose [B] or [C] and enter a review note.", style="warning")
        return Group(frame("DATA VALIDATION · REVIEW", Group(summary, rows)), controls)
    if state.mode == "research_strategy":
        choices = Table.grid(padding=(0, 2))
        choices.add_column(width=4)
        choices.add_column(width=22)
        choices.add_column(ratio=1)
        for number, strategy, detail in (("1", "ma-crossover", "Moving average crossover"),
                                         ("2", "mean-reversion", "Mean reversion"),
                                         ("3", "tsmom", "Time-series momentum")):
            marker = "▸" if state.research_strategy == strategy else " "
            choices.add_row(Text(marker, style="brass.bold"), Text(f"[{number}] {strategy}"), detail)
        for number, info in enumerate(state.strategy_menu, 4):
            strategy = info["id"]
            marker = "▸" if state.research_strategy == strategy else " "
            choices.add_row(Text(marker, style="brass.bold"), Text(f"[{number}] {info['name']}"),
                            f"User {info['kind']} · {info.get('sha256', '')[:12]}")
        body = Group(Text(f"Dataset: {state.dataset_path}", style="text_secondary"),
                     Text(f"Symbol: {state.research_symbol}   Parameters: {state.research_params}", style="text_primary"),
                     choices,
                     Text("1–3 built in · number selects custom · I imports trusted Python · N builds rules · Enter runs · Esc back",
                          style="text_muted"))
        return frame("BACKTEST CONFIGURATION", body)
    if state.mode == "strategy_import_path":
        body = Group(Text("Enter the path to a trusted Python strategy file:", style="label"),
                     Text(state.fields[0] if state.fields else "", style="focus"),
                     Text("The file executes on this computer. Import code only from a source you trust.", style="warning"),
                     Text("The file must define generate_positions(candles, params). Enter imports · Esc cancels.",
                          style="text_muted"))
        return Align.center(frame("IMPORT PYTHON STRATEGY", body, focused=True), width=min(94, width - 4))
    if state.mode == "strategy_builder":
        prompts = ["Strategy name", "Indicator (sma, ema, rsi, momentum, bollinger-percent)",
                   "Period (2–1000)", "Entry operator (>, >=, <, <=)", "Entry value",
                   "Exit operator (>, >=, <, <=)", "Exit value"]
        index = min(state.focus, len(prompts) - 1)
        rows = Table.grid(padding=(0, 1))
        rows.add_row("Name", state.builder_fields[0] or "—")
        rows.add_row("Indicator", f"{state.builder_fields[1]} · period {state.builder_fields[2]}")
        rows.add_row("Enter long when", f"indicator {state.builder_fields[3]} {state.builder_fields[4]}")
        rows.add_row("Exit when", f"indicator {state.builder_fields[5]} {state.builder_fields[6]}")
        body = Group(rows, Text(prompts[index], style="label"),
                     Text(state.builder_fields[index], style="focus"),
                     Text("Enter accepts this field · Backspace edits · Esc cancels", style="text_muted"),
                     Text("Rules use completed candles and are filled at the next candle open.", style="text_secondary"))
        return Align.center(frame("RULE STRATEGY BUILDER", body, focused=True), width=min(94, width - 4))
    if state.mode == "research_symbol_input":
        body = Group(Text(f"Selected dataset: {state.dataset_path}", style="text_secondary"),
                     Text("Enter the market symbol for validation:", style="label"),
                     Text(state.fields[0] if state.fields else "", style="focus"),
                     Text("Enter validates the file · Esc cancels", style="text_muted"))
        return Align.center(frame("DATASET SYMBOL", body, focused=True), width=min(76, width - 4))
    if state.mode == "research_note":
        prompt = "Review note (required; explain why you accept the displayed data findings):"
        body = Group(Text(prompt, style="warning"),
                     Text(state.fields[0] if state.fields else "", style="focus"),
                     Text("Enter confirms the note and runs the selected research; Esc returns.", style="text_muted"))
        return Align.center(frame("HUMAN DATA REVIEW", body, focused=True), width=min(76, width - 4))
    if state.mode == "research_output":
        tone = "positive" if state.research_success else "negative"
        output = state.research_output or "No output received."
        lines = output.splitlines()
        display = "\n".join(lines[-12:])
        body = Group(Text("Research command completed." if state.research_success else "Research command failed.", style=tone),
                     Text(display, style="text_primary"),
                     Text("[Enter] Return to validation   [Esc] Dataset list", style="text_muted"))
        return frame("RESEARCH RESULT", body)
    return frame("RESEARCH", Text("Research workflow unavailable.", style="warning"))


def modal_view(state: AppState, width: int, height: int):
    registering = state.mode == "register"
    labels = ["Username", "Password", "Confirm password"] if registering else ["Username", "Password"]
    form = Table.grid(expand=True, padding=(0, 1))
    form.add_column(ratio=1)
    for index, label in enumerate(labels):
        value = state.fields[index] if index < len(state.fields) else ""
        visible = value if index == 0 else "•" * len(value) + (f"  {len(value)} chars" if value else " [hidden]")
        line = Text()
        line.append("▌ " if index == state.focus else "  ", style="focus" if index == state.focus else "muted")
        line.append(f"{label:<20}", style="text_secondary")
        line.append(visible or " ", style="focus" if index == state.focus else "text_primary")
        form.add_row(line)
    errors = []
    username = state.fields[0] if state.fields else ""
    if username and not USERNAME_RE.fullmatch(username):
        errors.append("Username: 3–32 letters, digits, dot, dash, underscore.")
    if registering and len(state.fields) == 3 and state.fields[1] and state.fields[2] and state.fields[1] != state.fields[2]:
        errors.append("Passwords do not match.")
    if registering and len(state.fields) > 1 and state.fields[1] and len(state.fields[1]) < 12:
        errors.append("Password must be at least 12 characters.")
    if state.status_kind == "negative" and state.status_until > time.monotonic():
        errors.append(state.status)
    body = Group(Text("Local workstation credentials · stored offline", style="text_secondary"), form,
                 Text("\n".join(errors) if errors else "", style="negative"),
                 Text("[Tab] Next   [Enter] Submit   [Esc] Cancel", style="text_muted"))
    title = "REGISTER · LOCAL ACCOUNT" if registering else "SIGN IN · LOCAL ACCOUNT"
    return Align.center(frame(title, body, focused=True, fill="bg_elevated"),
                        vertical="middle", width=min(58, width - 4), height=max(8, min(16, height - 4)))


def footer(state: AppState, width: int) -> Text:
    result = Text()
    if state.mode in {"register", "login"}:
        result.append("[Tab] Next   [Enter] Submit   [Esc] Cancel", style="text_secondary")
        return result
    if width < 100:
        keys = [("D", "Home"), ("H", "Runs"), ("A", "About"), ("B", "Research")]
        keys.extend([("O", "Out")] if state.username else [("N", "Reg"), ("L", "Login")])
    else:
        keys = [("D", "Dashboard"), ("H", "History"), ("A", "About"), ("B", "Research")]
        keys.extend([("R", "Refresh"), ("O", "Logout")] if state.username
                    else [("R", "Refresh"), ("N", "Register"), ("L", "Login")])
    keys.append(("Q", "Quit"))
    for index, (key, label) in enumerate(keys):
        if index:
            result.append("   ", style="text_muted")
        result.append(f"[{key}]", style="brass.bold")
        mode_label = {"dashboard": "Home" if width < 100 else "Dashboard",
                      "history": "Runs" if width < 100 else "History",
                      "about": "About", "research": "Research"}.get(state.mode)
        result.append(f" {label}", style="accent_brass" if label == mode_label else "text_muted")
    return result


def render(state: AppState, console: Console):
    width, height = console.size
    if width < 60 or height < 18:
        return Align.center(frame("EXCHEQUER", Text(f"Resize terminal to at least 60×18 · current {width}×{height}", style="warning"), focused=True), vertical="middle")
    if state.mode in {"register", "login"}:
        body = modal_view(state, width, height)
    elif state.mode == "history":
        body = history_view(state, width, height)
    elif state.mode == "about":
        body = about_view(state, width)
    elif state.mode.startswith("research"):
        body = research_view(state, width)
    else:
        body = dashboard_view(state, width, height)
    active = state.status_until == 0 or state.status_until > time.monotonic()
    status = state.status if active else "Ready · Auto-sync 1s (local watch)"
    status_style = state.status_kind if active else "text_secondary"
    top = compact_header(state) if width < 100 or height < 32 else header(state)
    return Group(top, Text(BAR * width, style="border_muted"), body,
                 Text("  " + status, style=status_style), Text(BAR * width, style="border_muted"),
                 Align.center(footer(state, width)))


def begin_form(state: AppState, mode: str) -> None:
    state.prior_mode = state.mode
    state.mode = mode
    state.fields = [""] * (3 if mode == "register" else 2)
    state.focus = 0
    state.status, state.status_until = "", 0.0


def clear_secrets(state: AppState) -> None:
    for index in range(1, len(state.fields)):
        state.fields[index] = ""


def submit_form(state: AppState, accounts: AccountStore) -> None:
    try:
        if state.mode == "register":
            user = accounts.register(*state.fields)
            state.username = user
            notify(state, f"Account created · signed in as {user}", "positive")
        else:
            user = accounts.authenticate(state.fields[0], state.fields[1])
            state.username = user
            notify(state, f"Signed in as {user}", "positive")
        state.mode = state.prior_mode if state.prior_mode in {"dashboard", "history", "about"} else "dashboard"
        state.fields.clear()
        state.focus = 0
    except AccountError as exc:
        clear_secrets(state)
        state.focus = min(1, max(0, len(state.fields) - 1))
        notify(state, str(exc), "negative", 8)


def _run_research_cli(arguments: list[str]) -> tuple[int, str]:
    cli_path = PROJECT_ROOT / "hft-strategies" / "research_cli.py"
    try:
        result = subprocess.run(
            [sys.executable, os.fspath(cli_path), *arguments],
            cwd=PROJECT_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
        )
        return result.returncode, result.stdout.strip() or result.stderr.strip() or "Command finished without output."
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, f"Could not run the research command: {exc}"


def validate_selected_dataset(state: AppState) -> None:
    if state.dataset_path is None:
        notify(state, "Select a dataset first.", "warning")
        return
    args = ["validate", os.fspath(state.dataset_path), "--symbol", state.research_symbol]
    code, output = _run_research_cli(args)
    try:
        state.research_validation = json.loads(output)
    except json.JSONDecodeError:
        state.research_validation = {}
        state.research_output = output
        state.research_success = False
        state.mode = "research_output"
        return
    state.mode = "research_review"
    validation = as_mapping(state.research_validation.get("validation"))
    notify(state, "Validation complete · review findings before running.",
           "warning" if validation.get("requires_review") else "positive")


def run_selected_research(state: AppState) -> None:
    validation = as_mapping(state.research_validation.get("validation"))
    args = [state.research_action, os.fspath(state.dataset_path), "--symbol", state.research_symbol]
    if state.research_action == "backtest":
        args += ["--strategy", state.research_strategy, "--params", state.research_params]
    if validation.get("requires_review"):
        source = as_mapping(state.research_validation.get("source"))
        data_hash = source.get("sha256")
        review_hash = validation.get("review_context_sha256")
        note = state.fields[0].strip() if state.fields else ""
        if not data_hash or not review_hash or not note:
            notify(state, "Both validation hashes and a non-empty review note are required.", "negative", 8)
            return
        args += ["--approve-data-hash", str(data_hash), "--approve-validation-hash", str(review_hash),
                 "--approval-note", note]
    code, output = _run_research_cli(args)
    state.research_success = code == 0
    try:
        result = json.loads(output)
        if isinstance(result, dict) and "reports" in result:
            output = "Reports saved:\n" + "\n".join(
                "  " + os.fspath(Path(report).relative_to(PROJECT_ROOT))
                if Path(report).is_absolute() and Path(report).is_relative_to(PROJECT_ROOT)
                else "  " + str(report)
                for pair in result["reports"] for report in pair
            )
    except (json.JSONDecodeError, TypeError):
        pass
    state.research_output = output
    state.mode = "research_output"
    state.fields.clear()
    state.status_until = 0.0
    state.status = "Research run complete · report index updating" if code == 0 else "Research command failed"
    state.status_kind = "positive" if code == 0 else "negative"


def begin_research(state: AppState) -> None:
    data_dir = PROJECT_ROOT / "data"
    state.datasets = sorted((path for path in data_dir.glob("*")
                             if path.is_file() and path.suffix.lower() in {".csv", ".parquet", ".pq"}),
                            key=lambda path: path.name.casefold()) if data_dir.is_dir() else []
    state.dataset_index = min(state.dataset_index, max(0, len(state.datasets) - 1))
    state.mode = "research"
    state.status = "Choose a local dataset to validate."
    state.status_kind = "label"
    state.status_until = 0.0


def refresh_strategy_menu(state: AppState) -> None:
    code, output = _run_research_cli(["strategy", "list"])
    if code:
        state.strategy_menu = []
        notify(state, output, "negative", 8)
        return
    try:
        state.strategy_menu = [item for item in json.loads(output)
                               if item.get("kind") in {"python", "rules"}]
    except (json.JSONDecodeError, TypeError):
        state.strategy_menu = []
        notify(state, "Could not read the custom strategy registry.", "negative", 8)


def import_strategy_from_terminal(state: AppState) -> None:
    path = state.fields[0].strip() if state.fields else ""
    if not path:
        notify(state, "Enter a Python file path.", "negative", 6)
        return
    code, output = _run_research_cli(["strategy", "import", path])
    if code:
        notify(state, output, "negative", 10)
        return
    try:
        result = json.loads(output)
        state.research_strategy = result["id"]
        state.research_params = "{}"
    except (json.JSONDecodeError, KeyError, TypeError):
        notify(state, output, "negative", 8)
        return
    state.fields.clear()
    refresh_strategy_menu(state)
    state.mode = "research_strategy"
    notify(state, f"Imported trusted strategy · {result['name']}", "positive", 6)


def save_rule_strategy_from_terminal(state: AppState) -> None:
    values = state.builder_fields
    definition = {"name": values[0].strip(), "indicator": values[1].strip().lower(),
                  "period": values[2].strip(), "entry_operator": values[3].strip(),
                  "entry_value": values[4].strip(), "exit_operator": values[5].strip(),
                  "exit_value": values[6].strip()}
    code, output = _run_research_cli(["strategy", "create", "--definition",
                                      json.dumps(definition, separators=(",", ":"))])
    if code:
        notify(state, output, "negative", 10)
        return
    try:
        result = json.loads(output)
        state.research_strategy = result["id"]
        state.research_params = "{}"
    except (json.JSONDecodeError, KeyError, TypeError):
        notify(state, output, "negative", 8)
        return
    state.builder_fields.clear()
    refresh_strategy_menu(state)
    state.mode = "research_strategy"
    notify(state, f"Saved rule strategy · {result['name']}", "positive", 6)


def handle_key(state: AppState, key: str, accounts: AccountStore) -> None:
    if state.mode == "strategy_import_path":
        if key == "ESC":
            state.fields.clear()
            state.mode = "research_strategy"
            return
        if key == "ENTER":
            import_strategy_from_terminal(state)
            return
        if key == "BACKSPACE" and state.fields:
            state.fields[0] = state.fields[0][:-1]
            return
        if key == "CTRL_C":
            state.running = False
            return
        if len(key) == 1 and key.isprintable() and state.fields and len(state.fields[0]) < 512:
            state.fields[0] += key
        return
    if state.mode == "strategy_builder":
        if key == "ESC":
            state.builder_fields.clear()
            state.mode = "research_strategy"
            return
        if key == "ENTER":
            if not state.builder_fields[state.focus].strip():
                notify(state, "This field cannot be empty.", "negative", 5)
                return
            if state.focus < len(state.builder_fields) - 1:
                state.focus += 1
            else:
                save_rule_strategy_from_terminal(state)
            return
        if key == "BACKSPACE":
            state.builder_fields[state.focus] = state.builder_fields[state.focus][:-1]
            return
        if key == "CTRL_C":
            state.running = False
            return
        current = state.builder_fields[state.focus]
        if len(key) == 1 and key.isprintable() and len(current) < 80:
            state.builder_fields[state.focus] += key
        return
    if state.mode in {"research_note", "research_symbol_input"}:
        if key == "ESC":
            state.fields.clear()
            state.mode = state.research_return_mode
            return
        if key == "ENTER":
            if state.mode == "research_symbol_input":
                value = state.fields[0].strip().upper() if state.fields else ""
                if value:
                    state.research_symbol = value
                state.fields.clear()
                validate_selected_dataset(state)
            elif not state.fields[0].strip():
                notify(state, "Enter a non-empty review note.", "negative", 8)
            else:
                run_selected_research(state)
            return
        if key == "BACKSPACE" and state.fields:
            state.fields[0] = state.fields[0][:-1]
            return
        if key == "CTRL_C":
            state.running = False
            return
        if len(key) == 1 and key.isprintable() and state.fields and len(state.fields[0]) < 240:
            state.fields[0] += key
        return
    if state.mode == "research":
        key = key.upper()
        if key == "Q":
            state.running = False
            return
        if key == "ESC":
            state.mode = "dashboard"
        elif key in {"UP", "K"}:
            state.dataset_index = max(0, state.dataset_index - 1)
        elif key in {"DOWN", "J"}:
            state.dataset_index = min(max(0, len(state.datasets) - 1), state.dataset_index + 1)
        elif key == "ENTER" and state.datasets:
            state.dataset_path = state.datasets[state.dataset_index]
            stem = state.dataset_path.stem.split("_", 1)[0].split("-", 1)[0]
            state.research_symbol = stem.upper()
            state.research_validation = {}
            state.research_return_mode = "research"
            state.fields = [""]
            state.mode = "research_symbol_input"
        return
    if state.mode == "research_review":
        key = key.upper()
        if key == "Q":
            state.running = False
        elif key == "ESC":
            begin_research(state)
        elif key == "S":
            state.fields = [""]
            state.research_return_mode = "research_review"
            state.mode = "research_symbol_input"
        elif key == "B":
            state.research_action = "backtest"
            state.research_strategy = "tsmom"
            state.research_params = '{"lookback":20}'
            refresh_strategy_menu(state)
            state.mode = "research_strategy"
        elif key == "C":
            state.research_action = "compare"
            validation = as_mapping(state.research_validation.get("validation"))
            if validation.get("requires_review"):
                state.fields = [""]
                state.research_return_mode = "research_review"
                state.mode = "research_note"
            else:
                run_selected_research(state)
        return
    if state.mode == "research_strategy":
        if key.upper() == "Q":
            state.running = False
            return
        choices = {"1": ("ma-crossover", "{}"), "2": ("mean-reversion", "{}"),
                   "3": ("tsmom", '{"lookback":20}')}
        choices.update({str(index): (item["id"], "{}")
                        for index, item in enumerate(state.strategy_menu, 4) if index < 10})
        if key == "ESC":
            state.mode = "research_review"
        elif key in {"UP", "DOWN"}:
            all_ids = ["ma-crossover", "mean-reversion", "tsmom"] + [item["id"] for item in state.strategy_menu]
            current = all_ids.index(state.research_strategy) if state.research_strategy in all_ids else 0
            offset = -1 if key == "UP" else 1
            state.research_strategy = all_ids[(current + offset) % len(all_ids)]
            state.research_params = '{"lookback":20}' if state.research_strategy == "tsmom" else "{}"
        elif key.upper() == "I":
            state.fields = [""]
            state.mode = "strategy_import_path"
        elif key.upper() == "N":
            state.focus = 0
            state.builder_fields = ["", "sma", "14", "<", "30", ">=", "50"]
            state.mode = "strategy_builder"
        elif key in choices:
            state.research_strategy, state.research_params = choices[key]
        elif key == "ENTER":
            validation = as_mapping(state.research_validation.get("validation"))
            if validation.get("requires_review"):
                state.research_action = "backtest"
                state.fields = [""]
                state.research_return_mode = "research_review"
                state.mode = "research_note"
            else:
                run_selected_research(state)
        return
    if state.mode == "research_output":
        if key.upper() == "Q":
            state.running = False
            return
        if key == "ESC":
            begin_research(state)
        elif key == "ENTER":
            state.mode = "research_review"
        return
    if state.mode in {"register", "login"}:
        if key == "ESC":
            clear_secrets(state)
            state.fields.clear()
            state.mode = state.prior_mode
            state.status, state.status_until = "Ready · local report watch (1s scan)", 0
            return
        if key in {"TAB", "DOWN", "UP"}:
            state.focus = (state.focus + (-1 if key == "UP" else 1)) % len(state.fields)
            return
        if key == "ENTER":
            if state.mode == "register" and state.focus < 2:
                state.focus += 1
            else:
                submit_form(state, accounts)
            return
        if key == "BACKSPACE":
            state.fields[state.focus] = state.fields[state.focus][:-1]
            return
        if key == "CTRL_C":
            state.running = False
            return
        if len(key) != 1 or not key.isprintable():
            return
        current = state.fields[state.focus]
        if state.focus == 0:
            if key.isascii() and (key.isalnum() or key in "_.-") and len(current) < 32:
                state.fields[0] += key
        elif len(current) < MAX_PASSWORD_LENGTH:
            state.fields[state.focus] += key
        return
    state.status, state.status_until = "Ready · local report watch (1s scan)", 0
    key = key.upper()
    if key in {"Q", "CTRL_C"}:
        state.running = False
    elif key in {"D", "1"}:
        state.mode = "dashboard"
    elif key in {"A", "2"}:
        state.mode = "about"
    elif key in {"H", "3"}:
        state.mode = "history"
    elif key == "B":
        begin_research(state)
    elif key in {"UP", "K"} and state.mode == "history":
        state.selection = max(0, state.selection - 1)
    elif key in {"DOWN", "J"} and state.mode == "history":
        state.selection = min(max(0, len(state.artifacts) - 1), state.selection + 1)
    elif key == "N" and not state.username:
        begin_form(state, "register")
    elif key == "L" and not state.username:
        begin_form(state, "login")
    elif key == "O" and state.username:
        state.username = None
        notify(state, "Signed out", "label")
    elif key == "R":
        state.last_scan = 0
        notify(state, "Refreshing local artifacts…", "label", 2)


def read_key() -> str | None:
    if os.name != "nt":
        return None
    import msvcrt
    if not msvcrt.kbhit():
        return None
    key = msvcrt.getwch()
    if key in {"\x00", "\xe0"}:
        extension = msvcrt.getwch()
        return {"H": "UP", "P": "DOWN", "K": "LEFT", "M": "RIGHT"}.get(extension)
    return {"\r": "ENTER", "\x1b": "ESC", "\x08": "BACKSPACE", "\x03": "CTRL_C", "\t": "TAB"}.get(key, key)


def run_terminal(initial_mode: str = "dashboard") -> int:
    console = make_console()
    state = AppState(mode=initial_mode if initial_mode in {"dashboard", "about", "history", "research"} else "dashboard")
    if initial_mode == "research":
        begin_research(state)
    if initial_mode in {"register", "login"}:
        begin_form(state, initial_mode)
    accounts = AccountStore()
    repository = ArtifactRepository(REPORTS_DIR)
    rendered_minute = int(time.time() // 60)
    rendered_size = console.size
    try:
        with Live(render(state, console), console=console, screen=True, auto_refresh=False,
                  redirect_stdout=False, redirect_stderr=False, vertical_overflow="crop") as live:
            while state.running:
                now = time.monotonic()
                key = read_key()
                if key:
                    handle_key(state, key, accounts)
                expired_status = False
                if state.status_until and now >= state.status_until:
                    state.status = "Ready · local report watch (1s scan)"
                    state.status_kind = "label"
                    state.status_until = 0.0
                    expired_status = True
                artifacts_changed = False
                if now - state.last_scan >= 1.0 or key == "R":
                    prior_ids = state.known_run_ids
                    scanned = repository.scan()
                    signature = tuple((item["run_id"], item["mtime_ns"], item["status"], item.get("input_integrity"))
                                      for item in scanned)
                    artifacts_changed = signature != state.artifact_signature
                    state.artifacts = scanned
                    state.artifact_signature = signature
                    state.known_run_ids = {item["run_id"] for item in state.artifacts}
                    appeared = state.known_run_ids - prior_ids if prior_ids else set()
                    if appeared:
                        notify(state, f"New run indexed · {sorted(appeared)[-1][:8]}", "positive")
                    elif key == "R":
                        notify(state, f"Report index refreshed · {len(state.artifacts)} runs", "label")
                    elif artifacts_changed:
                        notify(state, "Research reports updated", "positive")
                    state.last_scan = now
                    if state.mode == "history":
                        state.selection = min(state.selection, max(0, len(state.artifacts) - 1))
                current_size = console.size
                current_minute = int(time.time() // 60)
                if key or artifacts_changed or expired_status or current_minute != rendered_minute or current_size != rendered_size:
                    live.update(render(state, console), refresh=True)
                    rendered_minute = current_minute
                    rendered_size = current_size
                time.sleep(0.05)
    except KeyboardInterrupt:
        state.running = False
    finally:
        clear_secrets(state)
        state.fields.clear()
    return 0
