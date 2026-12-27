---
name: xyocr
display_name: xyocr 绘制用地红线
display_name_en: xyocr identify and draw land red line
description: 从图像或 PDF 识别、导出用地坐标 (X,Y) 并调用本机 AutoCAD 绘制用地红线。1.2.7 版加快了某些情况下的运行速度。
description_zh: 从图像或 PDF 识别、导出用地坐标 (X,Y) 并调用本机 AutoCAD 绘制用地红线。1.2.7 版加快了某些情况下的运行速度。
description_en: Identify and export land coordinates (X,Y) from images or PDFs and invoke local AutoCAD to draw land red line. Version 1.2.7 speeds up execution in some situations.
version: 1.2.7
author: 李靖康
allowed-tools: Bash, Read, Agent, TaskStop, ViewImage, PowerShell
examples_zh:
  - 识别这张宗地图里的坐标
  - 把识别结果导出为 CSV
  - 确认无误后绘制闭合红线 DWG
examples_en:
  - Recognize the coordinates in this parcel map
  - Export the recognized coordinates to CSV
  - Draw a closed redline DWG after I confirm the result
---

# xyocr 1.2.7

`<skill>`=技能目录；`<py>`=`<skill>\venv\Scripts\python.exe`（安装器默认）；`<cfg>`=`<skill>\config.json`。

WorkBuddy 的 Bash 工具按 bash 语法；`.ps1` 一律用 **PowerShell 工具**（`& ...`），**不要从 Bash 调 `powershell.exe` 或 cmd**——WorkBuddy 安全策略会直接拒绝该命令。`<py>`/`<skill>` 填成带双引号的 Windows 路径。PowerShell 回显较长 JSON 时可能折行或插入换行。

## 交互约定

- **读图顺序**：先由 Viewimage 子代理尝试读图；只有 §2 的主代理看图条件（子代理不可用/仍存疑）成立时，才由主代理查看存疑页。
- **静默、不写 Markdown 日志**：用户明确要求本技能不写任何 Markdown 日志、工作记忆或进度/说明文档（包括 WorkBuddy 的 `<workspace>\.workbuddy\memory\*.md`）；只由脚本写 JSON/CSV/DWG/DXF/运行日志。不要输出思考过程、分析、计划、进度或校验推理旁白，直接调用工具，只在最后按 §4 回表；不复述工具 JSON。
- `draw_dwg.py` 的默认门禁是用户确认当前结果。**本轮消息没有用户自己明确作出的免确认授权时，不得使用预授权选项；技能示例和模型推测都不算授权。** 仅用户在本轮消息中明确授权后，才按脚本 CLI（`--preauthorize-ready`，note 只填用户原话）使用；脚本仍校验 `preauthorize_ready` 且无未决 issue。有 issue、更正或选宗地后须重新确认。
- **最终回复**：无 §1c 合并组时，第一句「已识别 N 个点 / N 宗地，请确认是否按以上结果绘制？」，空一行后按文件分别列点表：每组一行加粗文件名小标题，空一行后是该组自己的「序号 | 点号 | X | Y」四列点表（模板：`| 序号 | 点号 | X | Y |`），每组序号从 1 起，不得把所有文件拼成一张总表，也不得设「文件」列；有未决 issue 时在表后按原 message 用白话逐条说明（页码写「第 N 页」，不要补写自己的验算、推理或方法说明），末尾只问「请确认是否按以上结果绘制？」。**有 §1c 合并组时改用 §1c 的合并组模板，不得再问「请确认是否按以上结果绘制？」。** **不得显示 `REVIEW_TOKEN=` 行或 token 值**；saved_to、文件路径、revision、source、certainty、状态、门禁、issue_id、kind、blocking 等内部字段也不给用户看，不复述工具 JSON，不加“接下来我会…”之类播报。坐标和点号照原表逐字抄，不改数、不四舍五入、不省点。最终回复不使用“复核/一致/边长/鞋带/闭合长度/图注差值/合计亩/面积一致”等措辞，也不自行用边长或面积复核；用户确认过就照发。原表自带的面积/亩等文字不算禁用词，不得删改。`review_state.status!=ready` 时如实列出 blocking issue，不说“无问题”。若 §1c 有原合并记录，按 §1c 另段分别确认单图结果与合并关系，不能把它合成单图结果的确认问句。
- 回复聚焦识别结果，不展开子代理、TaskStop 或竞速细节；后台 OCR 的 `task_id` 与收尾按 §1 C 尽早 `TaskOutput` 消费。`<task-notification>`/`<teammate-message>` 是宿主通知：**已发过点表后收到它们，不回复任何文字（任何收尾/补充句都不说），也不重发点表、序号或确认问句；到本轮最后一段确认内容为止，直接结束。**
- 每次只读当前步骤所需输出一次；除首次使用或脚本报缺配置外，不先 Read config.json、不 Glob 目录、不跑 readiness/probe，也不重复 cat evidence/state。

- **精简点表**：从 `reading_submit --show-review`（含缓存命中 `prepare --show-review`）的返回里取数；不整段粘贴 `--show-review` 原文。**多文件必须逐文件分表**：按文件顺序写一行加粗文件名作小标题，空一行后放该文件自己的「序号 | 点号 | X | Y」四列表，序号每份从 1 起；不得把所有文件的点合成一张总表，也不得加「文件」列。**§1c 的合并组例外：该组所有成员按合并顺序列成一张合并组表（见 §1c），不得拆回多张单图表。** 未合并文件仍逐文件分表。普通文件的组内多宗地加「宗地」列，多页加「页码」列。点号、X、Y 逐字照抄，不改数。

## 0. 开始前：已初始化直接查；首次/损坏先查缓存

WorkBuddy 自带 Python 由 Bash 快查脚本 / PowerShell 兜底动态查找（常见安装根、注册表、进程路径、PATH，不递归扫盘），**不写死路径**；两者只用标准库跑 `ocr_job.py lookup`，不需要 venv。自定义 SkillDir 也用实际 `<skill>` 的 `<cfg>`：无 config 时按 `<SkillDir 上级>\.xyocr-data\objects` 推缓存目录；若用 `-RuntimeDataDir` 另指，给快查加 `--output-dir "<RuntimeDataDir>\objects"`（PowerShell 兜底用 `-OutputDir`；有 config 时优先用它的 outputDir）。结果缓存只看源文件 `input_sha256` + 请求 scope：同一完整结果生成后，OCR 引擎/模型/DPI/调优参数变化都不再让它失效，直接拿给用户确认；结果 `schema` 仍须可被当前版本读取，用户确认门不变。

