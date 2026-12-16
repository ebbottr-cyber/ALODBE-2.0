# Change operator-approved sources of an existing install. Stop the backend first.
# Every switch left out is turned OFF; this replaces the whole operator configuration.
[CmdletBinding()]
param(
    [switch]$ApproveBinanceObservations,
    [switch]$ApproveSolanaObservations,
    [switch]$BealodAutoScan,
    # mint:pool:quote_mint entries, comma separated (stable quote mints only).
    [string]$BealodWatchlist,
    [switch]$ApproveBealodSizeQuotes,
    # Equity markets with a licensed operator quote feed, e.g. 'bist,xetra'.
    [string]$QuoteFeedMarkets,
    # e.g. 'bist=THYAO,ASELS;nasdaq=AAPL;binance_futures=BTCUSDT,ETHUSDT'
    [string]$AutoPaperUniverse,
    [string]$EtreSignalFile,
    # etre_file (operator signal file) or alodbe_trend_v1 (ALODBE's own trend rule, not ETRE).
    [ValidateSet('etre_file','alodbe_trend_v1')][string]$BinanceSignalSource = 'etre_file',
    # Scanner-driven BEALOD watchlist (needs Solana observations).
    [switch]$BealodDynamicWatchlist,
    [switch]$ApproveBinanceStream,
    [switch]$ApproveBealodGecko,
    [switch]$ApproveBealodDex,
    [switch]$ApproveEquitySync,
    [string]$DelayedEquityFeeds,
    [ValidateRange(1024,65535)][int]$OfficeHealthPort = 0,
    [string]$OfficeCaFile,
    [switch]$OfficeReadToken,
    [switch]$KeepOfficeReadToken
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'INSTALL_NOT_FOUND' }
$argv = @('-I','-B',(Join-Path $PSScriptRoot 'windows_deploy.py'),'configure')
if ($ApproveBinanceObservations) { $argv += '--approve-binance-observations' }
if ($ApproveSolanaObservations) { $argv += '--approve-solana-observations' }
if ($BealodAutoScan) { $argv += '--bealod-auto-scan' }
if ($BealodWatchlist) { $argv += @('--bealod-watchlist',$BealodWatchlist) }
if ($ApproveBealodSizeQuotes) { $argv += '--approve-bealod-size-quotes' }
if ($QuoteFeedMarkets) { $argv += @('--quote-feed-markets',$QuoteFeedMarkets) }
if ($AutoPaperUniverse) { $argv += @('--auto-paper-universe',$AutoPaperUniverse) }
if ($EtreSignalFile) { $argv += @('--etre-signal-file',$EtreSignalFile) }
$argv += @('--binance-signal-source',$BinanceSignalSource)
if ($BealodDynamicWatchlist) { $argv += '--bealod-dynamic-watchlist' }
if ($ApproveBinanceStream) { $argv += '--approve-binance-stream' }
if ($ApproveBealodGecko) { $argv += '--approve-bealod-gecko' }
if ($ApproveBealodDex) { $argv += '--approve-bealod-dex' }
if ($ApproveEquitySync) { $argv += '--approve-equity-sync' }
if ($DelayedEquityFeeds) { $argv += @('--delayed-equity-feeds',$DelayedEquityFeeds) }
if ($OfficeHealthPort -ne 0) { $argv += @('--office-health-port',[string]$OfficeHealthPort) }
if ($OfficeCaFile) { $argv += @('--office-ca-file',$OfficeCaFile) }
if ($KeepOfficeReadToken) { $argv += '--keep-office-read-token' }
if ($OfficeReadToken) {
    $argv += '--office-read-token-stdin'
    $secure = Read-Host -AsSecureString 'AI Office read token'
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {
        [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) | & $python @argv
    } finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
} else {
    & $python @argv
}
if ($LASTEXITCODE -ne 0) { throw "ALODBE_CONFIGURE_FAILED_EXIT_$LASTEXITCODE" }
