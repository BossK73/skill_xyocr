# xyocr 开发记忆

最后整理：2026-12-23。仅构建阶段使用，不进入发行包。记录边界、关键决定与未解决事项。

## 项目身份与边界

- 产品：xyocr — 从图像/PDF 识别用地坐标 X/Y，复核后导出 CSV，经用户确认后用 AutoCAD 生成闭合红线 DWG/DXF。
- 当前版本：1.1.0（相对 1.0.X 的重大更新：OCR 执行层改为 RapidOCRLite + PP-OCRv6；版本号固定 1.1.0，后续调整不再加号）。
- 仓库根顶层目录：docs、logs、assets、tests、scripts、build；顶层文件：AGENTS.md、README.md、LICENSE、NOTICE、.gitignore、THIRD_PARTY_INVENTORY.csv；另有 third_party_notices/。
- 只有 docs 和 scripts 可以手改（.gitignore 属 Git 配置）；logs、assets、tests、build 都由脚本生成。AGENTS.md 禁止由 AI 编辑；README.md 本轮由用户明确要求重写为简短抽象的架构说明（用户/助手/执行层/状态层），不写 OCR 型号、机器数据、路径等敏感信息。
- 运行阶段：installRoot 默认 = SkillDir；运行目录有 logs/、venv/、models/、objects/、config.json，其中 venv/models 可用 `-VenvDir` / `-ModelDir` 放到仓库外。OCR proxy 位于 scripts/proxy.py，由 ocr_call.py 同进程加载，无 HTTP 服务、无守护进程。

## 核心架构决定