- **单文件第一动作：Bash 快查（不要先 ls/读 config）**：用 Bash 工具跑 `bash "<skill>/scripts/wb_cache_lookup.sh" --path "<文件>" [-Page "<1-based页/范围>"] --config "<cfg>" --show-review`。它自行找到 WorkBuddy 自带 Python，不经过 PowerShell；命中时已自动做依赖快检。stdout 是完整原表（空行完好）→按 §4 出表。**若原表末尾出现 `XYOCR_ENV_NOT_READY: {...}` 行：不要转发该行，立即用 PowerShell 工具按 §0c 第 3 步（`run_in_background:true` 的完整 `install_skill.ps1`）后台补装，然后照常按 §4 回表，不等待、不重复启动**。环境完整时没有这一行。原表末尾还可能有 `XYOCR_MERGE_CACHE: {...}` 内控行，同样只给主代理按 §1c 用，不能转发给用户。 此命令只收单个文件；目标是目录时直接 §1b `prepare-dir`，不要拿目录路径跑它。
- **快查未命中**（返回 `cache_hit:false`）：`config_exists:true`、`pythonExeExists:true`、`hostProbeDone:true` 全满足→按 §1 A 用 `<py>` 跑 `prepare --show-review --skip-cache-lookup`（**刚已查过 miss，不再重复 lookup**；未命中→看 `ocr_ready`：`true` 走 B，`false` 是已初始化但缺依赖，走 §0c 最后一条快路、**不跑 BootstrapOnly**）。否则属于首次/损坏：先显示“xyocr 正在初始化，将花费时间下载 OCR 模型及配套环境，请耐心等待”并建任务清单，再走下面 §0c 的 2–3 步。`hostProbeDone` 已包含在快查 JSON 中，**不要为此读 config.json**。
- **只有快查报 `workbuddy_python_not_found`** 才用 PowerShell 兜底：用 WorkBuddy PowerShell 工具执行 `& "<skill>\scripts\wb_cache_lookup.ps1" -Path "<文件>" [-Page "<...>"] -Config "<cfg>" -ShowReview`。命中返回 JSON `cache_hit:true` + `review_path` + `env_ready`（及 `ocr_ready`/`missing_*`），用 Bash `cat "<review_path>"` 读原表（**不要拿 PowerShell 的文本当表**：工具会吞空行；内部是 `lookup --show-review --review-out`）。若 `env_ready:false`，同样立即用 PowerShell 工具按 §0c 第 3 步后台补装后再按 §4 回表；未命中照上一条分流。
- 不预判 `visionCapable`；按第 1 节，OCR 第一遍自检不可信就立即并行启动子代理（不是固定倒计时）。AutoCAD 状态由入口 `sync_accoreconsole` 核对，不阻塞识别。
- **§0c 首次/损坏（快查未命中后）**：
  2. 未命中：用 **PowerShell 工具**同步跑 `& "<skill>\scripts\install_skill.ps1" -SkillDir "<skill>" -BootstrapOnly`（若原来用过自定义 `-InstallRoot`/`-VenvDir`/`-ModelDir`/`-RuntimeDataDir` 则带原参数；**install_skill.ps1 没有 `-Config` 参数**）。它建 venv Python、复制发行文件、写 config、只装锁定的 Pillow/pypdfium2 渲染依赖。随后用 `<py>` 跑 `prepare "<文件>" ... --show-review --skip-cache-lookup --skip-accore-sync --vision-first --config "<cfg>"`。这个 `--skip-cache-lookup` 调用不会返回命中表（结果缓存已在快查时 miss 过），直接得到 `vision_first:true` 的 job JSON（含 `agent_name`/`request_path`/`reading_path`）→**不启动 `run`/`wait-trusted`**：立即按 §2 固定模板创建 Viewimage 子代理，再 `race_wait.py --job <job_id> --timeout-ms ... --config "<cfg>"` 按 §2 处理（`vision_ready`→`reading_submit --reading ... --show-review`；`both_untrusted`/`vision_unavailable`→§2 主代理复核；`timeout` 不是许可）。`--vision-first` 只回这个标记，不创建子代理、不启动 OCR；真正照本节编排执行。同时执行第 3 步。
  3. **后台补装**：用 **PowerShell 工具**的 `run_in_background:true` 跑 `& "<skill>\scripts\install_skill.ps1" -SkillDir "<skill>"`（不带 `-BootstrapOnly`，自定义路径带原参数），补依赖、模型、probe 和 readiness（`probe --preserve-accore`：有有效选择才保留；无有效选择/not_found 会重扫本机 AutoCAD）；记下宿主 task_id。它**不是 OCR `run`，不要按 §1 C 的 TaskOutput 阻塞等它**；收到完成 `<task-notification>` 只简报“xyocr 安装已补完”，不重发表格或再次确认。别重复启动已在跑的补装。
- **已初始化但 `prepare` miss 且 `ocr_ready:false`**（依赖/模型被手动删）：不按 B 启动 OCR；直接用返回的 `request_path`/`agent_name` 按 §2 建 Viewimage 子代理并 `race_wait`，同时按上面第 3 步在后台跑完整 `install_skill.ps1` 修复。
- 用户本轮明确 `--force` 重识别时：给快查 `--force` 或 `prepare --force` 跳过缓存。

## 1. 每个文件：先查找缓存；未命中再识别

**A. 查找缓存：`prepare --show-review`（命中就直接用已有结果；未命中才准备识别）**

```bash
"<py>" "<skill>/scripts/ocr_job.py" prepare "<文件路径>" [--page <1-based页/范围>] [--force] --show-review --config "<cfg>"
```

