[CmdletBinding()]
param(
    [string]$InstallRoot = '',
    [string]$ModelDir = '',
    [string]$VenvDir = '',
    [string]$SkillDir = '',
    [string]$PythonVersion = '',
    [string]$UvExe = '',
    [string]$UvPythonDir = '',
    [switch]$RecreateVenv,
    [string]$AccoreConsoleExe = '',
    [switch]$SkipDependencies,
    [switch]$SkipCopy
)

$ErrorActionPreference = 'Stop'
$scriptDir = $PSScriptRoot
$sourceRoot = Split-Path -Parent $scriptDir
$pythonPinFile = Join-Path $scriptDir '.python-version'
if ([string]::IsNullOrWhiteSpace($PythonVersion)) {
    if (Test-Path -LiteralPath $pythonPinFile) { $PythonVersion = (Get-Content -LiteralPath $pythonPinFile -Raw).Trim() }
    if ([string]::IsNullOrWhiteSpace($PythonVersion)) { $PythonVersion = '3.12' }
}
function Resolve-Abs([string]$p) {
    if ([string]::IsNullOrWhiteSpace($p)) { return '' }
    $p = $p.Trim().Trim('"')
    if ($p.StartsWith('~')) { $p = Join-Path $env:USERPROFILE $p.Substring(1).TrimStart('\','/') }
    if (-not [IO.Path]::IsPathRooted($p)) { $p = Join-Path (Get-Location).Path $p }
    return [IO.Path]::GetFullPath($p)
}
if ([string]::IsNullOrWhiteSpace($SkillDir)) { $SkillDir = Join-Path $env:USERPROFILE '.workbuddy\skills\xyocr' }
$SkillDir = Resolve-Abs $SkillDir
$cfgPath = Join-Path $SkillDir 'config.json'
$existingConfig = $null
if (Test-Path -LiteralPath $cfgPath) {
    try { $existingConfig = Get-Content -LiteralPath $cfgPath -Raw -Encoding UTF8 | ConvertFrom-Json }
    catch { Write-Host ('[xyocr] existing config unreadable; a new config will be written: ' + $_.Exception.Message); $existingConfig = $null }
}
if ([string]::IsNullOrWhiteSpace($InstallRoot)) {
    if ($existingConfig -and -not [string]::IsNullOrWhiteSpace([string]$existingConfig.installRoot)) { $InstallRoot = [string]$existingConfig.installRoot } else { $InstallRoot = $SkillDir }
}
$InstallRoot = Resolve-Abs $InstallRoot
if ([string]::IsNullOrWhiteSpace($ModelDir)) {
    if ($existingConfig -and -not [string]::IsNullOrWhiteSpace([string]$existingConfig.modelDir)) { $ModelDir = [string]$existingConfig.modelDir } else { $ModelDir = Join-Path $InstallRoot 'models\ppocrv6' }
}
$ModelDir = Resolve-Abs $ModelDir
if ([string]::IsNullOrWhiteSpace($VenvDir)) {
    if ($existingConfig -and -not [string]::IsNullOrWhiteSpace([string]$existingConfig.venvDir)) { $VenvDir = [string]$existingConfig.venvDir }
    elseif ($existingConfig -and -not [string]::IsNullOrWhiteSpace([string]$existingConfig.pythonExe)) {
        $existingScripts = Split-Path -Parent ([string]$existingConfig.pythonExe)
        if ((Split-Path -Leaf $existingScripts) -ieq 'Scripts') { $VenvDir = Split-Path -Parent $existingScripts } else { $VenvDir = Join-Path $InstallRoot 'venv' }
    }
    else { $VenvDir = Join-Path $InstallRoot 'venv' }
}
$VenvDir = Resolve-Abs $VenvDir
if ([string]::IsNullOrWhiteSpace($AccoreConsoleExe) -and $existingConfig -and -not [string]::IsNullOrWhiteSpace([string]$existingConfig.accoreConsoleExe)) { $AccoreConsoleExe = [string]$existingConfig.accoreConsoleExe }
$AccoreConsoleExe = Resolve-Abs $AccoreConsoleExe

Write-Host ('[xyocr] source: ' + $sourceRoot)
Write-Host ('[xyocr] installRoot: ' + $InstallRoot)
Write-Host ('[xyocr] modelDir: ' + $ModelDir)
Write-Host ('[xyocr] venvDir: ' + $VenvDir)
Write-Host ('[xyocr] skillDir: ' + $SkillDir)
foreach ($folderParent in @($InstallRoot, $ModelDir, $SkillDir, $VenvDir)) {
    New-Item -ItemType Directory -Force -Path $folderParent | Out-Null
}
foreach ($sub in @('logs','objects')) { New-Item -ItemType Directory -Force -Path (Join-Path $InstallRoot $sub) | Out-Null }

$venvDir = $VenvDir
$venvPython = Join-Path $venvDir 'Scripts\python.exe'
$cfgPath = Join-Path $SkillDir 'config.json'
$isFresh = (-not (Test-Path -LiteralPath $venvPython)) -and (-not (Test-Path -LiteralPath $cfgPath))
$installMode = if ($isFresh) { 'fresh' } else { 'upgrade' }

function Find-Uv {
    param([string]$Explicit = '')
    if (-not [string]::IsNullOrWhiteSpace($Explicit)) {
        if (Test-Path -LiteralPath $Explicit) { return (Resolve-Path -LiteralPath $Explicit).Path }
        throw ('-UvExe not found: ' + $Explicit)
    }
    $cmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    foreach ($p in @((Join-Path $env:USERPROFILE '.local\bin\uv.exe'), (Join-Path $env:USERPROFILE '.cargo\bin\uv.exe'), (Join-Path $env:LOCALAPPDATA 'Programs\uv\uv.exe'), (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links\uv.exe'))) {
        if (Test-Path -LiteralPath $p) { return $p }
    }
    return ''
}

if (-not $SkipDependencies) {
    $uv = Find-Uv $UvExe
    if (-not $uv) {
        Write-Host '[xyocr] uv not found; bootstrapping official standalone uv (no local Python required) ...'
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
        if ($LASTEXITCODE -ne 0) { throw 'uv bootstrap failed; install uv (https://docs.astral.sh/uv/) and rerun with -UvExe <full path to uv.exe>' }
        $uv = Find-Uv ''
    }
    if (-not $uv) { throw 'uv not found after bootstrap. Install uv and rerun with -UvExe <full path to uv.exe>.' }
    Write-Host ('[xyocr] using uv: ' + $uv + ' (' + (& $uv --version 2>$null) + ')')
    if (-not [string]::IsNullOrWhiteSpace($UvPythonDir)) {
        $UvPythonDir = Resolve-Abs $UvPythonDir
        $env:UV_PYTHON_INSTALL_DIR = $UvPythonDir
        New-Item -ItemType Directory -Force -Path $UvPythonDir | Out-Null
        Write-Host ('[xyocr] uv managed Python directory: ' + $UvPythonDir)
    }
    Write-Host ('[xyocr] ensuring uv-managed Python ' + $PythonVersion + ' ...')
    & $uv python install $PythonVersion
    if ($LASTEXITCODE -ne 0) { throw 'uv python install failed' }
    if ($RecreateVenv -and (Test-Path -LiteralPath $venvDir)) {
        Write-Host '[xyocr] -RecreateVenv: recreating venv with uv-managed Python ...'
        & $uv venv $venvDir --python $PythonVersion --clear
        if ($LASTEXITCODE -ne 0) { throw 'uv venv --clear failed' }
    } elseif (-not (Test-Path -LiteralPath $venvPython)) {
        & $uv venv $venvDir --python $PythonVersion
        if ($LASTEXITCODE -ne 0) { throw 'uv venv failed' }
    } else {
        Write-Host '[xyocr] existing venv found; reusing. Use -RecreateVenv to rebuild it with uv-managed Python.'
    }
    if (-not (Test-Path -LiteralPath $venvPython)) { throw ('venv python not found: ' + $venvPython) }
    Write-Host ('[xyocr] venv Python: ' + (& $venvPython --version 2>$null))
    $lockProject = Join-Path $scriptDir 'pyproject.toml'
    $lockFile = Join-Path $scriptDir 'uv.lock'
    if (-not (Test-Path -LiteralPath $lockProject)) { throw ('uv lock project missing: ' + $lockProject) }
    if (-not (Test-Path -LiteralPath $lockFile)) { throw ('uv lock file missing: ' + $lockFile) }
    $previousProjectEnv = $env:UV_PROJECT_ENVIRONMENT
    try {
        $env:UV_PROJECT_ENVIRONMENT = $venvDir
        Write-Host '[xyocr] installing Python environment from scripts\uv.lock (locked) ...'
        & $uv sync --project $scriptDir --locked --no-install-project
        if ($LASTEXITCODE -ne 0) { throw 'uv sync --locked failed' }
    } finally {
        if ([string]::IsNullOrEmpty($previousProjectEnv)) { Remove-Item Env:UV_PROJECT_ENVIRONMENT -ErrorAction SilentlyContinue } else { $env:UV_PROJECT_ENVIRONMENT = $previousProjectEnv }
    }
}
if (-not (Test-Path -LiteralPath $venvPython)) { throw ('venv python not found: ' + $venvPython) }
# RapidOCRLite ships optional Indra lite weights under a non-Apache license.
# xyocr only uses the Apache-2.0 PP-OCRv6 models, so drop that unused directory.
$rapidOcrLiteWhere = Join-Path $venvDir 'Lib\site-packages\rapidocr\models\lite'
if (Test-Path -LiteralPath $rapidOcrLiteWhere) {
    Remove-Item -LiteralPath $rapidOcrLiteWhere -Recurse -Force
    Write-Host '[xyocr] removed unused bundled non-Apache lite weights.'
}
& $venvPython -c "import importlib.metadata as md, rapidocr, pypdfium2, numpy, PIL, openpyxl, psutil; print('xyocr deps OK', rapidocr.__version__, md.version('pypdfium2'), numpy.__version__)"; if ($LASTEXITCODE -ne 0) { throw 'xyocr dependency verification failed' }
$runtimeProxy = Join-Path $scriptDir 'proxy.py'
if (-not (Test-Path -LiteralPath $runtimeProxy)) { throw ('runtime proxy missing: ' + $runtimeProxy) }
Write-Host '[xyocr] runtime proxy present in skill scripts (imported in-process).'

$srcFull = [IO.Path]::GetFullPath($sourceRoot).TrimEnd('\')
$dstFull = [IO.Path]::GetFullPath($SkillDir).TrimEnd('\')
if (-not $SkipCopy -and ($srcFull -ine $dstFull)) {
    New-Item -ItemType Directory -Force -Path $SkillDir | Out-Null
    Copy-Item -Path (Join-Path $sourceRoot '*') -Destination $SkillDir -Recurse -Force
    Write-Host ('[xyocr] skill copied to ' + $SkillDir)
} elseif ($srcFull -ieq $dstFull) { Write-Host '[xyocr] installer is running from the installed skill directory; copy skipped.' }
if (-not (Test-Path -LiteralPath (Join-Path $SkillDir 'SKILL.md'))) { throw ('SKILL.md missing in target skill directory: ' + $SkillDir) }
$legacyRuntime = Join-Path $SkillDir 'scripts\runtime'
if ((Test-Path -LiteralPath (Join-Path $SkillDir 'scripts\proxy.py')) -and (Test-Path -LiteralPath $legacyRuntime)) {
    Remove-Item -LiteralPath $legacyRuntime -Recurse -Force
    Write-Host '[xyocr] removed legacy scripts\runtime nested directory.'
}

$installVersion = '1.1.0'
$ocrEngineName = 'RapidOCRLite'
$ocrEngineVersion = '5.0.0a18'
$ocrVersion = 'PP-OCRv6'
$ocrDetModel = 'PP-OCRv6_det_small'
$ocrRecModel = 'PP-OCRv6_rec_small'
$nowText = (Get-Date).ToString('o')
if ($null -ne $existingConfig) {
    # Upgrade: keep the complete existing config (paths, OCR tuning, probe
    # results, preflight state and unknown future fields). Only refresh the
    # fields owned by this installer and the install version stamp.
    $config = $existingConfig
    $config.schemaVersion = 2
    $config.installRoot = $InstallRoot
    $config.pythonExe = $venvPython
    $config.modelDir = $ModelDir
    $config.accoreConsoleExe = $AccoreConsoleExe
    if (-not ($config.PSObject.Properties.Name -contains 'outputDir') -or [string]::IsNullOrWhiteSpace([string]$config.outputDir)) { $config | Add-Member -NotePropertyName outputDir -NotePropertyValue (Join-Path $InstallRoot 'objects') -Force }
    if (-not ($config.PSObject.Properties.Name -contains 'logDir') -or [string]::IsNullOrWhiteSpace([string]$config.logDir)) { $config | Add-Member -NotePropertyName logDir -NotePropertyValue (Join-Path $InstallRoot 'logs') -Force }
    if (-not ($config.PSObject.Properties.Name -contains 'firstRunState') -or $null -eq $config.firstRunState) { $config | Add-Member -NotePropertyName firstRunState -NotePropertyValue ([pscustomobject]@{}) -Force }
    $st = $config.firstRunState
    $st | Add-Member -NotePropertyName installMode -NotePropertyValue 'upgrade' -Force
    $st | Add-Member -NotePropertyName installedAt -NotePropertyValue $nowText -Force
    $st | Add-Member -NotePropertyName installVersion -NotePropertyValue $installVersion -Force
    # 1.1.0 replaces the OCR engine (RapidOCRLite + PP-OCRv6). Only the OCR
    # model selection is migrated; tuning values, paths, host/accore probe data,
    # history and unknown fields are preserved.
    if (-not ($config.PSObject.Properties.Name -contains 'ocrVersion') -or [string]$config.ocrVersion -ne $ocrVersion) {
        $config | Add-Member -NotePropertyName ocrVersion -NotePropertyValue $ocrVersion -Force
        $config | Add-Member -NotePropertyName ocrDetModel -NotePropertyValue $ocrDetModel -Force
        $config | Add-Member -NotePropertyName ocrRecModel -NotePropertyValue $ocrRecModel -Force
    }
    if (-not ($config.PSObject.Properties.Name -contains 'ocrDetModel') -or [string]::IsNullOrWhiteSpace([string]$config.ocrDetModel)) { $config | Add-Member -NotePropertyName ocrDetModel -NotePropertyValue $ocrDetModel -Force }
    if (-not ($config.PSObject.Properties.Name -contains 'ocrRecModel') -or [string]::IsNullOrWhiteSpace([string]$config.ocrRecModel)) { $config | Add-Member -NotePropertyName ocrRecModel -NotePropertyValue $ocrRecModel -Force }
    $config | Add-Member -NotePropertyName ocrEngine -NotePropertyValue $ocrEngineName -Force
    $config | Add-Member -NotePropertyName ocrEngineVersion -NotePropertyValue $ocrEngineVersion -Force
} else {
    $config = [ordered]@{
        schemaVersion = 2
        installRoot = $InstallRoot
        pythonExe = $venvPython
        modelDir = $ModelDir
        outputDir = (Join-Path $InstallRoot 'objects')
        logDir = (Join-Path $InstallRoot 'logs')
        modelSource = 'ModelScope RapidAI/RapidOCR v3.10.0'
        cpuThreads = 0
        swapXY = $true
        ocrDpi = 200
        ocrEngine = $ocrEngineName
        ocrEngineVersion = $ocrEngineVersion
        ocrVersion = $ocrVersion
        ocrDetModel = $ocrDetModel
        ocrRecModel = $ocrRecModel
        ocrDetLimitSideLen = 960
        ocrDetLimitType = 'max'
        ocrRecBatchSize = 16
        ocrPipeline = 'image_ocr'
        accoreConsoleExe = $AccoreConsoleExe
        drawTimeoutSec = 180
        firstRunState = [ordered]@{
            schemaVersion = 1
            installMode = $installMode
            installedAt = $nowText
            installVersion = $installVersion
            hostProbeDone = $false
            hostProbeAt = $null
            accoreConsoleProbeDone = $false
            accoreConsoleProbeAt = $null
            accoreConsoleNeedsChoice = $false
            accoreConsoleCandidates = @()
            accoreConsoleSelectedBy = ''
            drawingPreflightDone = $false
            drawingPreflightAt = $null
            drawingPreflight = $null
            firstRunComplete = $false
        }
    }
}
$cfgText = $config | ConvertTo-Json -Depth 10
$cfgPath = Join-Path $SkillDir 'config.json'
[IO.File]::WriteAllText($cfgPath, $cfgText + [Environment]::NewLine, (New-Object System.Text.UTF8Encoding($false)))
Write-Host ('[xyocr] config written: ' + $cfgPath)
if ($null -ne $existingConfig) { Write-Host '[xyocr] existing config fields preserved on upgrade.' }
$firstRunScript = Join-Path $SkillDir 'scripts\first_run.py'
if (Test-Path -LiteralPath $firstRunScript) {
    Write-Host '[xyocr] probing host environment and accoreconsole candidates ...'
    & $venvPython $firstRunScript probe --config $cfgPath
    if ($LASTEXITCODE -ne 0) { Write-Host '[xyocr] first-run probe returned nonzero; run first_run.py probe manually.' }
}
if (Test-Path -LiteralPath $firstRunScript) {
    Write-Host '[xyocr] verifying/downloading Apache-2.0 PP-OCRv6 model files ...'
    & $venvPython $firstRunScript models --config $cfgPath
    if ($LASTEXITCODE -ne 0) { Write-Host '[xyocr] model verification returned nonzero; rerun first_run.py models --config <config.json> when online.' }
}

if ([string]::IsNullOrWhiteSpace($AccoreConsoleExe)) { Write-Host '[xyocr] accoreConsoleExe not supplied: the first on-demand OCR service start auto-detects the local AutoCAD path from its registry/common install dirs.' }
Write-Host '[xyocr] Redline DWGs are always closed; multi-parcel inputs draw one separate closed polyline per parcel.'
Write-Host '[xyocr] v1.1.0: RapidOCRLite (native PP-OCRv6) replaces the PaddleOCR runtime; same-file SHA-256 cache, --parcel / --page selective OCR.'
Write-Host '[xyocr] INSTALL_OK'
Write-Host '[xyocr] image-OCR pipeline: in-process, no loopback HTTP service.'
Write-Host 'Next: read the probe JSON; if needs_user_choice is true ask the user which AutoCAD version to use, then run first_run.py select-accore <path>. Before the first draw run first_run.py preflight.'
Write-Host 'Then select the xyocr skill in WorkBuddy with ANY chat model; OCR runs locally in the ocr_call.py process.'
