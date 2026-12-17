param(
    [int]$Port = 8787,
    [string]$HostAddr = "127.0.0.1",
    [switch]$InitFirst,
    [switch]$WebOnly
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$env:PYTHONPATH = Join-Path $Root "backend"

if ($InitFirst) {
    Write-Host "[GTDumper] Running initial local + live telemetry + Akamai CDN pre-release hunt..." -ForegroundColor Cyan
    python -m gtdumper init
}

$DesktopExe = Join-Path $Root "GTDumper.exe"
if (-not $WebOnly -and (Test-Path $DesktopExe)) {
    Write-Host "[GTDumper] Launching native Windows Desktop GUI (GTDumper.exe)..." -ForegroundColor Green
    Start-Process -FilePath $DesktopExe -WorkingDirectory $Root
    exit 0
}

Write-Host "[GTDumper] Starting Web Command Center on http://${HostAddr}:${Port} ..." -ForegroundColor Green
python -m gtdumper serve --host $HostAddr --port $Port
