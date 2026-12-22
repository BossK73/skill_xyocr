---
name: xyocr
display_name: xyocr 绘制用地红线
display_name_en: xyocr identify and draw land red line
description: 从图像或 PDF 识别、导出用地坐标 (X,Y) 并调用本机 AutoCAD 绘制用地红线。1.1.0 将执行层 OCR 换为轻量 RapidOCRLite + PP-OCRv6（Apache-2.0），运行区体积缩小约 8 倍。
description_zh: 从图像或 PDF 识别、导出用地坐标 (X,Y) 并调用本机 AutoCAD 绘制用地红线。1.1.0 将执行层 OCR 换为轻量 RapidOCRLite + PP-OCRv6（Apache-2.0），运行区体积缩小约 8 倍。
description_en: Identify and export land coordinates (X,Y) from images or PDFs and invoke local AutoCAD to draw land red line. 1.1.0 switches the execution-layer OCR to lightweight RapidOCRLite + PP-OCRv6 (Apache-2.0) and shrinks the runtime footprint by about 8x.
version: 1.1.0
author: 李靖康
allowed-tools: Bash, Read
examples_zh:
  - 识别这张宗地图里的坐标
  - 把识别结果导出为 CSV
  - 确认无误后绘制闭合红线 DWG
examples_en:
  - Recognize the coordinates in this parcel map
  - Export the recognized coordinates to CSV
  - Draw a closed redline DWG after I confirm the result
---

# xyocr — 按需用地坐标 OCR 与成果输出

**版本**：1.1.0（2026-12-23）｜**运行根**：由本技能目录的 `config.json` 中 `installRoot` 决定（未指定时默认就是本技能目录）



## 输出纪律（硬性）

- **严禁写文档/记忆**：任务中及任务结束后，都不得写 `.workbuddy/memory`、`MEMORY.md`、工作日志、进度、总结、步骤、说明、备忘等任何文档（不要用 Write 或记忆工具写）。只允许本技能脚本自动生成 JSON/CSV/DWG/DXF 和更正用临时 patch JSON；`activity.log` 由脚本自动写，不要在回复里复述。
- 不复述工具 JSON、原始文本或推理过程；只给必要结论（点数/宗地/面积、issue、产物路径、下一步）。不重复已展示内容，最终回复尽量短。
- 同一结果不要重复调用 ocr_call/review_result；除用户要求或 --force 外走缓存。

## 首次安装 / 首次运行（必须先做）

**只要 `config.json` 不存在，或 `firstRunState.hostProbeDone` 不是 `true`，就按全新安装处理：先完成本节，再运行 OCR 或绘图。** 详细命令、参数与字段见同目录 `DEPLOYMENT.md` 的「首次安装与首次运行」；不要跳过首次探测直接调用 `ocr_call.py` / `draw_dwg.py`。

1. **初始化反馈与任务清单**：首次安装/首次运行开始前，向用户显示“xyocr 正在初始化，将花费时间下载 OCR 模型及配套环境，请耐心等待”，并建立、持续更新初始化任务清单（环境探测→依赖与模型→accoreconsole 探测→预检）。然后**先询问运行区位置**。问用户“xyocr 的运行区要安装在哪里？”。没有指定就默认用技能目录本身 `%USERPROFILE%\.workbuddy\skills\xyocr`；将用户选择或默认值作为 `-InstallRoot`。
2. **运行安装脚本**。按 `DEPLOYMENT.md` 执行 `scripts\install_skill.ps1 -SkillDir <技能目录> -InstallRoot <运行区>`。`-InstallRoot` 可省略，默认 `<SkillDir>`；`-VenvDir` / `-ModelDir` 可另指位置，默认 `<InstallRoot>\venv` / `<InstallRoot>\models\ppocrv6`。安装器把首次运行标志写入 `config.json` 的 `firstRunState`，自动执行 `first_run.py probe`，并用 `first_run.py models` 校验/下载 PP-OCRv6 模型。
3. **宿主性能探测**。`<pythonExe> scripts\first_run.py probe --config <config.json>` 会测本机 CPU 核数与内存，生成 `hostProfile`，并把建议值写入 `cpuThreads`、`ocrRecBatchSize`、`ocrDetLimitSideLen`。若显示 `hostProbeDone:true` 且无需重测，不要重复探测；需要重测用 `--force-host`。
4. **accoreconsole 多版本必须询问用户**。若 `probe` 返回 `needs_user_choice:true`，把 `accoreConsoleCandidates` 中的版本（例如 AutoCAD 2020 / 2018）和路径列给用户，请用户明确选一个，然后运行 `<pythonExe> scripts\first_run.py select-accore "<accoreconsole.exe 路径>" --config <config.json>` 写回；**不能自行选第一个**。只有一个候选时才可自动选择。若本机无 AutoCAD，OCR 仍可用，但绘图不可用；安装 AutoCAD 后重做 probe。
5. **首次绘图前做 AutoCAD 预检**。在第一次调用 `draw_dwg.py` 前，运行 `<pythonExe> scripts\first_run.py preflight --config <config.json>`。它会查询并把可能阻碍脚本绘图的 FILEDIA、CMDDIA、SECURELOAD 等选项置为 0（写入当前 AutoCAD 用户配置），实际测试 `BatchPolyLine.lsp` 能否加载；**预检结束会把 FILEDIA 恢复为 1**（`draw_dwg.py` 每次绘制结束也恢复），结果写入 `firstRunState.drawingPreflightDone`。只有为 `true` 才允许绘图，否则 `draw_dwg.py` 返回 `DRAWING_PREFLIGHT_REQUIRED`。
6. 当 `firstRunState.hostProbeDone`、`accoreConsoleProbeDone` 为 `true`、`accoreConsoleNeedsChoice` 为 `false`（即 `firstRunComplete:true`），进入正常 OCR 流程。重装/升级的 `installMode` 会是 `upgrade`，但同样按这些缓存标志决定是否重做首次步骤。

