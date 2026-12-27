# xyocr 1.2.6 多图像合并缓存改造记录

> 本文是本版本的审阅、设计、改动与验收账本，仅供构建阶段使用，不进入发行包。1.2.5 的账本已归档到 `logs/TASK-1.2.5.md`。运行规范以 `SKILL.md`、代码和回归测试为准。

状态：1.2.6 初版已完成；同版本追加“已确认多图合并输出统一”修订，并再次完成回归、构建与本机升级。

## 一、来源与目标

实机反馈：两张图片是同一用地的两部分时，模型按要求拼合了坐标，但缓存仍只是每张图一份，没有记录“这些图曾被用户确认合并、顺序是什么”。1.2.6 只增强**已由用户确认合并的多张图像**的缓存关系，不改变普通单文件、PDF、批量、OCR 竞速、坐标校验与确认门。

必须保留的约束：
- 单图结果缓存命中仍只看 `input_sha256 + scope`；1.2.5 旧识别缓存继续命中，不需要重识别或重建。
- 单图的坐标、修订、review token、确认回执和更正仍完全归单图缓存；合并缓存只是指向与顺序索引，格式上不含坐标。
- 合并仅用于图像；PDF 不参与，单张图像也不能建立合并。
- 初版不改 OCR/vision 竞速、`reading_submit` 坐标校验、`result_select`、`draw_dwg`、预授权或确认门禁；同版本追加的输出端改动见 §六（仍不放宽确认门禁）。
- 继续遵守：Bash `description` 只写用户能懂的一句白话；不写 WorkBuddy/Markdown 日志；不输出思考过程；文档和测试脱敏；不自动 commit/pull；`.ps1` 保持 BOM 与 Windows PowerShell 5.1 语法。

## 二、方案与取舍

### 1. 单图识别缓存的输入类型
- 新结果文档及 `index/current`、`index/confirmed` 记录增加 `input_type`，标准值为 `image` / `pdf`（用户直接给坐标等非图非 PDF 输入为 `unknown`）；`ocr_evidence` 的 meta 也记录。
- 旧 1.2.5 文档/记录没有此字段仍合法：命中时不检查它；仅按页来源（`pdf_render`/`input_image`）、`sources/index.json` 的原文件内容、原文件名补判类型。补判不影响是否命中。显式写入的 `unknown` 保留为 unknown，不被文件名/来源再改成 image。

### 2. 独立合并缓存与命名
- 目录 `<outputDir>/merges/`，一组合并一个 JSON，schema `xyocr.merge_cache.v1`，不进入单图 `index/{current,confirmed}/`、不新增 scope、不占 `review_token`。
- `merge_id` 由**用户确认后的有序**完整 `input_sha256` 序列确定性生成：`merge-1-<sha前12位>__2-<sha前12位>-<sha短摘要>`（图多时用 `merge-<N>imgs-<digest>`）；同顺序重存是同一 id，改序/增减成员是新 id。文件名直接显示顺序和短哈希，AI 不必遍历目录即可摸清关系。
- 记录：`merge_id`、`input_type:"image"`、`sha256_order`、`images`（1..N 的 `input_sha256`、`file` 及保存时的 `result_json`/`revision`/`review_token` 快照）、`created_at`、`confirmed_at`、`confirmation_count`、`confirmation_note`、`order_source:"user_confirmed"`。没有 `points`/坐标副本。读取时按 `input_sha256 + full` 解析**当前**单图结果，因此单图更正后的新 revision 自动仍被同一合并引用。
- 每个单图 `current`/`confirmed` 记录带合并标记：`merge_id`、`merge_path`、`merge_order`、`merge_count`。一个图像只属于一个有效合并；对任一成员保存新组会先删除所有涉及的旧组、清旧成员标记，再写新索引和标记（同顺序重存只刷新确认时间/计数）。

