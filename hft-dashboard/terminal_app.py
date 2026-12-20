"""EXCHEQUER Windows Terminal entry point and command help."""
from __future__ import annotations

import sys

from rich.panel import Panel
from rich.text import Text

from terminal_ui import run_terminal
from terminal_theme import make_console


HELP = """[brand]EXCHEQUER · QUANT RESEARCH TERMINAL[/]

[heading]START[/]
  [positive]market[/]                  Open the interactive terminal from any directory
  [positive]market research[/]         Validate a local dataset and run a research workflow
  Research screen: choose a built-in strategy, press I to import trusted Python, or N to build indicator rules
  [positive]market --help[/]           Show this guide

[heading]SCREENS & ACCOUNT[/]
  [info]D[/] Dashboard   [info]H[/] History   [info]A[/] About
  [info]N[/] Register    [info]L[/] Login     [info]O[/] Logout
[info]R[/] Refresh     [info]B[/] Research     [info]Q[/] Quit

[heading]INPUT[/]
  Forms: [bold]Tab / Up / Down[/] moves between fields, [bold]Enter[/] submits,
  [bold]Esc[/] cancels. Password characters are hidden. Form keys are isolated
  from dashboard hotkeys, so typing “q” in a field will not quit the app.

[heading]DASHBOARD[/]
  The dashboard reads JSON/HTML reports from the project’s research_runs folder,
  pairs artifacts by run ID, shows recent metrics, and refreshes when files change.
  It is a local research view; it does not connect to a live market feed or route orders.

[heading]CUSTOM STRATEGIES[/]
  Python files define generate_positions(candles, params) and return one -1, 0, or 1 signal per candle.
  Imported Python executes on this computer. Import only files you trust. Rule strategies use built-in indicators.
  CLI: python .\\hft-strategies\\research_cli.py strategy --help

[heading]FIRST-TIME SETUP[/]
  If PowerShell does not recognize [bold]market[/], run [bold].\\setup.ps1[/] from
  V:\\quant_project and open a new Windows Terminal window.
"""


def show_help() -> None:
    make_console().print(Panel(Text.from_markup(HELP), border_style="border_subtle", padding=(1, 2)))


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    action = args[0].lower() if args else "dashboard"
    if action in {"help", "--help", "-h"}:
        show_help()
        return 0
    if action == "web":
        print("The browser dashboard is a separate, later-stage component.")
        return 0
    if action not in {"dashboard", "register", "login", "about", "history", "research"}:
        print("Unknown terminal command. Run 'market --help'.", file=sys.stderr)
        return 2
    return run_terminal(action)


if __name__ == "__main__":
    raise SystemExit(main())
