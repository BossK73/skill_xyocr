# xyocr 1.2.7 主代理兜底读数提速记录

> 本文是本版本的审阅、设计、改动与验收账本，仅供构建阶段使用，不进入发行包。1.2.6 的账本已归档到 `logs/TASK-1.2.6.md`。运行规范以 `SKILL.md`、代码和回归测试为准。

状态：1.2.7 初版与同版本第二轮实机回归修复均已完成。

## 一、来源与对 WorkBuddy 文档的核实

用户反馈 1.2.6 的某些实机场景比早前版本慢；WorkBuddy 在 14:48 的实机会话后整理出 `xyocr-reading_submit-源码查看问题分析.md`。已读该文档，并直接解析同一会话的 jsonl 记录，另用 1.2.3 的同目录会话作对照。

**属实的事实**：24 个条目、4 个缓存命中、20 个 prepared、19 个唯一 OCR job；gate 为 6 个 trusted + 13 个 vision；13 个 vision 最终 8 个 vision_ready、3 个 both_untrusted、2 个 vision_unavailable；5 个兜底文件（3+2）。4 次源码查看（2 次 Read + 2 次 Grep `reading_submit.py`）全部发生在最后一批 tokens 之后、5 份手工 reading 提交之前；其余正常链路没有读脚本源码。文档引用的 1.2.6 行号与校验点基本准确。

**耗时证据**：1.2.6 从用户发出到首张待确认表 540 秒（9.0 分钟），1.2.3 同目录 398 秒（6.6 分钟），相差 142 秒。1.2.6 从最后一批 tokens 返回到首次手工提交之间 62.6 秒，其中 4 次源码工具调用合计约 5.1 秒，其余是读了源码内容后的模型推理/往返；这段确是可见的额外成本，但**不是 142 秒的全部**。1.2.6 的兜底面更大：多出 2 个 vision_unavailable，主代理还查看了 5 张图、读了 5 次 tokens并手工重建 5 份 reading；1.2.3 的 3 个 both_untrusted 是把不确定的 vision reading 直接提交。因此不能把整体变慢都归于看源码。

**文档需要校正的四点**：
- `evidence` 自带的 issue 不是一律变 blocking；`build_result` 按原 `blocking` 布尔值导入（当前 `ocr_evidence` 的 evidence issue 均为 `blocking:false`）。
- “唯一能一次通过的组合是 `source=vision` + 省略 `--evidence` + `page-001`”不成立：`source=vision` 也允许带 `--evidence`，并且不触发 `point_id_unverified`（该检查只用于 `ocr_text|both`）。
- 无 evidence 时顶层真正硬性必填的是 `input_sha256`；`file`、`artifact_base` 有默认回退（文件名 `user-input`、按 sha+文件名生成 artifact_base），但为避免路径/名称不确定，仍建议一并写。
- `_ref_resolves` 并不接受缩写的 `t0001`：实际 token id 是 `ocr:t0001`，`t0001` 既不在 token 索引中也没有冒号，会变成 `unknown_evidence_ref`；SKILL 只写 `ocr:tNNNN`/`page-NNN` 是对的，`--show-rules` 已按实际写成完整 id。

**代码层面的更准确根因（文档只说“prepare 没有生成”，不够深）**：`_vision_retry_images` 在 `enhance=True` 时本应生成 size-safe zoom，但旧代码只沿长边切条：3650×2626 的条带仍为 912×2626，算出的 `scale=min(2, 2000/2626)=0.76<1.05` 后被 `continue` 丢掉；旋转 90° 后同理。宽高都大于 1000 的大页因此永远拿不到 zoom，也没有 overview，两个大图于是 `vision_unavailable`。1.2.3 对照里没有这两个大图兜底，这也是 1.2.6 更慢的一部分。

## 二、方案取舍

