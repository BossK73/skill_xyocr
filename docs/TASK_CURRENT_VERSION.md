# xyocr 1.2.4 审阅与修复记录

> 本文是当前版本的审阅、决定、改动与验收账本，仅供构建阶段使用，不进入发行包。运行规范以 `SKILL.md`、代码和回归测试为准。1.2.3 的账本已脱敏归档到 `logs/TASK-1.2.3.md`。

状态：对 1.2.3 可视化文末 8 条待确认行为已完成原因定位、判断与处理；1.2.4 的离线单测 14/14 通过并已构建、校验。未执行本机安装与实机 AutoCAD / OCR / WorkBuddy 复测。

## 一、来源与结论

来源：`build/visualization/1.2.3/xyocr-flowchart.html` 的“对照源码：8 个值得确认的当前行为细节”。逐条先定位根因，再判断是否值得改。

| # | 1.2.3 的行为 | 根因 | 判断 | 1.2.4 处理 |
|---:|---|---|---|---|
| 01 | §0c 的“若命中→§4”在 `--skip-cache-lookup` 下走不到 | §0c 的 prepare 加了 skip flag 后，未删掉旧命中句；skip 时 `cmd_prepare` 不调 `lookup`，`main` 也只在 cache_hit 时打印表 | **值得改**（文档漂移） | 删除死句；写明直接得到 job JSON；契约断言 |
| 02 | `--vision-first` 只是 JSON 标记 | `ocr_job.main` 只设 `vision_first:true`；创建子代理/不 run 是 SKILL 的主代理编排 | 不改（编排契约） | SKILL 写明它只回标记、不创建子代理 |
| 03 | `record_preauthorization` 不查未决 issue，`preauthorization_allows` 查 | record 记用户原话审计；allows 是免确认判定 | 不改（职责分离） | 保留，不加 record 早拒 |
| 04 | `draw_dwg` 先写确认回执再做筛选校验；还重复确认一次 | token 通过就 `confirm_result`；`confirm_result` 每次都新增回执并更新时间 | **值得改**（副作用顺序 + 幂等） | 确认回执后置到全部校验后；同 revision+token 幂等；测试 |
| 05 | FILEDIA 两次恢复失败：ok:false 但 DWG/DXF 保留 | 文件移入交付目录后 `success=true`，finally 不删；随后 ok 被改 false | 不删文件 **值得改进** 状态可读性 | 新增 `artifacts_written:true`；SKILL 写清告知用户检查 FILEDIA=1；测试 |
| 06 | `export_coords` 不看 current revision 和确认回执 | 直接读任意 result JSON；`--parcel` 只在内存 select_subset | 不改（只读导出旁路） | SKILL 注明不校验 current/确认、通常传当前 saved_to |
| 07 | `--skip-cache-lookup` 只跳 result lookup；by_key/evidence 仍复用；`--force` 不打断 live worker | skip 只包住 lookup 调用；by_key/evidence 路径不依赖 flag；live pid 分支先 return | 不改（缓存边界/不双跑） | SKILL 写明边界；测试已有 spy |
| 08 | 模型被删但三标志全 true 时先 §1A prepare → ocr_ready:false → 缺依赖快路 | lookup 只回三个标志，`hostProbeDone` 不因模型/依赖被删变 false；`probe_readiness` 返回 imageReady=false | 不改（有正确路径） | SKILL 写明这是已初始化缺依赖路径、不跑 BootstrapOnly |

### 01 文案落差（已改）

- **原因**：1.2.3 第十二节给 §0c 的 prepare 加了 `--skip-cache-lookup`；`cmd_prepare` 只有 `not args.force and not args.skip_cache_lookup` 才调用 `lookup()`，`main` 只有 `out.cache_hit` 才打印复核表。旧句“若命中→§4+后台补装”永远走不到。
- **判断**：值得改；会影响主代理等待不会出现的命中表，但不影响运行时正确性。
- **改进步骤**：① `docs/SKILL.md` §0c 第 2 步删掉“若命中→§4+后台补装”，改成“这个 `--skip-cache-lookup` 调用不会返回命中表，直接得到 `vision_first:true` 的 job JSON”；② §1A 补上 `--skip-cache-lookup` 只跳过 result lookup、by_key/evidence 仍可能复用；③ `test_ocr_job_protocol.py` 增加旧句不存在（`若命中→§4`）与新契约词的断言。`ocr_job.py` 行为未改。

### 02 `--vision-first` 标记（保留）

