# xyocr 1.2.0 → 1.2.1 修复计划书

**状态：已实施（见末尾实施回执）。** 基线为 1.2.0（`c3ea000`），目标版本 1.2.1。下列行号按 1.2.0，改后按符号名定位。只改构建阶段的文档、脚本和测试；不提交 `build/`、`logs/`、`objects/` 或实机数据。

目标：OCR worker 改由 WorkBuddy 受管后台启动；修复启动、心跳、竞速兜底和置信度边界。**不改** OCR 算法、确认/绘图门禁、主代理 ViewImage 硬门，也不把双路交叉校验变成强制流程。

## 1. 已确认的根因（1.2.0）

- `scripts/ocr_job.py:328–381` 的 `cmd_launch` 用裸 `subprocess.Popen` 启动 `pythonw.exe ocr_job.py run`（`CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW`）。这不能脱离 Bash 调用所在的 Job Object/进程树；`DETACHED_PROCESS` 只管控制台继承，补它不能解决。
- Popen 成功就被当作启动成功：`_job_payload` 在 `ocr_job.py:98–117` 无条件带 `ok:true`，没有等待 worker 首次写 pid；`SKILL.md` 只在 `launch` 返回 `ok:false` 时才回退前台 run，所以 worker 没跑也落入 vision。
- `ocr_job.py:527–539` 的 `_worker` 一开始就写 `pid`、`state:"rendering"`。观测到 state 一直是 `queued/pages_ready` 且 `wait-trusted` 给 `stalled`，说明 worker 没走到这次状态写入；不是 OCR 引擎问题。`worker.log=0` 只是旁证（成功时也只在最后打印一行 JSON）。
- `wait-trusted` 的 20 秒 watchdog（`ocr_job.py:27,403–473`）只看 state 变化，把“从未启动”和“运行中模型加载慢”混为一谈；`page_done` 要等每页 OCR 返回才写。
- 竞速：vision 可信先到会 `cmd_cancel` OCR、写 `winner:"vision"`（`race_wait.py:92–116`），这是正常规则要保留；但 OCR 先 `autoread_ready:true` 时只在 `race_wait.py:137–181` 写 `vision/stop.json`，`SKILL.md:86` 没要求主代理 `TaskStop` 子代理，而子代理只在开始前/每页后查该文件（`ocr_job.py:840`），正在 ViewImage 时不会立刻停。
- 两路都不可信时：`race_wait` 只在 `ocr_ready` 分支（184–188 行）返回 `needs_main_vision:true`。OCR 还在 `ocr`/`rendering` 会落成普通 `timeout`（无 `needs_main_vision`），OCR `failed/cancelled` 时连 `vision_uncertain` 都丢；SKILL:90/91 因此不给主代理 ViewImage 许可。且 `ocr_ready` 分支会在 `auto_retry_done:false` 时提前放行主代理看图。
- `race_wait.py:75–92,117–124` 只看 `reading.get("trusted") is True` 就判 vision 可信并取消 OCR，没有做 `reading_submit` 的确定性校验；`trusted:true` + `certainty:"low"` 会先胜出，随后 `build_result` 才报 blocking。
- `race_wait.py:150` 的 `ocr_wins = clean and auto_ready is not False` 会把 `_autoread_ready()` 返回的 `None` 当获胜（`_autoread_ready` 在无 flag 且无 evidence 文件时返回 None）。SKILL 的规则是只有 `autoread_ready:true` 才算 OCR 可信。
- `cmd_prepare` 的 by_key 复用（`ocr_job.py:184–205`）忽略 `args.force`：queued 且无 pid 的孤儿 job 会被 `prepare --force` 原样返回。

## 2. P0（必须实施）

### P0-1 删除 `cmd_launch` 的裸 Popen，改用受管后台

- 移除 `cmd_launch` 的 Popen、flags、`pythonw`、`worker.log`、`launched_at*` 写入及 `import subprocess`（此文件原本只用于 launch）。`launch` 子命令只留兼容告警，不创建进程：

