# xyocr 1.2.5 部署与升级说明

本文只讲安装、升级与首次运行前准备；识别、读数、确认、绘图流程以 `SKILL.md` 为准。

## 运行要求

- Windows 10/11 x64，Windows PowerShell 5.1 或 PowerShell 7；普通用户即可，无需预装 Python/pip。
- 安装器用 `uv` 按 `scripts\.python-version` 建 venv，并以 `uv sync --locked --no-install-project` 严格按 `scripts\uv.lock` 安装；无 `uv` 时会运行官方独立安装器，也可 `-UvExe <uv.exe>` 指定。
- 首次安装需联网（uv/Python、PyPI、模型源），之后可离线。OCR 模型是 RapidOCRLite 的 Apache-2.0 PP-OCRv6 det/rec/dict 三件（`ocr_models.py` 固定 SHA-256）。
- AutoCAD 可选：OCR/CSV/XLSX 不需要，生成 DWG/DXF 才需要 `accoreconsole.exe`。

## 安装（新机 / 升级共用）

先向用户显示：“xyocr 正在初始化，将花费时间下载 OCR 模型及配套环境，请耐心等待”，并建立初始化任务清单。

```powershell
$skill = Join-Path $env:USERPROFILE '.workbuddy\skills\xyocr'   # 用户指定则替换
$kit = '<解压后的 flat 发行目录>'
& "$kit\scripts\install_skill.ps1" -SkillDir "$skill" -InstallRoot "$skill"   # WorkBuddy：用 PowerShell 工具执行；不要从 Bash 调 powershell.exe
```