- **原因**：`ocr_job.main` 在未命中时给 out 加 `vision_first=true`；不创建子代理、不启动 OCR、不写 state。真正执行“不 run/wait-trusted、直接建 Viewimage 并 race_wait”的是 SKILL §0c/§1A 的主代理编排；子代理调度属于宿主层，脚本不能替代。
- **判断**：不改代码；把语义写进 SKILL：`--vision-first` 只回这个标记，不创建子代理、不启动 OCR。
- **验证**：`test_ocr_job_protocol.py` 锁定“只回这个标记”的契约词。

### 03 预授权两段判定（保留）

- **原因**：`record_preauthorization` 只验 input_sha256、current revision，然后写 `preauthorize_ready=true` 与回执；`preauthorization_allows` 另外要求 `open_issues(doc)` 为空，且 sha/scope/revision/token/receipt 全匹配。有未决 warning/blocking 时“有预授权回执”不等于“当前可免确认”。
- **判断**：不改 record 去拒绝未决 issue。用户原话授权即使本轮有存疑也要留审计；有 issue 仍逐条确认，是否豁免只由 `preauthorization_allows` 判定。现有 `test_reading_workflow.py` 已断言未决 issue（含 warning）时 allows=false。

### 04 draw_dwg 确认回执顺序与重复确认（已改）

- **原因**：1.2.3 的 `draw_dwg` 在 token/current 通过后立即 `confirm_result`，之后才做 `--parcel` 唯一匹配、`--order`、`build_groups` 与资产检查；这些后续失败也会留下 confirmation 回执并更新 confirmed 索引。若已先跑 `confirm_result.py`，draw 内会再写一份回执并改 `confirmed_at`。
- **判断**：值得改。有副作用的确认写入应放在请求/结果校验之后；同一确认应可重入幂等。
- **改进步骤**：① `scripts/draw_dwg.py` 把内部 `confirm_result` 调用移到 `_parse_order_filter`、`--parcel` 唯一匹配、`build_groups`（≥3、去重）与资产存在检查之后；前置失败返回 ok:false，不写新回执、不建 confirmed 索引。② `scripts/result_store.py::confirm_result` 对同一 current revision+review_token 幂等：若 `doc.confirmation` 与其回执文件一致，返回原回执和原 `confirmed_at`（只刷新 confirmed 索引），不新增 confirmation 文件。③ `docs/SKILL.md` §5 同步。④ 新增 `scripts/test_draw_confirmation_contract.py`：无效 `--parcel`/`--order` 不产生回执/索引；先 confirm_result 再 draw 仍只有一份回执且 confirmed_at 不变；成功结果带 `artifacts_written:true`。
- **相容性**：门禁不放宽；仍必须先过 current revision 与 token/预授权。

### 05 FILEDIA 失败尾态（保留文件 + 改提示）

- **原因**：产物从临时目录移入交付目录后 `success=true`，finally 只在 `not success` 时删除；随后 `filedia_restored:false` 把 ok 改为 false 并返回 `FILEDIA_NOT_RESTORED`。文件有效且已写出，是唯一“文件已写但 ok:false”的尾态。
- **判断**：不删 DWG/DXF（用户已得到的结果不应因 AutoCAD 设置失败而丢）；值得把“文件在”变成机器可读字段并在 SKILL 给执行动作。
- **改进步骤**：① `draw_dwg` 成功 result 增加 `artifacts_written:true`（FILEDIA 失败时该字段保留），继续保留 `dwg_path`/`dxf_path`、`ok:false` 与退出码 1；② `docs/SKILL.md` §5 写明：向用户说明文件已生成，并请其先检查 AutoCAD 的 FILEDIA 已回到 1；③ 新测试用 fake accoreconsole 模拟两次恢复失败，断言 ok:false、`FILEDIA_NOT_RESTORED`、文件存在、`artifacts_written:true`。

### 06 export_coords 旁路（保留）

- **原因**：`export_coords.py` 直接读取传入的任意 result JSON：不调 `is_current_revision`，不看确认回执；`--parcel` 只做内存 `select_subset`，不注册 scope。
- **判断**：不改硬门。SKILL 已明确 CSV 导出不需要先 `confirm_result`；导出是只读数据转换，不能替代绘图确认；用户也可能要导出旧快照。
- **1.2.4 文档**：SKILL §5 注明 `export_coords.py` 是只读旁路、不校验 current/确认、通常传当前 `saved_to`。

### 07 skip-cache-lookup 的边界（保留）