```python
def cmd_launch(cfg, args):
    return {"ok": False, "deprecated": True, "job_id": args.job_id,
            "error": "1.2.1: launch removed; use WorkBuddy Bash run_in_background=true with ocr_job.py run",
            "hint": "ocr_job.py run <job_id> --config <cfg>"}
```

- 更新 `ocr_job.py:5–8` 的 docstring：本模块不启动子进程，主代理用 WorkBuddy Bash `run_in_background:true` 运行 `ocr_job.py run`。`wait-trusted` 不再读 `launched_at_epoch` 做判断，改用本次等待开始的 `time.monotonic()`。

### P0-2 主流程、批量流程改用受管后台

`docs/SKILL.md` §1 B 改为：`prepare` 返回 job 后，对每个未缓存 job **各发一条 Bash 工具调用**，设 `run_in_background:true`，命令是 `run` 不是 `launch`：

```text
"<py>" "<skill>/scripts/ocr_job.py" run <job_id> --config "<cfg>"
# 立即返回宿主任务标识后，另起一条前台 Bash：
"<py>" "<skill>/scripts/ocr_job.py" wait-trusted <job_id> --config "<cfg>"
```

- 不得用 shell `&`、`nohup`、`Start-Process` 或 `ocr_job.py launch`。Bash 返回任务句柄不等于 OCR 启动成功，启动状态看 `state.json` 的 pid/`wait-trusted`。
- `wait-trusted` 返 `ocr_trusted` → `ocr_job.py autoread`；返 `launch_vision` → 立刻建 vision Agent（OCR 在宿主后台继续）；返新的 `ocr_not_started`（P0-3）→ **不走 vision**，在同一 Bash 调用内前台跑同一个 job：`ocr_job.py run <job_id> --config <cfg>`，timeout≥180000ms。后台 Bash 调用本身报错也这样回退；若前台被宿主自动转后台或超时，只看 `status`，不重跑。
- 删除 `docs/SKILL.md` 中正常流程的 `launch` 文案和“launch ok:false 才回退”的说法，并更新 `ocr_job.py` 中相关 docstring/hint（如 1020 行）。
- `scripts/batch_job.py:231–255` 的 `cmd_gate` 删除 `ocr_job.cmd_launch` 循环、`launched` 字典及 `it['launch']`：`gate` 只做 `_parallel_wait_trusted(...)` 和汇总。SKILL §1b 改为：对 `prepare-files` 的每个未缓存 job 分别用 Bash `run_in_background:true` 启动 `ocr_job.py run`，再 `batch_job.py gate <ids...>` 并发等事件，`race-wait` 不变。改 `batch_job.py` 顶部 docstring。

### P0-3 启动握手与心跳：区分 `ocr_not_started` / `stalled`

- `_worker` 首次写 state 时记录 `worker_started_at_epoch`（保留 pid/create_time）。`wait_trusted` 用局部 `worker_seen`（见过 pid）和 `OCR_START_GRACE_MS=30000`（可加 `--startup-ms`）。约 30 秒仍从未见 pid → `ok:false`、`event:"ocr_not_started"`、`ocr_signal:"worker_not_started"`、`timed_out:false`、hint 指向前台 run。**此时不改 state 为 cancelled/failed，不调 `cmd_cancel`。**
- **未见 pid 时 stall 和 timeout 分支不得返回 `launch_vision`**（默认 stall=20s 会先到），只能到 startup grace 后返 `ocr_not_started`。见过 pid 且存活但无进度超过 `stall_ms` → 仍 `event:"launch_vision"`、`ocr_signal:"stalled"`，加 `ocr_alive:true`、`worker_seen:true`；state 不写 cancelled。pid 死由 `_dead_state` 走 `ocr_failed`。
- 加 worker 心跳，覆盖 `cmd_run` 的**全生命周期**（`_worker` 首轮 OCR、`auto_rotation`、`auto_upscale`）。在 `cmd_run` 开头启动、`finally` 停止，写独立文件 `job_dir/worker.heartbeat.json`（`{"pid":...,"epoch":...}`，`atomic_write_json`，每 `OCR_HEARTBEAT_MS=2000`，启动先写一次）。**不要在线程里写 state.json**（会与主线程写冲突）。
- `wait_trusted` 的 `sig`/`last_change` 纳入有效心跳 epoch（heartbeat.pid 必须等于 state.pid），任一 state 字段或 epoch 变化都刷新；用 `time.monotonic()` 做预算。

