[CmdletBinding()]
param(
    [string]$InstallRoot = '',
    [string]$ModelDir = '',
    [string]$VenvDir = '',
    [string]$SkillDir = '',
    [string]$RuntimeDataDir = '',
    [string]$PythonVersion = '',
    [string]$UvExe = '',
    [string]$UvPythonDir = '',
    [switch]$RecreateVenv,
    [string]$AccoreConsoleExe = '',
    [switch]$SkipDependencies,
    [switch]$SkipCopy,
    [switch]$BootstrapOnly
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

function Test-InstallManifest {
    param([string]$Root)
    $manifestPath = Join-Path $Root 'scripts\install_manifest.json'
    if (-not (Test-Path -LiteralPath $manifestPath)) { throw ('install manifest missing: ' + $manifestPath) }
    $manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $files = @($manifest.files)
    if ($files.Count -eq 0) { throw 'install manifest has no files' }
    foreach ($f in $files) {
        $rel = [string]$f.path
        if ([string]::IsNullOrWhiteSpace($rel)) { throw 'install manifest has an empty path' }
        $target = Join-Path $Root ($rel -replace '/', '\')
        if (-not (Test-Path -LiteralPath $target -PathType Leaf)) { throw ('manifest file missing: ' + $rel) }
        $len = (Get-Item -LiteralPath $target).Length
        if ($len -ne [int64]$f.size) { throw ('manifest size mismatch: ' + $rel) }
        $h = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($h -ne ([string]$f.sha256).ToLowerInvariant()) { throw ('manifest sha256 mismatch: ' + $rel) }
    }
    Write-Host ('[xyocr] install manifest verified: ' + $files.Count + ' files')
}
function Assert-NativeSuccess {
    param([string]$Step, [int]$Code)
    if ($Code -ne 0) { throw ($Step + ' failed (exit code ' + $Code + ')') }
}

if ([string]::IsNullOrWhiteSpace($SkillDir)) { $SkillDir = Join-Path $env:USERPROFILE '.workbuddy\skills\xyocr' }
$SkillDir = Resolve-Abs $SkillDir
if ([string]::IsNullOrWhiteSpace($RuntimeDataDir)) { $RuntimeDataDir = Join-Path (Split-Path -Parent $SkillDir) '.xyocr-data' }
$RuntimeDataDir = Resolve-Abs $RuntimeDataDir
$LogDir = Join-Path $RuntimeDataDir 'logs'
$ObjectDir = Join-Path $RuntimeDataDir 'objects'
$cfgPath = Join-Path $SkillDir 'config.json'
$versionFile = Join-Path $scriptDir 'VERSION'
$installVersion = ''
if (Test-Path -LiteralPath $versionFile) { $installVersion = (Get-Content -LiteralPath $versionFile -Raw).Trim() }
if ([string]::IsNullOrWhiteSpace($installVersion)) { $installVersion = '1.2.4' }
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
Write-Host ('[xyocr] runtimeDataDir: ' + $RuntimeDataDir)
foreach ($folderParent in @($InstallRoot, $ModelDir, $SkillDir, $VenvDir, $RuntimeDataDir)) {
    New-Item -ItemType Directory -Force -Path $folderParent | Out-Null
}
foreach ($sub in @($LogDir, $ObjectDir)) { New-Item -ItemType Directory -Force -Path $sub | Out-Null }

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
    if (-not $BootstrapOnly) {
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
}
if (-not (Test-Path -LiteralPath $venvPython)) { throw ('venv python not found: ' + $venvPython) }
# RapidOCRLite ships optional Indra lite weights under a non-Apache license.
# xyocr only uses the Apache-2.0 PP-OCRv6 models, so drop that unused directory.
$rapidOcrLiteWhere = Join-Path $venvDir 'Lib\site-packages\rapidocr\models\lite'
if (Test-Path -LiteralPath $rapidOcrLiteWhere) {
    Remove-Item -LiteralPath $rapidOcrLiteWhere -Recurse -Force
    Write-Host '[xyocr] removed unused bundled non-Apache lite weights.'
}
# RapidOCRLite also ships an unrelated demo Skill (rapidocr/_skills). WorkBuddy
# recursively scans skill directories, so remove the whole _skills tree and assert.
$rapidOcrSkills = Join-Path $venvDir 'Lib\site-packages\rapidocr\_skills'
if (Test-Path -LiteralPath $rapidOcrSkills) {
    Remove-Item -LiteralPath $rapidOcrSkills -Recurse -Force
    Write-Host '[xyocr] removed rapidocr/_skills demo skill tree (avoids duplicate WorkBuddy skill scan).'
}
$rapidOcrRoot = Join-Path $venvDir 'Lib\site-packages\rapidocr'
if (Test-Path -LiteralPath $rapidOcrRoot) {
    $leftSkillMd = @(Get-ChildItem -LiteralPath $rapidOcrRoot -Recurse -File -Filter 'SKILL.md' -ErrorAction SilentlyContinue)
    if ($leftSkillMd.Count -gt 0) { throw ('rapidocr still contains SKILL.md after cleanup: ' + $leftSkillMd[0].FullName) }
}
if ((-not $SkipDependencies) -and (-not $BootstrapOnly)) {
    $checkScript = Join-Path $scriptDir 'upgrade_migrate.py'
    if ((Test-Path -LiteralPath $checkScript) -and (Test-Path -LiteralPath (Join-Path $scriptDir 'uv.lock'))) {
        $venvCheckText = & $venvPython $checkScript check-venv --lock (Join-Path $scriptDir 'uv.lock')
        $venvCheckCode = $LASTEXITCODE
        $venvCheck = $null
        try { $venvCheck = ($venvCheckText | Out-String | ConvertFrom-Json) } catch { $venvCheck = $null }
        if ($venvCheckCode -ne 0) {
            if ($venvCheck -and $venvCheck.extras -and $venvCheck.extras.Count -gt 0) {
                Write-Host ('[xyocr] removing stale distributions not in uv.lock: ' + ($venvCheck.extras -join ', '))
                & $uv pip uninstall --python $venvPython @($venvCheck.extras) | Out-Host
                $venvCheck2 = & $venvPython $checkScript check-venv --lock (Join-Path $scriptDir 'uv.lock')
                try { $venvCheck = ($venvCheck2 | Out-String | ConvertFrom-Json) } catch { $venvCheck = $null }
                if ($LASTEXITCODE -ne 0 -and $venvCheck -and $venvCheck.extras) {
                    throw ('venv still has distributions outside uv.lock (' + ($venvCheck.extras -join ', ') + '); rerun with -RecreateVenv')
                }
            } else {
                throw 'venv package set does not match uv.lock; rerun with -RecreateVenv'
            }
        }
    }
}
if (-not $BootstrapOnly) {
    & $venvPython -c "import importlib.metadata as md, rapidocr, pypdfium2, numpy, PIL, openpyxl, psutil; print('xyocr deps OK', rapidocr.__version__, md.version('pypdfium2'), numpy.__version__)"; if ($LASTEXITCODE -ne 0) { throw 'xyocr dependency verification failed' }
}
foreach ($req in @('ocr_evidence.py','ocr_job.py','reading_submit.py','upgrade_migrate.py','install_manifest.json')) {
    if (-not (Test-Path -LiteralPath (Join-Path $scriptDir $req))) { throw ('required release file missing: ' + $req) }
}
Write-Host ('[xyocr] ' + $installVersion + ' evidence / reading / job modules present.')

$oldManifestTmp = Join-Path $env:TEMP ('xyocr-old-manifest-' + $PID + '.json')
$oldConfigTmp = Join-Path $env:TEMP ('xyocr-old-config-' + $PID + '.json')
$oldManifestSrc = Join-Path $SkillDir 'scripts\install_manifest.json'
if (Test-Path -LiteralPath $oldManifestSrc) { Copy-Item -LiteralPath $oldManifestSrc -Destination $oldManifestTmp -Force }
if (Test-Path -LiteralPath $cfgPath) { Copy-Item -LiteralPath $cfgPath -Destination $oldConfigTmp -Force }

$srcFull = [IO.Path]::GetFullPath($sourceRoot).TrimEnd('\')
$dstFull = [IO.Path]::GetFullPath($SkillDir).TrimEnd('\')
$stageDir = Join-Path $SkillDir ('.xyocr-stage-' + $PID)
if (-not $SkipCopy -and ($srcFull -ine $dstFull)) {
    if (Test-Path -LiteralPath $stageDir) { Remove-Item -LiteralPath $stageDir -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $stageDir | Out-Null
    $srcManifest = Join-Path $sourceRoot 'scripts\install_manifest.json'
    if (-not (Test-Path -LiteralPath $srcManifest)) { throw ('source install manifest missing: ' + $srcManifest) }
    $srcManifestObj = Get-Content -LiteralPath $srcManifest -Raw -Encoding UTF8 | ConvertFrom-Json
    $manifestRels = @($srcManifestObj.files | ForEach-Object { ([string]$_.path).Replace('\', '/') })
    if ($manifestRels.Count -eq 0) { throw 'source install manifest has no files' }
    $expectedRels = @($manifestRels + @('scripts/install_manifest.json'))
    foreach ($rel in $expectedRels) {
        if ([string]::IsNullOrWhiteSpace($rel) -or $rel.StartsWith('/') -or $rel.StartsWith('\') -or $rel.Contains(':') -or $rel.Contains('..')) {
            throw ('unsafe manifest path: ' + $rel)
        }
        $srcFile = Join-Path $sourceRoot ($rel -replace '/', '\')
        $dstFile = Join-Path $stageDir ($rel -replace '/', '\')
        if (-not (Test-Path -LiteralPath $srcFile -PathType Leaf)) { throw ('manifest source file missing: ' + $rel) }
        $dstParent = Split-Path -Parent $dstFile
        if (-not (Test-Path -LiteralPath $dstParent)) { New-Item -ItemType Directory -Force -Path $dstParent | Out-Null }
        Copy-Item -LiteralPath $srcFile -Destination $dstFile -Force
    }
    foreach ($must in @('SKILL.md','scripts\install_skill.ps1','scripts\install_manifest.json')) {
        if (-not (Test-Path -LiteralPath (Join-Path $stageDir $must))) { throw ('staged release incomplete: missing ' + $must) }
    }
    $expectedNorm = @($expectedRels | ForEach-Object { $_.ToLowerInvariant() } | Sort-Object -Unique)
    $actualNorm = @(Get-ChildItem -LiteralPath $stageDir -Recurse -File -Force | ForEach-Object { $_.FullName.Substring($stageDir.Length + 1).Replace('\', '/').ToLowerInvariant() } | Sort-Object -Unique)
    $manifestDiff = Compare-Object -ReferenceObject $expectedNorm -DifferenceObject $actualNorm
    if ($null -ne $manifestDiff) {
        $diffText = (($manifestDiff | Select-Object -First 8 | ForEach-Object { $_.InputObject }) -join ', ')
        throw ('staged file set differs from install manifest: ' + $diffText)
    }
    Test-InstallManifest -Root $stageDir
    Get-ChildItem -LiteralPath $stageDir -Force | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $SkillDir -Recurse -Force }
    Remove-Item -LiteralPath $stageDir -Recurse -Force
    Write-Host ('[xyocr] skill copied from staged release tree to ' + $SkillDir)
} elseif ($srcFull -ieq $dstFull) { Write-Host '[xyocr] installer is running from the installed skill directory; copy skipped.'; Test-InstallManifest -Root $SkillDir }
if ($SkipCopy -and ($srcFull -ine $dstFull)) { Test-InstallManifest -Root $SkillDir }
if (-not (Test-Path -LiteralPath (Join-Path $SkillDir 'SKILL.md'))) { throw ('SKILL.md missing in target skill directory: ' + $SkillDir) }
$legacyRuntime = Join-Path $SkillDir 'scripts\runtime'
if (Test-Path -LiteralPath $legacyRuntime) {
    Remove-Item -LiteralPath $legacyRuntime -Recurse -Force
    Write-Host '[xyocr] removed legacy scripts\runtime nested directory.'
}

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
    $config.schemaVersion = 3
    $config.installRoot = $InstallRoot
    $config.pythonExe = $venvPython
    $config.modelDir = $ModelDir
    $config.accoreConsoleExe = $AccoreConsoleExe
    if (-not ($config.PSObject.Properties.Name -contains 'outputDir') -or [string]::IsNullOrWhiteSpace([string]$config.outputDir)) { $config | Add-Member -NotePropertyName outputDir -NotePropertyValue $ObjectDir -Force }
    if (-not ($config.PSObject.Properties.Name -contains 'logDir') -or [string]::IsNullOrWhiteSpace([string]$config.logDir)) { $config | Add-Member -NotePropertyName logDir -NotePropertyValue $LogDir -Force }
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
    foreach ($nk in @('readingSchemaVersion','visionEnabled','raceWaitSec','visionHardTimeoutSec')) {
        $present = $config.PSObject.Properties.Name -contains $nk
        if (-not $present) {
            if ($nk -eq 'readingSchemaVersion') { $config | Add-Member -NotePropertyName $nk -NotePropertyValue 'xyocr.reading.v2' -Force }
            elseif ($nk -eq 'visionEnabled') { $config | Add-Member -NotePropertyName $nk -NotePropertyValue $true -Force }
            elseif ($nk -eq 'raceWaitSec') { $config | Add-Member -NotePropertyName $nk -NotePropertyValue 3 -Force }
            else { $config | Add-Member -NotePropertyName $nk -NotePropertyValue 15 -Force }
        }
    }
} else {
    $config = [ordered]@{
        schemaVersion = 3
        installRoot = $InstallRoot
        pythonExe = $venvPython
        modelDir = $ModelDir
        outputDir = $ObjectDir
        logDir = $LogDir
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
        readingSchemaVersion = 'xyocr.reading.v2'
        visionEnabled = $true
        raceWaitSec = 3
        visionHardTimeoutSec = 15
        firstRunState = [ordered]@{
            schemaVersion = 2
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
            accoreConsoleState = 'unknown'
            accoreConsoleLastCheckedAt = $null
            drawingPreflightDone = $false
            drawingPreflightAt = $null
            drawingPreflightExe = $null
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
if ($BootstrapOnly) {
    $uv = Find-Uv $UvExe
    if (-not $uv) { throw 'uv not found for bootstrap rendering dependencies' }
    $lockReq = Join-Path $scriptDir 'requirements.lock.txt'
    $renderReqs = @(Get-Content -LiteralPath $lockReq -Encoding UTF8 | Where-Object { $_ -match '^(pypdfium2|pillow)==' })
    if ($renderReqs.Count -ne 2) { throw ('minimal rendering dependencies missing from requirements.lock.txt: ' + $renderReqs.Count) }
    Write-Host '[xyocr] bootstrap: installing locked rendering dependencies (pypdfium2, pillow) ...'
    & $uv pip install --python $venvPython --no-deps --offline @renderReqs
    if ($LASTEXITCODE -ne 0) {
        Write-Host '[xyocr] offline wheel cache miss; retrying rendering dependencies online ...'
        & $uv pip install --python $venvPython --no-deps @renderReqs
    }
    if ($LASTEXITCODE -ne 0) { throw 'bootstrap rendering dependency install failed' }
    & $venvPython -c "from PIL import Image; import pypdfium2; print('xyocr render deps OK')"
    if ($LASTEXITCODE -ne 0) { throw 'bootstrap rendering dependency verification failed' }
    Write-Host ('[xyocr] BOOTSTRAP_OK version=' + $installVersion)
    exit 0
}
$migrateScript = Join-Path $SkillDir 'scripts\upgrade_migrate.py'
$newManifestPath = Join-Path $SkillDir 'scripts\install_manifest.json'
$firstRunScript = Join-Path $SkillDir 'scripts\first_run.py'
if (-not (Test-Path -LiteralPath $migrateScript)) { throw ('upgrade_migrate.py missing: ' + $migrateScript) }
if (-not (Test-Path -LiteralPath $firstRunScript)) { throw ('first_run.py missing: ' + $firstRunScript) }
$oldManifestArg = Join-Path $env:TEMP ('xyocr-no-old-manifest-' + $PID + '.json')
$oldConfigArg = Join-Path $env:TEMP ('xyocr-no-old-config-' + $PID + '.json')
if (Test-Path -LiteralPath $oldManifestTmp) { $oldManifestArg = $oldManifestTmp }
if (Test-Path -LiteralPath $oldConfigTmp) { $oldConfigArg = $oldConfigTmp }
Write-Host '[xyocr] migrating legacy owned files and config ...'
& $venvPython $migrateScript migrate --skill-dir $SkillDir --new-manifest $newManifestPath --old-manifest $oldManifestArg --config $cfgPath --old-config $oldConfigArg --install-version $installVersion --log-dir $LogDir
Assert-NativeSuccess 'upgrade migration' $LASTEXITCODE

Write-Host '[xyocr] probing host environment and accoreconsole candidates ...'
& $venvPython $firstRunScript probe --preserve-accore --config $cfgPath
Assert-NativeSuccess 'first-run probe' $LASTEXITCODE

Write-Host '[xyocr] verifying/downloading Apache-2.0 PP-OCRv6 model files ...'
& $venvPython $firstRunScript models --config $cfgPath
Assert-NativeSuccess 'model verification' $LASTEXITCODE

if ((Test-Path -LiteralPath $migrateScript) -and (Test-Path -LiteralPath $oldConfigTmp)) {
    Write-Host '[xyocr] cleaning legacy PP-OCRv5 model entries after new-model verification ...'
    & $venvPython $migrateScript cleanup-models --old-config $oldConfigTmp --new-config $cfgPath --log-dir $LogDir
    Assert-NativeSuccess 'legacy model cleanup' $LASTEXITCODE
}

& $venvPython $firstRunScript prepare-ocr --config $cfgPath
Assert-NativeSuccess 'prepare-ocr' $LASTEXITCODE

if (Test-Path -LiteralPath $oldManifestTmp) { Remove-Item -LiteralPath $oldManifestTmp -Force -ErrorAction SilentlyContinue }
if (Test-Path -LiteralPath $oldConfigTmp) { Remove-Item -LiteralPath $oldConfigTmp -Force -ErrorAction SilentlyContinue }

if ([string]::IsNullOrWhiteSpace($AccoreConsoleExe)) { Write-Host '[xyocr] accoreConsoleExe not supplied: the first on-demand OCR service start auto-detects the local AutoCAD path from its registry/common install dirs.' }
Write-Host '[xyocr] Redline DWGs are always closed; multi-parcel inputs draw one separate closed polyline per parcel.'
Write-Host ('[xyocr] v' + $installVersion + ': OCR token evidence + model reading_submit, scope-aware review/confirm cache, host-managed background OCR job, AutoCAD state machine.')
Write-Host '[xyocr] INSTALL_OK'
Write-Host '[xyocr] image-OCR evidence pipeline: in-process, no loopback HTTP service.'
Write-Host 'Next: read the probe JSON; if needs_user_choice is true ask the user which AutoCAD version to use, then run first_run.py select-accore <path>. Before the first draw run first_run.py preflight.'
Write-Host 'Then select the xyocr skill in WorkBuddy; the skill starts ocr_job.py for local OCR evidence.'