- **采纳 A（首选、低成本）**：在 `docs/SKILL.md` §3 模板后放紧凑的读数提交决策表，直接写明 `source` / `--evidence` / `evidence_refs` / 点号与 certainty 的硬规则；主代理兜底不再需要反读 `reading_submit.py`。
- **采纳 B 的轻量部分**：`reading_submit.py --show-rules` 输出同口径规则（不需要 config 或 reading、不写盘）。不新增 `--dry-run`：提交本身已返回可读的 issues，再增一个入口只会多一轮调用与维护面。
- **采纳 D 并修到根因**：`ocr_job._vision_retry_images` 在 enhance 时给超大页生成 `overview` 缩略全页 + 真正的二维 zoom 网格；用 JPEG(quality=92, subsampling=0；RGBA 在白底合成) 让耗时和体积可接受；每方向 `VISION_ZOOM_MAX_TILES=16` 内按 0.85 步长自适应倍率，1.05 floor 仍超 cap 就只留 overview，不生成残缺网格；仍只在 `launch_vision` 触发的 enhance 轮生成，`prepare` 轻量轮不额外做图；对大页从源头降低 `vision_unavailable`，减少兜底触发。
- **不做 C（build_reading.py 助手）与 E（tokens 分组新格式）**：都能再省一点，但要新增入口/解析推断或改已有协议，风险和维护成本高于收益；本次先解决最直接的规则缺口和超大页候选缺口。
- **保持不变**：reading 的校验语义与所有门禁、OCR/vision 竞速、合并缓存与合并输出、解除合并（`merge_cache.py drop`，清理标记但不做别的删除）、凭据与预授权、运行期 mtime 回拨、静默/不写 Markdown 日志、Bash description 简短、数据脱敏、禁止自动 commit/pull。

## 三、实际改动

- `docs/SKILL.md`：版本改 1.2.7（frontmatter 的三条 description 等按用户指定写“1.2.7 版加快了某些情况下的运行速度。”，英文 `Version 1.2.7 speeds up execution in some situations.`，H1 / version 同步）；§3 在 JSON 模板后新增提交决策表 + 规则摘要（197 行，≤200）；明确“先看此表，不要为查规则读 `reading_submit.py` 源码”。
- `scripts/reading_submit.py`：新增 `reading_rules_text()` 与 `--show-rules`（提前退出，不加载 config、不调用 sync、不写盘）；`--reading` 改为 default=None，在未给 `--show-rules` 时仍用 argparse error 要求提供，校验逻辑零改动。
- `scripts/ocr_job.py`：新增 `VISION_ZOOM_MAX_TILES = 16`；重写 `_vision_retry_images` 的 enhance 分支（双向切块、按上限自适应倍率；floor 1.05；scale 保留阈值放宽到 1.0，避免四舍五入到 1.04987 的整块被丢；overview、JPEG；RGBA 白底合成）；`_vision_request_payload` 的 retry_lines 对 zoom 标出网格 `r?c?`；`VISION_PROMPT` 补“原图 too large 先看 overview，再按需看 zoom（r1c1 起）”指引。超过 `VISION_MAX_SIDE` 的 rotation 候选不再列入（它们只会被 ViewImage 拒绝）；普通页面的 rotation/upscale 行为不变；`VISION_MAX_SIDE=2000` 不动。
- `scripts/test_reading_workflow.py`：新增 `test_reading_submit_rules_and_skill_decision_table`（`--show-rules`、缺 `--reading` 仍报错、SKILL 表词表、`source=vision` 带 evidence 不触发 `point_id_unverified`）。
- `scripts/test_ocr_job_protocol.py`：`test_vision_retry_enhance` 追加宽高都超限的 2600×1800 页面回归（enhance=False 不生成；enhance=True 有 overview+zoom；所有 viewable 候选≤2000；row/col 唯一；四方向 zoom 逻辑面积覆盖全页），并覆盖 3301×3301、3809×3809（cap8 floor）与 RGBA 透明页、overview-only fallback。
- `docs/TEST.md` 覆盖说明补两处；`docs/MEMORY.md` 1.2.7 基线并记录兜底规则、visual retry 约束（1.2.6 的合并缓存/输出条目保留）；`docs/DEPLOYMENT.md`、`docs/BUILD.md`、`scripts/VERSION`、`scripts/install_skill.ps1`、`scripts/upgrade_migrate.py`、声明与相关测试串版本同步到 1.2.7。`docs/TASK_CURRENT_VERSION.md` 旧 1.2.6 账本已原样归档 `logs/TASK-1.2.6.md`。
- 未修改 AGENTS.md、README.md；未 git commit/pull；未生成可视化。

## 四、验证与构建