```python
def _start_worker_heartbeat(job_dir):
    stop, hb = threading.Event(), Path(job_dir) / 'worker.heartbeat.json'
    def beat():
        while True:
            try: atomic_write_json(hb, {'pid': os.getpid(), 'epoch': time.time()})
            except Exception: pass
            if stop.wait(OCR_HEARTBEAT_MS / 1000.0): return
    beat()  # 立即写首拍
    threading.Thread(target=beat, name='xyocr-heartbeat', daemon=True).start()
    return stop
# cmd_run: stop=_start_worker_heartbeat(jd); try: 原 _worker+旋转+放大; finally: stop.set()
# wait_trusted: worker_seen |= bool(st.get('pid'))
# if not worker_seen and now - waited_from >= startup_ms/1000: return ok:false,event='ocr_not_started',...
```

### P0-4 双向停止：保留 vision 先胜取消 OCR；OCR 先胜立即 TaskStop vision

- **vision 先可信**：保留 `race_wait.py:92–116` 的 `cmd_cancel` → state `cancelled` → `winner:"vision"` 原逻辑和原测试。`vision_ready` 可信先到就停 OCR，是正确规则。
- **OCR 先可信**：`race_wait.py:137–181` 已会写 `vision/stop.json`、`winner:"ocr_text"`、`vision_stopped_at`。SKILL 的 OCR 胜出动作（§1 B / §2 行 64、86）要在 `event:"ocr_ready"` 且 `autoread_ready:true` 后**立即用 TaskStop 停掉该 job 的 vision 子代理**（用 prepare 返回的 `agent_name`；已结束则忽略），不等回复，然后再 `ocr_job.py autoread`。保留 `stop.json` 拒绝迟到 reading。不得因 `issue_count:0` 但 `autoread_ready` 非 true 而 TaskStop。
- **门槛收紧**：`ocr_wins = clean and auto_ready is True`（不是 `is not False`）。缺 `autoread_ready`/None 的 legacy state不得被当 OCR 赢，不得写 stop。同步修 `test_auto_discard`、`test_race_wait` 里靠 None 赢的 fixture，并新增缺 flag 不写 stop 的测试。
- 已有 `TaskStop` 在 allowed-tools 内；SKILL 的 §2 表第 86 行及第 64 行“race_wait 会停止 vision”改为“race_wait 写 stop.json，主代理立即 TaskStop”。

### P0-5 两路都不可信：显式 `both_untrusted` → 主代理 ViewImage 硬门

- 现状：`vision_uncertain`（reading 存在但 `trusted` 非 true，含 malformed JSON）只有在 `ocr_ready` 分支才转成事件；OCR `ocr/rendering` 时退化成普通 timeout（无 `needs_main_vision`），OCR failed/cancelled 时丢字段。另在 OCR `auto_retry_done:false` 时就已经 `needs_main_vision:true`。
- 改为：只要 vision 明确不确定就保持 `vision_uncertain`，**等 OCR 自动重试结束**（`state==evidence_ready` 且 `auto_retry_done:true` 仍非可信）或 OCR failed/cancelled、或安全超时后，返回新增 `event:"both_untrusted"`（不要冒充普通 timeout/failed）；带 `needs_main_vision:true`、`vision_uncertain:true`、`vision_trusted:false`、`viewed_images`、`evidence_json`、`ocr_state`、`autoread_ready`、`auto_retry_done`、`evidence_issue_count`。不能写 winner/stop。
- 没有 vision 明确回报的 timeout 仍不得给主代理 ViewImage 许可；`vision_uncertain` 在 `auto_retry_done:false` 时只继续等。SKILL §2/93 的“vision_uncertain:true 就可看”改成以 `both_untrusted`/`vision_unavailable` 为准，并列出该事件走既有主代理看图硬门（只能用 `viewed_images`）。

### P0-6 vision 可信预校验与置信度边界（不得依赖 OCR evidence）