`firstRunState` 的关键缓存标志：`installMode`（`fresh`/`upgrade`）、`hostProbeDone`、`accoreConsoleProbeDone`、`accoreConsoleNeedsChoice`、`accoreConsoleCandidates`、`drawingPreflightDone`、`firstRunComplete`。不要手工伪造这些标志；由安装器或 `first_run.py` 写入。

## 定位与边界

- 运行时分层：用户=验收层；当前对话 AI=业务层（调用脚本、读索引、分层判断异常并交用户确认）；脚本与 OCR/绘图组件=执行层；`objects` 与 `config.json`=状态层（本地识别对象索引）。

- 完整工作流与数据流见本文件「工作流与数据流总览」；部署与路径参数见同目录 `DEPLOYMENT.md`。

- 本技能可配合用户当前选择的任意对话模型使用，不绑定任何特定对话模型服务。
- OCR 在 `ocr_call.py` 的同一个 Python 进程里直接完成：不监听端口、不启动 HTTP 服务、不驻留守护进程。**不要向 WorkBuddy 添加任何 OCR 模型。**
- 识别结果由 `ocr_call.py` 直接交回当前对话模型；不要通过其他 LLM 二次“整理”或改写原始坐标。

## 工作流与数据流总览

- 当前默认：`ocrDpi=200`；PDF 的所有选中页先渲染为 PNG，再逐张走与截图相同的 PP-OCRv6 图像 OCR（RapidOCRLite 5.0.0a18 原生 C++ 引擎，`PP-OCRv6_det_small` + `PP-OCRv6_rec_small` + `ppocrv6_dict.txt`，Apache-2.0；检测 `limit=max/960`，识别 batch 16，`cpuThreads` 映射原生线程池，`use_cls=False`）。不加载 `model_type=lite` 的 Indra 权重（非 Apache-2.0，安装后已删除）；原生文本/矢量/结构/表格路由已移除。
- `ocr_call.py` 在同一 Python 进程直接加载 runtime：没有 HTTP 回环服务、监听端口或常驻守护进程。安装器用独立 uv 按 `scripts\.python-version` 安装 Python 3.12.16，并用 `scripts\uv.lock`（`uv sync --locked`）创建锁定 venv，不需要预装 Python；详见 `DEPLOYMENT.md`。
- `swapXY=true` 默认：表 X（北）→ CAD Y，表 Y（东）→ CAD X；JSON `points.x/y` 仍保留原表列值。
- 实际耗时随 CPU、DPI 与文档规模变化；可用 `meta.elapsed_ms`、`render_ms`、`ocr_ms` 查看。同文件再次请求走 SHA-256 缓存，不加载 OCR 引擎。

```text
PDF/截图 → ocr_call.py 同进程 → PDF选中页渲染PNG/截图同一图像OCR函数 →
  PP-OCRv6 small → raw_items → 分层结构解析链 → 跨页合并/去重/面积/page_index →
  <base>.json + latest.json + sources/<base><ext> 存 objects；<base>.csv 存会话工作区 →
  可选 --parcel / --copy-to → stdout JSON (artifact_base, artifacts, review_token)
ocr_call.py 精简 stdout（含 points/parcels/issues/review_token）→ 向用户展示并确认 →
draw_dwg.py --confirm-token → 工作区/<base>.dwg + <base>.dxf → 可选 --deliver-dir / --copy-to
```

