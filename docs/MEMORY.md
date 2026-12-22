# xyocr 开发记忆

最后整理：2026-12-22。仅构建阶段使用，不进入发行包。记录边界、关键决定与未解决事项。

## 项目身份与边界

- 产品：xyocr — 从图像/PDF 识别用地坐标 X/Y，复核后导出 CSV，经用户确认后用 AutoCAD 生成闭合红线 DWG/DXF。
- 当前版本：1.0.3；display_name：xyocr绘制用地红线。
- 仓库根顶层目录：docs、logs、assets、tests、scripts、build；顶层文件：AGENTS.md、README.md、LICENSE、NOTICE、.gitignore、THIRD_PARTY_INVENTORY.csv；另有 third_party_notices/。
- 只有 docs 和 scripts 可以手改（.gitignore 属 Git 配置）；logs、assets、tests、build 都由脚本生成。AGENTS.md 和 README.md 禁止由 AI 编辑。
- 运行阶段：installRoot 默认 = SkillDir；运行目录有 logs/、venv/、models/、objects/、config.json，其中 venv/models 可用 `-VenvDir` / `-ModelDir` 放到仓库外。OCR proxy 位于 scripts/proxy.py，由 ocr_call.py 同进程加载，无 HTTP 服务、无守护进程。

## 核心架构决定

- 唯一 OCR 路径：PDF 按 200DPI 用 PyMuPDF 逐页渲染 PNG，再与截图走同一 PaddleOCR 图像识别（PP-OCRv5 mobile det/rec，960 max，batch16，CPU/MKL-DNN）。无原生文本/矢量路由。
- `ocr_call.py` 有同文件 SHA256 缓存；支持 `--page`（1-based）、`--parcel`（序号/名称/点号/面积）、`--force`。缓存要求结果带 `meta.parser_sources`，旧解析器结果自动失效。
- 解析来源：①《坐标转换成果表》（序号分组+跨页）；②《实测成果表》（点号+X+Y+D，无序号，按页成宗；OCR 把 X/Y 粘成一串也能拆）；③ 表头分列坐标表（按 X/Y 表头几何锚点定列，首列名和点号形状不设限，`测站`/`Q-03-A` 可读；行内高程、施工 A/B 等额外数值列按列窗口隔离，不参与 X/Y 配对）；④《宗地图》拐点旁 `点号 X=… Y=…` 标注；⑤通用坐标对。多个来源的坐标一致时两份候选都保留，`duplicate_of` 互指并记非阻断 `duplicate_parcel_candidate`，由验收层确认/去重。
- 同一宗地跨页按序号连续或后缀-前缀重叠合并；坐标去重覆盖相邻重复、首尾闭合重复和跨页重叠；`parcels[].duplicates_removed` / `dedupe_counts` 有计数。
- 所有宗地都闭合；`draw_dwg.py` 默认 `swapXY=true`：表 X（北）→ CAD Y，表 Y（东）→ CAD X。绘图标准：图层 `arch-site`（颜色索引 1）、线型 `ACAD_ISO05W100`、闭合 LWPOLYLINE。
- 产物命名：`YYYYMMDD-HHMMSS-<sha8>-<源文件stem≤32>`；`--parcel` 追加 `-<parcel_id>`；objects 只留 sources/、结果 JSON、latest.json（哈希/索引）；CSV/DWG/DXF 默认写到会话工作区（cwd）或 --deliver-dir。
- 复核边界：OCR 层只输出 `issues[]` 与 `review_state`（ready/needs_review/needs_correction）；`review_result.py` 展示；`apply_corrections.py`（set_point/add_point/delete_point/dismiss_issue）生成新 revision 且不改原结果；`review_token` 绑定 revision/issue_state/points/parcels/selection，更正后旧 token 失效；`draw_dwg.py` 的确认 token 门禁要求任何结果先经用户确认，未确认则拒绝；有 blocking issue 时用户确认是误报后可直接带 token 放行（无需 patch）。
- `ocr_call` 顶层 `ok:true` 只表示请求完成，不等于数据全对。单页 OCR 异常会隔离为 `ocr_page_failed` issue 后继续。
- 遮挡组测试证明 OCR 错值不总能被启发式检出：13 个失败中 6 个为 blocking issue，7 个静默错误仍需用户最终复核。

## 测试集

