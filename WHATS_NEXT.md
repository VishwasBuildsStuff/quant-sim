# EXCHEQUER Development Roadmap

This roadmap describes planned work. A listed item is not a completed feature.

## Current foundation

The local research CLI validates daily OHLCV files, flags findings for review, runs three simple candle strategies, compares results with buy-and-hold, and saves reports and local registry entries. The market PowerShell command opens a text-mode terminal with dashboard and research screens. A separate Rust matching engine has focused correctness tests.

## Priority order

1. Expand verification of data handling, execution timing, fees, slippage, and registry behavior.
2. Review and maintain the NSE session calendar and test data checks against permitted reference data.
3. Improve research evaluation with more walk-forward periods, benchmarks, cost sensitivity, and statistical checks.
4. Improve research workflow feedback and report navigation in the text terminal.
5. Evaluate optional market-data and broker integrations only after requirements, security controls, and paper-trading validation are defined.

## Acceptance principles

- Keep source provenance and assumptions visible in every result.
- Treat unusual or incomplete input data as a review concern.
- Label synthetic and unverified order-book data clearly.
- Measure software behavior before making performance claims.
- Keep simulations and research separate from real order execution.

See [README_PROJECT.md](README_PROJECT.md) for the purpose and [README_TECHNICAL.md](README_TECHNICAL.md) for current commands and limitations.