- 默认：`SkillDir=%USERPROFILE%\.workbuddy\skills\xyocr`，`InstallRoot=SkillDir`，`VenvDir=<InstallRoot>\venv`，`ModelDir=<InstallRoot>\models\ppocrv6`；后两者可另指省空间。其它参数：`-PythonVersion`、`-UvExe`、`-UvPythonDir`、`-RecreateVenv`、`-SkipDependencies`、`-SkipCopy`、`-AccoreConsoleExe <path>`。
- `-RuntimeDataDir` 默认 `%USERPROFILE%\.workbuddy\skills\.xyocr-data`，它的 `logs\`、`objects\` 是 `config.json` 的默认 `logDir`、`outputDir`（可另指）。它们在技能目录外，避免运行写入影响 WorkBuddy 对技能内容的判定；升级沿用 `config.json` 里已有的 `logDir`/`outputDir`。
- 安装器按 `scripts\install_manifest.json` 白名单复制到 stage（不整目录拷贝），校验每个文件 size+sha256，并断言 stage 文件集合严格等于 manifest；齐全后才覆盖 `SkillDir`。关键步骤（迁移、probe、models、cleanup-models、prepare-ocr）任一退出码非零立即抛错，不会打印 `INSTALL_OK`。
- 安装器做事：建 venv 并锁定同步 → 删除 `rapidocr/models/lite` 与整棵 `rapidocr/_skills`，断言 `rapidocr` 下无 `SKILL.md`，并核对 venv 无 lock 外旧包 → staged 复制并按旧 manifest / 1.0.3+1.1.0 快照清旧自有文件 → 写并迁移 `config.json` → `first_run.py probe --preserve-accore` → `first_run.py models` → 验证新模型后才 `cleanup-models` → `prepare-ocr`。
- 保留 `config.json`、`logs`、`objects`、`venv`、`models` 和用户自定义文件；旧模型只按旧配置可归因的名称在旧 modelDir 内清理（深度 ≤3，不整删目录）。升级记录写 `<logDir>\upgrade.log`。

### 升级 1.0.x / 1.1.0

- 解压新 flat zip 到临时 `$kit`，用同一组原路径参数重跑安装器即可；`installMode` 变为 `upgrade`，再次运行幂等。
- 1.0.x：`uv sync` 清掉 Paddle/PaddleX 等旧依赖；`ocrVersion`/`ocrDetModel`/`ocrRecModel` 迁到 PP-OCRv6 small，`ocrEngine=RapidOCRLite`；删旧 `scripts\runtime`；旧 PP-OCRv5 模型只删旧 `modelDir` 内可归因条目。
- 1.1.0：旧 parser 入口（`proxy.py`、`ocr_call.py`、`ocr_orientation.py`）被清单差集删除；旧结果保留但新 `reading_schema_version` 不命中旧缓存；objects/logs/venv/models/config/accore 状态保留。

## 快速冷启动（缓存命中先回表）

- 首次使用或 venv/模型被删导致 `hostProbeDone` 不成立时，先按 `SKILL.md` §0c 用 `scripts\wb_cache_lookup.ps1` 查找 WorkBuddy 自带 Python（按本机实际安装位置，含常见安装根、注册表、进程路径、PATH；不递归扫盘）并跑标准库 `ocr_job.py lookup`，不需要 venv；也可给该入口 `-OutputDir` 指定自定义 RuntimeDataDir 的 objects。
- 缓存未命中才运行 `install_skill.ps1 -BootstrapOnly`：建 venv Python、复制发行文件、写 config、按 lock 版本安装 Pillow/pypdfium2（渲染依赖）；随后 `prepare --show-review --skip-accore-sync --vision-first`，依赖/模型未装完时立即走 Viewimage，完整安装用不带 `-BootstrapOnly` 的 `install_skill.ps1` 在后台补完。普通完整安装行为不变。
- 自定义安装路径：发行文件复制到 `-SkillDir`，`config.json` 在 SkillDir；`-VenvDir`、`-ModelDir`、`-RuntimeDataDir` 可另指（`-RuntimeDataDir` 默认是 SkillDir 上级的 `.xyocr-data`，其下 `objects`/`logs`）。查缓存优先读 config 的 outputDir；无 config 时按 SkillDir 上级 `.xyocr-data\objects` 推；若另指定 `-RuntimeDataDir`，`wb_cache_lookup.ps1 -OutputDir "<RuntimeDataDir>\objects"`。

## 首次运行准备（安装后）

```powershell
$cfg = "$skill\config.json"
$py = (Get-Content $cfg -Raw | ConvertFrom-Json).pythonExe
& $py "$skill\scripts\first_run.py" status --config $cfg
& $py "$skill\scripts\readiness.py" --config $cfg             # imageReady / pdfReady
& $py "$skill\scripts\first_run.py" preflight --config $cfg  # 首次绘图前；无 AutoCAD 可跳过
```

- 安装器已跑 `first_run.py probe --preserve-accore`：测 CPU/内存并写 `hostProfile` 与推荐调优值；`--force-host` 可重测。
- **多版本 accoreconsole 必须问用户**：`autocad.state=needs_choice` 时把 `candidates` 的版本+路径给用户，再运行 `first_run.py select-accore "<accoreconsole.exe 路径>" --config <cfg>`；绝不自动选第一个。单候选自动写，无候选 `not_found`。
- 入口 `sync_accoreconsole` 只核对当前选择，不扫描注册表/进程/全盘（避免 WorkBuddy 沙箱误报）；失效时才清选择并置 `not_found`。重新扫描用 `first_run.py probe`（默认重扫），安装器用 `--preserve-accore` 保留当前有效选择，重扫候选包含当前 exe。
- `first_run.py preflight --config <cfg>` 在纯 ASCII 临时目录复制模板+LISP 并启动 accoreconsole：读/改 FILEDIA、CMDDIA、SECURELOAD，实测加载 BatchPolyLine.lsp 与 `xyocr-ensure-layer`，结束后用独立会话把 FILEDIA 恢复为 1；成功后写 `drawingPreflightDone=true`、`drawingPreflightExe=<exe>`。强制重做 `--force`；失败（含超时）会清掉旧预检门。
- `first_run.py prepare-ocr --config <cfg>` 写 `prepareStatus.json`（`imageReady`/`pdfReady` 分级）；未就绪时显示初始化提示。就绪检查在配置的 `pythonExe` 子进程里实际 import，不用启动 readiness 的当前解释器代替。
- 完成后完全退出并重开 WorkBuddy，在技能列表确认 `xyocr` 开启。

## 安装生成的配置（schemaVersion 3）

主要字段：`installRoot`、`pythonExe`、`modelDir`、`outputDir`、`logDir`；`ocrDpi`（默认 200）、`ocrVersion`、`ocrDetModel`、`ocrRecModel`、`ocrEngine`、`ocrEngineVersion`、`ocrPipeline`；OCR 调优 `ocrDetLimitSideLen`/`ocrDetLimitType`/`ocrRecBatchSize`/`cpuThreads`；`swapXY`；`accoreConsoleExe`、`drawTimeoutSec`；`readingSchemaVersion`（`xyocr.reading.v2`）；`visionEnabled`、`raceWaitSec`（默认 3，可调 1–10）、`visionHardTimeoutSec`（默认 15）；`hostProfile`、`accoreSearchRoots`。`firstRunState` 含 hostProbeDone、accoreConsoleState（selected/needs_choice/not_found）、accoreConsoleCandidates、accoreConsoleLastCheckedAt、drawingPreflightDone、drawingPreflightExe。旧顶层 `accoreConsoleNeedsChoice` 迁移时移除。

## 安装目录

- 发行目录 SkillDir：`SKILL.md`、`DEPLOYMENT.md`、`README.md`、`LICENSE`、`NOTICE`、`THIRD_PARTY_INVENTORY.csv`、`xyocr-avatar-512.png`、`third_party_notices/`、`scripts/`。
- 运行数据：`InstallRoot`（默认=SkillDir）下为 `config.json`、`venv/`、`models/ppocrv6/`、可选 `prepareStatus.json`；默认 `logDir`、`outputDir` 是 `%USERPROFILE%\.workbuddy\skills\.xyocr-data\logs` 与同级的 `objects`（`-RuntimeDataDir` / 既有 config 优先级照旧）。

## 安装排错

- 状态：`first_run.py status --config <cfg>`；模型/依赖：`readiness.py --config <cfg>` 或 `first_run.py prepare-ocr --config <cfg>`。
- 重测 host：`first_run.py probe --force-host`；重扫 AutoCAD：`first_run.py probe` 或 `select-accore`；重做预检：`first_run.py preflight --force`（失败会清除旧门）。
- 重下模型：`first_run.py models --force`（需联网）。若 `uv sync` 装回了 `rapidocr/_skills`：`<py> scripts\upgrade_migrate.py prune-rapidocr --venv-dir "<venv>"`。
- 日志：`logs/upgrade.log`（升级）；运行日志见 `SKILL.md`。
