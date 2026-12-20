# How to Run EXCHEQUER

This guide starts the Windows text terminal and the local NSE research workflow. Commands assume PowerShell is open at the repository root.

## Start the terminal

Run setup once:

~~~powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
~~~

Open a new PowerShell window and type market. Use market --help for the command guide. The terminal provides Dashboard, About, History, Register, Login, and Research screens. The Dashboard displays local research reports. Research uses files in the project's data/ folder. Account information is local to this installation.

## Fetch and inspect data

~~~powershell
python .\hft-strategies\research_cli.py history RELIANCE --months 3 --out .\data\RELIANCE.csv
python .\hft-strategies\research_cli.py validate .\data\RELIANCE.csv --symbol RELIANCE
~~~

History retrieval is limited to three months per request. Validation may report missing sessions or unusual observations. Inspect those findings before approving a run.

## Run a backtest or comparison

~~~powershell
python .\hft-strategies\research_cli.py backtest .\data\RELIANCE.csv --symbol RELIANCE --strategy tsmom --params '{"lookback":20}'
python .\hft-strategies\research_cli.py compare .\data\RELIANCE.csv --symbol RELIANCE --split-date 2026-10-01
~~~

When validation requires review, copy the data hash and review-context hash printed by validate into --approve-data-hash and --approve-validation-hash, and add a review explanation with --approval-note. Avoid shell placeholders such as <DATA_SHA256> in PowerShell because < is an operator.

JSON and HTML reports are saved under research_runs/. For detail, see [the technical guide](README_TECHNICAL.md) and [the CLI reference](hft-strategies/RESEARCH_CLI.md). The project currently provides research and simulation. It does not route trades to a broker.
