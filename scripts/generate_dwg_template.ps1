[CmdletBinding()]
param(
    [string]$OutputPath = '',
    [switch]$Force
)
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$root = Split-Path -Parent $here
if ([string]::IsNullOrWhiteSpace($OutputPath)) { $OutputPath = Join-Path $root 'assets\empty_r2010.dwg' }
$OutputPath = [IO.Path]::GetFullPath($OutputPath)
$logDir = Join-Path $root 'logs'; New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir 'generate_dwg_template.log'
function Log([string]$m) { Add-Content -LiteralPath $logFile -Encoding UTF8 -Value (('[' + (Get-Date).ToString('s') + '] ' + $m)) ; Write-Host $m }
if ((Test-Path -LiteralPath $OutputPath) -and -not $Force) {
    Log ('[sku] output exists (use -Force to regenerate): ' + $OutputPath)
    exit 0
}
$parent = Split-Path -Parent $OutputPath
if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
$tmpPath = $OutputPath + '.tmp-' + $PID + '.dwg'
if (Test-Path -LiteralPath $tmpPath) { Remove-Item -LiteralPath $tmpPath -Force }
try {
    $acad = $null
    try { $acad = [Runtime.InteropServices.Marshal]::GetActiveObject('AutoCAD.Application') }
    catch { throw 'No running AutoCAD COM instance. Start AutoCAD 2024 once and rerun generate_dwg_template.ps1; template generation needs AutoCAD COM.' }
    Log '[sku] connected to AutoCAD; creating new blank drawing...'
    $doc = $null
    for ($try = 1; $try -le 20 -and -not $doc; $try++) {
        try { $doc = $acad.Documents.Add() }
        catch { Log ('[sku] Documents.Add busy attempt ' + $try + ': ' + $_.Exception.Message); Start-Sleep -Milliseconds 1000 }
    }
    if (-not $doc) { throw 'AutoCAD Documents.Add was rejected repeatedly (application busy). Retry when AutoCAD is idle.' }
    $closed = $false
    try {
        $msCount = $null
        for ($try2 = 1; $try2 -le 20; $try2++) {
            try { $msCount = $doc.ModelSpace.Count; break }
            catch { Log ('[sku] ModelSpace.Count busy attempt ' + $try2 + ': ' + $_.Exception.Message); Start-Sleep -Milliseconds 1000 }
        }
        if ($null -eq $msCount) { throw 'AutoCAD ModelSpace.Count was rejected repeatedly.' }
        if ($msCount -ne 0) { throw ('new drawing modelspace is not empty: ' + $msCount) }
        # AcSaveAsType ac2010_dwg = 48 (AutoCAD 2010 DWG / AC1024)
        $saved = $false
        for ($try3 = 1; $try3 -le 20; $try3++) {
            try { $doc.SaveAs($tmpPath, 48); $saved = $true; break }
            catch { Log ('[sku] SaveAs busy attempt ' + $try3 + ': ' + $_.Exception.Message); Start-Sleep -Milliseconds 1000 }
        }
        if (-not $saved) { throw 'AutoCAD SaveAs was rejected repeatedly.' }
        for ($try4 = 1; $try4 -le 20; $try4++) {
            try { $doc.Close($false); $closed = $true; break }
            catch { Log ('[sku] Close busy attempt ' + $try4 + ': ' + $_.Exception.Message); Start-Sleep -Milliseconds 1000 }
        }
        if (-not $closed) { throw 'AutoCAD Close was rejected repeatedly.' }
        $b = [IO.File]::ReadAllBytes($tmpPath)
        $magic = [Text.Encoding]::ASCII.GetString($b, 0, 6)
        if ($magic -ne 'AC1024') { throw ('unexpected DWG magic: ' + $magic) }
        if (Test-Path -LiteralPath $OutputPath) { Remove-Item -LiteralPath $OutputPath -Force }
        Move-Item -LiteralPath $tmpPath -Destination $OutputPath
        Log ('[sku] generated blank R2010 DWG: ' + $OutputPath + ' bytes=' + $b.Length + ' magic=' + $magic)
        Write-Output ('GENERATE_DWG_TEMPLATE_OK ' + $OutputPath + ' ' + $magic + ' ' + $b.Length)
    } finally {
        if ($doc -and -not $closed) { try { $doc.Close($false) } catch {} }
    }
} catch {
    Log ('[sku] FAIL ' + $_.Exception.Message)
    if (Test-Path -LiteralPath $tmpPath) { try { Remove-Item -LiteralPath $tmpPath -Force } catch {} }
    Write-Error $_.Exception.Message
    exit 1
}