- `scripts/generate_tests.py` → `tests/`：154 个合成脱敏 case = 原 140（28 基础矩阵 × 5 种 `stamp_style`）+ 7 个 `aux_table` 干扰 case + 7 个 `area_table` 干扰 case（均 single、无章）。
- 原 140 维度：file_type × parcel_case × page_span × coordinate_style(table/map) × pdf_data_form；image 只有 span1。aux_table / area_table：PDF native/raster × span1/2/3 + image span1。
- 每宗地 6 点；table 是坐标转换成果表；map 是拐点旁 `A1 X=... Y=...` 标注。stamp_style：none / red_overlap / gray_overlap / red_translucent / gray_translucent。
- aux_table 是《测站成果表》：首列 `测站`（非 `点号`）、X (m)/Y (m) 表头、新测站高程、施工A/B（A 同 X 量级、B 同 Y 量级）及备注；点号 P-01/Q-03-A 等，额外数值列不参与 X/Y 配对，期望 source=boundary_table。
- area_table 是《地块面积及界址点坐标成果表》：`点号 | 距离 | 纵坐标 | 横坐标 | 备注`；距离值在点行之间的交错行；纵坐标→X（北）、横坐标→Y（东）；末点 T204 绘成 7204 模拟 OCR 前缀丢失，期望会被同列相邻序号保守回正。
- 全量结果（2026-12-22）：141/154 通过（664.1s）；none 42/42（含 aux 7/7、area 7/7）、red_overlap 19/28、gray_overlap 24/28、red_translucent 28/28、gray_translucent 28/28；13 个失败全是旧遮挡组，未修改期望；table 59/70、map 68/70、aux_table 7/7、area_table 7/7。
- `scripts/test_review_workflow.py`：复核层回归（need_correction → add_point → ready、token 变、原结果不变）。
- `scripts/test_measured_table_parser.py`：实测成果表解析回归（合成 OCR 项，无 OCR、无网络）。
- `scripts/test_flexible_xy_table_parser.py`：表头分列坐标表回归（全合成 18 行宽表、表头变体、额外数值列、纵/横坐标别名及数字点号修复）。
- aux_table 首轮暴露：原生 PDF 的 `X (m)` 被 OCR 读成 `×(m)`；`_axis_header_kind` 已把 ×/✕/╳ 归一为 X，7/7 通过。
- area_table 首轮暴露/修复：`纵坐标`→X、`横坐标`→Y 中文别名；距离列不进 X/Y；纯数字坏点号按同列相邻序号回正（合成样例 7204→T204）。点级最低置信度 <0.95 也触发原有 2× 重试，避免“解析成功”让低置信度误读侥幸通过；匿名化回归最终 0 issue、ready（parser_version imageocr-4）。
- 矩阵缺口：原 140 矩阵的 table 维度只造了《坐标转换成果表》，没有《实测成果表》版式，也没有覆盖同文档多来源；「mixed sources」测试仍待补。

## 构建与安装

- 运行依赖由 scripts/pyproject.toml + uv.lock + .python-version（3.12.16）锁定；安装器用 uv sync --locked --no-install-project 安装，不能用临时包版本。

- `scripts/build_skill.py` 生成 flat zip：根层直接 SKILL.md；发行阶段根为 README/LICENSE/NOTICE/INVENTORY/third_party_notices/SKILL/DEPLOYMENT/scripts；zip ≤ 3 MiB。1.0.3 共 35 个文件、269055 字节。
- `scripts/first_run.py`：首次运行的宿主探测（cpuThreads/ocrRecBatchSize/ocrDetLimitSideLen、hostProfile）、accoreconsole 候选探测（多版本必须让用户选）、preflight（AutoCAD 选项预检与 LISP 加载测试）。
- FILEDIA：preflight 与 draw_dwg 运行期把 FILEDIA 置 0；结束（含超时）用 `restore_filedia()` 恢复为 1。结果字段为 `filediaRestored`（preflight）/ `filedia_restored`（draw）。
- 安装脚本参数：`-SkillDir`、`-InstallRoot`（默认 SkillDir）、`-VenvDir`、`-ModelDir`、`-UvExe`、`-RecreateVenv`、`-SkipDependencies` 等。
- 升级安装（AGENTS 新要求）：读取现有 config，保留未显式覆盖的路径/OCR 配置/hostProfile/accoreconsole 探测结果/firstRunState/preflight 状态；只更新 installRoot/pythonExe/modelDir/accoreConsoleExe 与 installVersion、installedAt、installMode。objects/logs/历史索引不清理。
- `scripts/ocr_call.py` 先算 SHA-256，再找 `outputDir` 下同 sha 的完整结果；`--parcel` 命中生成独立 subset JSON，`latest.json` 只指完整结果。

## 未解决/后续

- 旧遮挡组 13 个失败是已知 OCR 鲁棒性缺口；优先对红/灰章与关键坐标文字重叠做预处理/容错解析，不要降低测试期望。
- `review_state` 自动检测不到全部错值（静默错值），仍需用户最终复核。
- 测试集未覆盖实测成果表的原始矩阵；新增解析回归为独立脚本，未并入 154 矩阵。
- 全量 154 OCR 已于 2026-12-22 重跑（141/154，13 个旧遮挡失败）；metadata、解析回归均通过；匿名化截图回归均 review_state=ready。
- 新增 7 个 aux_table、7 个 area_table 干扰 case 全过；旧遮挡 13 失败仍待解。
- 第三方许可提醒：PyMuPDF 为 AGPL-3.0-only 或 Artifex 商业许可；发布前复核通知文件。
