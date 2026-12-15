<#
.SYNOPSIS
  ALODBE 2.0 VPS preflight: READ-ONLY checks before installing V2.0.014.

.DESCRIPTION
  Writes no file, changes no setting, starts/stops no service or process, opens no
  firewall port, and does not touch the existing AI Office. It only reads OS, CPU,
  memory, disk, Python, port, clock and (optionally) outbound reachability.
  Every line is PASS / WARN / FAIL; the last line is the overall result.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\vps_preflight.ps1 -InstallRoot C:\ALODBE
#>
[CmdletBinding()]
param(
    [string]$InstallRoot = 'C:\ALODBE',
    [int]$Port = 8710,
    [int]$OfficeBudgetGB = 8,
    [int]$MinFreeDiskGB = 15,
    [switch]$CheckNetwork
)
$ErrorActionPreference = 'Stop'
$script:fail = 0
$script:warn = 0

function Report([string]$Status, [string]$Name, [string]$Detail) {
    if ($Status -eq 'FAIL') { $script:fail++ }
    if ($Status -eq 'WARN') { $script:warn++ }
    Write-Output ("{0,-4} {1}: {2}" -f $Status, $Name, $Detail)
}

Write-Output 'ALODBE V2.0.014 VPS PREFLIGHT (read-only)'

# --- operating system / CPU ----------------------------------------------------------
$os = Get-CimInstance -ClassName Win32_OperatingSystem
$caption = [string]$os.Caption
if ($caption -match 'Windows Server 2022') {
    Report 'PASS' 'os' "$caption build $($os.BuildNumber)"
} else {
    Report 'WARN' 'os' "$caption (tested target: Windows Server 2022)"
}
$cpu = Get-CimInstance -ClassName Win32_Processor
$logical = ($cpu | Measure-Object -Property NumberOfLogicalProcessors -Sum).Sum
$cpuName = ($cpu | Select-Object -First 1).Name
Report 'PASS' 'cpu' "$cpuName, $logical logical processors"
# Windows Job Objects with JOB_OBJECT_LIMIT_JOB_MEMORY exist since Windows 8 / 2012.
if ([int]$os.BuildNumber -ge 9200) {
    Report 'PASS' 'job_objects' 'supported (training tree memory limit enforceable)'
} else {
    Report 'FAIL' 'job_objects' 'OS too old for job memory limits'
}

# --- memory --------------------------------------------------------------------------
$totalGB = [math]::Round($os.TotalVisibleMemorySize / 1MB, 1)
$freeGB = [math]::Round($os.FreePhysicalMemory / 1MB, 1)
$leftGB = [math]::Round($totalGB - $OfficeBudgetGB, 1)
Report 'PASS' 'memory_total' "$totalGB GB total, $freeGB GB free now (measured)"
if ($leftGB -lt 6) {
    Report 'FAIL' 'memory_budget' "$leftGB GB left after AI Office budget $OfficeBudgetGB GB"
} elseif ($freeGB -lt 4) {
    Report 'WARN' 'memory_budget' "only $freeGB GB free now; research jobs will be queued"
} else {
    Report 'PASS' 'memory_budget' "$leftGB GB after AI Office budget; training cap default 4096 MiB"
}
$top = Get-Process | Sort-Object -Property WorkingSet64 -Descending | Select-Object -First 8
foreach ($p in $top) {
    Write-Output ("INFO process: {0} pid={1} ws={2} MB" -f $p.ProcessName, $p.Id,
        [math]::Round($p.WorkingSet64 / 1MB))
}

# --- disk ----------------------------------------------------------------------------
$drive = [System.IO.Path]::GetPathRoot($InstallRoot)
$disk = Get-CimInstance -ClassName Win32_LogicalDisk -Filter ("DeviceID='{0}'" -f $drive.TrimEnd('\'))
if ($null -eq $disk) {
    Report 'FAIL' 'disk' "drive $drive not found"
} else {
    $diskFree = [math]::Round($disk.FreeSpace / 1GB, 1)
    $status = if ($diskFree -ge $MinFreeDiskGB) { 'PASS' } else { 'FAIL' }
    Report $status 'disk' "$diskFree GB free on $drive (need $MinFreeDiskGB GB)"
}
if (Test-Path -LiteralPath $InstallRoot) {
    Report 'WARN' 'install_root' "$InstallRoot exists (installer refuses to overwrite)"
} else {
    Report 'PASS' 'install_root' "$InstallRoot does not exist yet"
}

# --- Python 3.12 ---------------------------------------------------------------------
$py = Get-Command -Name py -ErrorAction SilentlyContinue
if ($null -ne $py) {
    $ver = (& py -3.12 -c "import sys; print('%d.%d.%d' % sys.version_info[:3])" 2>$null)
    if ($LASTEXITCODE -eq 0 -and $ver -like '3.12.*') {
        Report 'PASS' 'python' "CPython $ver via py launcher"
    } else {
        Report 'FAIL' 'python' 'py launcher present but Python 3.12 not found'
    }
} else {
    Report 'FAIL' 'python' 'py launcher not found (install Python 3.12 x64)'
}

# --- port / existing services ----------------------------------------------------------
$listen = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($null -eq $listen) {
    Report 'PASS' 'port' "$Port is free"
} else {
    $owner = ($listen | Select-Object -First 1).OwningProcess
    Report 'FAIL' 'port' "$Port already listening (pid $owner); choose another -Port"
}
$listeners = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue |
    Where-Object { $_.LocalAddress -in @('127.0.0.1', '::1', '0.0.0.0', '::') } |
    Sort-Object -Property LocalPort -Unique | Select-Object -First 30
foreach ($l in $listeners) {
    Write-Output ("INFO listening: {0}:{1} pid={2}" -f $l.LocalAddress, $l.LocalPort, $l.OwningProcess)
}
Report 'PASS' 'ai_office' 'not touched by preflight or installer (listed above only)'

# --- clock -----------------------------------------------------------------------------
$w32 = (& w32tm /query /status 2>$null) -join ' '
if ($LASTEXITCODE -eq 0 -and $w32 -match 'Source') {
    Report 'PASS' 'clock_sync' (($w32 -replace '\s+', ' ').Substring(0, [math]::Min(160, $w32.Length)))
} else {
    Report 'WARN' 'clock_sync' 'w32tm status unavailable; quote freshness checks need an accurate clock'
}

# --- network (optional, read-only TCP connect) ---------------------------------------------
if ($CheckNetwork) {
    foreach ($h in @('pypi.org', 'files.pythonhosted.org', 'fapi.binance.com',
            'api.dexscreener.com', 'lite-api.jup.ag', 'api.mainnet-beta.solana.com')) {
        $ok = Test-NetConnection -ComputerName $h -Port 443 -InformationLevel Quiet -WarningAction SilentlyContinue
        $status = if ($ok) { 'PASS' } else { 'WARN' }
        Report $status "net_$h" ($(if ($ok) { 'reachable:443' } else { 'not reachable' }))
    }
} else {
    Write-Output 'INFO network: skipped (add -CheckNetwork for read-only TCP probes)'
}

Write-Output 'INFO real_orders: never (paper only); this script changed nothing'
if ($script:fail -gt 0) {
    Write-Output "PREFLIGHT_FAIL ($script:fail fail, $script:warn warn)"
    exit 1
}
Write-Output "PREFLIGHT_PASS ($script:warn warn)"
exit 0
