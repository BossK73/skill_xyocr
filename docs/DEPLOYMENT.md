# xyocr SKILL 套件部署说明

## 当前架构（统一图像 OCR）

```text
PDF/截图 → ocr_call.py（同进程）
  PDF: pypdfium2 把所有选中页先渲染为 PNG（ocrDpi=200）
  截图: 直接图像（同一个图像 OCR 函数）
  → RapidOCRLite 5.0.0a18 + PP-OCRv6_det_small / PP-OCRv6_rec_small（Apache-2.0；max side 960 / batch16 / cpuThreads）
  → raw_items → _finalize
      分层解析：转换表 / 表头分列坐标表（忽略高程、施工A/B等额外数值列） / 实测成果表 / 宗地图标注等结构证据 → 通用坐标对
      跨页合并、去重、面积、page_index、parcel筛选
  → objects：<base>.json + latest.json + sources/<base><ext>；会话工作区：<base>.csv → 返回 stdout
（没有 HTTP 回环服务/监听端口/后台守护进程）

ocr_call.py 精简输出 → 向用户展示并明确确认 → draw_dwg.py --confirm-token <review_token> → swapXY → accoreconsole + BatchPolyLine.lsp → 闭合DWG + 同名DXF
工作区/<base>.dwg, <base>.dxf
```

- `ocr_call.py` 直接加载技能目录 `scripts\proxy.py`，同一进程完成渲染/OCR/解析/保存。不会启动任何本地服务器。
- 入口始终是图像 OCR：`_process_pdf` 用 pypdfium2 将所选页渲染为 PNG；`_process_image` 将截图交给同一个 `_extract_ocr_path`。没有原生文本/矢量/PP-Structure 路由。 pypdfium2 自动应用 PDF 页 `/Rotate` 元数据。图像先按 EXIF 方向归一；正常流程（含 2× 放大）仍非 ready 时，单图/弱页自动尝试 90/180/270 旋转，再用投影估计 ±30° 倾斜并旋转裁白边，采用最高分结果（`meta.orientation` / `meta.orientation_pages` / `pages[].orientation`）。
- 1.1.0 执行层 OCR 为 RapidOCRLite（原生 C++，无 onnxruntime/OpenCV 依赖）；`scripts/ocr_models.py` 固定模型 URL 与 SHA-256 并校验下载；安装后删除 `rapidocr/models/lite`（非 Apache-2.0 的 Indra 权重，xyocr 不使用）。
- 缓存、`--page`、`--parcel`、`page_index`、`parcels[].pages/page_roles` 都保留。
- 旧0点结果不会命中缓存；`load_cached_full` 会跳过 `points` 为空的结果。 缓存还需匹配 `meta.ocr_engine`、`ocr_engine_version`、OCR 版本与 det/rec 模型、`ocr_dpi`、检测限长/类型、识别 batch 和 `parser_version`；旧 1.0.x 缓存自动失效（历史 JSON 保留）。
- **0.3.1-alpha**：识别后自动归档 `sources\<base><原后缀>` 在 objects；CSV 默认写会话工作区 `<base>.csv`；`draw_dwg.py` 默认写工作区 `<base>.dwg`+同名 `.dxf`。命名基名 `YYYYMMDD-HHMMSS-<SHA256前8位>-<源文件名缩略≤32字符>`，selected 派生加 `-<parcel_id>`。`--copy-to <DIR>` 另存本次产物。
- 绘制前硬门禁：默认任何状态都必须先向用户展示识别结果并取得明确确认；一般直接用 ocr_call 的紧凑输出（含 points/parcels/issues/review_token），无需额外 review_result。例外：用户开头明确预授权时，带 `preauthorize_ready:true` 的 ready 结果可用 `ocr_call.py --preauthorize-ready` 标记后免确认绘制；有 issue 仍要确认。确认后传 `--confirm-token <review_token>` 给 draw_dwg；有 issue 时用户确认误报无需 patch；缺/错 token 返回 `needs_confirmation:true` 且不生成文件。 CSV/DWG/DXF 默认直接写在 WorkBuddy 会话工作区（当前目录）；用户指定目录时给 ocr_call.py / draw_dwg.py 传 `--deliver-dir <目录>`。objects 只留源文件、哈希和索引 JSON。

## 性能