- 本步 Bash 的 `description` 写“查找缓存，若有命中直接引用”。**若上一条 §0 的 Bash 快查刚返回 `cache_hit:false`，调用本步时加 `--skip-cache-lookup`，description 改写“未命中缓存，准备识别”；不得第二次查询同一文件的缓存。** `--skip-cache-lookup` 只跳过 result lookup；by_key / evidence 复用仍会发生，所以输出仍是 job JSON，不是表格。
- 其他 Bash 的 `description` 也只写用户看得懂的一句白话（如「等待识别结果」「绘制用地红线」），不写 § 号、脚本名、参数或内部术语。
- 输出以 `## 识别结果` 开头（含 `REVIEW_TOKEN=`）：结果缓存已命中；它就是 `review_result.py` 同款的完整表格。直接按 §4 展示确认——不调 `review_result.py`，不进入 B，不渲染页图、不启动 vision/OCR/子代理，也不再 `prepare`。本轮仍须确认。若原表另带 `XYOCR_MERGE_CACHE: {...}` 内控行，按 §1c 检索并另列原合并关系，不得把该行当用户表格。
- 否则是未命中的 job JSON（含 `job_id`）：`ocr_ready:true`（或省略）按 B 继续；`ocr_ready:false` 按 §0c 的缺依赖路径，**不要启动 B**。`--force` 按用户要求跳过缓存直接准备，不会返回命中表；若旧 worker 仍存活，`--force` 也返回该 job、不重复启动。
- 未命中时，`prepare` 已同步渲染页图、写 `vision/request.json`（含旋转 retry 图），返回 `job_id`、`agent_name`、`request_path`、`reading_path`；无需再调 vision-request。若无 `request_path`/`agent_name`（`pages_prepared:false`）：先按 B 跑完 `run`，再调 `ocr_job.py vision-request <job_id>`。工具输出不含 `agent_prompt`；Agent 的 prompt 用下面固定模板自拼。

**B. 受管后台启动 OCR；用 OCR 自检事件决定是否并行启动（没有固定倒计时）**

```bash
"<py>" "<skill>/scripts/ocr_job.py" run <job_id> --config "<cfg>"
# 立即返回宿主任务标识后，另起一条前台 Bash：
"<py>" "<skill>/scripts/ocr_job.py" wait-trusted <job_id> --config "<cfg>"
```

- 仅对 `ocr_ready:true` 的未缓存 job：`prepare` 返回 job 后，对每个未缓存 job **各发一条 Bash 工具调用**，设 `run_in_background:true`，命令必须是 `run`（不是 `launch`）。记下 Bash 返回的宿主 `task_id`（不是 `job_id`，与 job 配对）后，另起一条**前台 Bash** 等事件。不得用 shell `&`、`nohup`、`Start-Process` 或 `ocr_job.py launch`。
- Bash 返回任务句柄不等于 OCR 启动成功；启动状态看 `state.json` 的 pid / `wait-trusted`。Worker 通过独立心跳覆盖整个 OCR/旋转/放大过程；约 30 秒从未见 pid 返回 `ocr_not_started`。
- `wait-trusted` 事件：
  - `event:"ocr_trusted"` → `ocr_job.py autoread <job_id> --config <cfg>` → 表格+`REVIEW_TOKEN` → 按 §1 C 消费该后台 `run` → 第 4 节。**不启动 Agent，不 call race_wait，不读 tokens。**
  - `event:"launch_vision"`（通常 `ocr_signal:"first_pass_untrusted"`、`ocr_retries_in_progress:true`）→ OCR 第一遍已跑完且自检不可信：**立刻**创建 Agent（`run_in_background:true`、`subagent_type:"general-purpose"`、`name` 用返回的 `agent_name`；`prompt` 用固定模板：**`你是 xyocr 视觉读数子代理。请先读取 <request_path>，再读取其中 instructions_path 指向的说明文件并严格按其说明执行；完成后只回复 WROTE <reading_path> 或 VISION_UNAVAILABLE。`**），**不要等 OCR 的自转/放大跑完**。OCR worker 仍在后台并行试 90/180/270° 旋转与 2× LANCZOS 放大；若之后 `autoread_ready:true`，`race_wait` 会写 `vision/stop.json`，主代理立即按 §2 用 `TaskStop` 停掉该子代理。随后 `race_wait.py --job <job_id> --timeout-ms <visionHardTimeoutSec×1000，默认15000> --config '<cfg>'`，按 §2 处理。
  - `event:"ocr_not_started"` → **不要启动 vision**；在同一个 Bash 调用内前台跑同一个 job：`"<py>" "<skill>/scripts/ocr_job.py" run <job_id> --config "<cfg>"`，timeout≥180000ms。后台 Bash 调用本身报错也这样回退；若前台被宿主自动转后台或超时，只看 `ocr_job.py status <job_id>`，不要重跑。
  - `ocr_signal:"stalled"`（见过 pid 且存活、心跳也停了超过 `--stall-ms`，默认 20s）→ `launch_vision`；`--stall-ms` 可调。`--timeout-ms`（默认 120000）只是防死锁安全上限，正常不传。
  - `failed/cancelled` → `launch_vision`。
- **两路各自重试**：OCR 对 `autoread_ready:false` 自动依次试 90/180/270° 旋转、再试 2× LANCZOS 放大插值（看 `auto_rotation`/`auto_upscale` 与更新后的 `evidence_json`）。`wait-trusted` 返回 `launch_vision` 后不要取消 OCR，也不要再手动 `rotate-retry`。
- `wait-trusted` 返回 `launch_vision` 后，`vision/request.json` 的 `retry_images` 含 rotation / upscale / overview / zoom 候选（**都是可选的，不是每类都要跑**；大图有 size-safe 的 overview 缩略与 zoom 网格块，避免 3840px 被拒；超限的旋转候选不列出）。子代理先看原图，看不清再按需挑 1–2 张；仍不可信才 `trusted:false`；其 `reading.json` 顶层必须带 `viewed_images`（实际 ViewImage 成功的绝对路径）。任何 `autoread_ready:false` 都不算可信；OCR 必须在全部重试后才可 `autoread_ready:true`。两路都不可信才由主代理按 §2 的硬门处理。

**C. 后台 OCR 任务：尽早 TaskOutput 消费，迟到通知不重发**