### 3. 命中后的检查与两道确认
- `lookup --show-review`、`prepare --show-review` 的单图命中表后，**仅有合并标记时**追加一行 `XYOCR_MERGE_CACHE: {...}`（内控行，不转发用户）；非 `--show-review` 的 lookup/prepare/batch 结果也带 `merge_cache` 字段与 `input_type`。没有合并标记时输出与 1.2.5 一致，wrappers 不变。`--review-out` 也写同一内控行（JSON 同时带 `merge_cache`）。
- 主代理看到内控行后调用 `merge_cache.py check --image <本轮全部图像路径>...`：返回原有序成员、每个成员当前单图缓存是否可用、`missing_inputs`（原成员不在本轮上传）、`new_inputs`（本轮不在任一已命中合并组的图像）以及 `matches`。缺失按完整 SHA 集合比较，不把上传先后猜作用户顺序；用户确认的顺序以合并缓存为准。同一批可含多个独立宗地：每组只报自己成员，绝不把另一组合法成员误报为新增。若本轮上传只有新图、没有带出合并内控行，但对话已知旧 `merge_id`，`check --merge-id` 可回查该旧组的缺图与新增。`single_cache_available:false`/`status:single_cache_unavailable` 时不得把组当齐全，须按 §1A 重识别该图。
- 两道确认相分离：§4 原有四列点表只确认单图识别结果（沿用单图 review token / 确认流程）；合并关系另列『此前合并：1. ...；2. ...』及缺失/新增，单独询问是否仍按此顺序合并。不得展示 `merge_id`/路径/token 等内控字段，也不得把合并索引当作坐标结果或合并两个确认。预授权只免单图结果确认，不能替代合并关系确认。
- 用户确认仍合并：`merge_cache.py confirm --merge-id ...` 刷新确认时间/计数。用户同意新增/改序后，须先让新增图各自识别并确认单图结果，再以用户明确给出的完整顺序 `save`。用户说不再合并：`drop --merge-id ...` 删除该 JSON 并清空成员单图 `current`/`confirmed` 的合并标记，单图缓存保留；没有标记后普通 lookup 不再加载合并，重新合并再 `save`。

### 4. 边界与兼容
- 保存只接受至少两张、内容不重复、current 且 `scope=full` 的单图结果；解析类型非图像（PDF/unknown）报错。`check` 只读；`confirm`/`drop` 需显式调用，不自动改写用户确认。
- `register_current` 在单图更正/重提交时保留旧合并标记；`confirm_result` 把标记带入 confirmed；`--force`、重新识别不自动清除用户确认过的关系。
- 悬空/损坏的合并指针不作为命中条件：lookup 命中始终先按原 hash+scope；无法读取的合并只在 hint/check 中安全跳过（或显式 drop 清理），不阻止单图结果可用。drop 还会扫 `current`/`confirmed` 索引中同一 `merge_id` 的标记作为兜底。
- 没有新增坐标合并算法，也没有新合并结果/确认 token；合并关系仅引用原单图识别结果，实际坐标拼合与确认沿用 1.2.5 的既有流程。

## 三、实际改动面

- 新增 `scripts/merge_cache.py`：`save_merge`/`check_inputs`/`confirm_merge`/`drop_merge` + `hint_for_record`；CLI `save|check|confirm|drop`。加入 `build_skill.py` 的发行白名单和必需入口。
- `reading_submit.py`、`ocr_evidence.py`：新结果/证据写 `input_type`；`result_store.py`：兼容补判、单图 `input_type`、合并标记保留/清理。
- `ocr_job.py`：lookup/prepare 命中带 `merge_cache`、`input_type` 并写 show-review 内控行；`batch_job.py`：透传 `merge_cache`/`input_type`。
- `docs/SKILL.md`：新增紧凑的 §1c（保存条件、check、两道确认、confirm/drop、旧缓存兼容、预授权不替代合并确认）；§0/§1A/§1b/§4/§7 同步一句，不碰 OCR 竞速和坐标规则。
- 新增 `scripts/test_merge_cache.py` 并加入 `docs/TEST.md` 的离线命令和覆盖表。
- `docs/MEMORY.md` 更新 1.2.6 基线并记录合并缓存跨版本不变量；版本号统一到 1.2.6（SKILL frontmatter/H1/description、VERSION、DEPLOYMENT、TEST、BUILD、install/migrate 默认值、声明、相关测试串）。旧可视化快照不动、不进包。
- 未修改 AGENTS.md、README.md；未 git commit/pull；未生成可视化。

## 四、验证与构建

- 全量离线回归 15/15 通过（`logs/tests_1.2.6/*.log`）：原有 14 项全通过，另加 `test_merge_cache.py`。旧 1.2.5 无 `input_type`/无合并标记的记录仍按 hash+scope 命中并从文件名/原文件补判类型。
- `test_merge_cache.py` 覆盖：图像/PDF 输入类型；旧缓存兼容；至少两张图像/去重/current/full 校验；有序单图链接且无坐标副本；缺图/新增/上传逆序不改变已确认顺序；单图更正保留标记并可解析新 revision；confirm 计数；新顺序替换旧合并；drop 删除 JSON 且清 current+confirmed 标记后单图仍可 hit，再次 save 成功；lookup/prepare `--show-review` 内控行、`--review-out`、批量透传、SKILL 契约；两个独立合并组同批不互相误判新增、缺图+新增、`--merge-id` 回查、成员单图缓存不可用状态、显式 unknown 保留。
- 构建：`build/xyocr-skill-1.2.6.zip`，53 个文件，284570 bytes，SHA-256 `96d0b6a30fb38a14766e77572dadd3f012f51c2c982d7b666ff157037cb5a4c2`；`build/xyocr-skill-1.2.6.manifest.json` 与 `build/SHA256SUMS.txt` 同步。
- 独立验收（`logs/verify_1.2.6_release.py`）通过：zip 无目录项、顶层与发行结构一致、深度≤2、≤3 MiB；52 个非 manifest 文件与 `scripts/install_manifest.json` 的 path/size/sha256 全匹配；stage 与 zip 一致；含 `scripts/merge_cache.py` 且与源一致；无 test/logs/visualization/__pycache__；无本机用户名、主机名或用户目录路径（7 条数字精度候选均为既有合成示例/常量）。
- 本机升级：通过安装器把 `%USERPROFILE%\.workbuddy\skills\xyocr` 从 1.2.5 升级到 1.2.6，保留既有 config 与历史缓存。