- 最终全量离线回归 **16/16** 通过（`logs/tests_1.2.7/*.log`，均 exit 0），包含更新后的 `test_ocr_job_protocol.py`、`test_reading_workflow.py`；`test_privacy_audit.py` 与 `test_security_review_regression.py` 也通过。新增覆盖：`--show-rules` 无 config/reading 可运行、缺 `--reading` 仍报错、SKILL 决策表词表、`source=vision` 带 evidence 不触发 `point_id_unverified`、缩写 `t0001` 仅 warning；2600×1800 与 3301×3301/3809×3809（cap8 下）大页的 overview/二维 zoom、1.05 floor 与 1.04987 舍入不丢块、RGBA 白底合成、floor 仍超 cap 时仅 overview。
- `docs/SKILL.md` 197 行（≤200）；全部发行文档无本机路径/用户名。
- 构建：`build/xyocr-skill-1.2.7.zip`，53 个文件，289148 bytes，SHA-256 `1b22c7672697ed27158e2a450bef35dc0d2441917dd78f1644e0e504b495f0c9`；`build/xyocr-skill-1.2.7.manifest.json` 与 `build/SHA256SUMS.txt` 同步。
- 独立验收 `logs/verify_1.2.7_release.py` 通过：zip 无目录项、顶层/深度≤2、≤3 MiB，52 个非 manifest 文件与 manifest 的 path/size/sha256 全匹配，stage 与 zip 一致；含 `reading_submit.py --show-rules`、`VISION_ZOOM_MAX_TILES` 与 1.2.7 版本文案；无 test/logs/visualization/`__pycache__`；无本机用户名、主机名、用户目录路径；7 条数字精度候选均为既有合成示例/常量。
- 本机升级：`build\xyocr\scripts\install_skill.ps1 -SkillDir %USERPROFILE%\.workbuddy\skills\xyocr` 从 1.2.6 升级到 1.2.7，`INSTALL_OK`；安装后 VERSION/SKILL/52 个 manifest 文件逐字节一致，`firstRunState.installVersion=1.2.7` 且 `upgradedFrom=1.2.6`；outputDir/logDir、568 个 objects 文件的集合与 digest 完全不变（合并目录仍在），`logs/verify_install_1.2.7.py` 通过。

## 五、独立复审与修正（仍 1.2.7）

独立只读子代理 `review-127` 审阅最终 diff（中途仅做非强制进度询问）。审阅提出 3 个 must-fix，均已落地并复测：
- `_vision_retry_images` 的 cap 循环把 tscale 降到约 1.044，`scale<1.05` 又丢掉全部 zoom（3508×4961、3307×4677 实测只剩 overview）。改为 floor 1.05，并把保留阈值放到 `scale>=1.0`，同时保留「floor 仍超 cap → 只留 overview」的明确兜底并加回归。
- 1.05 floor 下 1905px 块实际 scale≈1.04987 被 `<1.05` 丢掉（3809×3809 仅 1/4 块）。阈值改为 `<1.0` 后四方向满覆盖；加了 cap=8 的 3809×3809 回归。
- 新增 JPEG 改用 RGBA 页时保存失败（透明 PNG 的 overview/zoom 全被吞）。改为 `jpeg_ready` 将 alpha 合到白底，并加 2600×1800 RGBA 回归。
低风险项也处理：`VISION_ZOOM_MAX_TILES` 8→16（5000×5000、6000×4000 等大页有了 zoom）；把 SKILL §2 的“zoom 条带”改成 overview/zoom 网格并说明超限旋转候选不列出；`--show-rules` 补“带 --evidence 时所有 source 都需 refs”的精确表述；修正 MEMORY 的对应词句；补 overview-only fallback 断言。复审最终结论：无未解决的 must-fix；未改 `reading_submit` 的任何校验逻辑。

## 六、同版本追加：实机第二轮暴露的展示与通知回归（仍 1.2.7）

第二轮实机反馈：没有再看源码，但“思考更多、耗时更长、重复输出两次结果”，且没有按文件/合并组而是把所有结果合成一张大表。复核 15:43 的 WorkBuddy 会话，并与 14:48 会话对照：