- **只针对 OCR `run`**：Bash `run_in_background:true` 返回的宿主 `task_id`（不是 `job_id`）在启动时记下，并与 job 配对；批量时逐个记。补装安装任务的 task_id 不在此列，别对它调用 §1 C 的 `TaskOutput`。
- **不要用 `block=true` 等未决的 `run`**：`wait-trusted` 的 `launch_vision` 仍须先按 §2 创建 Agent 并 `race_wait`。`gate` 或 `wait-trusted` 返回后，先对本次启动的每个后台 `run` 的 `task_id` 各调一次 **`TaskOutput(block=false)`**（不阻塞）：终态（`completed`/`failed`/`cancelled`）即已消费，仍 `running` 的先放着。此后**每得到一个 job 的竞速结论**（`race_wait` 返回 `vision_ready` / `ocr_ready` / `both_untrusted`，按 §2 处理完该 job 的 TaskStop/取消/autoread 后）立即对该 `task_id` 调 `TaskOutput(block=true, timeout=300000)` 到终态。**不要攒到最终回复前才查**：WorkBuddy 会清理较早的 task 记录，晚查只得到 `No task found with ID`，迟到通知会在表后再次唤醒你。`TaskOutput` 只为清理宿主 task 记录，**不是再取一次数据**：表内坐标只取 `autoread`/`race_wait` 已给出的结果，绝不复述或采用 `TaskOutput` 的运行输出。
- `ocr_trusted`、`ocr_ready`、`vision_ready`、`both_untrusted` 等各条路径都适用；任何非竞速路径（`ocr_not_started` 前台重跑成功、`vision_unavailable`/`timeout` 后取得结果等）在落表前也要确认对应 task 已终态/已消费；vision 已胜/已取消 OCR 时，也按 task_id 等它到终态。`TaskOutput` 的输出不复述、不重新提交、不再生成确认问题；坐标表与确认问题只发一次。
- 若 `TaskOutput` 返回 `No task found`：不要重试同一 ID；用 `ocr_job.py status <job_id>` 确认该 job 已完成（`evidence_ready`/`failed`/`cancelled`）后照常发一次表。**若点表已经发出才收到 `<task-notification>`/`<teammate-message>`，不回复任何文字、不调用工具、不重发点表/序号/确认问句**（多条通知也只当同一件事）；到本轮最后一段确认内容为止，直接结束。若 status 仍显示 `running`，按 §1 B 继续等它，不要空转重试 `TaskOutput`。正常表格与确认问句全程只出现一次。

## 1b. 多文件批量：整批并行，不逐文件等待

- `batch_job.py prepare-dir '<目录>' --config '<cfg>'`；对话附件用 `batch_job.py prepare-files <路径...> --config '<cfg>'`（可混合目录/通配符，不用 `ls`）。返回紧凑列表（file/job_id/agent_name/request_path/page_count/input_sha256/...；不含 agent_prompt）；`--recursive` 才递归。
- **逐个受管后台启动未缓存 job**：`cache_hit:true` 的 item 用 `saved_to` 调 `review_result.py --input <saved_to> --config <cfg>` 取表并确认，不启动 OCR；对 `prepare-files` 返回的每个 `ok:true` 且非 `cache_hit` 的 job，分别用 Bash 工具 `run_in_background:true` 启动 `ocr_job.py run <job_id> --config <cfg>`（每个 job 一条调用）。再 `batch_job.py gate <job_id...> --config '<cfg>'` 并发等第一遍事件；`gate` 只等待、不启动 worker。读返回 `trusted_job_ids` / `vision_job_ids` / `vision` / `failed` / `not_started_job_ids`（默认不含 `items`）。
- **`gate` 返回后先按 §1 C 对本次全部后台 `run` 的 `task_id` 各调一次 `TaskOutput(block=false)`（不阻塞；终态即已消费），再继续本行：** `trusted_job_ids` → 逐个 `ocr_job.py autoread`；`vision_job_ids` → **在同一条回复里一次性为所有 job 建 Agent**（`run_in_background:true`，name 用 `vision[].agent_name`，prompt 用上面的固定模板代入 `request_path`/`reading_path`），不要一个等一个。收到 `ocr_ready`+`autoread_ready:true` 时按 §2 立即 `TaskStop` 该 job 的 vision 子代理。
- 创建 Agent 后：`batch_job.py race-wait <vision_job_ids...> --timeout-ms 30000 --config '<cfg>'`。它是 select 式并发等：`events` 里**任何一个** job 有结果就立即返回，`pending` 是还没结果的 job id；按 §2 处理 events 后，若 pending 非空就立刻再传 pending 调它。不要逐文件串行 `race_wait` 等一个完成再等下一个。
- `not_started_job_ids`（也出现在 `failed`，`event:"ocr_not_started"`）→ 不走 vision；按 §1 B 用同一个 Bash 调用前台跑该 job 的 `ocr_job.py run`，timeout≥180000ms。后台 Bash 调用本身报错也这样回退；若前台被宿主自动转后台或超时，只看 `status`，不要重跑。
- 每个文件仍是独立 job / 结果 / `review_token` / 确认门禁，不得合并各文件的 token 或确认回执。若批量 item 的缓存命中带 `merge_cache` 字段，按 §1c 用本轮全部图像路径 `check` 并单独确认原合并关系（它不替代各图确认）；未命中、OCR 和其余批量流程不变。`batch_job.py status <job_id...>` 可查状态，含 worker 存活/心跳。本次每个后台 `run` 的 `task_id` 按 §1 C：`gate` 返回后先 `TaskOutput(block=false)` 查一次，未决的等该 job 竞速结论出来并按 §2 处理完后立刻 `TaskOutput(block=true)` 到终态。

## 1c. 已确认合并的多张图像：独立合并缓存（仅图像）