识别后自动保存：`outputDir/<base>.json`、`outputDir/sources/<base><原后缀>`（objects=源文件/哈希/索引）、`<workspace>/<base>.csv`。绘制后自动保存：`<workspace>/<base>.dwg` 与同名 `.dxf`：在纯 ASCII 临时目录调用 accoreconsole/LSP，成功后把 DWG/DXF 移到工作区，路径含中文或空格也无需处理。`<workspace>` 是 WorkBuddy 会话工作区（当前目录）；用户指定位置时给 `ocr_call.py`/`draw_dwg.py` 加 `--deliver-dir <目录>`（同一目录）。`--output` 可指定主 DWG；`--copy-to DIR` 可按用户指示另存一份。完整门禁见第三阶段。

## 配置

读取 `${CODEBUDDY_SKILL_DIR}/config.json`（不要改它，除非用户明确要求配置）：

- `pythonExe`：包含本技能依赖的 Python 解释器（下文命令用 `<pythonExe>` 表示）。
- `outputDir`（默认 `<SkillDir>\objects`）：只放结果 JSON、`latest.json`、`sources\`（源PDF/截图副本）等源文件/哈希/索引；**不放 CSV、DWG、DXF**。CSV、DWG、DXF 默认直接在 WorkBuddy 会话工作区（当前目录），或由 `--deliver-dir <目录>` 指定。`latest.json` 指向最近一次**完整**识别结果（`--parcel` 生成的 selected 子集不会覆盖它）。
- **统一命名**：`YYYYMMDD-HHMMSS-<原始文件SHA256前8位>-<源文件名称缩略(≤32字符)>`，如 `20260101-000000-1a2b3c4d-example`。结果 JSON、源文件副本、CSV、DWG、DXF 共用基名；`--parcel` 派生文件在基名后追加 `-<parcel_id>`。CSV/DWG/DXF 默认直接写到会话工作区（当前目录），用 `--deliver-dir <DIR>` 改到用户指定目录；`--copy-to <DIR>` 仍可另存一份。
- `logDir`：每次成功操作只追加一行 `activity.log`（time、file、sha256、outputs）；异常中断或严重错误才写详细日志。
- `ocrDpi`：PDF 统一渲染成图像时使用的 DPI，默认 200。**PDF 所有选中页先全部渲染为 PNG 图像，再逐张走与截图完全相同的图像 OCR**；不做原生文本、矢量或版式路由。
- `ocrDetModel` / `ocrRecModel`：默认 `PP-OCRv6_det_small` / `PP-OCRv6_rec_small`（同档可改 `_tiny`/`_medium`，`scripts/ocr_models.py` 固定 URL 与 SHA-256）；`ocrDetLimitSideLen=960`、`ocrDetLimitType=max`、`ocrRecBatchSize=16`、`ocrVersion=PP-OCRv6`、`ocrEngine=RapidOCRLite`、`ocrEngineVersion=5.0.0a18`、`ocrPipeline=image_ocr`。`modelDir` 默认 `<InstallRoot>\models\ppocrv6`；缺模型用 `first_run.py models` 下载并校验。
- `accoreConsoleExe`：AutoCAD 的 `accoreconsole.exe` 路径。首次设置按上面的首次流程由 `first_run.py probe` 枚举候选；多个版本时必须先询问用户再用 `select-accore` 写入，不要静默选第一个。绘图前还必须通过 `first_run.py preflight`。`drawTimeoutSec` 为绘制超时。
- `scripts/BatchPolyLine.lsp`：从用户原插件复制到 xyocr 内再做最小适配的副本（原文件不改）；`scripts/empty_r2010.dwg` 为空白 R2010 模板（`AC1024`，AutoCAD 2010 及以上可用）。图层固定 `arch-site`（颜色索引 1）、线型 `ACAD_ISO05W100`。**所有用地红线始终自动闭合，不需要 `--close` 开关，也不允许生成开放折线。** 绘制不依赖 ezdxf/ODA/LibreDWG 等额外 Python 库。
- `swapXY`：绘制时的坐标轴交换，默认 `true`。测绘表里 X 是北坐标、Y 是东坐标；`draw_dwg.py` 写 CAD 时转换 `CAD X=表Y（东）`、`CAD Y=表X（北）`，并在返回 JSON 里带 `xy_swapped:true`。结果 `points[].x/y` 仍是原表列值/坐标值，不要用它们直接判断 CAD 轴。`swapXY:false` 可恢复不交换的旧画法。

部署参数由安装脚本写入配置；脚本中不含任何固定盘符。


## 第0阶段：用户指定宗地 → 先用缓存，不要重复全量 OCR

指定宗地时用 `ocr_call.py <file> --parcel '<条件>'`。支持：序号（`第一块`、`第2宗`、`1号地`）、`parcel_01`、名称子串（如“范围”关键词）、点号（如 `A1` / `编号A1`）、面积（带亩或平方米单位，按容差匹配）。没有 `parcels` 的单宗地结果不适用。

1. `ocr_call.py` 先算输入文件 SHA-256，在 `outputDir` 找同 sha 的**完整**结果（排除 `selection` 子集和只跑过部分页的结果）。命中时不导入 OCR 引擎、不重新识别，返回 `cache_hit:true` 和只含目标宗地的 `points/parcels`、`selection`、`source_saved_to`。 缓存还要求 `meta` 的 `ocr_engine`、`ocr_engine_version`、`ocr_version`、`ocr_det_model`/`ocr_rec_model`、`ocr_dpi`、检测限长/类型、识别 batch 与 `parser_version` 都匹配当前配置；不匹配视为未命中并重算。
2. 没有缓存时，默认先正常全量识别再筛选。若已知目标宗地所在页，可以加 `--page`（**1-based**，支持 `6` 或 `5-7,6`）只渲染并 OCR 这些页；例如 `--page 6 --parcel 第一块 --force` 只处理所选页。必须确保所选页包含目标宗地的 `parcels[].page + 1`；只传 `--page` 而未传 `--parcel` 时结果只含这些页，宗地序号可能被局部重编。
3. 无匹配 → `ok:false, available`；一个条件匹配多宗地（如某关键词命中多宗地）→ `ok:false, candidates`。把候选告诉用户、请其进一步指定，**不能擅自取第一个**。
4. `--parcel` 命中后的 `saved_to` 是独立 `<artifact_base>-parcel_01.json`，`source_saved_to` 指向完整结果；`latest.json` 仍是最近完整结果。下次同文件任意请求默认命中缓存，并补齐/复用 artifacts。`--force` 才忽略缓存重算。
5. 最终只绘制/导出该宗地：`draw_dwg.py ... --parcel '<条件>'` / `export_coords.py ... --parcel '<条件>'`，也可用已筛选 JSON。`--order` 是底层点序过滤，不能把不同宗地混成一条线。

**首次遇到完全未知的 PDF**，在 OCR 前不可能知道“第一块/第三块”是哪页：第一次直接 `--parcel`（不要猜 `--page`）让它完整识别并按序号连续性跨页合并；结果里读 `parcels[].pages`/`page_index`。之后同文件走哈希缓存。`--page` 是页级选择，不是语义理解；在还不知跨页范围时不要传 `--page`，否则可能漏续页。

### 跨页续接

- 解析器先按每页 `序号` 重置找组；若下一页的起始序号恰好等于上一组最后的序号+1（不是从1重新开始），整组视为同一宗地的续页合并，`pages` 增至多页、`page_roles` 标 start/continue，`points` 的 `page` 保持各自实际页。
- 跨页的 `parcel` 在 `page_index` 的每页都出现：起始页 role=start，续页 role=continue。
- **坐标去重（必须）**：同一宗地相邻两项坐标相同、列表末尾又重复了首点，解析器在合并后按坐标（6 位小数）去掉这些重复项；旧结果在 `draw_dwg.py` 画前还会再次兜底去重。若下一页开头复述上一页末尾若干点（甚至重写整页），按最长“上一页后缀 = 下一页前缀”的重叠长度跳过重复行。`raw_items` 原样保留；`points/point_count/point_orders` 为去重后的唯一顶点。查看 `parcels[].duplicates_removed` / `dedupe_counts`（adjacent/cross_page_overlap/closing）。不要因重复坐标把续页当新宗，也不要重复画点。
- 首次运行才发现跨页不丢：不要先猜 page；完整识别后按 pages 自动合并。若先用低层 `--page` 截取，可能无法判断续页/边界，故未知时优先全量。7 页样例已验证无跨页时结果不变，另用坐标表人工拆成两页的合成用例验证：拆成 4+5 行的同序号续页会合并成 9 点、`pages:[5,6]`、roles start/continue。
- **分层渐进解析（粗看→正常识别→异常探测；不按标题一刀切）**：每页先做通用坐标对；再以结构证据尝试：①《坐标转换成果表》式（序号+原点号+四坐标，靠“序号/原点号”列头与行几何，不要求标题）；② 表头分列坐标表（不要求标题；X/Y 列头宽松匹配 `x(m)`、`Y(m)`、`X坐标(m)`、`纵坐标`/`横坐标`（纵→X/北、横→Y/东）等，按列头几何锚点读取 X/Y 列；首列叫 `点名`/`点号`/`测站` 均可；复合点号可接受，前缀字符误读可按同列主前缀保守回正，纯数字坏点号按同列相邻序号保守回正；行内高程、施工坐标 A/B、点间距离等额外数值列不属于 X/Y 列（距离值可在点行之间的交错行），按列窗口隔离，不参与配对也不导致整表失败；数字列中的小数逗号可转为小数点，数字中混入字母时做保守探测）；③ 实测成果表式（点号+X+Y+D，X/Y 粘连可拆）；④ 宗地图 `点号 X=… Y=…` 标注（按前缀/序号分组）；⑤ 兜底通用坐标对。**标题只是辅助提示，不是先决条件**；每个结构解析器只有真正得到满足列/行几何的行才被接受。多来源坐标一致时保留候选并互指 `duplicate_of`、记非阻断 `duplicate_parcel_candidate`，交验收层确认/去重；有点行缺列仍只在 issue 中记录，不把整份说成失败。 若某页没解析出点但有疑似坐标信息（X/Y表头、数字成列、坐标关键词等），返回 `coordinate_like_page_unparsed` issue 交验收层核对；`ok:true` 不因此丢失已解析结果。 跨页点行缺列时，若后续页有同 `point_id` 的完整 X/Y，自动以后续页坐标补齐并把该 `boundary_row_unreadable` 置为 `resolved`，不丢点；验收层仍看到已补齐的 issue 记录。

## 第一阶段：识别（同进程统一图像 OCR）

1. 输入可为附件、单文件路径、多个路径或**文件夹路径**（都算已给出，不只认附件）。若给文件夹：运行 `scripts/list_inputs.py '<目录>'` 递归列出全部 `.pdf/.png/.jpg/.jpeg/.webp/.bmp/.tif/.tiff`，随后按返回的 `files` 逐个 `ocr_call.py`；不得只处理第一个、只看附件或漏图。若用户说“<文件夹>下的每一块用地单独画”：对每个文件按 `parcels[]` 逐宗 `ocr_call.py --parcel <id>` → 确认 → `draw_dwg.py --parcel <id>`，每宗一套独立 DWG/DXF，不能只画第一宗。最后用 `list_inputs.py` 的 count 与已处理数量对账，失败文件单独报出。
2. 调用客户端（脚本同进程完成全部处理，不需要也不应启动任何监听端口）：

```powershell
& '<pythonExe>' '${CODEBUDDY_SKILL_DIR}/scripts/ocr_call.py' '<文件路径>' [--type pdf|image] [--out <可选结果.json>] [--deliver-dir '<目录>'] [--parcel <宗地条件>] [--page <1-based页码/范围>] [--force] [--full] [--preauthorize-ready]
```

   如果当前工具是 bash，直接把 `<pythonExe>` 换成配置中的 `pythonExe` 值。

   若用户在本轮开头明确预授权“无存疑点的结果直接绘制，存疑的再让用户复核”，给当次 `ocr_call.py` 调用加 `--preauthorize-ready`（批量时每个调用都加）。该授权仅让无未决 issue 的 `ready` 结果免确认绘制；有 issue 的结果仍必须逐条展示并取得用户确认。

3. `ocr_call.py` 的行为：先算 SHA-256 查同文件完整缓存 → 命中则直接返回（`cache_hit:true`，不导入 OCR 引擎）；未命中或 `--force` 才在同一进程加载 runtime：PDF 先按 `ocrDpi` 把选中页**全部渲染**成 PNG → 逐张调用 RapidOCRLite（PP-OCRv6）图像识别（截图则直接走同一识别函数）→ 解析器链 → 写 `outputDir` JSON/latest → 把源文件副本写到 `outputDir\sources\<base><原后缀>`、坐标 CSV 写到会话工作区 `<workspace>\<base>.csv`（或 `--deliver-dir`） → 进程退出。没有 HTTP 请求、没有监听端口、没有常驻服务。`--page` 只渲染/OCR 所选页（`meta.selected_pages` 为 0-based、`pages_processed` 为实际页数）。 图像 OCR 若平均 confidence<0.90、最低点 confidence<0.95 或 `blocking_open_count>0`，会自动 LANCZOS 2× 插值放大并重试一次，取状态/阻断数/置信度更优的结果；`meta.upscale` 有记录，无需模型判断。
4. 脚本 stdout 默认是精简 JSON：含 `ok`、`saved_to`、`summary`、`file`、`input_sha256`、`cache_hit`、`point_count`、`parcel_count`、`parcels`、`pages`、`page_index`、`issues`、`review_state`、`review_token`、`revision`、`artifact_base`、`artifacts`、`meta`、`deliver_dir`、`preauthorize_ready`；`points` 只保留 `order`、`point_id`、`x`、`y`、`page`、`source`、`parcel_id`、`converted_x`、`converted_y`，不含 `raw_items`/`bbox`/`raw_text`/`confidence`。完整 JSON 始终在 `saved_to`；需诊断可加 `--full` 把完整 JSON 打到 stdout。`--parcel` 时还有 `selection`、`source_saved_to`、`source_artifacts`。不要把大 JSON 原样贴进回复。
   **同一文件有多块用地时**，`parcels` 会分组列出每宗地：`id`、`name`、`page`、`pages`、`page_roles`、`point_count`、`point_orders`、`point_ids`、`duplicates_removed`、`dedupe_counts`、`closed:true`、`area_m2`、`area_mu`、`coordinate_system`、`converted_coordinate_system`；分列坐标表还带 `declared_area_m2`、`area_delta_m2`；对应 point 还带 `parcel_id`/`parcel_name`/`parcel_order`/`point_id`，转换表点位另有 `converted_x`、`converted_y`。不要把不同宗地混成一条折线；先按 `parcels` 逐宗总结。若 `parcels` 为空，所有 points 属于一条闭合红线。
   顶层 `page_index` 给出 `{page, parcel_ids, roles}`；跨页宗地的 `pages` 例如 `[1,2]`、`page_roles:["start","continue"]`，同一 parcel 的 points 分布在多页。**索引产生后一律用 `pages` 判断候选页，不要只看 `page`。**
5. 若 `ok:false`：把 `error` 与 `hint` 告诉用户，并按 hint 检查 `config.logDir`；不要伪造识别结果。
### 识别失败 / 待核对项：反馈 + 人工更正（复核层）

- **层次边界**：OCR/解析层只做 best-effort，把疑点写入结构化 `issues`（非致命，仍保存结果并返回 `ok:true`）；**编排/复核层**必须先向用户展示识别结果（有 issue 时同时列出）并等用户明确确认；确认后 `draw_dwg.py` 放行。不要把交互规则塞进 OCR prompt 或让模型自行补值。
- `ocr_call.py` 返回顶层 `issues[]` 和 `review_state`：`review_state.status` 为 `ready` / `needs_review` / `needs_correction`；issue 有 `id`、`kind`、`page`（0-based）、`severity`、`blocking`、`status`、`message`，可带 `point_id`/`seq`/`observed`/`bbox`。 常见 kind：`table_row_unreadable`、`boundary_row_unreadable`、`map_missing_point`、`ocr_page_failed`、`page_without_points`、`no_coordinates_recognized`、`parcel_too_few_points`、`duplicate_parcel_candidate`、`coordinate_like_page_unparsed`；页级 OCR 异常会隔离为 `ocr_page_failed` 后继续处理其它页。
- 只有顶层 `ok:false` 才是请求级失败；`ok:true` 表示识别流程已完成、部分结果已保存。即使 `needs_correction`，也不要把整份说成“识别失败”或扔掉已识别 points：先告诉用户“已识别 N 点，存在 M 个待核对问题”，列出 issue id、页、点号、原因。
- **门禁**：默认任何结果都必须先向用户展示并取得明确确认（`ready` 也不能跳过）；用户确认后带当前 `review_token` 调用 `draw_dwg.py --confirm-token` 才放行。例外：用户本轮开头明确预授权且 `preauthorize_ready:true` 的 `ready` 结果可免确认（见第三阶段）。有未决 issue（含 blocking）时，用户确认是误报或确认按当前结果绘制即可直接放行，无需写 patch。未确认或 token 无效则不生成文件。
- 请用户逐项确认或给出正确值（例如第几页哪个点号 x/y 为多少）。不得自行猜、补或把未核实的 OCR 值写成更正。
- 用户给出更正后，按其原话写一个 patch JSON，例如：`{"note":"用户核对原件","corrections":[{"action":"set_point","order":4,"x":<X>,"y":<Y>,"issue_id":"issue_0001"},{"action":"add_point","parcel_id":"parcel_01","point_id":"A4","page":1,"after_point_id":"A3","x":<X>,"y":<Y>,"issue_id":"issue_0001"}]}`；然后运行：

```powershell
& '<pythonExe>' '${CODEBUDDY_SKILL_DIR}/scripts/apply_corrections.py' --input '<saved_to>' --patch '<patch.json>'
```

  该脚本输出 revision 的新 `saved_to`、`review_state`、`review_token`，原识别 JSON 不被覆盖。支持动作：`set_point`（x/y/page/point_id/converted_x/converted_y）、`add_point`（含 after_point_id/page）、`delete_point`、`dismiss_issue`（用户确认误报时附 note）。它只写入用户提供的值；重算宗地面积、点序、pages/page_index、issue 状态。
- 更正后必须重新展示修订结果及剩余问题；旧 token 因 revision/issue/point 变化自动失效。`needs_review` / `needs_correction` 的未决 issue 都要先给用户看；用户确认是误报或确认按当前结果绘制后，直接把当前 `review_token` 传给 `draw_dwg.py --confirm-token` 即可，无需写 patch 或 `dismiss_issue`。只有用户给出更正值时才走 `apply_corrections.py`。
- `review_result.py` 负责展示 issue 表（含 blockage 提示）；`apply_corrections.py` 负责保存修订与重算；`draw_dwg.py` 负责最终门禁。识别过程的 `issues` 只是证据与定位，不参与用户对话。

### 统一图像 OCR（脚本自动处理，无需模型判断）

- 只有一个图像 OCR 路径：PDF →（pypdfium2 渲染为 200DPI PNG）→ 与截图相同的 RapidOCRLite（PP-OCRv6）图像识别 → `_finalize`。
- 所有页 `route=image_ocr`、`label=IMAGE_OCR`、`pipeline=image_ocr`；`points[].source` 对 OCR 原始点是 `ocr_v6`，解析后是 `conversion_table`、`boundary_table` 或 `map_annotation`。
- 无原生文本/矢量/PP-Structure 分支，无逐页路由；结果始终直接写入 `outputDir`，不经过任何下游模型。
- 图像输入先按 EXIF 方向归一（JPEG 手机照片等）。常规 OCR（含 2× 放大重试）仍未 `ready` 时，自动逐页尝试 90/180/270 旋转；对最高分方向再用投影法估计并纠正 ±30° 以内倾斜（旋转后裁白边），取评分最高结果。图像记在 `meta.orientation`，PDF 记在 `meta.orientation_pages` 与 `pages[].orientation`（含 `attempted`、`used`、`rotation_ccw_deg`、`skew_ccw_deg`、`attempts`）。这只是自动补救：大角度透视、镜面、强反光或严重模糊不自动改数，仍看 `issues` 并交用户确认。

## 第二阶段：根据用户意图决定交付形式

1. **只回答坐标/说明**：用文字或 Markdown 表呈现 `order | x | y | page | source`；`parcels` 非空时按宗地分别列出 `name`、`point_count`、`area_mu` 并标明宗数。超过 20 点时先给前 20 点并说明总数。同时给出 `saved_to`（完整 JSON 路径）。不要无谓生成 DWG。
2. **要坐标文件**：识别后默认已经在 `artifacts.coords_csv` 保存了完整坐标 CSV（路径在返回 JSON 里）；若用户需要用户指定的表格文件：

```powershell
& '<pythonExe>' '${CODEBUDDY_SKILL_DIR}/scripts/export_coords.py' --input '<saved_to>' --format csv --output '<目标.csv>'
```

   也支持 `--format xlsx`；可加 `--parcel '<条件>'` 只导出选定宗地。脚本返回 `ok`、`output`、`rows`、`parcels`、`matched_parcel_ids`。优先在 `config.outputDir` 下保存；已存在同名文件时会自动追加时间戳。
3. **要画 DWG/DXF 红线**：按下面的「绘制前门禁」执行。

## 第三阶段：识别结果展示 + 用户确认门禁（绘制前必须）

> **硬门禁**：默认无论 `review_state.status` 是 `ready` 还是 `needs_*`，在用户明确确认之前，不得调用 `draw_dwg.py`，也不得生成或修改 DWG/DXF。唯一例外：用户在本轮开头已明确预授权“无存疑点的结果直接绘制”，本次结果为 `preauthorize_ready:true` 的 `ready`（无未决 issue）可免确认直接绘制；任何有 issue 的结果仍须展示并按下面的核实/确认流程。

1. 展示识别结果（不能只问“是否确认”而不给结果）：直接把 `ocr_call.py` 的精简 stdout 展示给用户——`summary`、文件、点数、`parcels`、`points`（order/point_id/x/y/page/source）；有 `issues` 时逐条列 issue id、页、原因。`ready` 同样要展示摘要并确认（用户已预授权的除外）；无需为确认额外运行 `review_result.py`，也不需要重列完整复核表。
2. **明确询问用户是否确认按此结果绘制**。只有用户明确回复“确认/可以绘制/按这个画”等后才可继续；用户要求改点/换宗地/重新识别时重新走识别/展示。
3. 用户指定了宗地：**优先用 `--parcel '<条件>'`**（不要自己猜 `--order`；有歧义先让用户选；selected JSON 的 `review_token` 独立）。用户要求更细的点选才用 `--order 1,2,3`（不能把不同宗地合并）。**绘制永远闭合，没有 `--close` 开放折线选项。**
4. 用户明确确认后调用（默认必须传当前 `--confirm-token`；只有上述预授权的 `ready` 结果例外；`--copy-to` 仅在用户指示另存时传）：

```powershell
& '<pythonExe>' '${CODEBUDDY_SKILL_DIR}/scripts/draw_dwg.py' --input '<saved_to>' --confirm-token '<review_token>' [--parcel '<宗地条件>'] [--order 1,2,3] [--deliver-dir '<目录>'] [--copy-to '<指定目录>']
```

   - 不传 `--confirm-token` 或令牌不匹配：脚本直接返回 `ok:false`、`needs_confirmation:true`、`USER_CONFIRMATION_REQUIRED`/`确认令牌无效`，**不生成任何文件**。
   - 有未决 issue 时，用户确认（含确认是误报）即视为接受当前结果；**blocking issue 经用户确认后也直接放行，无需写 patch 或 dismiss_issue**。需要改数时才用 `apply_corrections.py`。
   - 用户确认后再改动/筛选了结果，必须重新展示并取新 token（`review_result.py --input <新 saved_to>` 可重出完整复核表/token）；`apply_corrections.py` 后也应运行它。不要编造或猜 token。
   - 默认输出到 `<workspace>\<artifact_base>.dwg` 和同名 `.dxf`（原始结果用 full base；`--parcel` 派生加 `-<parcel_id>`；`--order` 派生加 `-order-<...>`）。`--deliver-dir <DIR>` 改到用户指定目录；`--output` 可指定主 DWG 路径（同名 DXF 自动生成）；`--copy-to <DIR>` 仍可另存一份。
   - 默认 `swapXY=true`：表 X（北）→CAD Y，表 Y（东）→CAD X；返回 `xy_swapped:true`。展示给用户的 `points.x/y` 仍按原表。
5. 绘制结果 JSON 包含：`ok`、`dwg_path`、`dxf_path`、`dxf_bytes`、`points_drawn`、`closed:true`、`engine:'accoreconsole_lisp'`、`dwg_version`、`xy_swapped`、`parcels_drawn`、`parcel_details`、`orders`、`elapsed_ms`、`filedia_restored`；`--copy-to` 时还有 `copy_to`。DWG 与 DXF 都由同一 `accoreconsole.exe` + `scripts/BatchPolyLine.lsp` 用本机 AutoCAD 生成，不再使用 ezdxf/ODA。把两个文件路径、宗地数和点数告诉用户。

## 边界与排错

- 纯 CPU 同进程图像 OCR；耗时随 CPU、DPI 与文档规模变化，用 `meta.elapsed_ms` / `meta.client_elapsed_ms` 查看，`render_ms` / `ocr_ms` 是阶段用时。同文件再次请求命中 SHA-256 缓存（不加载 OCR）；已知页用 `--page` 只渲染并 OCR 相关页。OCR 可能偶发数字缺失或误读，必须结合 `issues` 与用户确认，不要跳过确认门禁。
- 截图建议 ≤512×512；大型扫描 PDF 勿设为过高 DPI（默认 200；250 仅作为更高精度备选，改后需 --force 重跑）。
- 本技能只做坐标提取/导出/红线，不用于通用 OCR。
- WorkBuddy 模型选择器不需要添加任何 OCR 模型，可自由选择其它对话模型。
- 成功操作日志：`<logDir>/activity.log`，一行一个 JSON：time、file、sha256、outputs（如 csv / dwg,dxf）。详细日志只在异常中断或严重错误时写：`draw_dwg.log`、`draw_dwg_accore.log`。

## 安装包布局

- 发行包根目录：SKILL.md（本文件）、DEPLOYMENT.md、README.md、LICENSE、NOTICE、THIRD_PARTY_INVENTORY.csv、xyocr-avatar-512.png、third_party_notices/、scripts/。
- scripts/：识别/复核/导出/绘图脚本、输入枚举 list_inputs.py、install_skill.ps1、first_run.py、pyproject.toml、uv.lock、.python-version、config.example.json、requirements.lock.txt、VERSION、THIRD_PARTY_NOTICES.md、BatchPolyLine.lsp、empty_r2010.dwg、proxy.py、ocr_models.py。
- scripts/empty_r2010.dwg 是空白 R2010 模板（AC1024）；scripts/BatchPolyLine.lsp 是红线绘制的 AutoLISP 适配副本；scripts/proxy.py 由 ocr_call.py 同进程加载。
- 安装后的技能目录还包含运行阶段文件：logs/、venv/、models/、objects/、config.json，venv 和 models 可另指位置。installRoot 默认为技能目录本身。