- **分组回归**：1.2.7 的第一条最终回复 15469 字，是单张 `序号|点号|X|Y|文件|宗地|页码` 七列总表（宗地/页码列全空，217 个点全局编号）；1.2.6 的回复是 23 个加粗文件名小标题 + 每份自己的四列表（多宗地、多页才在该表加列），每组序号从 1 起。1.2.6 的原文“按文件顺序重排成上面的四列点表”并没有明确要求“按文件分块、禁止文件列”，1.2.7 模型将其理解成按文件排序的总表；这是规则歧义导致的回归。现已把逐文件分表写成硬约束。
- **重复回复**：首张表在 645s 发；23 个 `<task-notification>` 于 646s 到达（23 个后台 `run` 的完成通知）；681s 模型再次发了 9422 字（只剩全局 `序号|点号|X|Y`）的同一张表。原因链：这些 job 的 state 最迟约 157s 已写完成（completed_at），而主代理直到 593s 才调用 `TaskOutput`，所有调用返回 `No task found with ID`（1.2.3 的 21 个 TaskOutput 全成功，1.2.6 的 19 个和本轮的 46 个全失败：只有在本轮早早期读的才拿得到，晚了宿主已清掉记录）。模型把 no-task 当作已消费并发出点表，迟到的通知又将其唤醒；它虽然判断“不应重发表格”，实际仍重发。修复：`SKILL §1 C` 要求 `gate`/`wait-trusted` 返回后先对全部 task 用 `TaskOutput(block=false)` 不阻塞查终态（终态即已消费，running 先放着），**不得用 block=true 等未决 run（会推迟 race_wait，违反先到先得）**；每得到一个 job 的竞速结论并按 §2 处理完后立刻对该 task_id `TaskOutput(block=true)` 到终态。`No task found` 时用 `ocr_job.py status` 确认该 job 已完成再只发一次表；若表已发出才收到通知，严禁重发表格/序号/确认问句（该兜底句随后已按实机反馈删除，见 §七）。
- **耗时与“思考更多”**：1.2.7 首张表 645s，1.2.6 540s，多 105s；但本轮 `prepare-dir` 是 `cache_hits:0, prepared:24`（上一轮 4 hits、20 prepared、19 job），4 份旧缓存结果已不在 objects 里（安装后曾核对 objects 的 568 文件 digest 未变，不能归因于本次代码写入；本轮只能全部重跑）。另外 13 个 vision 子代理平均在转录时间上 220s（1.2.6 为 91s），首张表前 reasoning token 13777（1.2.6 18884）、completion 33488（38943）反而更少——记录不支持“思考内容变多”，更多是缓存丢失/子代理耗时与重复回复造成的感知。子代理 ViewImage 调用 50 次（1.2.6 40 次，候选更多）与推理字符 148225（1.2.6 170373）也未增加。第二轮因此不再改模型/候选代码，只消除规则歧义和重复。
- 本轮还有一个因“第一动作快查”措辞引起的浪费：模型先拿**目录**路径跑了 `wb_cache_lookup.sh`（返回 input file not found），再进 §1b。已在 §0 写明快查只收单个文件，目录直接 §1b `prepare-dir`。

### 第二轮实际改动（保持 1.2.7）

- `docs/SKILL.md`：最终回复与“精简点表”都明确：多文件必须逐文件分表——加粗文件名小标题 + 该文件自己的四列表，序号每份从 1 起；不得把所有点拼成一张总表，不得设/加「文件」列；仍按组内多宗地加宗地列、多页加页码列。§1c 曾收紧为逐成员单图四列表、不得用合并组表（第四轮按实机反馈改为合并组一张表，见 §八；确认仍逐成员 + 合并关系两道）。禁止在答案里补写自己的验算/推理或方法说明（只按原 issue 白话）。§1 C 改为：不得用 block=true 等未决 run（会挡住 race_wait）——gate/wait-trusted 返回后对每个 task 做一次不阻塞的 `TaskOutput(block=false)` 查终态，之后每得到一个 job 的竞速结论并按 §2 处理完后，立即对该 task_id `TaskOutput(block=true, timeout=300000)`；`No task found` 时用 `ocr_job.py status` 确认完成后只发一次表，迟到通知严禁重发点表/序号/确认问句。§1b 末尾同步；§0 补“快查只收单个文件”；§交互约定补“已发过点表后收到通知不重发”。全文 197 行（≤200）。
- `scripts/test_background_notification_contract.py`：断言不阻塞的 gate 查终态、`block=true` 只在竞速结论后、`No task found` 用 status 确认、禁重发点表/序号/确认问句、逐文件分表等新措辞，并断言旧“批量表格发出前”的晚消费文案已不在。
- `scripts/test_security_review_regression.py`：锁定逐文件分表、不得总表、不得「文件」列、每组序号从1起、宗地/页码列、不得用合并组表替代确认（第四轮已按 §八 改为展示合并组表、确认仍分两道）。
- `docs/TEST.md`、`docs/MEMORY.md` 同步描述与不变量；未动 `reading_submit` 校验、OCR/vision 竞速、合并/解除合并、确认/预授权、mtime、版本号及版本说明（仍 1.2.7）。