性能取决于 CPU、DPI 与文档规模。`meta` 中可看 `elapsed_ms`、`render_ms`、`ocr_ms`、`ocr_pipeline=image_ocr`、`ocr_engine=RapidOCRLite`、`ocr_engine_version=5.0.0a18`、`ocr_version=PP-OCRv6`、`ocr_det_model=PP-OCRv6_det_small`、`ocr_rec_model=PP-OCRv6_rec_small`、`ocr_det_limit_side_len=960`、`ocr_rec_batch_size=16`。其它 CPU 若慢，可调 `ocrDpi`、检测限长、batch、`cpuThreads`。


## 运行要求

- Windows 10/11 x64，PowerShell 5.1（亦兼容 PowerShell 7）。普通用户即可。
- **无需预装 Python 或 pip**。安装器使用 `uv`，按 `scripts\.python-version`（3.12.16）安装解释器、创建 venv，并用 `uv sync --project scripts --locked --no-install-project` 按 `scripts\uv.lock` 安装全部依赖。
- 若本机没有 `uv`，`install_skill.ps1` 会调用官方独立脚本 `https://astral.sh/uv/install.ps1`；也可预装 uv 并传 `-UvExe 'C:\...\uv.exe'`。uv 托管 Python 默认 `%APPDATA%\uv\python`，可用 `-UvPythonDir D:\AI\uv-python` 改位置。
- 首次安装需联网（uv/Python、PyPI、ModelScope 模型源；`first_run.py models` 会预取并校验模型）；之后可离线。已删除 lite 权重并归档旧 PP-OCRv5 模型。安装后 venv 与 models 可位于技能目录之外；实际占用随依赖锁定、所选模型与运行时字节码缓存变化。UV 托管 Python 也可用 `-UvPythonDir` 放到指定位置。
- 可选：本机有带 `accoreconsole.exe` 的 AutoCAD 2024。只做 OCR/CSV/XLSX 不需要 AutoCAD；出 DWG 才需要。无需 ODA/LibreDWG/ezdxf。

## 首次安装与首次运行

首次安装开始前先向用户显示“xyocr 正在初始化，将花费时间下载 OCR 模型及配套环境，请耐心等待”，并建立/更新初始化任务清单。

SKILL.md 开头的「首次安装 / 首次运行」是入口；本节给出完整细节。新安装不先做这一节，就不要调用 `ocr_call.py` 或 `draw_dwg.py`。

### 0. 用缓存标志判断是否全新安装

读取技能目录的 `config.json`（默认 `%USERPROFILE%\.workbuddy\skills\xyocr\config.json`）：

- `config.json` 不存在，或 `firstRunState.hostProbeDone != true` → 视为全新安装，必须执行本节；
- 安装器写入的 `installMode` 区分 `fresh`（首次）和 `upgrade`（升级）；不要手工伪造标志；
- 可用 `<pythonExe> scripts\first_run.py status --config <config.json>` 查看当前状态与 `next_action`；
- 安装后 `firstRunState` 至少包含：`installMode`、`hostProbeDone`、`hostProbeAt`、`accoreConsoleProbeDone`、`accoreConsoleNeedsChoice`、`accoreConsoleCandidates`、`drawingPreflightDone`、`drawingPreflightAt`、`firstRunComplete`。

### 1. 解压发行包

发行包是符合 WorkBuddy 开放平台规范的 flat zip，总大小 ≤ 3 MiB，**压缩包根层直接是 `SKILL.md`**（不再有外层 `xyocr\` 目录）。

```powershell
$zip = 'D:\Downloads\xyocr-skill-1.1.0.zip'
$kit = 'D:\Downloads\xyocr-skill'
Expand-Archive -LiteralPath $zip -DestinationPath $kit -Force
Test-Path "$kit\SKILL.md"                    # 必须为 True
Test-Path "$kit\scripts\install_skill.ps1"   # 必须为 True
```

若 zip 被 Windows 锁定，可先 `Unblock-File $zip`。发行包只带脚本、文档、模板和 source，不含 venv/模型；完整运行空间由安装器按下面的步骤创建。

### 2. 询问运行区位置，然后运行安装脚本

**先问用户：xyocr 的运行区要安装在哪里？** 用户没有指定时，用 WorkBuddy 默认技能目录本身 `%USERPROFILE%\.workbuddy\skills\xyocr`。不要擅自换成其他盘符。

```powershell
$skill = Join-Path $env:USERPROFILE '.workbuddy\skills\xyocr'
$installRoot = $skill   # 用户未指定时用这个 default
# 用户指定了其他目录时，把 $installRoot 改成用户给的位置
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$kit\scripts\install_skill.ps1" `
  -SkillDir "$skill" `
  -InstallRoot "$installRoot"
```

