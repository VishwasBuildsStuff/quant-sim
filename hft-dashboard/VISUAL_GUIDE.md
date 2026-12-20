# EXCHEQUER Interface Guide

## Windows text terminal

Run market in PowerShell after setup. The text-mode interface shows local system status, recent saved research artifacts, and keyboard controls. Its Research screen selects local CSV or Parquet files, displays validation, and invokes supported research runs. Forms accept keyboard navigation and submission.

Use market --help to see current commands and controls. The terminal does not show live exchange prices unless a future integration is explicitly added.

## Optional browser dashboard

The older browser dashboard can be started with python dashboard_server.py from this directory after installing requirements.txt. It is a separate local application. Generated or simulated panels should be treated as examples, not exchange data or live account state.

For component details, see [README.md](README.md). For research assumptions, see [RESEARCH_CLI.md](../hft-strategies/RESEARCH_CLI.md).
