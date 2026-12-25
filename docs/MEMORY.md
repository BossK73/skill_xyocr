# xyocr 开发记忆

最后整理：2026-12-25。仅构建阶段使用，不进入发行包。实测数据与机器路径只写本地日志，不写本文件。

## 当前版本（1.2.1）

- 流程：本地 OCR evidence → 模型 reading → 确定性校验 → 用户确认 → draw。无坐标解析器。
- 证据层：`ocr_evidence.build_evidence` 输出页图与 tokens（text/page/bbox/confidence/issues/meta），保存页图供视觉子代理使用；`reading_schema_version=xyocr.reading.v2`。
- 自动读数：`auto_reading.reading_from_evidence` 只生成候选。要求全页覆盖（pages_total/selected_pages 与 pages 集合）、全部 token 对账（未消费的数字/点号 token → fail closed）、同页多表/重复表头/空白带/不同范围名 → fail closed，分宗按显式范围名或续表；所有点号与坐标 token 置信度 ≥0.90 才能 certain=high，否则 certainty=low（reading_submit 自动 blocking），autoread_ready=false。
- OCR 链路：`prepare` 预渲染页图/vision request；主代理用 WorkBuddy Bash `run_in_background:true` 对每个未缓存 job 起 `ocr_job.py run`，再前台 `wait-trusted`。`launch` 子命令已降级为 deprecated 空回执（无 Popen、无状态写入、无 worker.log）。`cmd_run` 启动独立心跳 `worker.heartbeat.json`（`OCR_HEARTBEAT_MS=2000`，pid 必须等于 state.pid），覆盖首轮 OCR、auto_rotation、auto_upscale，finally 停止；wait-trusted 预算用局部 monotonic，只有见过 pid 且存活才适用 `--stall-ms` 看门狗（默认 20s，返回 ocr_alive/worker_seen），无 pid 满 `OCR_START_GRACE_MS=30000`（`--startup-ms`）返回 ok:false/event:ocr_not_started/worker_not_started 且不改 state；无 pid 的 timeout 不给 vision 许可。第一遍 `autoread_ready:true` → `ocr_trusted`；`autoread_ready:false` → 立即 `launch_vision`（OCR 后台继续 90/180/270° 与 2× LANCZOS）；`--timeout-ms` 默认 120000 仅安全上限。批量：主代理逐 job 受管起 run 后 `batch_job.py gate` 只并发等（不再调 cmd_launch），`race-wait` select 任一返回。视觉 retry 在 `enhance=True` 时生成 0/90/180/270° 2× LANCZOS 与旋转+放大候选；`reading.json.viewed_images` 回传，主代理只可复看已有图，不许 PIL 重造。
- 竞速/vision：`ocr_wins = clean and auto_ready is True`（None/缺 flag 不算、不写 stop；`batch_job.status.ocr_winner_ready` 同步严格）。vision 先可信前做 `reading_submit.build_result(reading, evidence=None, cfg)` 纯校验：trusted is True、review_state.status==ready、reading 自报的非空 viewed_images 路径均存在（不拿 request fallback 判可信）；按 reading path/mtime 缓存；只另验 input_sha256 任务元数据；通过才 cancel OCR。OCR 先可信则 race_wait 写 `vision/stop.json`，主代理立即用 TaskStop 停该 job 的 vision 子代理（agent_name 来自 prepare）再 autoread；stop 后迟到 reading 不采信。vision 明确不确定时保持 vision_uncertain：OCR auto_retry_done:false 继续等；OCR 重试结束仍不可信、failed/cancelled 或安全超时 → `both_untrusted`（needs_main_vision:true、viewed_images、ocr_state、autoread_ready、auto_retry_done、evidence_issue_count 等，不写 winner/stop）。**主代理 ViewImage 硬门**：只有 `both_untrusted` 或 `vision_unavailable` + OCR 存疑才可；timeout（无明确 vision 存疑回报）、launch_vision、单独 vision_uncertain:true、OCR issue 都不是许可。
- 确认/缓存：`readings_submit` 统一入口，revision 文件不覆盖，`review_token` 绑定当前 revision；scope 为 full/pages/parcel；`result_store` 的 current/confirmed 索引与 confirmation 回执；旧 token 返回 STALE_REVIEW_RESULT；派生 parcel scope 用 derived_from 验证父仍 current；选宗地/更正清 confirmation 与预授权，必须重新确认。
- 预授权：`record_preauthorization` 回执绑定 input_sha256+scope_key+revision+review_token，`preauthorization_allows` 逐项校验且必须无未决 issue；只用于 ready 结果，不跨 scope/revision。
- 几何：`geometry_rules` 先平移到局部原点，面积用局部鞋带，方向容差由局部范围/边向量确定（平移不变）；自交、重复顶点、零长度边 blocking；`geometry_conditions` 与 `apply_corrections._recalc` 用 point_orders / parcel_order 成员关系，不按 parcel_id join；reading_submit 要求 parcel id 唯一。
- certainty 边界：显式 low → blocking；medium 不 blocking；缺失/None → unknown（不 blocking、不当 high，也不把未知当可信胜者）；大小写归一；无法识别的非空值保留 unknown + 非阻塞 `certainty_unrecognized` warning，不静默改 medium。trusted 缺失不 blocking，但 vision 只有 trusted is True 才可能胜出。
- 输入约束：input_sha256 强制 64 位小写 hex；--out 拒绝覆盖；review_result --limit 截断视图为 partial，不发可绘图 token；read file 模块探测应用 cfg.pythonExe 子进程实际 import；draw_dwg 的 FILEDIA 恢复失败（重试一次仍失败）按失败门禁退出 1；forced preflight 超时/异常清掉旧成功门。
- AutoCAD：入口 sync 只读核对且不扫描；多候选 needs_choice 必须用户 select-accore；显式 probe 默认重扫并保留当前有效选择（也把当前 exe 纳入候选）；安装器用 probe --preserve-accore，不再无条件清用户选择。preflight 绑定 drawingPreflightExe，失败（含 timeout）清门；选中 exe 消失清选择回 not_found，不自动扫描。
- 缓存门：ocr_job 的 by_key 路径与 evidence 路径使用同一 evidence_cached_ok 契约（sha/scope/ocrDpi/model/engine/schema）；版本变了新建 job。`prepare --force` 不复用 queued/无 pid 的孤儿 job（建新 id）；rendering/ocr 且 live pid 时即使 force 也不重复启动。
- cancel：只能终止状态 pid 经 create_time + 命令行（ocr_job.py run <job_id> 或 --job-dir）确认属于该 job 的进程；否则不得宣称取消成功；worker 在 OCR 前和每页检查 cancel_requested；_worker 取消后写 cancelled。无 pid 的 queued 显式 cancel 返回 cancelled:true、killed:false、worker_present:false、reason（明确未杀进程）。status 暴露 worker_alive/heartbeat_age_ms；_worker 在 job.log 记启动 pid。
- 安装/升级：build_skill.py 生成 install_manifest.json（files 的 path/size/sha256）；install_skill.ps1 只按 manifest 白名单 copy 到 stage，逐文件校验并断言 stage set == manifest；关键 native 步骤用 Assert-NativeSuccess 在非零时 throw（仅全部成功才 INSTALL_OK）；cleanup_legacy_models 必须先经 _new_models_verified（新 PP-OCRv6 文件 size/sha256）；upgrade cleanup 只删旧 snapshot/旧 manifest 的 old-owned 文件并仅回收 scripts/ 内被删文件的空父目录，不清 objects/venv 或任意 __pycache__。安装器 probe 加 --preserve-accore。
- 文档：README 极简（用途/架构/安装，无数字）；SKILL/DEPLOYMENT/THIRD_PARTY_NOTICES 为发行 Markdown，始终 ≤200 行、无敏感数据；frontmatter 1.2.1 更新说明（修复 OCR 引擎在某些情况下未能启动的问题）；docs/TASK.md 为最新修复计划与实施回执（构建阶段）。

## 测试与构建

- 离线单测：`test_reading_workflow.py`、`test_auto_reading.py`、`test_autocad_state.py`、`test_upgrade_compat.py`、`test_ocr_engine_contract.py`、`test_cache_versioning.py`、`test_ocr_job_protocol.py`、`test_readiness.py`、`test_privacy_audit.py`、`test_degraded_dataset.py`。
- 基准：`run_tests.py --suite base|degraded|all`（evidence 数字召回）；全量写 logs/tests，须谨慎，不用作语义正确率。详见 `docs/TEST.md`。
- 构建：`<py> scripts/build_skill.py` → BUILD_OK，生成 build/xyocr、zip、manifest、SHA256SUMS；安装后用 install_manifest.json 核对安装树；`docs/TASK.md` 记录最新审阅与决定。
