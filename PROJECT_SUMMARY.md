# EXCHEQUER Project Summary

## Purpose

EXCHEQUER is a local workspace for quantitative research and market simulation. The active development path focuses on inspecting historical NSE data, running simple strategy experiments, and keeping results reproducible.

## Current user workflow

- Start the Windows text terminal with market after running setup.ps1.
- Use market research or research_cli.py to select and validate local OHLCV data.
- Review validation findings before running a strategy.
- Backtest built-in strategies, import a trusted Python strategy file, or build rules from supported indicators.
- Compare results with buy-and-hold, optionally using a chronological split.
- Review JSON and HTML reports and the local experiment registry.

## Other repository components

The Rust order-book matching engine has focused correctness tests. Separate folders contain stochastic market simulations, ML experiments, a trend-intelligence prototype, and an optional browser dashboard. These components have different levels of completion and integration. Design blueprints are proposals, not proof of implementation.

## Limits

The research workflow uses local historical files for strategy runs. NSE MCP quote data is delayed and informational. Order-book-shaped samples may be synthetic. There is no established broker order routing or validated live performance, and backtests cannot guarantee future returns.

For setup, see [HOW_TO_RUN.md](HOW_TO_RUN.md). For the user-facing explanation, see [README_PROJECT.md](README_PROJECT.md). For implementation and commands, see [README_TECHNICAL.md](README_TECHNICAL.md).
