# Building a Quantitative Research and Simulation System

This document is a learning roadmap for research and simulation software. It does not describe a completed or production HFT deployment. EXCHEQUER's current delivered workflow is local historical research, a Windows text terminal, and a separately tested Rust matching-engine component.

## Suggested learning sequence

1. Define data formats, timestamps, symbol identity, and provenance.
2. Build deterministic market-data validation and retain original input.
3. Implement a historical simulator with explicit signal timing, fills, fees, and slippage.
4. Compare against simple benchmarks and reserve chronological data for evaluation.
5. Verify order matching, book invariants, partial fills, and failure cases with focused tests.
6. Add replay and simulation tools with synthetic data clearly labeled.
7. Add monitoring and a user interface after research outputs can be reproduced.
8. Treat live feeds, broker access, security, and operations as separate projects with dedicated testing.

## EXCHEQUER mapping

Local candle research and validation are under hft-strategies/research_platform/. The user terminal is in hft-dashboard/terminal_*.py. The Rust matching engine is in hft-matching-engine/. Market simulation examples are under hft-simulation/. Detailed order-book strategy proposals are in ORDER_BOOK_IMBALANCE_BLUEPRINT.md and STAT_ARB_BLUEPRINT.md.

These folders are not a single low-latency production system. Performance goals in design notes must be benchmarked before being treated as measurements.