- 第二轮改动后再次全量离线回归 **16/16** 通过（`logs/tests_1.2.7/*.log`）；`test_background_notification_contract.py`、`test_security_review_regression.py`、`test_privacy_audit.py` 按新契约通过；`docs/SKILL.md` 为 197 行（≤200）。
- 重建：`build/xyocr-skill-1.2.7.zip` 53 个文件、289148 bytes，SHA-256 `1b22c7672697ed27158e2a450bef35dc0d2441917dd78f1644e0e504b495f0c9`；`build/xyocr-skill-1.2.7.manifest.json`／`build/SHA256SUMS.txt` 同步，`logs/verify_1.2.7_release.py` 全部通过（manifest 52 文件一致、stage=zip、≤3 MiB、隐私与敏感词）。
- 已把重建的 1.2.7 再次装到本机并验证：installed 52 manifest 文件与 stage 逐字节一致、SKILL version 1.2.7；安装前后当前 719 个 objects 文件集合与 digest 均不变（`5fb8852f…e298676`），config outputDir/logDir 未变（`logs/verify_install_1.2.7.py` 通过）。安装后再次清理了运行安装器产生的 build stage `__pycache__`，release verify 复跑仍通过。
- 本轮未 commit/pull；未改 `reading_submit.py` 校验、`ocr_job.py` 竞速/tiling、合并与解除合并、确认/预授权、mtime 或版本说明。
- 第二轮独立复审（review-127）确认无遗留 must-fix：修正了“block=true 等未决 run 会破坏 race_wait 先到先得”和“合并组表与 §1c 两道独立确认冲突”两处；随后`No task found` 改回用 status 确认后再发一次表、非竞速路径在落表前确认 task 终态、status 仍 running 时按 §1 B 继续等、并把 193→197 行同步。最终 `test_background_notification_contract.py`、`test_security_review_regression.py`、`test_privacy_audit.py` 均 exit 0；二审无遗留 must-fix。

## 七、同版本第三轮：删除表后收尾句、明确 TaskOutput 不是数据源（仍 1.2.7）

用户实机确认：这一轮没有再重发整张表，但最终确认问句之后又出现了一句「后台任务已结束，以上结果不变。」。用户要求：不要显示这句话；既然前台已读完数据，不应再看后台任务数据；没有变化就不要再发消息，到「请确认是否按以上结果绘制？」为止。

复核 16:20:34 的会话（8.6 分钟，首次表 510s 发出 12010 字，已按 24 个文件分块）确认：510s 发出表后，512s 收到 23 个 `<task-notification>`（对应的 `ocr_job.py run` 后台 shell 完成）；模型在 516s 引用了上一版“至多回一句「后台任务已结束，以上结果不变。」”的许可，517s 发出了这 15 字。TaskOutput 在 463s 才被调用（全部 `No task found`）；**它没有提供任何新坐标，只是 WorkBuddy 宿主 task 的记录查询**。本次 gate 在 145s 返回后，模型没有按 §1 C 立即调用 block=false 的 TaskOutput（新增的步骤未被照做），直到 463s 才调用；但即便失败，`ocr_job.py status` 也已确认全部任务完成，表已可正常发出。

**更改（仍固定 1.2.7）**：
- 从 `SKILL.md` 中彻底删除「后台任务已结束，以上结果不变。」和“至多回一句”的许可；交互约定与 §1 C 改为：表发出后才收到任何 `<task-notification>`/`<teammate-message>`，**不回复任何文字、不调用工具、不重发点表/序号/确认问句，直接结束本轮**；到「请确认是否按以上结果绘制？」为止。`test_background_notification_contract.py` 明确断言这两句旧文案不再存在，并要求“不回复任何文字”“到…为止”。
- §1 C 补一句定义：`TaskOutput` 只是清理 WorkBuddy 对后台 shell 的宿主 task 记录，不是再取一次数据；表内坐标只来自已经通过 `autoread`/`race_wait` 的结果，绝不复述或采用 TaskOutput 的运行输出。
- 把“gate 返回后先对全部 task_id 调 `TaskOutput(block=false)`”直接并入 §1b 的 `trusted_job_ids`/`vision_job_ids` 动作行（标为“先”），不再只留在 §1 C 末尾；不阻塞、仍按竞速先到先得。
- `docs/MEMORY.md`、`docs/TEST.md` 同步；“至多一句”在账本旧段落标明已废，本轮取代。未改代码逻辑与版本说明。

