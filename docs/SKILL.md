---
name: xyocr
display_name: xyocr 绘制用地红线
display_name_en: xyocr identify and draw land red line
description: 从图像或 PDF 识别、导出用地坐标 (X,Y) 并调用本机 AutoCAD 绘制用地红线。1.2.2 版优化了用户体验与目录结构。
description_zh: 从图像或 PDF 识别、导出用地坐标 (X,Y) 并调用本机 AutoCAD 绘制用地红线。1.2.2 版优化了用户体验与目录结构。
description_en: Identify and export land coordinates (X,Y) from images or PDFs and invoke local AutoCAD to draw land red line. Version 1.2.2 improves the user experience and directory structure.
version: 1.2.2
author: 李靖康
allowed-tools: Bash, Read, Agent, TaskStop, ViewImage
examples_zh:
  - 识别这张宗地图里的坐标
  - 把识别结果导出为 CSV
  - 确认无误后绘制闭合红线 DWG
examples_en:
  - Recognize the coordinates in this parcel map
  - Export the recognized coordinates to CSV
  - Draw a closed redline DWG after I confirm the result
---

# xyocr 1.2.2

`<skill>`=技能目录；`<py>`=`<skill>\venv\Scripts\python.exe`（安装器默认）；`<cfg>`=`<skill>\config.json`。

WorkBuddy 的 Shell 是 bash；下面的命令示例按 bash 语法给出，`<py>`/`<skill>` 填成带双引号的 Windows 路径。PowerShell 回显较长 JSON 时可能折行或插入换行。

## 交互约定

- **读图顺序**：先由 Viewimage 子代理尝试读图；只有 §2 的主代理看图条件（子代理不可用/仍存疑）成立时，才由主代理查看存疑页。
- 只由脚本写 JSON/CSV/DWG/DXF/日志；不写说明或进度文档。不复述工具 JSON/推理过程。
- `draw_dwg.py` 只在用户确认当前结果后调用。用户本轮开头已明确预授权「无存疑点的结果直接绘制，存疑的再确认」时，提交时加 `--preauthorize-ready --preauthorize-note '<用户原话>'`；只有 `preauthorize_ready:true` 且无未决 issue 的 `ready` 结果可免确认直接 draw。有 issue 仍逐条展示并确认；更正或选宗地后旧预授权失效，需重新确认。
- **最终回复**：一句「已识别 N 个点 / N 宗地，请确认是否按以下结果绘制？」+ 返回的原始表格 + issues。读 token、配对、写 reading、校验等中间过程留在工具调用里，不写进回复，也不加“接下来我会…”之类播报。最终回复不使用“复核/一致/边长/鞋带/闭合长度/图注差值/合计亩/面积一致”等措辞，也不自行用边长或面积复核；用户确认过就照发。`review_state.status!=ready` 时如实列出 blocking issue，不说“无问题”。
- 回复聚焦识别结果，不展开子代理、TaskStop 或竞速细节；后台 OCR 的 `task_id` 与收尾按 §1 C 用 `TaskOutput(block=true)` 消费。`<task-notification>`/`<teammate-message>` 是宿主通知，不针对通知文字另写回复。
- 每次只读当前步骤所需输出一次；除首次使用或脚本报缺配置外，不先 Read config.json、不 Glob 目录、不跑 readiness/probe，也不重复 cat evidence/state。

- **表格原样转发**：按文件顺序直接粘贴各 `reading_submit --show-review` 返回的原始表格；不手工重排、压缩或拼列，也不另写说明。

## 0. 开始前

- `config.json` 不存在或 `firstRunState.hostProbeDone != true`：按 `DEPLOYMENT.md` 首次安装；先显示“xyocr 正在初始化，将花费时间下载 OCR 模型及配套环境，请耐心等待”并建立任务清单。
- 平时直接用上面的默认 `<py>` 按第 1 节 `prepare`（脚本自己加载配置）；它报缺 config/未初始化时再按 `DEPLOYMENT.md`。
- 不预判 `visionCapable`；按第 1 节，OCR 第一遍自检不可信就立即并行启动子代理（不是固定倒计时）。AutoCAD 状态由入口 `sync_accoreconsole` 核对，不阻塞识别。

