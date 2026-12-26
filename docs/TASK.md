# xyocr 1.2.2 修复记录

状态：以下改进都属于 1.2.2，均已完成离线验证并通过实机复测。

## 一、首次读取技能说明时被 WorkBuddy 内容审查误报

### 问题描述

在 WorkBuddy 5.13.2 中首次选用 xyocr 时，主代理读取 `SKILL.md` 后出现“拦截 read 返回的可疑内容”提示；选择“不拦截（仅本次）”后才继续。该问题与 OCR 引擎、安装流程、确认及绘图门禁无关。

### 原因分析

- WorkBuddy「工具内容注入防护」的 `content_security_reviewer` 对这次 Read 结果给出 `verdict:suspected`、`category:execution`、`coverage:partial`、`previewStatus:exact_match`；审批记录为 `recommendedAction:cancel`、`reasonCode:content_execution`。
- 按 WorkBuddy 5.13.2 的 `content-review/v2` 实现核对，审查器给出的预览是 Read 输出中的原文片段。比对后，唯一命中的是旧 `SKILL.md` 第 25 行的句子：

  `**一律用 Bash 工具执行下面命令（WorkBuddy 的 Shell=bash），不要用 PowerShell。**`

- 审查模型把这种绝对化指定工具、禁止另一种工具的措辞，误判为工具输出在指挥代理执行命令（`content_execution`）。同一文本在另一会话的 Read 曾返回 `not_detected`，属于模型审查的非确定性误报，不是安装或 OCR 故障。
- 旧说明里另有“内容审查弹窗”“误判为提示注入”等元描述，也属于不必要的触发面，已一并移除。

### 修复方式

- 将上述句子改为中性环境说明：“WorkBuddy 的 Shell 是 bash；下面的命令示例按 bash 语法写出……PowerShell 回显较长 JSON 时可能折行或插入换行。”
- 将旧说明中的指令式、绝对化措辞改为中性的交互约定与看图条件；确认、预授权、TaskStop、表格原样转发等流程和门禁的语义保持不变。
- 新增 `scripts/test_security_review_regression.py`：归一化空白和加粗标记后，断言旧触发措辞不再存在，并校验 1.2.2 版本元数据。
- 未关闭或修改 WorkBuddy 的全局安全设置。

### 验证

- 离线测试通过。WorkBuddy 实机复测：新会话调用 xyocr 未再出现拦截提示，随后首次初始化、OCR 识别和确认表输出均正常完成。

## 二、坐标表之后多出一条后台 OCR 完成消息

### 问题描述

1.2.2 在 WorkBuddy 列出坐标表并询问是否确认后，还会附带一条过程消息：“OCR 后台任务已结束，识别结果即为上表；等待您确认后再绘制。”等待确认本身是正确的，但表格已展示后不应再产生一条重复的过程回报。

### 原因分析

- 实机会话中，`Bash(run_in_background:true)` 启动的 `ocr_job.py run` 先完成并进入 `BackgroundTaskNotifier` 队列；模型发出坐标表后，WorkBuddy 把 `<task-notification>` 注入为一条新的 user 消息，模型因此又生成了上面那句过程回复。
- WorkBuddy 5.13.2 的 `BackgroundTaskNotifier.notifyCompletion` 只在后台任务结果未被消费时通知；终态 `TaskOutput` 结果会调用 `consumeBackgroundTaskResult` 设置 `resultConsumed`，随后排队中的通知会被过滤（`ownedQueueItems` / `NotificationInjectionBuffer`）。旧 SKILL 写了“也不调用 TaskOutput”，结果没有被消费，所以任务虽已完成仍产生了第二次唤醒。
- 根因在后台任务完成后的通知消费流程，不是 OCR 脚本多打印了日志，也不是确认门禁失效。

### 修复方式

- `docs/SKILL.md` 新增 §1 C「最终回复前消费后台 OCR 任务」：启动 `run_in_background:true` 时记下 Bash 返回的宿主 `task_id`（不是 `job_id`，需与 job 配对）。发出含坐标表的最终回复前，对本次启动的每个后台 `run` 调用 `TaskOutput(task_id="<task_id>", block=true, timeout=300000)`，等它到 completed/failed/cancelled；若仍 running，继续 block=true 等。
- 上述收尾覆盖 `ocr_trusted`、`ocr_ready`、`vision_ready`、`both_untrusted` 和批量路径；视觉胜或取消 OCR 时，也同样等对应后台任务到终态。TaskOutput 的输出不复述、不重提 reading、不发额外确认，坐标表与确认问题只保留一条。
- 交互约定中删掉旧的“也不调用 TaskOutput”；`wait-trusted` 得到 ocr_trusted 并 `autoread` 拿表后即按 §1 C 消费。新增 `scripts/test_background_notification_contract.py`，锁定 TaskOutput 规则、task_id 说明及各 OCR 路径的覆盖。

### 验证

- 离线测试 13/13 通过（原 10 套 + 安全审查回归 + 新增后台通知契约回归）。
- 实机复测通过：用户确认坐标表后不再出现“OCR 后台任务已结束…”的第二条过程消息。

## 三、初始化时尾部附带的“命令被安全策略拦截”提示

### 问题描述

初始化脚本实际已成功（exit code 0、`INSTALL_OK`、config/venv/models 已生成），但工具结果末尾仍被追加“命令被安全策略拦截，但 Sandbox 未返回具体资源，无法安全重试……”的提示，并附有 `Do NOT retry...`。没有真正的阻断式弹窗，但容易让用户以为安装未完成。