- 1.1.0 唯一 OCR 路径：PDF 按 200DPI 用 pypdfium2 逐页渲染 PNG，再与截图走同一 RapidOCRLite 图像识别。RapidOCRLite 5.0.0a18（PyPI rapidocrlite，import 名仍为 rapidocr）是原生 C++ PP-OCRv6 引擎，不依赖 onnxruntime/OpenCV。
- 默认模型: PP-OCRv6_det_small / PP-OCRv6_rec_small + ppocrv6_dict.txt（Apache-2.0）。`scripts/ocr_models.py` 固定 URL/字节数/SHA-256；`ensure_models()` 只在缺失/损坏时下载（`.part-<pid>` 原子替换）；`first_run.py models --config ...` 在安装末尾做预取/校验；modelDir 默认 `<InstallRoot>\models\ppocrv6`。
- RapidOCRLite 参数：显式 model_path/rec_keys_path；`Global.use_cls=False`；`Det.limit_side_len=960`、`Det.limit_type=max`；`Rec.rec_batch_num=16`；`Rec.fast_mode=False`；`Global.log_level=warning`；导入前设置 `PPOCR_BENCH_THREADS=CPU_THREADS`、`PPOCR_USE_CLS=0`、`PPOCR_REC_FAST=0`（cpuThreads 映射原生线程池）。`OCR_ENGINE_NAME='RapidOCRLite'`，meta 追加 `ocr_engine`/`ocr_engine_version`；`ocr_version=PP-OCRv6`；`ocr_det_model`/`ocr_rec_model` 配置值。
- `_extract_ocr_path` 从 RapidOCROutput 取 `txts/scores/boxes` 转成 rec_texts/rec_scores/rec_polys 再进 `_ocr_items`；raw_items 的 source 改 `ocr_v6`。
- **绝不使用** RapidOCRLite wheel 自带的 `model_type="lite"` 的 Indra 权重（`rapidocr/models/lite`，修改版 OpenRAIL-M，非 Apache-2.0）。install_skill.ps1 在 uv sync 后删除该目录；ocr_models.py 只列 PP-OCRv6 Apache-2.0 模型。
- 1.1.0 parser_version 升到 `2026-12-23-imageocr-7`：新增 `_repair_map_decimal_loss`，只对同宗地同轴中“无小数点、位数超过中位数”且缩放后仍落在同轴观测区间内的值按多出位数除以 10 的幂；不放松测试期望。
- 方向恢复：EXIF Orientation 先经 Pillow `exif_transpose` 归一；`_process_image` 先走原流程（含 2× 放大），仍 non-ready 才试 90/180/270；仍 non-ready 才用投影剖面估计 ±30° skew 并旋转裁白边；比较 `_orientation_score` 取最优，记录 `meta.orientation`。PDF 用逐页弱页恢复，记录 `meta.orientation_pages`/`pages[].orientation`。pypdfium2 自动应用 `/Rotate` 元数据。仅自动补救，不自动补/改坐标。
- 方向测试：`scripts/generate_orientation_tests.py` 从已有合成底图生成 `tests/orientation/` 26 个脱敏 case（旋转、倾斜、EXIF、PDF 内容旋转、PDF `/Rotate`、4 页混合）；`scripts/test_orientation_recovery.py` 断言坐标/状态/方向元数据。`test_privacy_audit.py` 保留。
- 依赖锁定：pyproject 直接依赖 openpyxl、psutil、pypdfium2 5.16.0、rapidocrlite 5.0.0a18。PyMuPDF/PyMuPDFb 已全部移除（无 AGPL 依赖）；pypdfium2 用 page.render 渲染 PDF。另移除 Paddle/PaddleOCR/PaddleX/onnxruntime/OpenCV/SciPy/pandas/sklearn 等。
- 2026-12-23 复核：certifi 从 2026.1.4 升级到 2026.11.20（uv lock --upgrade-package certifi 重新解析；uv.lock / requirements.lock.txt / NOTICE / THIRD_PARTY_INVENTORY 同步）。
- `ocr_call.py` 有同文件 SHA256 缓存；支持 `--page`（1-based）、`--parcel`（序号/名称/点号/面积）、`--force`。缓存要求结果带 `meta.parser_sources`。
- 解析来源：①《坐标转换成果表》（序号分组+跨页）；②《实测成果表》（点号+X+Y+D，无序号，按页成宗；OCR 把 X/Y 粘成一串也能拆）；③ 表头分列坐标表（按 X/Y 表头几何锚点定列，首列名和点号形状不设限，`测站`/复合点号可读；行内高程、施工 A/B 等额外数值列按列窗口隔离，不参与 X/Y 配对）；④《宗地图》拐点旁 `点号 X=… Y=…` 标注；⑤通用坐标对。多个来源的坐标一致时两份候选都保留，`duplicate_of` 互指并记非阻断 `duplicate_parcel_candidate`，由验收层确认/去重。
- 同一宗地跨页按序号连续或后缀-前缀重叠合并；坐标去重覆盖相邻重复、首尾闭合重复和跨页重叠；`parcels[].duplicates_removed` / `dedupe_counts` 有计数。
- 所有宗地都闭合；`draw_dwg.py` 默认 `swapXY=true`：表 X（北）→ CAD Y，表 Y（东）→ CAD X。绘图标准：图层 `arch-site`（颜色索引 1）、线型 `ACAD_ISO05W100`、闭合 LWPOLYLINE。
- 产物命名：`YYYYMMDD-HHMMSS-<sha8>-<源文件stem≤32>`；`--parcel` 追加 `-<parcel_id>`；objects 只留 sources/、结果 JSON、latest.json（哈希/索引）；CSV/DWG/DXF 默认写到会话工作区（cwd）或 --deliver-dir。
- 复核边界：OCR 层只输出 `issues[]` 与 `review_state`（ready/needs_review/needs_correction）；`review_result.py` 展示；`apply_corrections.py`（set_point/add_point/delete_point/dismiss_issue）生成新 revision 且不改原结果；`review_token` 绑定 revision/issue_state/points/parcels/selection，更正后旧 token 失效；`draw_dwg.py` 的确认 token 门禁要求任何结果先经用户确认，未确认则拒绝；有 blocking issue 时用户确认是误报后可直接带 token 放行（无需 patch）。
- `ocr_call` 顶层 `ok:true` 只表示请求完成，不等于数据全对。单页 OCR 异常会隔离为 `ocr_page_failed` issue 后继续。

## 测试与体积（只记结论，不回填实机数据）

