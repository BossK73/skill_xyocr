# xyocr 1.2.0 审阅与修复记录

> 本文件仅用于构建阶段；不含实际用地数据、本机路径或实测指标。最新一轮只读审阅已逐项落实。

## 1.2.0 改进文案（用户指定）

> 1.2.0 版并行使用 OCR 与 Viewimage 进行识别，移除可能引发阻塞的坐标解析器，改为由大模型纠错。

已写入 `docs/SKILL.md` 的 description / description_zh（英文对应句亦已更新）。README 已精简为用途、架构、安装三部分。

## P0（已修复）

1. **几何容差随绝对坐标膨胀**：`geometry_rules` 先平移到局部原点（面积用局部鞋带、方向/容差由局部范围与边向量确定），并用未舍入面积判零；同一多边形在不同平移下结论与面积一致。新增平移不变性回归（自交样例、合法凹多边形、面积）。
2. **autoread 多宗地合并**：同页多表（重复表头、多个范围名、垂直空白带、点号前缀混列）一律 ok:false；跨页按显式范围名/续表分组，不同标题即使点号连续也拆宗，同名续页才合并；没有标题的续页不能再跳过。
3. **对账只覆盖进入候选的 token**：识别页做全量 token 消费核对（未消费的数字/点号 token → unresolved），并校验 pages_total / selected_pages / pages 集合覆盖；无标题续页和坏行不再静默消失。
4. **rotate-retry 清空 issue**：候选保留原 issue 中未被解决的页面问题（尤其 page_render_failed），并对 pages_total/selected_pages 覆盖缺失追加 blocking `page_coverage_incomplete`；缺页候选不得 ready、不得停 vision。
5. **极低置信度 OCR 自动胜出**：`auto_reading.AUTOREAD_MIN_CONFIDENCE=0.90`，点号、x、y 任一置信度低于阈值标 certainty=low（reading_submit 产生 blocking），autoread_ready=false 不停 vision。覆盖 0.21、0.90 边界、混合与点号置信度测试。
6. **user CSV order 列被丢弃**：按宗地校验整数 order（非整数、缺失、重复、缺号 → blocking issue），有效时按 order 排序；无表头"序号 x y"同样处理。

## P1（已修复）

7. **预授权泄漏**：preauthorization 回执绑定 input_sha256 + scope_key + revision + review_token，校验回执文件逐项一致；`select_subset` 与 `apply_corrections` 清除旧授权（选宗地/更正后必须重新确认）；不再继承 applied_revisions。
8. **--out 覆盖**：reading_submit 的 --out 与 result_select 的 CSV 在写入前拒绝已存在目标；--out 不得指向 reading/evidence；reading 副本用 next_available。
9. **cancel 杀不掉真实 worker**：用 create_time + 命令行 `ocr_job.py run <job_id>`（或旧 --job-dir）精确识别；归属不匹配、无 pid 或无法确认退出时不得宣称取消成功；worker 在 OCR 前及逐页循环检查 cancel_requested；新增真实 run 子进程（stub OCR）测试与外来 pid 负例。
10. **by_key 绕过缓存版本门**：by_key 命中也要 state/record 的 sha/scope 一致且 `evidence_cached_ok` 通过（ocrDpi/model/engine/schema）；不匹配新建 job。测试覆盖改 ocrDpi / ocrEngineVersion。
11. **安装强制 probe 清 AutoCAD 选择**：安装器改调 `first_run.py probe --preserve-accore`（非 force sync）；显式 probe 才重扫，重扫纳入并保留当前有效选择，多候选只有无有效选择时才 needs_choice。`accoreconsole_candidates` 也加入当前有效 exe。
12. **安装失败仍 INSTALL_OK / 未验证新模型就清旧模型**：install_skill.ps1 增加 `Assert-NativeSuccess`，迁移、probe、models、cleanup-models、prepare-ocr 非零即 throw；cleanup-models 前 `_new_models_verified` 按 ocr_models 的 size+sha256 校验新模型，不通过不删旧 PP-OCRv5。

## P2（已修复）

- 强制 preflight 进入即清旧成功门，timeout/异常失败分支也保持 false。
- batch_job status 暴露 autoread_ready / autoread_reason，调用 `ocr_job._dead_state` 并给 ocr_winner_ready。
- 升级文件清理不再全盘扫空目录/__pycache__，只回收已删脚本在 scripts/ 内的空父目录（保护 objects/venv 等）。
- 安装 stage 只从 manifest 白名单拷贝，并 Compare-Object 断言 stage 文件集合严格等于 manifest（+ manifest 自身）。
- review_result --limit 截断显示标 PARTIAL，review_token=null，不发可绘图 token；完整视图才给 token。
- draw_dwg 的 FILEDIA 恢复先重试一次；仍失败则 ok:false 退出码 1（DWG/DXF 已写提示）。
- reading_submit 校验 parcel id 唯一；geometry_conditions / apply_corrections._recalc 用 point_orders/parcel_order 成员关系，不再按 parcel_id join；重复 id 时也不会把两份 point_orders 合并。
- input_sha256 强制 `[0-9a-f]{64}`（build_result、submit_to_outputs、confirm/preauthorization）；回执文件名改哈希短名并检查父目录边界。
- readiness 在配置的 pythonExe 子进程中实际 import 模块，不再用启动 readiness 的当前解释器 find_spec。
- 文档一致性：更新 OCR 旋转链、probe/安装语义、test 指南、MEMORY；删除旧 orientation 数据集；frontmatter/正文/测试描述统一 1.2.0。

