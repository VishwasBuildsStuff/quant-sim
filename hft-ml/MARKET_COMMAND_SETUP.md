# EXCHEQUER Market Command Setup

The supported market command is registered by setup.ps1 in the repository root. From that folder, run:

~~~powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
~~~

Open a new PowerShell window and type market. This launches the Windows text terminal in hft-dashboard. Use market --help for current commands.

This setup is separate from scripts and aliases previously created inside hft-ml. Do not add multiple profile aliases for market. The terminal account is local to the computer.