## 1. 每个文件：OCR 先行；第一遍自检不可信就立即并行启动 Viewimage

**A. `prepare`（缓存检查 + 页图 + 视觉请求）**

```bash
"<py>" "<skill>/scripts/ocr_job.py" prepare "<文件路径>" [--page <1-based页/范围>] [--force] --config "<cfg>"
```

- `cache_hit:true` → 直接 `review_result.py --input <saved_to> --config <cfg>` 拿到表格并让用户确认（本轮仍须确认）；不重跑 OCR。
- `prepare` 已同步渲染页图、写 `vision/request.json`（含旋转 retry 图），返回 `job_id`、`agent_name`、`request_path`、`reading_path`；无需再调 vision-request。若无 `request_path`/`agent_name`（`pages_prepared:false`）：先按 B 跑完 `run`，再调 `ocr_job.py vision-request <job_id>`。工具输出不含 `agent_prompt`；Agent 的 prompt 用下面固定模板自拼。

**B. 受管后台启动 OCR；用 OCR 自检事件决定是否并行启动（没有固定倒计时）**

```bash
"<py>" "<skill>/scripts/ocr_job.py" run <job_id> --config "<cfg>"
# 立即返回宿主任务标识后，另起一条前台 Bash：
"<py>" "<skill>/scripts/ocr_job.py" wait-trusted <job_id> --config "<cfg>"
```

- `prepare` 返回 job 后，对每个未缓存 job **各发一条 Bash 工具调用**，设 `run_in_background:true`，命令必须是 `run`（不是 `launch`）。记下 Bash 返回的宿主 `task_id`（不是 `job_id`，与 job 配对）后，另起一条**前台 Bash** 等事件。不得用 shell `&`、`nohup`、`Start-Process` 或 `ocr_job.py launch`。
- Bash 返回任务句柄不等于 OCR 启动成功；启动状态看 `state.json` 的 pid / `wait-trusted`。Worker 通过独立心跳覆盖整个 OCR/旋转/放大过程；约 30 秒从未见 pid 返回 `ocr_not_started`。
- `wait-trusted` 事件：
  - `event:"ocr_trusted"` → `ocr_job.py autoread <job_id> --config <cfg>` → 表格+`REVIEW_TOKEN` → 按 §1 C 消费该后台 `run` → 第 4 节。**不启动 Agent，不 call race_wait，不读 tokens。**
  - `event:"launch_vision"`（通常 `ocr_signal:"first_pass_untrusted"`、`ocr_retries_in_progress:true`）→ OCR 第一遍已跑完且自检不可信：**立刻**创建 Agent（`run_in_background:true`、`subagent_type:"general-purpose"`、`name` 用返回的 `agent_name`；`prompt` 用固定模板：**`你是 xyocr 视觉读数子代理。请先读取 <request_path>，再读取其中 instructions_path 指向的说明文件并严格按其说明执行；完成后只回复 WROTE <reading_path> 或 VISION_UNAVAILABLE。`**），**不要等 OCR 的自转/放大跑完**。OCR worker 仍在后台并行试 90/180/270° 旋转与 2× LANCZOS 放大；若之后 `autoread_ready:true`，`race_wait` 会写 `vision/stop.json`，主代理立即按 §2 用 `TaskStop` 停掉该子代理。随后 `race_wait.py --job <job_id> --timeout-ms <visionHardTimeoutSec×1000，默认15000> --config '<cfg>'`，按 §2 处理。
  - `event:"ocr_not_started"` → **不要启动 vision**；在同一个 Bash 调用内前台跑同一个 job：`"<py>" "<skill>/scripts/ocr_job.py" run <job_id> --config "<cfg>"`，timeout≥180000ms。后台 Bash 调用本身报错也这样回退；若前台被宿主自动转后台或超时，只看 `ocr_job.py status <job_id>`，不要重跑。
  - `ocr_signal:"stalled"`（见过 pid 且存活、心跳也停了超过 `--stall-ms`，默认 20s）→ `launch_vision`；`--stall-ms` 可调。`--timeout-ms`（默认 120000）只是防死锁安全上限，正常不传。
  - `failed/cancelled` → `launch_vision`。
