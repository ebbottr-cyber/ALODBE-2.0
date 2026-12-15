# Start the ALODBE 2.0 backend on port 8710 (Windows Server 2022 / Windows 10+).
# Requires Python 3.12 (py launcher). Does not install a service; run manually.
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
if (-not (Test-Path ".venv")) { py -3.12 -m venv .venv }
& .\.venv\Scripts\python.exe -m pip install -q -e "backend[dev]"
& .\.venv\Scripts\python.exe -m alodbe
