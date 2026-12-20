# EXCHEQUER Terminal Status

This note records the local terminal work and its current boundaries. It is not a production-readiness claim.

## Available

- market opens the Windows text-mode terminal after setup.
- Dashboard, History, About, Register, and Login screens are available.
- The Dashboard reads local JSON and HTML research reports.
- The Research screen selects a local CSV or Parquet dataset, invokes validation, and guides users through supported research runs.
- Forms support keyboard navigation, with field input kept separate from global shortcuts.

## Limits

The terminal does not show a connected live exchange feed and does not place broker orders. The optional browser dashboard is a separate component. Local account screens are a convenience feature, not hosted identity or access control for a trading service.

## Run

~~~powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
~~~

Open a new PowerShell window, run market, and use market --help for controls. See [README_TECHNICAL.md](README_TECHNICAL.md) for the research workflow and [the terminal README](hft-dashboard/README.md) for this folder.
