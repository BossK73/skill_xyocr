# xyocr 测试指南

仅构建阶段使用，不进入发行包。
本文件说明 xyocr 开发区的测试集如何生成、如何执行、结果怎么看。所有测试文件由脚本生成，不直接手工改。

## 布局

- `tests\`：测试集数据（由 scripts\generate_tests.py 生成）
  - manifest.json — 140 个 case 的维度、期望点/宗地/面积、stamp_logs、SHA256
  - coverage_matrix.csv — 覆盖矩阵
  - files\ — 140 个 PDF/PNG
- `scripts\generate_tests.py` — 生成测试集（会覆盖 tests\ 中的 files/manifest/coverage）
- `scripts\run_tests.py` — 完成测试、写入 logs 并断言期望
- `scripts\test_review_workflow.py` — 复核/人工更正回归（无 OCR）
- `scripts\test_measured_table_parser.py` — 《实测成果表》(点号+X+Y+D) 解析回归（无 OCR、无网络）
- `logs\tests\` — run_tests.py 的结果（case_*.json、report.json）

## 步骤

用当前运行时 Python（示例：`<venv>\Scripts\python.exe`，只读依赖）执行：

```powershell
$py = '<venv>\Scripts\python.exe'
$w  = '<repo>'

# 1. 生成/重新生成测试集（只写 tests\）
& $py "$w\scripts\generate_tests.py"

# 2. 元数据覆盖、哈希、stamp_logs 与透明/遮挡对照校验（不加载 OCR）
& $py "$w\scripts\run_tests.py" --metadata-only

# 3. 全量 OCR 断言（140 个；约数分钟）
& $py "$w\scripts\run_tests.py"

# 4. 选定类型或单个 case（id 子串）
& $py "$w\scripts\run_tests.py" --case translucent
& $py "$w\scripts\run_tests.py" --case pdf_native_single_span1_table_red_translucent --verbose

# 5. 复核/人工更正回归
& $py "$w\scripts\test_review_workflow.py"

# 6. 实测成果表（点号+X+Y+D）解析回归
& $py "$w\scripts\test_measured_table_parser.py"
```

run_tests.py 使用 scripts\test-config.json（路径按本机环境填写；运行时/模型只读），outputDir/logDir 指向 `<repo>\logs\tests`。它直接加载 scripts\runtime\app\proxy.py（源码），不走 WorkBuddy 已安装副本。

## 覆盖矩阵（140 case）

| 维度 | 取值 |
|---|---|
| file_type | pdf / image |
| parcel_case | single（1宗地） / multi（2宗地） |
| page_span | 1 / 2 / 3 页（每个宗地） |
| coordinate_style | table（X/Y表列） / map（宗地图拐点标注） |
| pdf_data_form | native（矢量文本） / raster（整页位图） |
| stamp_style | none / red_overlap / gray_overlap / red_translucent / gray_translucent |

- PDF：native/raster × single/multi × span1/2/3 × table/map = 24 组合 × 5 个 stamp_style = 120 PDF
- 图像：single/multi × table/map = 4 组合 × 5 个 stamp_style = 20 PNG（单张图片只有1页，跨页仅适用于 PDF）
- 共 140 个文件：5 种 stamp_style 各 28 个
- 所有坐标、名称、面积、印章都是合成脱敏数据
- 每个宗地 6 个点；table 使用《坐标转换成果表（合成测试）》列，map 在拐点旁写 点号 X=... Y=...（多宗地前缀 A/B）
- 跨 2 页为 3+3 点，跨 3 页为 2+2+2 点
- none 是最基础 28 个；其余 4 个带章组与对应 none 使用相同底稿/坐标期望

### 印章设计

- red_overlap alpha 50、gray_overlap alpha 45：原遮挡挑战组（保留，用于检测错误处理）。章心落在当页坐标文字框中心，与文字重叠。
- red_translucent alpha 20、gray_translucent alpha 18：透明度印章组。与对应的 overlap 组共享同一目标文字框和旋转角度（stamp_logs 完全相同），只降低墨色不透明度，模拟真实扫描中印章明度浅于黑色文字、通常不完全遮挡的情况。
- 每页 1 枚 360px 合成圆章，含外圈/内圈/五角星和“合成测试专用章 / 仅限测试”文字；不真实。
- manifest.json 的 stamp_logs 逐页记录 center_px / diameter / angle / target_text / target_bbox / overlaps_text_count。140 例中 112 个带章 case、288 页、共 1264 个文字框命中（最少1）。
- 透明章与对应 overlap 的 stamp_logs 必须完全一致（run_tests 校验）。

## 断言内容

run_tests.py 默认校验：

- 140 个唯一 case；5 种 stamp_style 各28；所有组合与文件 hash 匹配 manifest
- 带章 case 的 page_count=filled stamp logs，且每页 overlaps_text_count>=1；期望 parcels 与对应无章底稿一致
- 透明章 stamp_logs == 对应 overlap 版
- 逐宗地：point_count、point_ids、point_orders、pages、page_roles、area_m2（容差0.02）、source
- 逐点：order、point_id、x、y、page（坐标容差0.0005）；table 还校验 converted_x/converted_y
- page_index 的 parcel_ids/roles；meta.ocr_pipeline == image_ocr

## 参考结果（最后一轮全量）

- **127/140 通过**：none 28/28；red_overlap 19/28；gray_overlap 24/28；red_translucent 28/28；gray_translucent 28/28
- 56 个透明度印章 case 全部通过（56/56）
- 13 个失败全部来自原遮挡组（红章表格7、灰章表格4、红章地图2）。这些 case 用于暴露/验证错误处理与印章鲁棒性缺口，不修改期望来让它们通过
- 通过案例全部 review_state=ready；13 失败中6个被启发式标记 blocking issue，7个是看似合法但读错/漏位的静默错误（仍待用户复核）
- 全量约 735.8s（8 核测试机、200DPI；含进程/模型初始化）

## 复核层回归

test_review_workflow.py 读取 logs\tests\ 下的 case 与 correction_demo_patch.json，断言：

- needs_correction 状态和 blocking issue 可见
- 用用户提供的补丁 add_point A4 后 revision=1、issue resolved、review_state=ready、面积/点序/期望通过、review_token 变化、原结果未被修改
- 对应日志留在 results/correction_demo_*.json 与 logs\tests\report*.json

## 日志

- 每轮 run_tests.py 生成/覆盖 logs\tests\case_*.json 与 report.json（--case filter 写 report_<case>.json）
- logs\legacy\pre-refactor 保存结构重构前的旧测试结果、dist、archive 等历史快照
- 运行期 OCR 日志在 `<installRoot>\logs`（未改动）

## 实测成果表解析回归（2026-12-16）

原 140 合成矩阵的 table 维度只造了《坐标转换成果表》（序号+原点号+四列坐标），没有造真实样例中的《实测成果表》（点号+单列 X/Y+D，无序号）；mixed sources 也没有覆盖。
`scripts\test_measured_table_parser.py` 用小型合成 OCR 项验证：标题《实测成果表》、X/Y 表头 + 点号行；X/Y 同框（含粘成一串）可拆为两数；结果 source=measured_table、6 点/1 宗、页 points_count>0、无 page_without_points。
