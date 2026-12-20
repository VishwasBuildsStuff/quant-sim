# EXCHEQUER Quick Start

## Windows text terminal

From the project root, run:

~~~powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
~~~

Open a new PowerShell session and type market. Use market --help to see commands. Use market research to inspect local data and start a research run.

## Research CLI

Install Python 3.10 or later, pandas, and numpy. Install pyarrow if you plan to use Parquet files. Then, from the repository root:

~~~powershell
python .\hft-strategies\research_cli.py --help
python .\hft-strategies\research_cli.py history RELIANCE --months 3 --out .\data\RELIANCE.csv
python .\hft-strategies\research_cli.py validate .\data\RELIANCE.csv --symbol RELIANCE
~~~

Inspect validation findings. If review is required, rerun only after checking the data and supplying both hashes printed by validate plus a meaningful approval note.

Example strategy run:

~~~powershell
python .\hft-strategies\research_cli.py backtest .\data\RELIANCE.csv --symbol RELIANCE --strategy tsmom --params '{"lookback":20}'
~~~

By default, reports and the experiment registry go to research_runs/. For complete options, see [RESEARCH_CLI.md](../hft-strategies/RESEARCH_CLI.md).
