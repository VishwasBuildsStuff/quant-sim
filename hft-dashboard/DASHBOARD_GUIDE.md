# Optional EXCHEQUER Browser Dashboard Guide

This guide covers the separate FastAPI browser dashboard in this folder. The primary market interface is a Windows text terminal, and historical strategy research is run by hft-strategies/research_cli.py.

## Start locally

~~~powershell
python -m pip install -r requirements.txt
python dashboard_server.py
~~~

Open http://localhost:8000 on the same computer. Stop the server with Ctrl+C.

## Interpretation

This dashboard is a local monitoring and simulation interface. Any generated prices, agents, order books, or trades are examples unless their source is explicitly established in the running implementation. The dashboard does not prove that a market feed is connected, and it does not route broker orders.

For the main terminal and research workflow, see [README.md](README.md) and [the CLI reference](../hft-strategies/RESEARCH_CLI.md).