- 第三轮改动后全量离线回归 **16/16** 通过（`logs/tests_1.2.7/*.log`）；`test_background_notification_contract.py` 另断言 SKILL 不再出现「后台任务已结束」字样、要求“不回复任何文字”“到「请确认是否按以上结果绘制？」为止”、说明 TaskOutput 不是数据源、gate 动作行包含 block=false 复查；privacy/security 仍通过；`docs/SKILL.md` 197 行（≤200）。
- 第三轮重建：`build/xyocr-skill-1.2.7.zip` 53 个文件、289148 bytes，SHA-256 `1b22c7672697ed27158e2a450bef35dc0d2441917dd78f1644e0e504b495f0c9`；manifest、SHA256SUMS 与 `logs/verify_1.2.7_release.py` 通过。
- 已本机重装第三轮 1.2.7（`INSTALL_OK`，52 manifest 文件 match，`verify_install_1.2.7.py` 通过）；安装前后 718 个 objects 文件 digest `833838ca…3e4d` 不变，config 未变；安装后再清 stage `__pycache__`。未 commit/pull。

## 八、同版本第四轮：合并组的待复核表恢复 1.2.6 的合并展示（仍 1.2.7）

用户看 16:35:16 的实机会话：先说“把前两张图合并为1个用地，我再复核下”，模型在 684s 调 `merge_cache.py save` 成功（返回 `needs_confirmation:true`），699s 的待复核回复仍是两个文件各自一张表（18 点 / 2 宗地，两张表分别以两个文件名作标题），表下才问合并关系。用户指出这与 1.2.6 的预期行为不符。

对照 1.2.6 的 12:03:20 实机会话：收到合并要求后，先问「已识别 8 个点 / 2 宗地，请确认是否按以下结果绘制？」；点表是**一张** `| 序号 | 宗地 | 点号 | X | Y |`，`宗地` 列依次为 `图1`、`图2`，序号 1..8 组内连续，表后再单独列“两张图已按以下顺序记为同一用地：1. …；2. …。”和合并确认问句。它没有把该组拆回两张单图表，也没有用 `build_merged_document` 的临时视图（该视图没有 review_token；本轮实测它会因两图坐标本非同一宗地而给出 duplicate_point_id/self-intersects 的 blocking，不能拿来作可确认表）。

**根因**：上一轮为回应对“合并组表”的误解，把分组规则写成绝对“多文件必须逐文件分表”，还写了“§1c 先逐成员单图四列表”“不得用合并组表替代单图确认”。这把**展示方式**和**确认归属**混在了一起：展示可以用一张合并组表，确认仍必须分别落到每个成员的 review_token 上。

**更改（仍 1.2.7，只改 SKILL/契约测试/文档，不改代码逻辑）**：
- `SKILL.md` 的最终回复与精简点表增加 §1c 例外：**合并组待复核表（1.2.6 设计）**——用户明确要求合并（或本轮命中已有合并记录）的组，按合并顺序用**一张合并组表**，表头 `| 序号 | 宗地 | 点号 | X | Y |`（多页再加页码），序号组内连续 1..N，`宗地`列写 `图1`、`图2`…（下方按顺序列文件名）；不得拆回多张单图表。未合并文件仍逐文件分表；首句的 N 个点/N 宗地仍按成员单图合计。
- 新增的该条款同时保留原确认门：表后先问「请确认是否按以上结果绘制？」，再另起一段列顺序并问合并问句；两问是**两道独立确认**，用户确认后仍按每个成员各自 `review_token` 调 `confirm_result`，再 `merge_cache.py confirm`；不创建合并 token，不拿 `build_merged_document` 临时视图当可确认结果。
- `scripts/test_security_review_regression.py` 改为断言“合并组待复核表（1.2.6 设计）”“一张合并组表”“不得拆回多张单图表”“序号组内连续 1..N”“两道独立确认”，不再要求“不得用合并组表替代单图确认”；`docs/MEMORY.md`、`docs/TEST.md` 同步。

