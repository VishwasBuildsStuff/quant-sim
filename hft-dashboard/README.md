# EXCHEQUER Terminal and Optional Browser Dashboard

This folder contains the main Windows text terminal and an optional, separate FastAPI browser dashboard. The text terminal is the primary interface. It displays local research reports and can guide a local dataset through validation and supported research commands.

## Text terminal

From the repository root, run powershell -ExecutionPolicy Bypass -File .\setup.ps1, open a new PowerShell window, and type market. Use market --help for commands. The terminal includes Dashboard, History, About, Register, Login, and Research screens. Its local user accounts are a convenience feature, not hosted identity management.

## Optional browser dashboard

The browser dashboard is separate from the text terminal and the research CLI. From this directory:

~~~powershell
python -m pip install -r requirements.txt
python dashboard_server.py
~~~

Then open http://localhost:8000. Data shown by this older dashboard may be simulated or locally generated. Do not interpret it as a connected NSE feed or broker execution screen.

## Main files

- terminal_app.py parses market actions and help.
- terminal_ui.py renders screens and keyboard interaction.
- terminal_artifacts.py reads local research reports.
- terminal_auth.py handles local terminal accounts.
- dashboard_server.py starts the separate browser application.

The terminal and dashboard are for local research and simulation. They do not establish live trading capability.