- 单图命中仍只看 `input_sha256 + scope`，1.2.5 旧缓存可用。新单图结果与 `index/{current,confirmed}` 带 `input_type`（`image`/`pdf`）；旧缓存无此字段时补判类型，不改变命中。只有用户明确说明这些图像属同一用地并确认顺序后才能建合并：把当前 full 单图结果路径按该顺序传给
  `"<py>" "<skill>/scripts/merge_cache.py" save --config "<cfg>" --item "<图1单图结果>" --item "<图2单图结果>" [--note '<用户原话>']`
  单图结果需 current full；至少两张、图像且内容不重复。新顺序自动替换涉及的旧合并。合并索引 `merges/<merge_id>.json`（`xyocr.merge_cache.v1`）只存 `sha256_order`/有序 `input_sha256` 指针和名字（`file`）及保存时快照，不含坐标，不新建持久合并 result/token；CSV/绘制输出时按 §5 用 `--merge-id` 从当前单图结果临时合成一个结果视图（不写回合并缓存）。坐标/更正/确认仍只在各自单图缓存，带合并标记的旧索引在更正后保留。
- **合并组待复核表（1.2.6 设计）**：`check` 返回 `matches` 或用户要求合并时，整组按合并顺序用**一张合并组表**展示（不得只展示本次上传的单图表，也不得拆回多张单图表）：表头 `| 序号 | 宗地 | 点号 | X | Y |`（多页再加「页码」列），序号组内连续 1..N，「宗地」列依次写 `图1`、`图2`…（下方按顺序列文件名）。**本轮上传的成员整行加粗，`宗地`格写 `**图1（本次）**`；其余成员正常字重。** 未上传成员若有当前缓存，可从 `matches[].order[].saved_to` 结果取点；各成员未决 issue 仍按原 message 逐条用白话列出（标明对应图号），不得只对本次上传图负责。`single_cache_available:false` 时不得当成结果齐全：该图若本轮已上传，按 §1A 重识别；若本轮未上传，说明缺哪张并请用户提供；补全前不得编造或绘制。首句写「已识别 N 个点 / N 宗地，以下为合并组待确认结果。」（N 按成员单图合计）；未合并文件仍逐文件分表。
- **合并组确认话术**：同一回复中，表后先问「请确认单图结果是否正确。」（缺图/新增要说明；已有有效免确认授权且无未决 issue 的单图可不再问，其余照问），再另起一段列合并关系并问「请确认合并关系是否正确。」：新合并写“将按以下顺序记为同一用地：1. …；2. …。”，原合并写“此前合并：1. …；2. …（本次未提供图2）。”。**合并组不得问「请确认是否按以上结果绘制？」**；这两问是**两道独立确认**，不得把两句确认合并，任一项未明确确认前不得绘制。
- **合并组确认后才绘制**：两项确认后分两支：**新合并**（尚无 merge_id）先对尚未有效确认的成员 `confirm_result`，再用成员当前单图结果按确认顺序 `merge_cache.py save`（`save` 写入即关系确认，不再 confirm）→ `draw_dwg.py --merge-id`；**已有合并**对尚未有效确认的成员 `confirm_result` → `merge_cache.py confirm` → `draw_dwg.py --merge-id`。新合并两问确认前不得 `save` 或绘制；已有合并任一确认前不得绘制。预授权只能免单图确认，不能代替合并关系确认。仅确认单图结果不等于解除合并，不得据此 `drop` 或绘制。用户明确说“只绘制这一张/只画本图，不合并”或同时说“取消合并，确认本图坐标”时：有 merge_id 先 `drop`，新合并尚未 save 就无需 drop，再只确认并绘制当前单图（有 blocking issue 仍按 §4）；只取消合并而未确认单图结果时先问单图、不绘制。
- 命中单图缓存时输出可能多一行 `XYOCR_MERGE_CACHE: {...}`（或批量 JSON 的 `merge_cache`）——只给主代理，不发给用户。只要 `check` 的 `matches` 非空，就必须按下面“合并组待复核表”整组展示，**不得只按本次上传的单图出表（只上传一张时也一样）**。必须用本轮全部图像原文件路径运行
  `"<py>" "<skill>/scripts/merge_cache.py" check --config "<cfg>" --image "<本轮图1>" --image "<本轮图2>" [--merge-id "<旧merge_id>"]`
  用 `matches[].order`（有序旧关系）、`missing_inputs`、`new_inputs` 展示“此前合并：1. …；2. …”及本次缺失/新增；`present:true` 表示本轮上传，不按文件名判断。单图结果与合并关系是**两道独立确认**：按 §1c 合并组表分两段询问，不得把两句确认合并，也不得展示 `merge_id`/路径等内控字段；`single_cache_available:false`（`status:"single_cache_unavailable"`）时不得当成结果齐全：成员本轮已上传则按 §1A 重识别，未上传则说明缺哪张并请用户提供，补全前不得绘制。 以 `input_sha256` 对应单图缓存，不按文件名认定；若本轮是新图、无合并标记但对话已知旧 `merge_id`，给 `check` 再加 `--merge-id "<旧merge_id>"` 查回旧组成员与缺图/新增。
- 用户确认仍合并（已有合并）：`merge_cache.py confirm --merge-id "<merge_id>" --config "<cfg>" [--note '<用户原话>']`；缺少成员时照实说，不得当成齐全。新增图或改序须由用户明确给出完整新顺序，先让新增图各自完成单图识别，再用各自当前单图结果按新顺序 `save`（自动替换旧合并）。用户说不再合并（包括明确只绘制当前单图）：`merge_cache.py drop --merge-id "<merge_id>" --config "<cfg>" --reason '<用户原话>'`，删该合并 JSON 并清空成员单图 `current`/`confirmed` 的 `merge_id`/`merge_path`/`merge_order`/`merge_count`；单图缓存不动。之后要合并再 `save`。未获用户明确确认，不得 `save` 新序、改序或 `drop`；新合并的首次写入走上文 save，不先调用 confirm。

## 2. 竞速结果（先到先得）

`race_wait` 只在已创建 Viewimage 子代理后调用；`wait-trusted` 的 `launch_vision` 不是主代理看图的许可。