- **两路各自重试**：OCR 对 `autoread_ready:false` 自动依次试 90/180/270° 旋转、再试 2× LANCZOS 放大插值（看 `auto_rotation`/`auto_upscale` 与更新后的 `evidence_json`）。`wait-trusted` 返回 `launch_vision` 后不要取消 OCR，也不要再手动 `rotate-retry`。
- `wait-trusted` 返回 `launch_vision` 后，`vision/request.json` 的 `retry_images` 含 rotation / upscale / zoom 候选（**都是可选的，不是每类都要跑**；大图用 size-safe 的 zoom 条带，避免 3840px 被拒）。子代理先看原图，看不清再按需挑 1–2 张；仍不可信才 `trusted:false`；其 `reading.json` 顶层必须带 `viewed_images`（实际 ViewImage 成功的绝对路径）。任何 `autoread_ready:false` 都不算可信；OCR 必须在全部重试后才可 `autoread_ready:true`。两路都不可信才由主代理按 §2 的硬门处理。

**C. 最终回复前消费后台 OCR 任务**

- Bash `run_in_background:true` 返回的宿主 `task_id`（不是 `job_id`）在启动时记下，并与 job 配对；批量时逐个记。
- 发出含坐标表的最终回复前，对本次启动且未消费的每个后台 `run` 调用 `TaskOutput(task_id="<task_id>", block=true, timeout=300000)`，等它返回 `completed`/`failed`/`cancelled` 终态；若仍 `running`，继续用 `block=true` 等。这样 WorkBuddy 会把后台结果标为已消费，表格之后不会再因 `<task-notification>` 另起一轮过程回复。
- `ocr_trusted`、`ocr_ready`、`vision_ready`、`both_untrusted` 等各条路径都适用：在发送表格或最终结论前完成该消费；vision 已胜/已取消 OCR 时，也按 task_id 等它到终态。`TaskOutput` 的输出不复述、不重新提交、不再生成确认问题；坐标表与确认问题只发一次。

## 1b. 多文件批量：整批并行，不逐文件等待

- `batch_job.py prepare-dir '<目录>' --config '<cfg>'`；对话附件用 `batch_job.py prepare-files <路径...> --config '<cfg>'`（可混合目录/通配符，不用 `ls`）。返回紧凑列表（file/job_id/agent_name/request_path/page_count/input_sha256/...；不含 agent_prompt）；`--recursive` 才递归。
- **逐个受管后台启动未缓存 job**：对 `prepare-files` 返回的每个 `ok:true` 且非 `cache_hit` 的 job，分别用 Bash 工具 `run_in_background:true` 启动 `ocr_job.py run <job_id> --config <cfg>`（每个 job 一条调用）。再 `batch_job.py gate <job_id...> --config '<cfg>'` 并发等第一遍事件；`gate` 只等待、不启动 worker。读返回 `trusted_job_ids` / `vision_job_ids` / `vision` / `failed` / `not_started_job_ids`（默认不含 `items`）。
- `trusted_job_ids` → 逐个 `ocr_job.py autoread`；`vision_job_ids` → **在同一条回复里一次性为所有 job 建 Agent**（`run_in_background:true`，name 用 `vision[].agent_name`，prompt 用上面的固定模板代入 `request_path`/`reading_path`），不要一个等一个。收到 `ocr_ready`+`autoread_ready:true` 时按 §2 立即 `TaskStop` 该 job 的 vision 子代理。
- 创建 Agent 后：`batch_job.py race-wait <vision_job_ids...> --timeout-ms 30000 --config '<cfg>'`。它是 select 式并发等：`events` 里**任何一个** job 有结果就立即返回，`pending` 是还没结果的 job id；按 §2 处理 events 后，若 pending 非空就立刻再传 pending 调它。不要逐文件串行 `race_wait` 等一个完成再等下一个。
- `not_started_job_ids`（也出现在 `failed`，`event:"ocr_not_started"`）→ 不走 vision；按 §1 B 用同一个 Bash 调用前台跑该 job 的 `ocr_job.py run`，timeout≥180000ms。后台 Bash 调用本身报错也这样回退；若前台被宿主自动转后台或超时，只看 `status`，不要重跑。
- 每个文件仍是独立 job / 结果 / `review_token` / 确认门禁，不许合并 token 或合并确认。`batch_job.py status <job_id...>` 可查状态，含 worker 存活/心跳。批量表格发出前，对本次每个后台 `run` 的 `task_id` 按 §1 C 逐个 `TaskOutput(block=true)` 消费。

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