安装参数：

- `-SkillDir` 默认 `%USERPROFILE%\.workbuddy\skills\xyocr`；
- `-InstallRoot` 可省略，默认 `<SkillDir>`；
- `-VenvDir` 可省略，默认 `<InstallRoot>\venv`；`-ModelDir` 可省略，默认 `<InstallRoot>\models\ppocrv6`；
- 其它可选：`-PythonVersion`（默认读取 `scripts\.python-version`=3.12.16）、`-UvExe <uv.exe>`、`-UvPythonDir <dir>`、`-RecreateVenv`、`-SkipDependencies`、`-SkipCopy`、`-AccoreConsoleExe <path>`。

安装器创建运行阶段目录（`logs`、`objects`、`venv`、`models`）→ 按 `scripts\.python-version` 安装 uv 管理的 Python 3.12.16 → 创建 venv 并用 `scripts\uv.lock` 执行 `uv sync --locked --no-install-project`（`scripts\pyproject.toml` 声明依赖）→ 删除 `rapidocr/models/lite` → 把技能包复制到 SkillDir → 写 `config.json` → 写入 `firstRunState` 缓存标志 → 自动运行 `first_run.py probe --config <config.json>` → 运行 `first_run.py models --config <config.json>` 校验/下载 PP-OCRv6 模型。看到 `[xyocr] INSTALL_OK` 后继续核对 probe 的 JSON。