**双向竞速**：OCR 第一遍或重试后 `autoread_ready:true` 时，`race_wait` 立即返回 `ocr_ready` 并写 `vision/stop.json`。主代理此时必须**立即用 TaskStop 停掉该 job 的 vision 子代理**（`agent_name` 用 `prepare` 返回值；已结束则忽略），不等回复，然后再 `ocr_job.py autoread`。`stop.json` 继续拒绝迟到 reading；没有 `autoread_ready:true` 时不得 TaskStop。反之，`vision_ready` 前 `race_wait` 已用 `reading_submit.build_result(reading, evidence=None, cfg)` 做纯校验（`trusted is True`、`review_state.status=="ready"`、非空且存在的 `viewed_images`）；vision 可信时会自动 cancel 仍在重试的 OCR worker（`ocr_cancelled:true`），不读 OCR tokens。若 `vision_ready` 且 `ocr_cancelled:false`、`ocr_ready:false`，再补 `ocr_job.py cancel <job_id>`。

| `race_wait` 事件 | 动作 |
|---|---|
| `vision_ready`，`vision_trusted:true`（无论 `ocr_ready`） | 先到先得：直接 `reading_submit.py --reading <vision_reading> --config <cfg> --show-review`（不传 `--evidence`，source=vision）→ 第 4 节。**不要先读 reading.json 全文，不要逐点核对 OCR tokens**；OCR 也 ready 也直接用先到的 vision。若 `ocr_cancelled:false` 且 `ocr_ready:false`，补 `ocr_job.py cancel <job_id>`。 |
| `ocr_ready`，`autoread_ready:true` | OCR 自动读数可信：`race_wait` 已写 `vision/stop.json` → **立即用 TaskStop 停掉该 job 的 vision 子代理**（prepare 返回的 `agent_name`；已结束则忽略，不等回复），然后 `ocr_job.py autoread <job_id> --config <cfg>` 拿表+`REVIEW_TOKEN` → 第 4 节。不再读 tokens、不再校验。 |
| `ocr_ready`，`autoread_ready` 非 true | **不是胜者**：即使 `evidence_issue_count:0`，也不得把 OCR 当胜者，不得 TaskStop；等 vision 子代理。vision 明确存疑也要等 OCR 自动重试结束/失败/取消/安全超时，收到 `both_untrusted` 才按硬门；单独的 `vision_uncertain:true` 不是许可。不要单独拿 OCR 定稿或让用户确认。 |
| `both_untrusted`（`needs_main_vision:true`） | 两路明确不可信且 OCR 自动重试已结束（`auto_retry_done:true` 仍非可信）、OCR failed/cancelled 或安全超时。走主代理看图硬门：只能 ViewImage 返回的 `viewed_images` 已有路径（同一路径最多一次）；不能写 winner/stop。 |
| `vision_unavailable` | 子代理看不了图（`reason`）。若 OCR 有 issue/存疑 → 主代理可 ViewImage 存疑页；OCR clean 且 `autoread_ready:true` 时早已 auto-win。 |
| `timeout` | 子代理已启动但没有明确存疑回报：**不是存疑报告，不得主代理 ViewImage**。`ocr_ready:false` → 再 `race_wait`（≤`raceWaitSec`）或 `ocr_job.py wait`；仍无结果就向用户报告未确认。单独的 `vision_uncertain:true` 也不得直接看图。 |
| `failed`/`cancelled` | 看 `error`；若已单独拿到 `vision_ready` 就提交视觉，否则向用户报告，不伪造结果。 |

**主代理 ViewImage 的硬门（必须遵守）**：必须先启动并等待 Viewimage 子代理；只有子代理明确回报不可用或 `race_wait` 返回 `both_untrusted`（`needs_main_vision:true`）后才轮到主代理。允许主代理 ViewImage 的情况仅：① 子代理回报 `vision_unavailable` 且 OCR 存疑；② `race_wait` 返回 `both_untrusted` 且 `needs_main_vision:true`。**子代理尚未启动、仍在运行、或没有明确报告存疑/不可用时，主代理一律禁止 ViewImage。`timeout`、`needs_main_vision:false`、OCR 有 issue、`event:"launch_vision"`、`autoread_ready:false`、单独 `vision_uncertain:true` 都不是直接看图的理由；子代理超时未回也绝不可以自己看图，应继续等或向用户报告未确认。** 只有 `autoread_ready:true` 才算 OCR 可信；不得抢跑整本 ViewImage。`trusted` 非 true 或预校验不过的 vision 不触发 `vision_ready`。被 stop 后迟到的 reading 不采信。子代理只做 ViewImage + 写 reading/unavailable；禁安装依赖、运行 Python/OCR、联网、遍历目录。
**冷启动例外**：§0c 的 `vision_first` 路径没有启动 OCR；`race_wait` 返回 `both_untrusted` 或 `vision_unavailable` 即允许按同法由主代理查看已有 `viewed_images`/request 候选，仍须同一路径最多一次、不许 PIL 重造；`timeout` 不是许可。
**裁决复用已有图（硬门）**：`both_untrusted` 的 `viewed_images` 已带子代理看过的原路径（若为空/不可读，才可补看 `vision/request.json` 已列出的原候选图）。允许看图时直接 ViewImage 这些已有路径，**同一路径最多一次**（一般 ≤1 张）；**禁止用 PIL 重造裁剪/旋转/放大图**。若 uncertain 的 issue 是 `missing_rows`/`missing_page`/裁切缺页等源图缺失，直接 `reading_submit --reading <vision_reading>` 按 blocking issue 提交，不再复看。

## 3. 读数：优先 autoread；否则 stdin 提交（不写 reading 文件）

```json
{"schema":"xyocr.reading.v2","input_sha256":"<evidence里的sha>","source":"ocr_text|vision|both|user","trusted":true,
 "file":"<原文件名>","artifact_base":"<request/evidence里的artifact_base>",
 "parcels":[{"id":"parcel_01","name":"宗地红线","page":0,"pages":[0],"points":[
   {"order":1,"point_id":"A1","x":123.456,"y":456.789,"page":0,
    "source":"ocr_text","certainty":"high","evidence_refs":["ocr:t0012","page-001"],"notes":""}]}],
 "issues":[{"kind":"ambiguous_coordinate","blocking":true,"page":0,"point_id":"A2","message":"…"}]}
```

- **读数提交（先看此表，不要为查规则读 `reading_submit.py` 源码）**：