- OCR 读数每点 `evidence_refs` 引用 `ocr:tNNNN` 或 `page-NNN`，`source:"ocr_text"`；视觉读数 `evidence_refs` 用 `page-NNN`、`source:"vision"`（无需 OCR evidence）。`low` certainty 会自动 blocking；`trusted` 由读数者判断。**不得按序号/边长猜点号**；OCR 文本没有的点号会产生 blocking `point_id_unverified`。自动读数还要求所有点号与 x/y token 置信度 ≥0.90，否则标 low/blocking 并回退。
- 系统先按 6 位坐标做同宗地相邻点去重 1 次 + 首尾闭合点去重（计入 `dedupe_counts`），**再**做确定性校验（schema、有限值 ±1e9、去重后≥3 唯一点、面积、引用、点号重复、parcel id 唯一）；不静默改数。因此闭合复列的 J1 不应再留下假的重复点号 blocking。`reading_submit --show-review` 做这一次即可。
- **autoread**（`ocr_job.py autoread <job_id>`）会走同一个 reading_submit 校验，成功直接打印表+REVIEW_TOKEN；失败(`ok:false`)则走人工 tokens 路径。**autoread 成功不读 tokens、不造 JSON、不再校验。**
- 手工提交：`'<py>' '<skill>/scripts/reading_submit.py' --reading - --evidence '<evidence_json>' --config '<cfg>' --show-review <<'XYOCR_JSON' … XYOCR_JSON`。`--reading -` 读 stdin；`--show-review` 直接返回表+`REVIEW_TOKEN`。`<evidence_json>` 用 race_wait/tokens 返回的路径。tokens 只看一次该命令 stdout，不清才加 `--bbox`。
- 用户本轮已明确预授权时，`reading_submit` 与 `ocr_job.py autoread` 都加 `--preauthorize-ready --preauthorize-note '<用户原话>'`。授权回执绑定 scope/revision/token；更正或选宗地后失效。
- 用户直接给坐标 CSV/文本：跳过 OCR → `user_coords.py --input <csv路径或 -> --config '<cfg>' --show-review`（stdin 用 `--input -`）。CSV 需 x,y 表头；无表头每行 点号 x y 或 x y。若有 order/序号列，会按宗地校验整数 order（重复/缺号/非整数 blocking）并按其排序。

## 4. 确认（硬门禁）

1. 直接把 `reading_submit --show-review` 返回的表格和 issues 给用户，明确问是否按当前结果确认/绘制；不再调 review_result 或其他校验。`preauthorize_ready:true` 且无未决 issue → 可进入第 5 节（不用 confirm-token）；有 issue 仍逐条确认。
2. 确认前不得 `draw_dwg.py`。用户确认后：`confirm_result.py --input <saved_to> --token <review_token> --config <cfg>`。
3. 用户给更正：按其原话写 patch → `apply_corrections.py --input <saved_to> --patch <patch.json> --config <cfg>`。动作：`set_point`（x/y/page/point_id/converted_x/converted_y）、`add_point`（parcel_id/point_id/after_point_id/x/y/page）、`delete_point`、`dismiss_issue`。产生新 revision + diff + 新 review_token；自动重算面积、重验几何 issue，并复核重复点号/面积差等指标；用返回 markdown 重新展示并**再次确认**；旧 token 返回 `STALE_REVIEW_RESULT`。更正后旧预授权失效。
4. 用户指定宗地：`result_select.py --input <saved_to> --parcel '<条件>' --config <cfg>` 生成独立 scope；仍展示确认；不继承父预授权。
5. `review_result.py --limit N` 是截断视图（`partial`，不给可绘图 token）；完整确认必须不带 --limit。`--json` 输出 review_state/markdown/token。