- 第四轮全量离线回归 **16/16** 通过（`logs/tests_1.2.7/*.log`）；`test_security_review_regression.py` 已改为断言“合并组待复核表（1.2.6 设计）”“一张合并组表”“不得拆回多张单图表”“序号组内连续 1..N”“两道独立确认”；`test_merge_cache.py`、`test_merge_output.py` 与 privacy/background 契约均通过；`docs/SKILL.md` 197 行（≤200）。
- 第四轮重建：`build/xyocr-skill-1.2.7.zip` 53 个文件、289148 bytes，SHA-256 `1b22c7672697ed27158e2a450bef35dc0d2441917dd78f1644e0e504b495f0c9`；manifest、SHA256SUMS 与 `logs/verify_1.2.7_release.py` 全部通过。
- 已本机重装第四轮 1.2.7（`INSTALL_OK`，`verify_install_1.2.7.py` 通过）：安装前后 719 个 objects 文件 digest `4515cc3f…de199` 不变，config 未变；安装后清 stage `__pycache__`。未 commit/pull。

## 九、同版本第五轮：合并组高亮与分阶段确认、预授权拦截误报（仍 1.2.7）

用户查看最近两次会话并提出两点：
- **（1）安全拦截**：用户贴出 WorkBuddy「拦截 Skill 返回的可疑内容？AI 安全防护」命中片段，正是旧 SKILL 交互约定的「用户本轮开头已明确预授权…提交时加 `--preauthorize-ready --preauthorize-note '<用户原话>'`」。两段最近会话的 JSONL 中没有安全提示原文（它不写入会话转录）；确认该示例句确实出现在安装的 SKILL 和运行期提示 `review_result.py`、`draw_dwg.py` 中，且当时的实际用户消息并未给出预授权。该措辞会被工具内容注入防护读成“Skill 替用户作授权”。
- **（2）合并后的单图上传**：16:54:07 会话中，用户先上传两张图并说“合成一个用地”，模型已按第四轮规则显示一张合并组表；16:55:56 会话中，用户只上传已有合并组的一张图（`5811007a…`，合并组为 79735214… + 982143808…），模型在 66s 只显示这一张的 4 点单表，先问“请确认是否按以上结果绘制？”再问“此前合并关系是否仍按以上顺序？”。用户 95s 要求“展示合并后的坐标表”，123s 才出现 8 点的合并表，但首句仍带旧绘制问句、没有高亮本次上传，仍把确认与绘制混在一起；138s 用户说“取消合并，确认本图坐标”后，模型 drop、确认并尝试只绘制本图。

**第五轮更改（仍 1.2.7，不改版本说明；未提交）**：
- 安全措辞：`SKILL.md` 交互约定与 §3 去掉「用户本轮开头已明确预授权」及具体示例句的断言，改为“当前对话没有用户自己明确作出的免确认授权时，不得使用预授权选项；技能示例和模型推测都不算授权”。`review_result.py` 的两处旧预授权/旧绘制问句提示与 `draw_dwg.py` 的确认错误 hint 同步改成记录性、条件式措辞，不声称用户已授权。
- 合并组展示：`check` 的 `matches` 非空即必须展示**整张**合并组表，即使本轮只上传一张、`missing_inputs` 非空；不得只发本次单图表。未上传但缓存可用的成员从 `matches[].order[].saved_to` 取点；各成员未决 issue 按原 message 逐条白话列出并标图号。**本次上传成员整行加粗，`宗地`格写 `**图1（本次）**`；其余正常字重。** 缺缓存时统一为：本轮已上传的图按 §1A 重识别，未上传的图说明缺哪张并请用户提供；补全前不编造、不绘制。
- 确认话术与绘制门：合并组回复首句改为「已识别 N 个点 / N 宗地，以下为合并组待确认结果。」，表后**分两段**问「请确认单图结果是否正确。」与「请确认合并关系是否正确。」，**合并组不得再问「请确认是否按以上结果绘制？」**；两问是两道独立确认，任一项未明确确认前不得绘制。两项确认后分两支：**新合并**（尚无 merge_id）先逐成员 `confirm_result`，再 `merge_cache.py save`（写入即关系确认，不另调 confirm），然后 `draw_dwg.py --merge-id`；**已有合并**逐成员 `confirm_result` 后 `merge_cache.py confirm`，再 `draw_dwg.py --merge-id`。新合并确认前不得 save；预授权只免单图确认、不免合并关系确认。仅确认单图不等于解除合并，不得 drop/绘制；用户明确说“只绘制这一张/只画本图，不合并”或同时说“取消合并，确认本图坐标”时，有 merge_id 先 drop（新合并未 save 就无需 drop），再只确认并绘制当前单图；只取消合并却未确认单图结果时不绘制。
- 文档与契约：`docs/MEMORY.md`、`docs/TEST.md` 与 `test_security_review_regression.py`、`test_background_notification_contract.py`、`test_merge_cache.py` 同步；security 测试锁定旧触发句不在 SKILL/review_result/draw_dwg、预授权只能由用户实际消息触发，并锁定合并组整行加粗、两段确认、不得复用合并前绘制问句、只画本图的 drop 规则。`docs/SKILL.md` 197 行（≤200）。

