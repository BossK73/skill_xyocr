[CmdletBinding()]
param(
    [string]$Path = '',
    [string]$Config = '',
    [string]$Page = '',
    [switch]$Force,
    [switch]$ShowReview,
    [string]$ReviewOut = '',
    [string]$OutputDir = '',
    [string]$Root = '',
    [switch]$FindOnly
)

$ErrorActionPreference = 'Stop'

function Test-PythonFile([string]$p) {
    if ([string]::IsNullOrWhiteSpace($p)) { return $false }
    return (Test-Path -LiteralPath $p -PathType Leaf)
}

function Find-FromRoot([string]$root) {
    if ([string]::IsNullOrWhiteSpace($root)) { return '' }
    $candidates = @()
    $versions = Join-Path $root 'versions'
    if (Test-Path -LiteralPath $versions -PathType Container) {
        $dirs = @(Get-ChildItem -LiteralPath $versions -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending)
        foreach ($d in $dirs) {
            $candidates += (Join-Path $d.FullName 'resources\vendor\python\python.exe')
        }
    }
    $candidates += (Join-Path $root 'resources\vendor\python\python.exe')
    $candidates += (Join-Path $root 'vendor\python\python.exe')
    foreach ($c in $candidates) {
        if (Test-PythonFile $c) { return (Resolve-Path -LiteralPath $c).Path }
    }
    return ''
}

$found = ''
if (Test-PythonFile $env:XYOCR_WORKBUDDY_PYTHON) { $found = (Resolve-Path -LiteralPath $env:XYOCR_WORKBUDDY_PYTHON).Path }

if ([string]::IsNullOrWhiteSpace($found) -and -not [string]::IsNullOrWhiteSpace($Root)) {
    $found = Find-FromRoot $Root
}

# Common install roots and executable directory from PATH.
if ([string]::IsNullOrWhiteSpace($found)) {
    $roots = @()
    if ($env:LOCALAPPDATA) { $roots += (Join-Path $env:LOCALAPPDATA 'Programs\WorkBuddy'); $roots += (Join-Path $env:LOCALAPPDATA 'WorkBuddy') }
    if ($env:ProgramFiles) { $roots += (Join-Path $env:ProgramFiles 'WorkBuddy') }
    if (${env:ProgramFiles(x86)}) { $roots += (Join-Path ${env:ProgramFiles(x86)} 'WorkBuddy') }
    if ($env:ProgramData) { $roots += (Join-Path $env:ProgramData 'WorkBuddy') }
    if ($env:APPDATA) { $roots += (Join-Path $env:APPDATA 'WorkBuddy') }
    if ($env:USERPROFILE) { $roots += (Join-Path $env:USERPROFILE 'WorkBuddy') }
    $cmd = Get-Command 'WorkBuddy.exe' -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source) { $roots += (Split-Path -Parent $cmd.Source) }
    foreach ($r in $roots) {
        if ([string]::IsNullOrWhiteSpace($found)) { $found = Find-FromRoot $r }
        if (-not [string]::IsNullOrWhiteSpace($found)) { break }
    }
}

# Windows registry pointers (bounded): App Paths and explicit uninstall entries.
if ([string]::IsNullOrWhiteSpace($found)) {
    try {
        foreach ($k in @('HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\WorkBuddy.exe',
                          'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\WorkBuddy.exe')) {
            if (Test-Path -LiteralPath $k) {
                $item = Get-Item -LiteralPath $k
                $v = [string]$item.GetValue('')
                if (Test-PythonFile $v) {
                    $found = Find-FromRoot (Split-Path -Parent $v)
                }
            }
        }
    } catch { }
    if ([string]::IsNullOrWhiteSpace($found)) {
        try {
            $unroots = @('HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*',
                         'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*',
                         'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*')
            foreach ($ur in $unroots) {
                $entries = @(Get-ItemProperty -Path $ur -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like '*WorkBuddy*' })
                foreach ($e in $entries) {
                    if ($e.InstallLocation) { $found = Find-FromRoot ([string]$e.InstallLocation) }
                    if ([string]::IsNullOrWhiteSpace($found) -and $e.DisplayIcon) {
                        $di = ([string]$e.DisplayIcon).Trim('"')
                        $comma = $di.IndexOf(',')
                        if ($comma -ge 0) { $di = $di.Substring(0, $comma) }
                        if (Test-PythonFile $di) { $found = Find-FromRoot (Split-Path -Parent $di) }
                    }
                    if (-not [string]::IsNullOrWhiteSpace($found)) { break }
                }
                if (-not [string]::IsNullOrWhiteSpace($found)) { break }
            }
        } catch { }
    }
}

# First look at running WorkBuddy process paths (targeted, no full-disk scan).
if ([string]::IsNullOrWhiteSpace($found)) {
    try {
        $procs = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -like '*WorkBuddy*' })
        foreach ($p in $procs) {
            $exe = ''
            try { $exe = [string]$p.Path } catch { $exe = '' }
            if ([string]::IsNullOrWhiteSpace($exe)) { continue }
            $dir = Split-Path -Parent $exe
            $found = Find-FromRoot $dir
            if ([string]::IsNullOrWhiteSpace($found)) { $found = Find-FromRoot (Split-Path -Parent $dir) }
            if (-not [string]::IsNullOrWhiteSpace($found)) { break }
        }
    } catch { }
}

# Last resort: the python on PATH (may be a usable stdlib interpreter).
if ([string]::IsNullOrWhiteSpace($found)) {
    try {
        $py = Get-Command 'python.exe' -ErrorAction SilentlyContinue
        if ($py -and (Test-PythonFile $py.Source)) { $found = $py.Source }
    } catch { }
}

if ([string]::IsNullOrWhiteSpace($found)) {
    Write-Output '{"ok": false, "error": "workbuddy_python_not_found", "hint": "set XYOCR_WORKBUDDY_PYTHON or pass -Root"}'
    exit 1
}

if ($FindOnly) {
    Write-Output $found
    exit 0
}

if ([string]::IsNullOrWhiteSpace($Path)) {
    Write-Output '{"ok": false, "error": "missing -Path input file"}'
    exit 1
}

$jobScript = Join-Path $PSScriptRoot 'ocr_job.py'
if (-not (Test-Path -LiteralPath $jobScript -PathType Leaf)) {
    Write-Output '{"ok": false, "error": "ocr_job.py missing next to wb_cache_lookup.ps1"}'
    exit 1
}

$pyArgs = @($jobScript, 'lookup', $Path)
if (-not [string]::IsNullOrWhiteSpace($Config)) { $pyArgs += @('--config', $Config) }
if (-not [string]::IsNullOrWhiteSpace($Page)) { $pyArgs += @('--page', $Page) }
if (-not [string]::IsNullOrWhiteSpace($OutputDir)) { $pyArgs += @('--output-dir', $OutputDir) }
if ($Force) { $pyArgs += '--force' }
if ($ShowReview) {
    $reviewOut = $ReviewOut
    if ([string]::IsNullOrWhiteSpace($reviewOut)) {
        $reviewOut = Join-Path ([IO.Path]::GetTempPath()) ('xyocr-review-' + [guid]::NewGuid().ToString('N') + '.md')
    }
    # WorkBuddy's PowerShell tool drops blank lines from stdout.  The Python
    # side writes exact UTF-8 Markdown to this file and prints JSON with review_path.
    $pyArgs += @('--show-review', '--env-check', '--review-out', $reviewOut)
}

& $found @pyArgs
exit $LASTEXITCODE