## 5. 绘制 / 导出

```bash
"<py>" "<skill>/scripts/draw_dwg.py" --input "<saved_to>" --confirm-token "<review_token>" [--parcel '…'] [--deliver-dir "<目录>"] --config "<cfg>"
"<py>" "<skill>/scripts/export_coords.py" --input "<saved_to>" --format csv --output "<目标.csv>" --config "<cfg>"
```

- draw 校验 token 与 current revision（或用户预授权且无未决 issue）；失败退出码 1、`ok:false`。通过后先写确认回执再绘图。FILEDIA 两次恢复失败也会 ok:false（不会报成功）。
- 默认输出到工作区 `<artifact_base>.dwg` + `.dxf`；红线闭合，图层 `arch-site`（色 1）、线型 `ACAD_ISO05W100`；`swapXY=true` 时 CAD x=表 Y、CAD y=表 X。无 AutoCAD 时 OCR/复核/CSV 正常；draw 返回 `autocad.state=not_found`。

## 6. AutoCAD 状态

- 入口 `sync_accoreconsole` 只核对：selected 检查 exe 文件；not_found/needs_choice 直接返回上次状态；**不扫描注册表/进程/全盘**。选中 exe 失效 → 清空 exe/预检并回 not_found（不自动扫描）。
- `needs_choice`：多候选，**绝不自动选第一个**；把 `autocad.candidates` 版本+路径给用户选，再 `first_run.py select-accore "<path>" --config <cfg>`。`not_found`：OCR 照常。新装 AutoCAD 后显式 `first_run.py probe --config <cfg>`；它默认重扫并保留当前有效选择、把当前 exe 纳入候选。`install_skill.ps1 -AccoreConsoleExe <path>` 也可指定。
- 绘图前 `first_run.py preflight --config <cfg>`，预检绑定当前 exe（`drawingPreflightExe`）；`--force` 重做，失败（含超时）会清旧门。
- `first_run.py status --config <cfg>` 看状态；`readiness.py --config <cfg>` 看 imageReady/pdfReady（在配置的 pythonExe 子进程里实际 import）。`first_run.py prepare-ocr --config <cfg>` 写 prepareStatus.json。

## 7. 缓存 / 范围 / 排错

- 缓存键 `input_sha256 + scope`（full、pages:<0-based>、parcel:<ids>）；`latest.json` 只指用户确认过的 full 结果；revision 文件永不覆盖，确认只对当前 revision/token 有效；`--out` 拒绝覆盖已有文件。
- `ok:false` 才是请求级失败：把 error/hint 告诉用户。`ok:true` 但 `needs_correction` 是待核对草稿，别丢。
- 数据在 `outputDir`（安装默认 `%USERPROFILE%\.workbuddy\skills\.xyocr-data\objects`）：`jobs/<job_id>/`（state.json、vision/...）、`evidence/<sha12>-<scope>/`（evidence.json、pages/page-NNN.png）、`sources/<sha12>-<原文件名>`（按完整 sha 去重的输入副本）、`index/{current,confirmed}/`、`confirmations/`、`readings/`。初稿 `<artifact_base>.json`，更正 `<artifact_base>-rNN.json`；CSV/DWG/DXF 默认写会话工作区或 `--deliver-dir`。
- 日志在 `logDir`（安装默认同级的 `logs`）：`activity.log`（成功一行）；严重错误才写 `draw_dwg.log`、`draw_dwg_accore.log`、`autocad-preflight.log`、`upgrade.log`。