技能目录中保留发行包全部内容；运行阶段新增 `logs\`、`venv\`、`models\`、`objects\`、`config.json`。`objects\` 就是 config 的 `outputDir`（只含 sources 与结果索引 JSON；CSV/DWG/DXF 默认到 WorkBuddy 会话工作区）；`venv` 和 `models` 可用参数改到用户指定位置。OCR runtime 源码 `scripts\proxy.py` 同进程加载，不再复制 app/。

### 3. 宿主性能探测（首次运行前）

安装器自动调用：`<pythonExe> scripts\first_run.py probe --config <config.json>`。它用 psutil 读取逻辑/物理 CPU 核数与内存，产生 `hostProfile`，并安排 OCR 参数：

| 条件 | hostProfile.profile | cpuThreads | ocrRecBatchSize | ocrDetLimitSideLen |
|---|---|---:|---:|---:|
| 逻辑核 ≥ 8 且内存 ≥ 16GB | standard | 8 | 16 | 960 |
| 逻辑核 ≥ 4 且内存 ≥ 8GB | limited | 4 | 8 | 960 |
| 其他 | low | 1–2 | 4 | 768 |

这些值是按核心数与内存分档的保守起始档位，不是每台机器的基准测试。用户可自行改 config 中的 `cpuThreads`、`ocrRecBatchSize`、`ocrDetLimitSideLen`。宿主改变后可强制重测：`<pythonExe> scripts\first_run.py probe --force-host --config <config.json>`。探测完成置 `firstRunState.hostProbeDone=true`。

### 4. 探测 accoreconsole（多个版本时询问用户）

同一个 `probe` 会扫描注册表 `AcadLocation` 与常见安装目录，输出去重的 `accoreConsoleCandidates`（含 `version`、`path`、`source`）：

- `needs_user_choice:true`（有多个版本，例如 AutoCAD 2020、2018）→ **把候选版本与路径列给用户，请用户选择**，不能自动取第一个。用户选定后执行：
  ```powershell
  & $py "$skill\scripts\first_run.py" select-accore "C:\Program Files\Autodesk\AutoCAD 2020\accoreconsole.exe" --config "$skill\config.json"
  ```
- 仅 1 个候选时自动写回 `accoreConsoleExe`；没有候选时 `accoreConsoleExe` 为空（OCR/CSV 仍可用，绘图不可用；安装 AutoCAD 后重跑 probe）；
- 选完会置 `accoreConsoleProbeDone=true`、`accoreConsoleNeedsChoice=false`、`accoreConsoleSelectedBy="user"`。改选/换 AutoCAD 版本会重置 `drawingPreflightDone=false`，需重新预检。

### 5. 首次绘图前：AutoCAD 选项预检与更正

第一次调用 `draw_dwg.py` 之前执行：

```powershell
& $py "$skill\scripts\first_run.py" preflight --config "$skill\config.json"
```

`preflight` 用 `accoreConsoleExe` 打开 `scripts\empty_r2010.dwg` 的临时副本，读取 `FILEDIA`、`CMDDIA`、`SECURELOAD`、`TRUSTEDPATHS`、`LISPSYS`、`ACADLSPASDOC` 等可能阻碍脚本绘图的选项，在预检期间把 `FILEDIA`、`CMDDIA`、`SECURELOAD` 置为 0，再实际测试 `scripts\BatchPolyLine.lsp` 能否加载、`xyocr-draw-file` 是否可用。预检结束（以及每次 `draw_dwg.py` 绘图结束）后，脚本用一次简短的 accoreconsole 会话把 `FILEDIA` 恢复为 1，保证用户正常使用；`CMDDIA`、`SECURELOAD` 保持更正后的 0。这些 `SETVAR` 更正值写入当前 AutoCAD 用户配置；脚本不直接编辑注册表。

- 成功 → `firstRunState.drawingPreflightDone=true`，记录 `drawingPreflightAt`、`drawingPreflight.variablesBefore` 和 `corrections`；
- 失败 → ok:false，`drawingPreflightDone` 保持 false；按 `error`/`hint` 修复（常见是 SECURELOAD/TRUSTEDPATHS，或权限问题）后重跑；`--force` 可强制重新预检；
- 有 `firstRunState` 的新安装上，`draw_dwg.py` 会检查此标志，`drawingPreflightDone` 不是 true 时返回 `DRAWING_PREFLIGHT_REQUIRED`，不会绘制。

### 6. 完成后重启 WorkBuddy

1. 看 probe 返回：`firstRunState.firstRunComplete=true` 表示 host 与 accore 探测完成且没有待选版本。
2. 首次绘图前还必须完成第 5 步的预检。
3. 完全退出并重新打开 WorkBuddy；在 `专家·技能·连接器 → 技能 → 已安装` 确认 `xyocr` 开启；用 `/` 选 `xyocr` 发送 PDF/截图即可。

### 7. 升级 / 重装 / 排错

- 升级：解压新 flat zip，用同一组 `-SkillDir`、`-InstallRoot`、`-VenvDir`、`-ModelDir` 重跑 `install_skill.ps1`；`installMode` 会是 `upgrade`。安装器读取现有 `config.json`，保留已有配置、host/accoreconsole 探测结果、preflight 状态、虚拟环境与模型路径、`objects` 历史/索引，只更新版本及必要的路径字段；从 1.0.x 升级会把 OCR 选择迁到 `PP-OCRv6`/`PP-OCRv6_det_small`/`PP-OCRv6_rec_small`（`ocrEngine=RapidOCRLite`），其余调优值保留。`uv sync --locked` 会替换掉 Paddle 依赖。参数显式传入时才覆盖对应路径。需要时可加 `-RecreateVenv`。
- 换机或换路径：重新走首次流程；不要跨机器照搬 `venv` 或旧 `config.json`。
- 重测宿主：`first_run.py probe --force-host`；重新探测 accoreconsole：`first_run.py probe --force-accore`（多版本会再次询问）。
- 查看状态：`<pythonExe> scripts\first_run.py status --config <config.json>`。
- 旧版遗留的 `service_ctl.py detect` 仍存在，但首次安装请使用 `first_run.py`；当 `accoreConsoleNeedsChoice=true` 时，`detect_accoreconsole()` 不会静默选择第一个。
- 成功操作摘要：`<logDir>\activity.log`（time、file、sha256、outputs）。异常中断或严重错误才写详细日志：`<logDir>\draw_dwg.log`、`<logDir>\draw_dwg_accore.log`、`<logDir>\autocad-preflight.log`（预检失败）。

## 配置字段（schemaVersion 2）

| 字段 | 说明 |
|---|---|
| `installRoot`、`pythonExe`、`modelDir`、`outputDir`、`logDir` | 本机绝对路径；安装器写入 |
| `ocrDpi` | PDF渲染DPI，默认200 |
| `ocrVersion` | `PP-OCRv6` |
| `ocrDetModel`、`ocrRecModel` | 默认 `PP-OCRv6_det_small`、`PP-OCRv6_rec_small`（同档可 `_tiny`/`_medium`，见 `scripts/ocr_models.py`） |
| `ocrEngine`、`ocrEngineVersion` | `RapidOCRLite`、`5.0.0a18`（1.1.0 写入；升级保留其它 OCR 调优值） |
| `ocrDetLimitSideLen`、`ocrDetLimitType` | 默认960、max |
| `ocrRecBatchSize` | 默认16 |
| `ocrPipeline` | `image_ocr` |
| `cpuThreads`、`modelSource` | `cpuThreads` 默认 0（按物理核，原生线程池）；`modelSource` 为说明性来源字段 |
| `swapXY` | true；表X→CAD Y，表Y→CAD X |
| `accoreConsoleExe`、`drawTimeoutSec` | AutoCAD与绘制超时 |
| `firstRunState` | 首次运行缓存标志：`installMode`、`hostProbeDone`、`accoreConsoleProbeDone`、`accoreConsoleNeedsChoice`、`accoreConsoleCandidates`、`drawingPreflightDone`、`firstRunComplete` 等；由安装器/`first_run.py` 写 |
| `hostProfile` | 首次宿主探测（logicalCpus、physicalCpus、memoryGb、profile、recommended） |

无 `host/port/autoLaunch/stopAfterRequest/startupTimeoutSec/requestTimeoutSec/idleTimeoutSec/stateDir`，无 `routing/structureDpi/structureDetModel/structureRecModel`。运行只下载 PP-OCRv6 的 det/rec/dict 三件；不使用 `model_type=lite` 的 Indra 权重。

## 常用命令

```powershell
$skill = Join-Path $env:USERPROFILE '.workbuddy\skills\xyocr'
$py = (Get-Content (Join-Path $skill 'config.json') -Raw | ConvertFrom-Json).pythonExe
& $py "$skill\scripts\ocr_call.py" 'D:\path\input.pdf'
& $py "$skill\scripts\ocr_call.py" 'D:\path\input.pdf' --parcel '第一块'
& $py "$skill\scripts\ocr_call.py" 'D:\path\input.pdf' --page 6 --force
& $py "$skill\scripts\export_coords.py" --input '<saved_to>' --format csv --output 'D:\out\coords.csv'
& $py "$skill\scripts\review_result.py" --input '<saved_to>'        # 可选：完整复核表（更正后必用）
# 向用户展示并取得明确确认后（token 来自 ocr_call 返回的 review_token）：
& $py "$skill\scripts\draw_dwg.py" --input '<saved_to>' --confirm-token '<review_token>' --parcel '第一块' [--deliver-dir '<目录>'] [--copy-to '<目录>']
```

## 结果字段/索引

- `page_index:[{page,parcel_ids,roles}]`，`parcels[].pages/page_roles=['start','continue']` 保留。`pages[].route=image_ocr`、`label=IMAGE_OCR`、`pipeline=image_ocr`。
- `points[].source`: OCR原始点 `ocr_v6`；解析后 `conversion_table`/`boundary_table`。`points[].x/y`是原表坐标值（或图像识别值）；画 DWG默认 `swapXY` 对调。
- `parcels`: point_count, point_orders, point_ids, area_m2, area_mu, duplicates_removed, dedupe_counts；分列表另有 declared_area_m2, area_delta_m2。
- 分层解析：按列头、点号列、坐标标注等结构证据尝试各解析器（标题只作提示，不作门槛）；未识别但像坐标的页发 `coordinate_like_page_unparsed` 交验收层。
- 去重：相邻重复/首尾重复/跨页后缀-前缀重叠；`raw_items` 原文保留。
- 识别产物：`artifact_base`、`artifacts.{result_json,source,coords_csv}`、`review_token`；selected 还有 `source_artifacts`。`--copy-to DIR` 的返回字段是 `copy_to.{directory,files}`。

## 绘制

**默认任何结果都必须先向用户展示并取得明确确认**（唯一例外：用户开头已明确预授权且本次 `preauthorize_ready:true` 的 ready 结果）；直接用 ocr_call 精简 stdout 展示 summary/parcels/全部 points；有 issue 时同时列 issues。确认后传当前 `review_token` 才可 `draw_dwg.py`。用户确认误报即放行（blocking 也可，无需 patch）；要改数才用 apply_corrections.py。review_result.py 可选。未确认或错 token 会拒绝，不生成 DWG/DXF。红线始终闭合，每宗≥3唯一点；多宗独立闭合 LWPOLYLINE（图层 `arch-site`，颜色索引 1，线型 `ACAD_ISO05W100`）。`--parcel`优先；`--order`仅点序过滤。`swapXY=true`：表X是北、Y是东，CAD x=表Y、CAD y=表X；返回 `xy_swapped:true`。DWG由accoreconsole+LISP生成，同时用同一会话 `DXFOUT` 生成同名 DXF（返回 `dxf_path`/`dxf_bytes`），不依赖ezdxf/ODA。`--copy-to DIR` 把DWG+DXF另存到用户指定目录。
