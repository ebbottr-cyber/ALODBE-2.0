# Build the PWA into frontend/dist; the backend then serves it on port 8710.
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..\frontend")
npm ci
npm run build