- `race_wait` 在 `reading.trusted is True` 时，先用与 vision 提交相同的纯校验：`reading_submit.build_result(reading, evidence=None, cfg=cfg)`（或共享 helper）。只有 `trusted is True`、`review_state.status == "ready"`、且 `viewed_images` 是非空且存在/可解析的路径列表，才 `vision_trusted=True`/`vision_ready`。否则视作 `vision_uncertain=True`，不取消 OCR，走 P0-5 兜底。校验异常同理。
- **必须 `evidence=None`**：与 SKILL 现在的 vision 提交一致；不读 OCR tokens/evidence、不比较两路数值、不等 OCR `evidence_ready`。只可另验 `reading.input_sha256 == state.input_sha256` 这类任务元数据。此校验只证结构/数值/几何自洽，不证明 vision 看对。要求无写入、按 reading 路径/mtime 缓存，避免 0.1s 轮询重复 build。**不得因为 `viewed_images` 缺失时 `_viewed_image_paths` 回退 request 图片而把它当 trusted。**
- **没有外部佐证 ≠ 校验失败**：最小合法读数只含 `x`、`y` 也必须能出结果。`build_result(evidence=None)` 会自动生成 `point_id`（P1…）、order、缺省 page=0，不要求 evidence_refs、notes、declared_area_m2；缺 point_id/order/page/evidence_refs/面积不得 blocking。3/4 个仅 XY 点且几何成立仍须 `ready`；2 点可 `needs_correction`，但 `doc.points`、表格、review_token 仍要给出。只对内部矛盾 blocking：非数值/非有限/超界、去重后<3、零面积、自交、重复点号等。
- **`certainty` 边界**：显式 `low` → blocking；`medium` 不 blocking；缺失/None 是 unknown，不得 blocking，不得当 high。大小写可归一（如 "Low"→low）；无法识别的非空值保留 unknown + 非阻塞 warning，不得静默改 medium。`trusted` 缺失不 blocking，但绝不能作为 vision 可信胜者（仍须 `trusted is True`）。

## 3. P1（顺手修）

- `ocr_job.py:184–205` by_key：`args.force` 为真且旧 state 是 queued/无 pid 时不要复用，建新 job；活着 pid 的 rendering/ocr 仍不得重复启动。测试 `prepare --force` 拿新 id。
- `ocr_job.py:687–696` `cmd_cancel` 无 pid 分支：可保持显式取消 queued，但返回要说明 `killed:false`、`worker_present:false`、reason（不能暗示杀过进程），补测试。
- `status`/`batch_job.status` 可加 `worker_alive`、`heartbeat_age_ms`；`_worker` 进入时向 `job.log` 写启动 pid（别写敏感数据）。不要把 `worker.log` 当判活依据。

## 4. 版本号与文档（1.2.1）

- 只把**当前版本**标记改 1.2.1：`docs/SKILL.md` 的 version/三份 description/标题（三份 description 的版本更新说明统一为：1.2.1 版修复了 OCR 引擎在某些情况下未能启动的问题。）`scripts/VERSION`；`scripts/install_skill.ps1` 缺省和日志；`scripts/upgrade_migrate.py` 默认 new_version/CLI 默认；`docs/DEPLOYMENT.md`、`docs/MEMORY.md`、`docs/TEST.md`、`docs/BUILD.md`、`scripts/THIRD_PARTY_NOTICES.md` 当前版本标记。
- 同步测试里把 1.2.0 当新版本的断言（如 test_upgrade_compat）。**不要**改 `tests/degraded/manifest.json` 的 1.2.0 baseline note、`generate_degraded_tests.py` historical note 等历史说明。
- 同步 SKILL/TEST/MEMORY 中 `launch detached`/launcher/worker.log 的旧流程描述。交付前 `git grep 1.2.0` 只剩历史/数据说明。
- `build_skill.py` 会从 SKILL 读 1.2.1 生成 zip/manifest；运行检查 flat、≤3 MiB、hash 与 manifest 一致。不提交 build。

## 5. 回归验收

