# EXCHEQUER Architecture

## Overview

The repository contains several research and simulation components. The currently connected user workflow is the local NSE research CLI and the Windows text terminal that invokes it. Other folders remain separate unless a direct integration is documented in their code.

~~~text
PowerShell command: market
          |
          v
hft-dashboard/terminal_app.py and terminal_ui.py
          | reads local report artifacts
          | invokes research_cli.py for research actions
          v
hft-strategies/research_cli.py
          |
          +--> research_platform/core.py              candle loading, strategies, reports
          +--> research_platform/validation.py        NSE sessions and anomaly findings
          +--> research_platform/corporate_actions.py optional input adjustments
          +--> research_platform/registry.py          local SQLite experiment chain
          |
          +--> research_runs/                         local JSON and HTML artifacts
~~~

## Research data path

A user fetches daily NSE history or supplies a local CSV/Parquet file. Validation fingerprints the source, checks the OHLCV structure and dates, compares sessions with the configured calendar, and reports robust price and volume anomalies. Runs that require review need approval tied to the current data and review-context hashes. The run records its parameters, costs, data information, and findings.

Candle signals are calculated from completed observations and filled at the next candle open. Reports include fees and slippage settings. A comparison may evaluate a chronological in-sample and out-of-sample split. Those checks help describe an experiment but do not establish a trading edge.

## Other components

- hft-matching-engine/ is a Rust order-book simulator with a focused verification suite.
- hft-simulation/ contains stochastic processes and historical scenario examples.
- hft-dashboard/dashboard_server.py is a separate optional browser dashboard.
- hft-ml/ and hft-trend-intelligence/ contain independent experiments and should not be assumed to be part of the active research workflow.
- docs/ includes research proposals. The OBI and statistical-arbitrage blueprints are designs, not deployed strategies.

## Boundaries

The CLI uses local historical files for candle runs. NSE MCP quotes are delayed and informational. Order-book replay requires explicit local data, which may be synthetic or unverified. No architecture described here establishes broker connectivity or live execution.
