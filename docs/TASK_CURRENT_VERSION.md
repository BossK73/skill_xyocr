# xyocr 1.2.5 审阅与修复记录

> 本文是当前版本的审阅、决定、改动与验收账本，仅供构建阶段使用，不进入发行包。运行规范以 `SKILL.md`、代码和回归测试为准。1.2.4 的账本已脱敏归档到 `logs/TASK-1.2.4.md`。

状态：按用户反馈精简最终确认回复；离线单测 14/14 通过并已构建，已用安装器把本机已安装的 xyocr 从 1.2.4 升级到 1.2.5。未重新做实机对话复测。

## 一、来源与结论

用户反馈：末尾不要显示 review token，只要求用户确认就可以；写太详细用户看不懂。

- **原因**：1.2.4 的 `docs/SKILL.md` 要求「最终回复」整段原样转发 `--show-review` 的原始表格。该输出为复核用途，含源文件、结果文件路径、来源、revision、OCR 路径、状态、门禁和末尾 `REVIEW_TOKEN=` 行；还有 source、certainty 等内部列。主代理照此转发，用户看到大量内部字段。
- **判断**：脚本的 `--show-review` 输出不变——主代理还要靠其中的 saved_to、review_token、issues 完成确认、更正和绘图；只改给终端用户看的最终回复契约，由主代理从完整表格中取点号和坐标值，重排成精简点表。

## 二、1.2.5 的改动

- `docs/SKILL.md` 交互约定：最终回复第一句「已识别 N 个点 / N 宗地，请确认是否按以下结果绘制？」，空一行后只列「序号 | 点号 | X | Y」四列点表（多宗地加「宗地」列，多页加「页码」列）；有未决 issue 时在表后按原 message 用白话逐条说明（页码写「第 N 页」）；末尾只问「请确认是否按以上结果绘制？」。**不得显示 `REVIEW_TOKEN=` 行或 token 值**，也不显示 saved_to、文件路径、revision、source、certainty、状态、门禁、issue_id、kind、blocking 等内部字段；不整段粘贴 `--show-review` 原文。点号和坐标照原表逐字抄，不改数。§4 引用该模板。
- `scripts/test_security_review_regression.py`：新增 1.2.5 最终回复契约断言：四列点表、确认问句、禁止显示 REVIEW_TOKEN、不整段转发 `--show-review` 原文；锁回旧文案或删掉新约束会失败。
- `docs/TEST.md`：同步该回归覆盖说明。
- `docs/MEMORY.md`：补记最终回复不变量，版本基线改为 1.2.5。
- 版本号统一到 1.2.5：SKILL frontmatter/H1 与三条 description、DEPLOYMENT、TEST、BUILD、MEMORY、VERSION、install_skill.ps1、upgrade_migrate.py、THIRD_PARTY_NOTICES、相关测试字符串。可视化仍为 1.2.4 的只读快照，本轮未要求生成，不进入发行包。
- 1.2.4 账本归档到 `logs/TASK-1.2.4.md`。

## 三、验证与构建（1.2.5）

- `test_security_review_regression.py` 通过：新最终回复契约存在，旧「原表整段原样转发」已删；版本元数据为 1.2.5。
- 离线回归 14/14 EXIT=0，日志 `logs/tests_1.2.5/*.log`。首轮 `test_upgrade_compat.py` 因编辑后 `install_skill.ps1` 的 UTF-8 BOM 丢失而失败；写回 BOM 后重跑 14/14 通过。
- 构建：`build/xyocr-skill-1.2.5.zip`，51 个文件，270521 bytes，SHA-256 `bb52ececd7e9f06cf3783147715061622c9de96d3f6e3867ba66fb644fa8b782`；`build/xyocr-skill-1.2.5.manifest.json` 与 `build/SHA256SUMS.txt` 同步。`logs/verify_1.2.5_release.py` 验收通过：zip 无目录项、顶层与发行结构一致、深度≤2、≤3 MiB；50 个非 manifest 文件与 `scripts/install_manifest.json` 的 path/size/sha256 全匹配；stage 与 zip 一致；无 test/logs/visualization/__pycache__；无用户名、主机名或用户目录路径（7 条数字精度候选均为既有合成示例/常量）。
- 本机升级：安装器已把 `%USERPROFILE%\.workbuddy\skills\xyocr` 从 1.2.4 升到 1.2.5（`INSTALL_OK`）；已核对安装版 `scripts/VERSION`=1.2.5、`SKILL.md` 含新回复契约，`config.json` 的 outputDir/logDir/pythonExe/modelDir 保留。本轮未重跑实机对话。
## 四、同版本文案微调：确认步骤 description 精简（仍 1.2.5）

- 用户要求把 §1A 的 Bash `description` 从“先查识别缓存（命中直接回表）”改为“查找缓存，若有命中直接引用”；把 §0 快查 miss 后改写为“准备页图并创建识别任务（缓存已查过）”改为“未命中缓存，准备识别”，并要求先判断可行性。
- 判断：两条 `description` 只是主代理填的 WorkBuddy 界面文字，不进脚本参数、不参与结果缓存/key/状态判定。是否查缓存只由 `--skip-cache-lookup` 决定，命中是否给表只由 `--show-review` 决定；改字不改任何运行机制。新说法与实际流程一致：§1A 先查 result lookup，命中直接引用；§0 快查已 miss 才带 `--skip-cache-lookup`，此时不再重复查，准备识别。
- 同步扫了一遍 SKILL：明确规定的 Bash `description` 只有上述两处；把相邻仍用旧术语的“先查识别缓存”“命中直接回表”也改成“查找缓存”“命中就用已有结果”，并加一条通则：其他 Bash 的 `description` 只写用户看得懂的一句白话（不写 § 号、脚本名、参数或内部术语）。未改脚本逻辑。
- 契约测试 `test_ocr_job_protocol.py` 锁定两条新文案、新通则，断言两条旧文案不在 SKILL.md。
- 验证：离线回归 14/14 EXIT=0（日志覆盖 `logs/tests_1.2.5/*.log`）；重新构建同版本 1.2.5 zip（51 文件、270521 bytes、SHA-256 `bb52ececd7e9f06cf3783147715061622c9de96d3f6e3867ba66fb644fa8b782`），zip/stage/manifest 校验通过（`logs/verify_1.2.5_release.py`）。
- 版本号保持 1.2.5；`docs/VISUAL_CURRENT_VERSION.md` 的可视化快照仍为 1.2.4 的旧记录（本轮未要求重生成可视化，不进发行包）。
## 五、版本说明统一（仍 1.2.5）

- 用户指定版本说明改为“1.2.5 版简化模型回复，改善用户体验。”：`docs/SKILL.md` 的 `description`、`description_zh` 按原话替换；`description_en` 同步为“Version 1.2.5 simplifies model replies and improves user experience.”
- 仅版本说明文字变化，无逻辑变化；重新构建同版本 1.2.5 zip（51 文件、270521 bytes、SHA-256 `bb52ececd7e9f06cf3783147715061622c9de96d3f6e3867ba66fb644fa8b782`），zip/stage/manifest 校验通过。
- 离线元数据/隐私回归通过；已重新安装同版本 1.2.5 到本机已安装技能目录。