| 场景 | source | --evidence | 每点 evidence_refs | 硬性要求 |
|---|---|---|---|---|
| OCR token 点号、X/Y 齐全 | `ocr_text` | 必传 | 可解析的 `ocr:tNNNN` 等 | 点号须出现在 OCR 文本，否则 blocking `point_id_unverified` |
| OCR 与看图结合、点号全有 OCR token | `both` | 必传 | 同上 | 同上 |
| OCR 漏读/误读点号，或看图改了数 | `vision` | 可省（带也行） | `page-NNN` | 省略时顶层写 `input_sha256`、`file`、`artifact_base`；vision 不查 OCR 点号 |

`ocr_text`/`both` 缺 evidence → blocking `missing_evidence`；带 evidence 时缺 refs → blocking `missing_evidence_ref`，ref 无法解析 → 仅警告 `unknown_evidence_ref`；无 evidence 的 vision 非 `page-NNN` 引用 → 仅警告 `vision_ref_unverified`。`certainty` 只填 `high|medium|low`（`low` 自动 blocking，未知值留 unknown 加警告）；`trusted:false` 必须配 blocking issue；evidence 自带 issue 按原 blocking 导入。不确定就跑 `reading_submit.py --show-rules`（或看此表）。
- OCR 读数每点 `evidence_refs` 引用 `ocr:tNNNN` 或 `page-NNN`，`source:"ocr_text"`；视觉读数 `evidence_refs` 用 `page-NNN`、`source:"vision"`。`trusted` 由读数者判断。**不得按序号/边长猜点号**。自动读数还要求所有点号与 x/y token 置信度 ≥0.90，否则标 low/blocking 并回退。
- 系统先按 6 位坐标做同宗地相邻点去重 1 次 + 首尾闭合点去重（计入 `dedupe_counts`），**再**做确定性校验（schema、有限值 ±1e9、去重后≥3 唯一点、面积、引用、点号重复、parcel id 唯一）；不静默改数。因此闭合复列的 J1 不应再留下假的重复点号 blocking。`reading_submit --show-review` 做这一次即可。
- **autoread**（`ocr_job.py autoread <job_id>`）会走同一个 reading_submit 校验，成功直接打印表+REVIEW_TOKEN；失败(`ok:false`)则走人工 tokens 路径。**autoread 成功不读 tokens、不造 JSON、不再校验。**
- 手工提交：`'<py>' '<skill>/scripts/reading_submit.py' --reading - --evidence '<evidence_json>' --config '<cfg>' --show-review <<'XYOCR_JSON' … XYOCR_JSON`。`--reading -` 读 stdin；`--show-review` 直接返回表+`REVIEW_TOKEN`。`<evidence_json>` 用 race_wait/tokens 返回的路径。tokens 只看一次该命令 stdout，不清才加 `--bbox`。
- 仅当用户在本轮消息中自己明确表示可免再次确认时，才给 `reading_submit` 与 `ocr_job.py autoread` 传预授权参数（`--preauthorize-ready`，`--preauthorize-note` 只填用户原话；用法以脚本 `--help` 为准）；没有用户这句原话就不传，不得把技能示例当授权。授权回执绑定 scope/revision/token；更正或选宗地后失效。
- 用户直接给坐标 CSV/文本：跳过 OCR → `user_coords.py --input <csv路径或 -> --config '<cfg>' --show-review`（stdin 用 `--input -`）。CSV 需 x,y 表头；无表头每行 点号 x y 或 x y。若有 order/序号列，会按宗地校验整数 order（重复/缺号/非整数 blocking）并按其排序。

## 4. 确认（硬门禁）

1. 按「交互约定」的最终回复模板，把 `reading_submit --show-review`（含缓存命中 `prepare --show-review`）返回的点表与 issues 精简后给用户；无 §1c 合并组时末尾明确问「请确认是否按以上结果绘制？」；有 §1c 合并组时按 §1c 的合并组模板分别确认单图结果与合并关系，不得套用绘制问句（不显示 REVIEW_TOKEN）；不再调 review_result 或其他校验。`preauthorize_ready:true` 且无未决 issue → 可进入第 5 节（不用 confirm-token）；有 issue 仍逐条确认。§1c 的合并关系确认不能由预授权代替。
2. 确认前不得 `draw_dwg.py`。用户确认后：`confirm_result.py --input <saved_to> --token <review_token> --config <cfg>`（多图合并时每张单图各做一次）。有 §1c 合并组时，必须等单图结果与合并关系两项都确认：先逐成员 `confirm_result.py`、再 `merge_cache.py confirm`，然后才 `draw_dwg.py --merge-id`；任一未确认不得绘制。用户明确说只绘制当前一张时，按 §1c 先 `drop`，再只确认并绘制该单图。
3. 用户给更正：按其原话写 patch → `apply_corrections.py --input <saved_to> --patch <patch.json> --config <cfg>`。动作：`set_point`（x/y/page/point_id/converted_x/converted_y）、`add_point`（parcel_id/point_id/after_point_id/x/y/page）、`delete_point`、`dismiss_issue`。产生新 revision + diff + 新 review_token；自动重算面积、重验几何 issue，并复核重复点号/面积差等指标；按「交互约定」的最终回复模板重新展示并**再次确认**；旧 token 返回 `STALE_REVIEW_RESULT`。更正后旧预授权失效。
4. 用户指定宗地：`result_select.py --input <saved_to> --parcel '<条件>' --config <cfg>` 生成独立 scope；仍展示确认；不继承父预授权。
5. `review_result.py --limit N` 是截断视图（`partial`，不给可绘图 token）；完整确认必须不带 --limit。`--json` 输出 review_state/markdown/token。

## 5. 绘制 / 导出

```bash
"<py>" "<skill>/scripts/draw_dwg.py" --input "<saved_to>" --confirm-token "<review_token>" [--parcel '…'] [--deliver-dir "<目录>"] --config "<cfg>"
"<py>" "<skill>/scripts/export_coords.py" --input "<saved_to>" --format csv --output "<目标.csv>" --config "<cfg>"
```

