# Run only from an extracted, commit-bound package. Windows PowerShell 5.1+.
# Every market-data source starts OFF unless the operator approves it here.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)]
    [ValidatePattern('^[0-9a-f]{64}$')]
    [string]$Commit,
    [string]$InstallRoot = 'C:\ALODBE-2.0',
    [string]$Python = 'C:\Python312\python.exe',
    [ValidateRange(1024,65535)][int]$Port = 8710,
    [ValidateSet('core','full')][string]$Profile = 'full',
    [string]$LegacyV131,
    [string]$EtreStatusFile,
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
    # Prompts for the AI Office read token; it is stored with DPAPI, never on a command line.
    [switch]$OfficeReadToken
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw 'PYTHON_312_NOT_FOUND' }
$entry = Join-Path $PSScriptRoot 'windows_deploy.py'
$argv = @('-I','-B',$entry,'install','--root',$InstallRoot,'--commit',$Commit,
    '--port',[string]$Port,'--profile',$Profile)
if ($LegacyV131) { $argv += @('--legacy-v131',$LegacyV131) }
if ($EtreStatusFile) { $argv += @('--etre-status-file',$EtreStatusFile) }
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
if ($OfficeReadToken) {
    $argv += '--office-read-token-stdin'
    $secure = Read-Host -AsSecureString 'AI Office read token'
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {
        [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) | & $Python @argv
    } finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
} else {
    & $Python @argv
}
if ($LASTEXITCODE -ne 0) { throw "ALODBE_INSTALL_FAILED_EXIT_$LASTEXITCODE" }