## 用户追加（已实现）

- **OCR 链路的旋转支持**：`ocr_job.py run` 在 evidence_ready 且 autoread_ready=false 时自动尝试 90/180/270°（`orientation_retry`）；候选须过 coverage/issue/autoread 门；`rotation_retry` 记录在 state。显式 `rotate-retry` 仍可 --upscale 进一步试。新增测试：仅旋转候选可读时 cmd_run 自动采用；缺页候选不得 ready/停 vision。
- **README 极简**：只说明用途、架构、安装；无数字、无模型名，满足 privacy audit。
- **移除不再使用的测试数据集**：删除 `tests/orientation/`（生成器与 parser 测试已删，旋转由 OCR rotate-retry 覆盖）。
- **清理 Markdown 敏感数据并精简发行 Markdown**：SKILL.md、DEPLOYMENT.md、README.md、third_party_notices 文案显著压缩；TASK/MEMORY/TEST 去除本机路径、实测指标和真实识别数值。
- **OCR 自检事件门与 ViewImage 硬门**（第 8 轮已取代固定 20 秒门）：`wait-trusted` 等 OCR 事件——第一遍 `autoread_ready:true` 返回 `ocr_trusted`；第一遍 `autoread_ready:false` 立刻返回 `launch_vision`（OCR 仍后台旋转/放大）；页面心跳 20 秒无变化才用 `stalled` 看门狗；`--timeout-ms` 默认 120000 仅为安全上限。`race_wait` timeout 不再授予 main-view 许可，只有子代理明确回报 `vision_unavailable` 或 `vision_uncertain`/冲突后才可主代理看图。

## 验证清单

- 10 个离线单测全通过：reading_workflow、auto_reading、autocad_state、ocr_job_protocol、upgrade_compat、readiness、ocr_engine_contract、cache_versioning、privacy_audit、degraded_dataset。
- 重新 build_skill.py → BUILD_OK；校验 install_manifest 与 zip 内容一致；安装器 WinPS 5.1 语法解析通过并保留 UTF-8 BOM。
- 未跑：真实 OCR 全量/降质矩阵、真实 AutoCAD preflight/绘制；按约定需用户明确许可/实机环境。

- **第 7 轮实机反馈修订（2026-12-25）**：检索最近 WorkBuddy 工作记录发现：① 上轮 5 秒门在 4 个文件全部触发 `launch_vision`，而 OCR 完成耗时约 8.6s（3 页）与 13.8s（7 页），且我们的 fail-closed 过严使两个此前可 auto 成功的文档（doc062、LT4）失败——已恢复：无 X/Y 的地图/封面页不算表格失败页；范围名只取表头以上（排除表头下注释中的其他范围名），无范围名时用同页表格标题作续页名；混合点号前缀只在两段各 ≥3 行时才判多表；D 列等距离/高程注释列与日期/页码/章/脚注不再误报 unconsumed。现在 doc062 恢复 26 点 1 宗、LT4 恢复 28 点 4 宗，仍保留假坐标/坏行/缺页 fail-closed。② 5 秒改 20 秒门（`VISION_START_DELAY_MS`，SKILL `--timeout-ms 20000`），OCR 自动重试完仍不可信（`auto_retry_done`）提前返回 launch_vision，不必虚等。③ 04:43 trace 的主代理 32 次 ViewImage 发生在 race_wait timeout 后（当时 timeout 带 needs_main_vision:true）；已取消 timeout 许可（needs_main_vision:false），只有子代理明确回报 vision_uncertain/unavailable/冲突后才可主代理看图；最新 04:59 session 的 1 次主代理 ViewImage 确实是在 vision_uncertain:true 之后，不是无据直接看。④ 命令行窗口：cmd_launch 的 DETACHED_PROCESS 与 CREATE_NO_WINDOW 组合被 Windows 忽略，改为只用 CREATE_NO_WINDOW + CREATE_NEW_PROCESS_GROUP 并用 pythonw.exe 启动 worker；不再弹窗。