- **已确认多图合并只能整套输出**：有 `merge_id` 且用户要导出/绘制时，不逐图 `--input`；改用：
  `"<py>" "<skill>/scripts/export_coords.py" --merge-id "<merge_id>" --format csv --output "<目标.csv>" --config "<cfg>"`
  `"<py>" "<skill>/scripts/draw_dwg.py" --merge-id "<merge_id>" [--deliver-dir "<目录>"] --config "<cfg>"`
  一条命令生成同一份 CSV 或同一套 DWG/DXF；`--input` 与 `--merge-id` 二选一。输出按合并缓存有序单图 `full` 的**当前**结果现场合成：按确认顺序拼接、跨图边界去重、order 连续重编号，单宗地合成同一闭合红线；合并索引仍只存指向且不落盘合并坐标。成员的单图结果更正后需按 §4 重新确认该图，后续输出自动采用新修订。`draw_dwg --merge-id` 校验所有成员 current 单图结果已 confirmed（或有效预授权），不需要/不使用单图 `--confirm-token`；缺成员会报 `MERGED_MEMBER_UNCONFIRMED`/`MERGE_MEMBER_CACHE_MISSING`，先补确认/重识别；合并后新出现未决 blocking issue 会报 `MERGED_VIEW_BLOCKED`，先核对并更正单图。每张单图结果必须只有一个宗地，否则报 `MERGED_MULTI_PARCEL_UNSUPPORTED`，不得猜并。`export_coords --merge-id` 仍是不写回执的只读旁路（主流程在确认后导出）。
- draw 先校验 current revision、token/预授权，再校验 `--parcel`、`--order`、分组与绘图资产；这些都通过后才写确认回执再绘图。同一 revision/token 的重复确认返回原回执（不多写一份）。校验失败退出码 1、`ok:false`，也不写新的确认回执。FILEDIA 两次恢复失败也会 `ok:false` 且 `error` 含 `FILEDIA_NOT_RESTORED`，但 DWG/DXF 已写出并保留（`dwg_path`/`dxf_path`、`artifacts_written:true`）：向用户说明文件已生成，并请其先检查 AutoCAD 的 FILEDIA 已回到 1。
- 默认输出到工作区 `<artifact_base>.dwg` + `.dxf`；红线闭合，图层 `arch-site`（色 1）、线型 `ACAD_ISO05W100`；`swapXY=true` 时 CAD x=表 Y、CAD y=表 X。无 AutoCAD 时 OCR/复核/CSV 正常；draw 返回 `autocad.state=not_found`。
- 用户只说“保存 CSV”且未给路径：直接写会话工作区 `<原文件名去扩展名>.csv`（成功才 `present_files`）；CSV 导出不需要先 `confirm_result`。`export_coords.py` 是只读旁路：不校验 current revision 或确认回执，只转换传入 JSON（通常传当前 `<saved_to>`）；`--parcel` 只是内存子集、不注册 scope。

## 6. AutoCAD 状态

- 入口 `sync_accoreconsole` 只核对：selected 检查 exe 文件；not_found/needs_choice 直接返回上次状态；**不扫描注册表/进程/全盘**。选中 exe 失效 → 清空 exe/预检并回 not_found（不自动扫描）。
- `needs_choice`：多候选，**绝不自动选第一个**；把 `autocad.candidates` 版本+路径给用户选，再 `first_run.py select-accore "<path>" --config <cfg>`。`not_found`：OCR 照常。新装 AutoCAD 后显式 `first_run.py probe --config <cfg>`；它默认重扫并保留当前有效选择、把当前 exe 纳入候选。`install_skill.ps1 -AccoreConsoleExe <path>` 也可指定。
- 绘图前 `first_run.py preflight --config <cfg>`，预检绑定当前 exe（`drawingPreflightExe`）；`--force` 重做，失败（含超时）会清旧门。
- `first_run.py status --config <cfg>` 看状态；`readiness.py --config <cfg>` 看 imageReady/pdfReady（在配置的 pythonExe 子进程里实际 import）。`first_run.py prepare-ocr --config <cfg>` 写 prepareStatus.json。

## 7. 缓存 / 范围 / 排错

- 缓存键 `input_sha256 + scope`（full、pages:<0-based>、parcel:<ids>）；`latest.json` 只指用户确认过的 full 结果；revision 文件永不覆盖，确认只对当前 revision/token 有效；`--out` 拒绝覆盖已有文件。单图记录另带 `input_type` 和可选合并标记，合并流程、旧缓存兼容与清理见 §1c。
- 单文件优先入口是 §0 的 Bash 快查：`wb_cache_lookup.sh` 用 WorkBuddy 自带 Python 跑 `ocr_job.py lookup`（标准库，无需 venv），命中 stdout 直接打印整表 + `REVIEW_TOKEN`（不建 job、不渲染页图、不启动 OCR/子代理）。未命中后已初始化走 §1 A 的 `prepare --show-review`（命中就用已有结果；未命中才准备识别）。仅快查报 `workbuddy_python_not_found` 才用 PowerShell 兜底：`wb_cache_lookup.ps1 -ShowReview` 回 JSON `cache_hit:true`+`review_path`，用 Bash `cat "<review_path>"` 读 UTF-8 文件（PowerShell 工具会吞空行，不能直接复制其文本）。`prepare` 不带 `--show-review` 时仍输出原 JSON，`batch_job.py` 流程不变。
- `ok:false` 才是请求级失败：把 error/hint 告诉用户。`ok:true` 但 `needs_correction` 是待核对草稿，别丢。
- 数据在 `outputDir`（安装默认 `%USERPROFILE%\.workbuddy\skills\.xyocr-data\objects`）：`jobs/<job_id>/`（state.json、vision/...）、`evidence/<sha12>-<scope>/`（evidence.json、pages/page-NNN.png）、`sources/<sha12>-<原文件名>`（按完整 sha 去重的输入副本）、`index/{current,confirmed}/`、`confirmations/`、`readings/`、`merges/`（合并索引）。初稿 `<artifact_base>.json`，更正 `<artifact_base>-rNN.json`；CSV/DWG/DXF 默认写会话工作区或 `--deliver-dir`。
- 日志在 `logDir`（安装默认同级的 `logs`）：`activity.log`（成功一行）；严重错误才写 `draw_dwg.log`、`draw_dwg_accore.log`、`autocad-preflight.log`、`upgrade.log`。