## 五、独立复审与修正（仍 1.2.6）

独立只读复审提出 3 个需要修正的边界，已全部落地并加回归：
- 同批含两个独立确认合并组时，check 原先会把另一组合法成员列为本组 `new_inputs`。现先汇总所有已命中合并的成员，只有不在任一已命中组的图像才算新增；`new_inputs` 也要能在多组同批下全部 `complete`（`test_check_multi_merge_edges`）。
- 只有新图、没有命中旧成员时无法靠内控行发现旧组；加入 `merge_cache.py check --merge-id ...` 回查并按 SKILL 在对话已知旧 ID 时使用。
- 成员单图缓存丢失时原先仍可 `status:complete`；现给 `single_cache_available`/`unavailable_inputs`，状态改为 `single_cache_unavailable`，SKILL 要求按 §1A 重识别。显式 `input_type:unknown` 也改为终态保留，不再被文件名/来源再判成图像。

修正后再次全量离线回归 15/15 EXIT=0，重新构建并升级本机安装到 1.2.6。

## 六、同版本追加：已确认多图合并的输出统一（仍 1.2.6）

### 1. 成因

1.2.6 首轮只补了缓存层：`merge_cache` 存了有序指向，单图结果和确认也各自正确；但 `export_coords.py`、`draw_dwg.py` 仍只接受一个 `--input <saved_to>` 结果 JSON，没有消费者读取 `merge_id`，SKILL §5 也只给了逐文件命令。模型知道图像已经合并，输出端却只能按单图导出/绘制，于是继续拆成多份 CSV/DWG。根因是**合并关系没有进入输出数据流**，不是 OCR 或单图缓存坏了。

修复不把坐标复制进合并缓存：合并索引仍只作有序指针；每次输出时，按 `sha256_order` 读取各成员 current full 单图结果，在内存里生成瞬态“合并结果视图”，用完不落盘。这样坐标更正仍只改单图缓存，下一次输出自动取新修订。

### 2. 合并视图规则（`scripts/merge_output.py` → `build_merged_document`）
- 输入为已验证的 merge 记录；逐个 `input_sha256` 用原 `result_store.lookup` 取 current full 单图结果，并用 `derived_from_merge` 记录成员顺序、修订、路径与确认层级（仅元数据）。缺成员即 `MERGE_MEMBER_CACHE_MISSING`，不输出半份结果。
- 点序：按合并确认的图像顺序（`sha256_order`）串联各图内部 `order` 顺序；每张图的原始 page 加全局页偏移（跨图页码唯一，仍保留单图内页码关系）；沿用 draw 的相邻同坐标、跨页后缀/前缀重叠、首尾闭合点去重，之后把 order 连续重编号为 1..N，不修改原始单图坐标。
- 宗地：只支持“每张单图结果只有一个宗地”的同一用地——所有成员点合成同一个宗地（沿用第一份单图的宗地 id/name），重新计算面积，使 LISP 只画一个闭合红线。若任一单图有多个宗地，合并缓存没有宗地对应关系，不能按同名 id 猜并：返回 `MERGED_MULTI_PARCEL_UNSUPPORTED`（fail closed）。`merge_dedupe` 记录去重计数。
- 用 `reading_submit.build_result` 从合成 reading 重建标准结果形状（连续 order、`point_orders`、`point_count`、面积等）；`input_sha256` 为当前成员修订/评审 token 的确定性指纹，附加 `merge_id`、`derived_from_merge`、`merge_dedupe`、`source:"merged"`、`artifact_base=merge_id`。**不写任何新缓存/结果文件，不新增 scope 或 review_token，不修改单图缓存与合并索引。**