- 第五轮全量离线回归 **16/16** 通过（`logs/tests_1.2.7/*.log`）；新增/更新的断言覆盖预授权触发词清除、合并组整行加粗、两问分阶段、新合并确认前不得 save、新合并 confirm_result → save → draw 门、旧合并 confirm 路径。`test_merge_output.py` 新增行为测试 `test_confirm_before_new_merge_save`（先确认成员，再 save 新合并，`require_confirmed=True` 的合并视图通过）；`docs/SKILL.md` 197 行（≤200）。
- 第五轮重建：`build/xyocr-skill-1.2.7.zip` 53 个文件、289148 bytes，SHA-256 `1b22c7672697ed27158e2a450bef35dc0d2441917dd78f1644e0e504b495f0c9`；`logs/verify_1.2.7_release.py` 全部通过。
- 已本机重装第五轮 1.2.7（`INSTALL_OK`，`verify_install_1.2.7.py` 通过）；安装前后当前 42 个 objects 文件 digest `f2721b2517cc36676797d35e142fe4703efa55c108c66319eac3b19cff3c96ee` 不变（本轮安装未改 objects），config 未变；清理 stage `__pycache__`。
- 独立复审 `review-127` 最终结论无遗留 must-fix；其本轮提出的 3 个 must-fix（缺缓存口径矛盾、§1c 列表结构、新合并漏 confirm_result）均已修复并复测。低优先建议中已采纳：统一 preauth 时间用语为「本轮消息」、让 review_result 所有门禁服从 SKILL 的合并场景、补 confirm-before-save 行为测试；仅 build-stage 可视化模板未改（不入发行包）。
- 本轮未 commit/pull；版本仍 1.2.7，版本说明未改。

## 十、追认边界：合并/解除合并/合并制表/绘制仍仅图像（仅补测试，仍 1.2.7）

用户确认“1.2.6 时的目标就是只针对图像输入”。复核实现：`merge_cache.save_merge` 要求每项 `effective_input_type == 'image'`，PDF/未知类型直接拒绝（现有测试已覆盖 image+PDF 混合 save 被拒）；`check_inputs` 只扫描和加入 `input_type == 'image'` 的候选，PDF 不会进入 `matches` 的成员或 `new_inputs`；`register_current` 的合并标记只会随既有图像成员传播，写入 `merges/` 的 marker 也只来自被 save 接受的图像；`drop_merge` 只按合并记录的图像成员清索引，不会碰 PDF 的单图缓存。

输出端：`export_coords.py` 与 `draw_dwg.py` 只有显式 `--merge-id` 才走 `build_merged_document`；普通 PDF 的 `--input` 确认/导出/绘制路径不变，`--merge-id` 只能引用已经存在且仅由图像构成的合并记录。最终展示：PDF 不产生合并提示或合并组；SKILL §1c 标题和条件均写明仅图像。

补充 `test_merge_cache.py::test_pdf_isolated_from_image_merge`：拒收 image+PDF 的 save；PDF 单独 check 无合并历史；image+image+PDF 混合 check 不把 PDF 加入成员或 new_inputs；PDF lookup 不出现 `merge_cache`；删除图像合并前后 PDF 的结果 JSON 与 current 索引逐字节不变、无合并标记。另同步 `docs/TEST.md`。未改运行时逻辑，未改变已构建的 1.2.7 包。

补测后全量离线回归 **16/16** 通过（`logs/tests_1.2.7/*.log`）；本轮只新增测试与文档，未改运行时代码或已安装发行包。
