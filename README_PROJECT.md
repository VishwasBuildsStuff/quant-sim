# EXCHEQUER: What We’re Building

EXCHEQUER is a local research workspace for people who want to test ideas about Indian stocks and understand exactly what went into each result.

## The problem we’re trying to solve

A backtest can look impressive for the wrong reasons. It may use a changed data file, leave out trading costs, or make decisions with information that would not have been available at the time. If the inputs and assumptions are not recorded, it is difficult for someone else—or your future self—to repeat the experiment and see how the result was produced.

EXCHEQUER is being built to make that research process easier to inspect and repeat. It brings local market data, simple strategy experiments, realistic cost assumptions, and experiment records into one workflow.

## How it works today

1. Start with a local CSV or Parquet file of historical prices, or request available NSE daily history.
2. Check dates against the NSE calendar, flag unusual price or volume behavior, and keep a fingerprint of the original data. Flagged files pause for review before a backtest can proceed.
3. Run a simple strategy against the history. Candle signals use completed candles and are filled at the following candle’s open, with fees and slippage recorded.
4. Optionally adjust a separate copy of the prices for stock splits, bonus issues, and dividends while keeping the original file unchanged.
5. Review a JSON record and an HTML report. The run’s settings, review findings, and data fingerprint are also saved in a local, hash-linked experiment registry.

The goal is not to tell anyone which stock to buy. It is to help researchers ask clearer questions, compare experiments fairly, and notice when a result depends on a particular dataset or assumption.

## What EXCHEQUER is not

- It does not send orders to a broker.
- A successful backtest does not show that a strategy will make money later.
- Delayed NSE quotes are informational and are separate from historical strategy inputs.
- Synthetic order-book examples are not real market depth or evidence of executable returns.
- The bundled NSE holiday calendar covers 2024–2026 and needs reviewed updates for later years. The anomaly detector is a first-pass review aid, not proof that data is clean.

## Where the project is headed

The build order favors trust in the results before adding more interface features:

1. Verify the matching engine and core execution behavior.
2. Record each experiment with its data hash and assumptions.
3. Expand the calendar and validate data checks against more permitted datasets.
4. Add chronological walk-forward evaluation, cost sensitivity, benchmarks, and statistical checks.
5. Consider a richer terminal interface after the command-line research workflow is dependable.

## Try it

On Windows, run `setup.ps1` once, reopen PowerShell, then type `market` from any folder to open the text-mode terminal. The technical guide has setup instructions and commands: [README_TECHNICAL.md](README_TECHNICAL.md).