- 体积累计：1.1.0 切换 OCR 执行层并精简依赖后显著缩小；精确测量仅存 `logs/1.1.0_size_report.json`（构建期），不写入文档或发行包。全量、候选比较、耗时等测试记录仅在 `logs/tests/`（构建期）。
- 回归结论：1.1.0 全量通过率较 1.0.3 基线提高，无新增失败类；仍余少量红章遮挡造成的静默错值（小数点/末位丢失），需用户最终复核，不修改测试期望。
- 通过 `_repair_map_decimal_loss` 修复了一批 raster map 遮挡 case；`test_review_workflow.py` 改为自包含的合成复核（先移除一个点并注入 blocking issue → add_point → ready）；新增 `test_ocr_engine_contract.py` 验证 Apache-2.0 模型 manifest、三文件 SHA-256、RapidOCROutput→_ocr_items 适配与 meta。
- 测试集：由 `scripts/generate_tests.py` 生成的合成脱敏矩阵；含 table/map/aux_table/area_table、跨页与印章等干扰。数字与具体坐标不在文档中复述（避免具体用地/测试数据外泄）。

## 构建与安装

- 运行依赖由 scripts/pyproject.toml + uv.lock + .python-version（3.12.16）锁定；安装器用 uv sync --locked --no-install-project 安装，不能用临时包版本。
- scripts/build_skill.py 生成 flat zip；1.1.0 增加 scripts/ocr_models.py；发行阶段根为 README/LICENSE/NOTICE/INVENTORY/third_party_notices/SKILL/DEPLOYMENT/scripts；zip ≤ 3 MiB。构建前已按 AGENTS 要求剔除文档、代码注释中的具体用地数据、实机运行及测试数据。
- `scripts/first_run.py`：首次运行的宿主探测（cpuThreads/ocrRecBatchSize/ocrDetLimitSideLen、hostProfile）、accoreconsole 候选探测、preflight，以及 `models` 子命令（校验/下载 PP-OCRv6 模型，`--force` 重下）。
- FILEDIA：preflight 与 draw_dwg 运行期把 FILEDIA 置 0；结束（含超时）用 `restore_filedia()` 恢复为 1。
- 安装脚本参数：`-SkillDir`、`-InstallRoot`（默认 SkillDir）、`-VenvDir`、`-ModelDir`、`-UvExe`、`-RecreateVenv`、`-SkipDependencies` 等。安装完成后删 `rapidocr/models/lite`，运行 probe 和 models。
- 升级安装：读取现有 config，保留未显式覆盖的路径/OCR 调优/hostProfile/accoreconsole 探测/firstRunState/preflight 状态/objects 历史；1.0.x→1.1.0 只把 ocrVersion/ocrDetModel/ocrRecModel 迁到 PP-OCRv6 small，并写 ocrEngine/ocrEngineVersion；其余配置与未知字段保留。
- `scripts/ocr_call.py` 先算 SHA-256，再找 outputDir 下同 sha 的完整结果；`--parcel` 命中生成独立 subset JSON，latest.json 只指完整结果。
- 实机：已按 WorkBuddy 默认技能目录安装，venv/models 放在用户指定运行区（不占技能目录）；安装成功并完成首次 probe、模型校验与 ocr_call 端到端验证。本机未检出 accoreconsole，绘图 preflight 需安装 AutoCAD 后再跑。旧 PP-OCRv5 模型已归档（logs，构建期）并删除。
- 通知：NOTICE 1.1.0 已重写；THIRD_PARTY_INVENTORY.csv 15 Python + Barlow（2026-12-23）；third_party_notices 含 requests NOTICE 与 pypdfium2 LICENSES 汇总；scripts/THIRD_PARTY_NOTICES.md 重写。PyMuPDF 已移除。附带：cache 契约要求 ocr_engine/ocr_engine_version/ocr_version/model/DPI/limit/batch/parser_version 全匹配，旧 1.0.x 缓存会失效。

## 未解决/后续

- 旧红章坐标表仍有少量静默错值（小数点/末位丢失）：不要降低测试期望；可考虑更稳的数值校验/用户复核提示。
- `review_state` 自动检测不到全部错值（静默错值），仍需用户最终复核。
- 测试集未覆盖实测成果表的原始矩阵；mixed sources 仍待补。
- 本机无 AutoCAD，无可用的 accoreconsole 预检/绘图实机验证；这是既有环境限制。
- 第三方许可提醒：RapidOCRLite Apache-2.0 但要删除其 wheel 自带非 Apache lite 权重；pypdfium2 为 Apache-2.0/BSD-3-Clause 及 PDFium 第三方许可。PyMuPDF AGPL 风险已移除。