- **第 8 轮实机反馈修订（2026-12-25）**：最近 05:17 session 用时约 6.4 分钟（30 次工具调用、2 个子代理、5 次主代理 ViewImage）。核对发现：① 固定 20 秒门只是表面症状，真正问题是批量逐个 `wait-trusted`、逐个 `race_wait`，加上子代理返回 uncertain 后主代理连续 5 次 ViewImage/3 次 PIL 重造 crop。② OCR 其实试了旋转/2×放大；但 OCR 自动放大把 `state.pages` 改为 3840 宽后，vision 重试图按该尺寸判断“大图”，漏生成 2× LANCZOS/旋转+2× 候选。③ 主代理曾先试 3840 大图报 `Image too large`，再看 4 张自造 crop。已改：`wait-trusted` 改为**自检事件门**（第一遍不可信立即 `launch_vision`；OCR 继续重试；`ocr_progress` 页面心跳+20s stall 看门狗；`--timeout-ms` 120s 仅安全上限）；新增 `batch_job.py gate <ids...>`（全员并发 launch+wait）与 `batch_job.py race-wait <ids...>`（select 式任一就绪即返，pending 接续）；`ocr_evidence` 每页上报 page_done；OCR 重试详情落 state；vision 在真正启动时 `enhance=True` 用**原图**补全 0/90/180/270° 2× LANCZOS 与旋转+放大候选；VISION_PROMPT 要求至少看 rotation+upscale 后才可 uncertain，并强制 reading 顶层 `viewed_images`；`race_wait` 透传 `viewed_images`，主代理裁决只能直接复看已有 viewed_images（同路径≤1 次，禁止 PIL 重造）；missing_rows/缺页等直接按 vision_reading 提交 blocking，不再复看。已加 3 个回归测试并通过全套 10 套离线测试，安装后待复测。

- **第 9 轮：WorkBuddy 内容审查弹窗**：05:40 实机 session 的 prepare-files PowerShell 返回被判 `verdict:suspected/category:other`（提示注入，previewStatus malformed），用户点 `allow_once` 后才继续；gate 本身是 not_detected。核对发现唯一指令样文本是工具返回的 `agent_prompt`。已从 prepare/wait-trusted/gate 输出中移除 `agent_prompt`；SKILL 改为给主代理一个固定 prompt 模板（代入 request_path/reading_path），不放回工具结果。gate 默认改紧凑：`trusted_job_ids`/`vision_job_ids`/`vision`/`failed_job_ids`/`failed`（不返回全部 items，`--full` 仅调试）；`vision` 只含 job_id/agent_name/request_path/reading_path/signal。另：WorkBuddy PowerShell 回传长 JSON 会插 CRLF/重复字符，导致 job id 抄错成 `...a2899c48c`（FileNotFound）；SKILL 所有命令示例改 Bash 并明确用 Bash 工具、不要用 PowerShell。测试相应更新并通过。

- **第 10 轮：token 回升与双向竞速**：05:48 总 token 再涨（prompt 1.21M/completion 31.1k/reasoning 19.5k，vs 05:40 的 836.6k/20.7k/10.2k）。拆解：主代理 13→8 步、prompt 645k vs369k（多了重试/提交轮次）；d409 子代理 reasoning 15.2k vs6.7k。日志显示两因：① 新加长 VISION_PROMPT 被 json 转成单行塞进 request.json.instructions，子代理 Read 被截断，额外 Read/Grep/Bash 三次去抠文本；② enhance=True 给 1920px 图生成 3840px 的 2× 候选，子代理连试多张全被 `Image too large` 拒收并烧掉约 19k 字符推理。已修：instructions 移到多行 vision/instructions.md，request.json 只指 instructions_path；候选上限 2000（可看）——小页整图 2×，大页用 2× LANCZOS zoom 条带（≤2000）；prompt 明确 rotation/upscale/zoom **可选、按需 1–2 张**，不要求每类都跑。另修复双向竞速：vision_trusted 时若 OCR 仍在 auto_retry（auto_retry_done:false）也调用 cmd_cancel 停 worker；若 OCR 自动重试后变 `autoread_ready:true` 则优先返回 ocr_ready 并写 vision stop。新增回归测试；05:48 记录里两路都是第一遍后的 auto-retry 仍 false（没有晚到 OCR 成功），且 vision trusted 前 OCR 已 auto_retry_done，所以旧逻辑在这轮未直接暴露；已补代码与测试。

- **第 11 轮：去重顺序与更正后复核**：06:01 实机测试单图 vision 读数带闭合复列 J1，去重实际把 8→7（`dedupe_counts.closing=1`），但 `duplicate_point_id` 校验在 `dedupe_points()` 之前按原始项生成，于是留下假的 blocking（用户看到“已7点”却又“J1 重复”）。已把重复点号与面积差校验移入 `geometry_conditions`，在去重后的点上运行：初始构建与 `apply_corrections` 的 `sync_geometry_issues` 都会重算/新增/解决这些 issue。用户用 `set_point` 改错点号会产生 `duplicate_point_id` blocking，改回后自动 resolved；改坐标使面积恢复声明值/偏离时 `area_mismatch` 会 open/resolve。新增回归并全 10 套通过。