### 3. 输出入口与确认门
- `export_coords.py --merge-id <merge_id>`：与 `--input` 二选一；生成**一张**合并 CSV（或 XLSX），沿用 `--parcel` 过滤、既有表头和审计日志。导出仍保持只读旁路（不写确认回执、不强制 confirmed），所以不破坏原“CSV 导出不需要先 confirm_result”的规则；正常流程仍按 §4 先确认后导出。
- `draw_dwg.py --merge-id <merge_id>`：与 `--input` 二选一；必须在合并缓存确认数≥1，且每个成员的单图 current 结果已在 `confirmed` 索引（或已通过该成员的无 issue 预授权），否则在 AutoCAD 前返回 `MERGED_MEMBER_UNCONFIRMED`/`MERGE_MEMBER_CACHE_MISSING`，不调用任何确认写操作。通过后使用同一个 `build_groups`/BatchPolyLine 路径，按合并视图中的单个合并宗地调用 LISP 一次；不使用/不需要单图 `--confirm-token`（原 `--input` 单图路径的 token/预授权硬门原样保留）。
- 单图更正后 `register_current` 仍保留合并标记，旧 confirmed 变 stale：`draw_dwg --merge-id` 会拒绝直到按 §4 重新确认该单图；`export_coords --merge-id` 与普通导出一样读取当前修订。再次确认后，输出自动采用新坐标。`drop` 后 merge 文件不在，两个输出入口均返回 `MERGE_CACHE_NOT_FOUND`。
- `SKILL.md` §5 新增整套输出命令与“不得逐图 --input”的指示；`--merge-id` 不暴露给最终用户。`build_skill.py` 白名单加入 `merge_output.py`。

### 4. 测试与验收
- 新增 `scripts/test_merge_output.py`：合并视图顺序/去重/page 偏移/单一宗地面积；确认前 draw 拒绝且不启动 AutoCAD；单次 LISP 调用只画一个 4 顶点合并宗地；`export_coords --merge-id` 只写一张 4 行 CSV，原 `--input` 仍是 3 行单图；单图更正后须重新确认且输出自动取新坐标；无效 merge id 不产生部分文件；合并新出现的 duplicate_point_id 等 blocking issue 被 `MERGED_VIEW_BLOCKED` 拒绝；多宗地单图被 `MERGED_MULTI_PARCEL_UNSUPPORTED` 拒绝。
- 追加后离线全量回归 **16/16** 通过（`logs/tests_1.2.6/*.log`），包括原 15 项和新增 `test_merge_output.py`。
- 最终构建：`build/xyocr-skill-1.2.6.zip`，53 个文件，284570 bytes，SHA-256 `96d0b6a30fb38a14766e77572dadd3f012f51c2c982d7b666ff157037cb5a4c2`；独立验收通过，52 个非 manifest 文件与 manifest 全部一致，zip 含 `scripts/merge_output.py`，无测试/日志泄漏。安装器再次把本机 `%USERPROFILE%\.workbuddy\skills\xyocr` 更新到同版本 1.2.6；配置与历史缓存保留，安装核对 52 个 manifest 文件。

### 5. 独立复审补修（仍 1.2.6）
- 复审指出合并视图的 `build_result` 会产生原单图没有的 blocking issue，而初版 draw 未检查：现在只在 `require_confirmed` 的绘制路径检查合并视图的未决 blocking；若有，抛 `MERGED_VIEW_BLOCKED`，不启动 AutoCAD。合并验证暂时不把原单图已接受的 low certainty 再报成新 blocking，验证后恢复源点的 certainty 等元数据；去重后的原坐标不变。
- 复审指出多宗地图按相同 parcel_id 拼并会误连；已删除该猜测，任一成员多宗地直接 `MERGED_MULTI_PARCEL_UNSUPPORTED`（导出、绘制均拒绝），常规每图一宗地仍合成一个宗地。
- 删除 SKILL 中误重复的一条“最终回复”契约（重复行含多余前导空格），保留含“合并关系另段确认”的唯一一条；`draw_dwg --merge-id` 同带 `--confirm-token` 明确报错；导出错误提示同时涵盖 `--merge-id`。

## 七、同版本文案统一：版本说明（仍 1.2.6）

- 用户指定版本说明：`1.2.6 版现已支持多图输入合并为同一用地。`；同步 `docs/SKILL.md` 的 `description`、`description_zh` 与 `description_en`（英文：`Version 1.2.6 now supports merging multiple image inputs into the same land parcel.`）。只改版本说明文字，功能行为/版本号不变。
- 重新运行全量离线回归 16/16 通过；重构 `build/xyocr-skill-1.2.6.zip` 为 53 个文件、284570 bytes、SHA-256 `96d0b6a30fb38a14766e77572dadd3f012f51c2c982d7b666ff157037cb5a4c2`，独立验收通过；本机安装再次升级为 1.2.6 并核对中英文文案、manifest 52 文件、配置保留。