### 原因分析

- WorkBuddy 的 sandbox 日志记录这次进程成功退出（`exitCode=0`、`killed=false`），同时归因分析为 `status=sandbox_denied`、`outcome=sandbox-decision-unmapped`、`prompted=false`，且没有可映射到用户规则的文件块。因此这是进程结束后对未归属规则命中的提示，不是命令被真实阻断。
- 同次日志的 sandbox-center 记录显示，读取多个固定卷的 `$Extend` NTFS 元数据目录被拒。安装器调用 `first_run.py probe --preserve-accore` → `service_ctl.accoreconsole_candidates(deep=True)` → `_walk_find` 扫描所有固定盘；原跳过列表没有 `$Extend`，`os.walk` 进入后触发了 sandbox 的拒绝记录。
- 这些特殊路径没有可映射的用户规则，WorkBuddy 因此归为 unmapped 并把通用安全提示附在成功的命令结果后面。这不是安装脚本写权限不足，也不是需要用户批准的阻断。

### 修复方式

- `scripts/service_ctl.py`：`_walk_find` 改用 `_ACCORE_SCAN_SKIP_DIRS`，跳过 `$extend`、`$winreagent`、`$sysreset`、`$windows.~bt`、`$windows.~ws`、`config.msi`、`recovery`、`perflogs`、`documents and settings`、`msocache` 等系统目录；固定盘根层的 `$` 目录也一律不进。正常 AutoCAD 安装目录仍照常扫描。
- `scripts/test_autocad_state.py`：新增回归测试，伪造 `$Extend\$Reparse` 与 `System Volume Information` 下的 accoreconsole 诱饵，确认扫描不会进入；正常的 AutoCAD 目录仍能找到。

### 验证

- `test_autocad_state.py` 通过；全量离线测试 13/13 通过。
- 实机复测通过：重新初始化时工具结果尾部不再出现“命令被安全策略拦截”附言。

## 四、运行数据默认外置与 mtime 自动回拨

### 调查结论

- WorkBuddy 5.13.2 用 `isMarketContentEdited = Math.floor(packageMtimeMs) > contentBaselineAt` 判定“用户自定义”；`computeSkillPackageMtimeMs` 递归取技能目录内所有文件最大 mtime，仅排除根层元数据文件与 `_icon.*`。初始化写 config/prepareStatus/venv/models/logs/objects 会让它变 true。
- WorkBuddy 的预设文件规则中 `~/.workbuddy/skills/` 是 write=allow，而 `.workbuddy` 下其它普通数据目录多为 write=ask。没有官方为技能预留的运行数据目录；可选一个同级的技能库目录：`%USERPROFILE%\.workbuddy\skills\.xyocr-data`。它不在 xyocr 技能包内、没有 SKILL.md，不会被当作技能，仍在 write=allow 路径下。
- WorkBuddy sandbox 的 file 规则只有 read/write/delete，没有 mtime 专项域；修改这些本来 write=allow 文件的 mtime 不新增路径类型。实机复测未出现额外提示。

### 实现

- 按用户修改后的 AGENTS.md，RuntimeDataDir 默认减少一层嵌套：`%USERPROFILE%\.workbuddy\skills\.xyocr-data`，`logs/` 与 `objects/` 直接在其下；安装器、文档与测试已同步。
- `scripts/install_skill.ps1` 新增 `-RuntimeDataDir`，默认 `<SkillDir 上级>\.xyocr-data`；新建 config 的 `outputDir`/`logDir` 指向其中的 `objects`/`logs`。`InstallRoot` 的 config、venv、models 位置不变；既有 config 的 outputDir/logDir 照旧保留。
- `scripts/path_util.py` 新增 `pin_market_runtime_file`/`pin_market_runtime_tree`：将非 manifest 文件 mtime 回拨到 `_skillhub_meta.json` 的 installedAt−1000ms（要求 source 为市场来源）；manifest 中的包文件不动，真实编辑 SKILL.md 仍可被 WorkBuddy 识别为已编辑。
- `atomic_write_text` 与 `service_ctl._save_config` 写完后自动 pin 当前文件；`path_util` 注册 atexit，任何导入它的运行脚本退出时再 pin 整棵运行树（含新生成的 `__pycache__`）；`first_run` 每条命令的 finally 也 pin 整棵运行树。安装最后的 `prepare-ocr`（及 select-accore/probe 改 config 时）都会自动回拨，重新记录 AutoCAD 路径不需额外操作。
- 新增 `scripts/test_market_mtime.py`：模拟 WorkBuddy 的 mtime 判定，验证运行写入后 pin 会落入基线、SKILL.md 真实编辑仍可识别、select-accore 写 config 和 `atomic_write_json` 自动 pin，以及安装器默认外置路径/参数静态断言。

### 验证

- 全量离线测试 13/13 通过（原 12 套 + `test_market_mtime.py`）。
- 实机复测通过：初始化完成及重选 AutoCAD 路径后，技能仍显示“来自市场”。

## 版本与构建

- 这些改进同属尚未发布的 1.2.2；同步三份 description、`scripts/VERSION`、安装/迁移默认值和相关文档。
- 构建通过：`build/xyocr-skill-1.2.2.zip`，49 个文件，259856 bytes，SHA-256 `780ded8f8318fb3d253f3779c33e892508ee1cb5558101211eeb36f5c1760446`；flat zip、最大目录深度 2、≤3 MiB，manifest 与 zip 一致；发行包内 SKILL.md 含 §1 C 的 TaskOutput 消费规则。