- **原因**：`cmd_prepare` 的 skip 标记只包住 `result_store.lookup` 的调用；by_key 记录（queued 无 pid、live worker、evidence_ready + evidence_cached_ok）与 evidence 文件路径不看这个标记；`--force` 跳过结果缓存，但 live pid 分支先 return，不重复启动 worker。
- **判断**：不改。复用 job/evidence 不是结果缓存；重跑存活 worker 会双跑。
- **1.2.4 文档**：SKILL §1A/§0c 写明 `--skip-cache-lookup` 只跳 result lookup（输出仍是 job JSON），`--force` 也不打断仍存活旧 worker。

### 08 模型被删的触发条件（保留，澄清分流）

- **原因**：`cmd_lookup` 只回 `config_exists / pythonExeExists / hostProbeDone`；`hostProbeDone` 不会因为 models/依赖被删变 false。三标志全 true 时先按 §1A 做 prepare，`probe_readiness` 给出 `ocr_ready:false`（带 missing_models/missing_modules），之后才走 §0c 的缺依赖快路：不启动 OCR、建 Viewimage、完整安装后台补装。
- **判断**：不改逻辑；正确路径已存在，只需把 SKILL 分流措辞指清楚。
- **1.2.4 文档**：§0 的 miss 分支写明 `ocr_ready:false` 是“已初始化但缺依赖”，走 §0c 最后一条快路、不跑 BootstrapOnly。

## 二、1.2.4 的代码与文档改动

- `scripts/draw_dwg.py`：确认回执后置；`artifacts_written:true`。
- `scripts/result_store.py`：`confirm_result` 同 current revision+token 幂等。
- `docs/SKILL.md`：§0/§0c/§1A/§5 的上述文案；版本 1.2.4，描述改为“1.2.4 版修正绘图确认回执的写入时机，并明确 FILEDIA 恢复失败时的交付状态。”
- `docs/TEST.md`：加入 `test_draw_confirmation_contract.py`（离线单测从 13 个增至 14 个）。
- `docs/MEMORY.md`：补充确认回执后置/幂等、FILEDIA artifacts_written、preauthorization 分工、vision-free 标记、skip 边界等 1.2.4 不变量。
- 版本号统一到 1.2.4：SKILL frontmatter/H1、DEPLOYMENT、TEST、BUILD、MEMORY、VISUALIZATION、VISUAL_CURRENT_VERSION、VERSION、install_skill.ps1、upgrade_migrate.py、THIRD_PARTY_NOTICES、相关测试字符串。
- 可视化：`scripts/visualization/flowchart_template.html` 按 1.2.4 更新 draw 图、FILEDIA/确认回执文字和文末 8 条核验结论（01/04/05 已改，02/03/06/07/08 保留），并生成 `build/visualization/1.2.4/`（12 张 SVG/PNG、HTML、manifest）。可视化仍是可选、非发行内容。
- 1.2.3 账本归档到 `logs/TASK-1.2.3.md` 时去掉了真实输入文件名与缓存结果文件名（脱敏占位）。

## 三、验证与构建（1.2.4）

- 离线回归：14/14 脚本 EXIT=0（`logs/tests_1.2.4/*.out`）。新增 `test_draw_confirmation_contract.py` 3 组断言通过；`test_ocr_job_protocol.py` 的 SKILL 契约断言通过；`test_privacy_audit.py` / `test_security_review_regression.py` 通过（版本元数据为 1.2.4）。
- 构建前敏感数据扫描（待入包 50 个源文件：48 文本 + 2 二进制）：未发现本机用户名、主机名或用户目录绝对路径；7 条高精度数字候选均为已知合成示例/常量（SKILL 示例 123.456/456.789、BatchPolyLine 合成注释 123456.789、面积换算 666.6666667 等），没有真实坐标。邮箱命中仅来自第三方许可证资料；uv.lock 中 1 条疑似手机号的数字在 sha256 摘要内（误报）。
- 构建：`build/xyocr-skill-1.2.4.zip`，51 个文件，270274 bytes，SHA-256 `49fa7dc4aa3dc9121693303e2f5fc4d0498f5f241de8b7a651a9e8ef77337e4f`；`build/xyocr-skill-1.2.4.manifest.json` 与 `build/SHA256SUMS.txt` 同步。
- zip 验收：51 条无目录项、顶层与 AGENTS.md 发行结构一致、深度 ≤2、≤3 MiB；50 个非 manifest 文件与 `scripts/install_manifest.json` 的 path/size/sha256 全匹配；stage 与 zip 完全一致；不包含 `test_*`、`logs/`、`visualization`、`flowchart`、`__pycache__`、`.pyc`、TASK/MEMORY 等构建资料。
- 安装：本机 `%USERPROFILE%\.workbuddy\skills\xyocr` 与 `.xyocr-data` 当前不存在，未执行安装或实机复测；发行包为待安装状态。