- 原 10 套离线测试全过，另至少覆盖：`launch` 返回 deprecated 且不创建进程；受管方式起的真实 `ocr_job.py run` 能让 `wait-trusted` 见到 pid→`ocr_trusted`；无 pid 到 startup grace→`ocr_not_started`（不改 state、不 launch_vision）；心跳维持的慢加载不误报；vision 先可信仍 cancel OCR；OCR 先可信写 stop 且 SKILL 有 TaskStop 指令；`auto_ready is None` 不赢；两路都不可信→`both_untrusted`+`needs_main_vision`（含 viewed_images，auto_retry 未完要继续等）；`trusted:true`+low→不可 `vision_ready`；`trusted:true` 正常全 high→可 vision_ready；仅 XY、缺 point_id/certainty/evidence_refs/面积仍可 ready；缺 certainty 不 blocking；`gate` 不再调 `cmd_launch`。
- 只读实机边界不能由单测验证：未在真实 WorkBuddy 宿主回收边界复测前，回执必须写“未实机复测”，不得宣称已通过。
- 实施完成后在本文件末尾写：改动文件、测试结果、build 结果、未完成/风险。

## 实施回执

- 改动文件：
  - 核心脚本：`scripts/ocr_job.py`、`scripts/race_wait.py`、`scripts/batch_job.py`、`scripts/reading_submit.py`、`scripts/upgrade_migrate.py`。
  - 测试与版本：`scripts/VERSION`、`scripts/install_skill.ps1`、`scripts/THIRD_PARTY_NOTICES.md`、`scripts/test_ocr_job_protocol.py`、`scripts/test_reading_workflow.py`、`scripts/test_upgrade_compat.py`、`scripts/test_ocr_engine_contract.py`、`scripts/run_tests.py`。
  - 文档：`docs/SKILL.md`、`docs/DEPLOYMENT.md`、`docs/TEST.md`、`docs/BUILD.md`、`docs/MEMORY.md`、`docs/TASK.md`。未提交 `build/`、`logs/`、`objects/` 或实机数据；为本地验证从本机已安装技能借用 gitignored 的 `assets/empty_r2010.dwg` 模板（AC1024），未入库。
- 测试结果：在 `scripts/.venv`（`uv sync --locked` 建立的锁定环境）依次运行原 10 套离线单测，**10/10 全过**：`test_reading_workflow.py`、`test_autocad_state.py`、`test_upgrade_compat.py`、`test_ocr_engine_contract.py`、`test_cache_versioning.py`、`test_ocr_job_protocol.py`、`test_auto_reading.py`、`test_readiness.py`、`test_privacy_audit.py`、`test_degraded_dataset.py`。新增断言覆盖：`launch` deprecated 且无副作用、真实 `run` 子进程 pid→`ocr_trusted`、无 pid 到 startup grace→`ocr_not_started` 且 state 不变、心跳维持慢加载、`autoread_ready is None` 不赢、`both_untrusted`（字段、retry 未完继续等、failed/cancelled、安全超时）、vision 纯校验 `evidence=None` 与路径/mtime 缓存、low certainty 拦截、仅 XY 最小读数与 2 点草稿 token、queued cancel 回执、`--force` 孤儿 job、`worker_alive`/`heartbeat_age_ms`、`gate` 不调用 `cmd_launch`。
- build：`BUILD_OK`，`build/xyocr-skill-1.2.1.zip`：49 files、257676 bytes、SHA-256 `ed8307616c826420fd852aebbd2c375cba25f14aedf79aa3b91a29c748a9caf2`。独立复核 flat（根层 SKILL.md、无外包目录）、最大目录层级 2、≤3 MiB（3145728 bytes）、zip size/sha256 与 `build/xyocr-skill-1.2.1.manifest.json` 一致；`scripts/install_manifest.json` 的文件集/版本/逐文件 sha256 均一致，且包内三份 description 已是用户指定的 1.2.1 更新说明。
- 未完成/风险：**未实机复测**。真实 WorkBuddy 宿主的 `run_in_background:true` 任务句柄与回收边界、模型加载期间的真实心跳节奏，仅由离线单测/真实子进程模拟覆盖，尚未在真实宿主中验证；上线前须在目标机做一次受管后台启动及回退实测。OCR 算法、确认/绘图门禁和主代理 ViewImage 硬门未改动。
