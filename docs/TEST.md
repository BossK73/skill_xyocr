# xyocr 1.2.7 测试指南（构建阶段，不入发行包）

当前版本已移除坐标解析器。`run_tests.py` 只做 **OCR token 证据的坐标数值召回**：对每个合成 case 渲染页图、运行 RapidOCRLite，检查 evidence 的 token 数字是否包含期望 x/y（容差 0.0005）。点对语义由模型 reading_submit 与离线单测校验；不再判断点号/宗地/跨页结构。

## 数据集（tests/）

- **基础矩阵**：`tests/manifest.json` + `tests/files/` + `coverage_matrix.csv`，`scripts/generate_tests.py` 生成，154 case（table / map / aux_table / area_table，跨 1–3 页、印章与干扰列等，全部脱敏合成）。
- **降质复合集**：`tests/degraded/`，`scripts/generate_degraded_tests.py` 生成，55 case（模糊×透视 16 格 + 覆盖数组 + 3 锚点），`--suite degraded|all`。
- **旧 orientation 数据集已移除**（对应生成器与 parser 测试已删；旋转恢复由 `ocr_job.py` 的 rotate-retry 覆盖，不再需要独立图片集）。
- 旧 parser 专用测试（flexible/measured/decimal/orientation/upscale/review_workflow）随 parser 退场删除；不要恢复。

## 离线单测（不需要 OCR 推断/网络）

用虚拟环境内的 Python（示例：`<venv>\Scripts\python.exe`）执行：

**临时目录**：Windows 的 CPython 3.12.16 会把 `tempfile.mkdtemp` 的 `0o700` 变成只含 CREATOR OWNER 的 ACL，当前用户随后无法访问 `TemporaryDirectory(dir=logs)` 建的目录（WinError 5）。因此所有使用 `tempfile.TemporaryDirectory` 的测试文件都在 `sys.path.insert(0, str(HERE))` 后 `import xyocr_test_temp`：它只在测试进程里把 `tempfile.mkdtemp` 换成不带 mode 的 `os.mkdir`（继承 `logs/` 的 ACL），不进入发行包。新增使用临时目录的测试也要加这一行，不要绕过它直接使用 `TemporaryDirectory`。

```powershell
$py = '<venv>\Scripts\python.exe'
$w  = '<repo>'
foreach ($t in 'test_reading_workflow.py','test_draw_confirmation_contract.py','test_autocad_state.py','test_upgrade_compat.py',
                'test_ocr_engine_contract.py','test_cache_versioning.py','test_ocr_job_protocol.py',
                'test_auto_reading.py','test_readiness.py','test_privacy_audit.py','test_degraded_dataset.py',
                'test_security_review_regression.py','test_background_notification_contract.py','test_market_mtime.py',
                'test_merge_cache.py','test_merge_output.py') {
  & $py "$w\scripts\$t"; if ($LASTEXITCODE -ne 0) { throw "FAILED $t" }
}
```

覆盖范围：

- `test_reading_workflow.py`：reading 校验 → 复核 → 更正 → 确认回执 → scope 缓存 → 子集失效；几何自相交/重复顶点/凹多边形、平移不变性；预授权只绑定当前 scope/revision/token；`--out` 不覆盖、input_sha256 格式；重复 parcel id；user_coords order（乱序排序/重复/缺号/非整数）；`review_result --limit` 不得发可绘图 token。另含 `reading_submit.py --show-rules` 规则输出与 SKILL §3 决策表一致性回归（含 source=vision 带 --evidence 不触发 point_id_unverified）。
- `test_draw_confirmation_contract.py`：draw_dwg 的 `--parcel` / `--order` 校验失败不写确认回执、不建 confirmed 索引；同一 token 重复 confirm_result 幂等（原回执、原 confirmed_at，不多写一份）；FILEDIA 两次恢复失败时 `ok:false` 但保留 DWG/DXF，JSON 带 `artifacts_written:true`。
- `test_auto_reading.py`：合并 XY、X/Y 分列（反序表头）、面积/边长串排除、坏行/未消费 token/缺页/多表 fail-closed；跨页同名续接、不同名拆宗、同页多表拒绝；置信度阈值（0.90 边界、混合、点号置信度）；autoread 成功/失败 CLI。
- `test_ocr_job_protocol.py`：prepare/run、取消真实 `run <job_id>` worker 与外来 pid、tokens/stop-vision/trusted 门控、迟到 reading、batch 状态；rotate-retry 保留 issue；by_key 缓存版本门与 `--force` 孤儿 job；`cmd_run` 自动旋转 + 2× LANCZOS 放大插值；`launch` 仅 deprecated 空回执，受管后台 `run` → `wait-trusted` 握手（见 pid→ocr_trusted、无 pid 到 startup grace→ocr_not_started、心跳防误报、stalled 看门狗、safety timeout）；OCR 严格胜出门（`autoread_ready is True`）、双向停止、vision `evidence=None` 纯校验与置信度边界、`both_untrusted` 兜底及重试等待、缓存；`batch_job.py gate` 不启动 worker，`race-wait` select；`viewed_images` 透传；vision retry enhance；`prepare --show-review` 缓存命中一调用直出整表（不渲染/不建 job/不启动 OCR），未命中与 `--force` 保持原 JSON，SKILL 契约锁定（含 §1A 与 miss 后 Bash description 新文案）；无 config 的 `lookup`/`--output-dir`（自定义安装）、`ocr_ready`/`vision_first` 与 `--skip-accore-sync` 冷启动标记也有覆盖；已完成的 OCR 结果（如 host 调优 batch 8）在无 config、Bootstrap 后或 OCR 设置变化后仍按源文件 hash+scope 命中，换文件/换 scope 才 miss。 `lookup --review-out` 写 UTF-8 原表并回 `review_path`，空行保留可渲染 GFM；`wb_cache_lookup.ps1 -ShowReview` 走该桥接（PowerShell 工具吞空行）。 正常缓存查先走 Bash `wb_cache_lookup.sh`（常见安装根找 WorkBuddy Python，无 venv/config 也可，`-S` 标准库 lookup，直接 stdout 原表）；仅 `workbuddy_python_not_found` 才走 PowerShell 的 `review_path` 兜底。 命中 env-check：`readiness.quick_readiness`（find_spec+model hash）能报 `envReady:false`/`missingModules`/`missingModels`；缓存表后附 `XYOCR_ENV_NOT_READY` 行，`--env-check` 的 JSON/`--review-out` 带 env_ready 字段，两个 wrapper 都传 flag，SKILL 指示立即后台补装。 快查 miss 后 `prepare --skip-cache-lookup` 不再 lookup（spy 0 次），`cmd_lookup` 输出 `hostProbeDone` 免得 Read config。 宽高都超 `VISION_MAX_SIDE` 的页面在 enhance 时生成 overview，cap 内可满足时另生成二维 zoom 网格（floor 1.05、覆盖全页、max side≤2000、RGBA 白底合成），prepare 轻量轮不生成。
- `test_autocad_state.py`：AutoCAD 只读入口 sync、显式 probe 重扫、保留当前有效选择并纳入候选、`probe --preserve-accore` 对 not_found 会重新扫描并自动选中单候选（有效选择仍不重扫）、needs_choice 不自动选、预检绑定与失败清门；深扫跳过 `$Extend`、System Volume Information 等系统目录。
- `test_upgrade_compat.py`：旧文件/旧配置迁移、清理范围限定 scripts/ 空父目录、新模型校验通过才清旧模型、rapidocr/_skills 清理、安装器失败门禁/BOM/白名单 probe 的静态断言；覆盖 `-BootstrapOnly`、锁定 Pillow/pypdfium2 最小安装与便携 `wb_cache_lookup.ps1` 白名单。
- `test_readiness.py`：imageReady / pdfReady；模块探测来自配置的 pythonExe 子进程。
- `test_ocr_engine_contract.py`：模型 manifest、RapidOCRLite token 适配、evidence 结构。
- `test_cache_versioning.py`：证据缓存仍须匹配引擎/模型/DPI；已完成的 result 按源文件 hash+scope 复用、不受 OCR 设置变化影响，但仍拒绝旧 reading schema、不同 scope。
- `test_privacy_audit.py`：文档≤200 行，无本机路径/用户名/实测数字；README 保持抽象（无数字）；DEPLOYMENT 仅安装内容；校验使用 `TemporaryDirectory` 的 `test_*.py` 都导入 `xyocr_test_temp`，且该 helper 不在 `build_skill` 发行白名单。
 - `test_security_review_regression.py`：锁定 1.2.1 触发 WorkBuddy 内容审查误报的旧措辞不再存在于 SKILL.md，并校验 1.2.7 版本元数据；锁定静默执行/不写 Markdown 日志（含 `.workbuddy/memory`）及原表豁免措辞禁令的契约；锁定最终回复只用四列精简点表，不显示 `REVIEW_TOKEN=` 或内部字段，不整段转发 `--show-review` 原文；锁定多文件逐文件分表（加粗文件小标题、序号每份从1起）、禁止拼成一张总表或加「文件」列；锁定 §1c 合并组用一张合并组表（不是逐文件表）、本轮上传成员整行加粗、合并组内分别问单图结果和合并关系、两项都确认才绘制，且明确只绘制本图才 drop；另锁定预授权只能由用户实际消息明确触发，SKILL/review_result/draw_dwg 不得声称“用户本轮开头已明确预授权”。
- `test_background_notification_contract.py`：锁定 SKILL.md 的 TaskOutput 消费规则，覆盖单文件、批量及竞速各收尾路径；1.2.7 锁定 `gate`/`wait-trusted` 返回后先 `block=false` 查终态、**未决 run 不得 block=true**（不推迟 race_wait）、竞速结论后立刻 `block=true`、`No task found` 用 status 确认、迟到通知不得重发点表/序号/确认问句，也不得回复任何文字（已删除「后台任务已结束，以上结果不变。」，到本轮最后确认段为止）。
- `test_degraded_dataset.py`：降质集 sha256/继承/16 格/361 对/3 锚点（无 OCR）。
- `test_merge_cache.py`：1.2.6 输入类型 `image`/`pdf` 与 1.2.5 旧缓存的无字段兼容；`merge_cache.py` 的有序合并保存/校验/确认、缺图与新增检测、单图更正保留标记、替换旧合并、`drop` 清空 `current`/`confirmed` 标记并可再次 `save`；show-review 内控行、批量字段透传和 SKILL 契约（合并组表/高亮/分阶段确认话术）；两组合并同批不互判新增、缺图+新增、`--merge-id` 回查、`single_cache_unavailable` 与显式 `unknown` 保留；并新增 PDF 隔离回归——PDF 不能 save 进合并、check 仅把图像列为候选/new_inputs、PDF lookup 不出现 merge_cache、drop 图像合并后 PDF 当前索引与结果文件逐字节不变。
- `test_merge_output.py`：按 `merge_id` 从当前单图结果现场合成合并视图（顺序拼接、跨图邻接/首尾去重、page 顺序、单一宗地面积）；`export_coords.py --merge-id` 只写一张合并 CSV；单图确认后 `draw_dwg.py --merge-id` 走同一次 LISP 绘制，未确认成员被 `MERGED_MEMBER_UNCONFIRMED` 拒绝；单图更正后须重新确认、输出自动取新修订；新增“先 confirm_result 各成员 → save_merge 新合并 → 合并绘制门”的顺序验证。
- `test_market_mtime.py`：模拟 WorkBuddy 的 packageMtime/contentBaselineAt 判定；运行态/config 写入后 mtime 回拨到基线内，manifest 包文件（如 SKILL.md）保持可识别编辑；原子写和 select-accore 写 config 自动 pin；first_run probe 自动选中新 AutoCAD、运行时发现已选 AutoCAD 被卸载并清除选择、模拟 venv/models 重装的新文件也会 pin；子进程退出时 atexit 会 pin 新写入与 `__pycache__`；安装器默认 `logs`/`objects` 指向 `.xyocr-data`。

## OCR 数值召回基准

```powershell
& $py "$w\scripts\run_tests.py" --metadata-only
& $py "$w\scripts\run_tests.py" --metadata-only --suite all
& $py "$w\scripts\run_tests.py" --case pdf_native_single_span1_table --model-dir '<models>\ppocrv6'
& $py "$w\scripts\run_tests.py" --limit 5 --allow-failures --model-dir '<models>\ppocrv6'
& $py "$w\scripts\run_tests.py" --suite degraded --allow-failures --model-dir '<models>\ppocrv6'
& $py "$w\scripts\run_tests.py" --suite all --allow-failures --model-dir '<models>\ppocrv6'
```

- 默认使用 `scripts\test-config.json` 的 modelDir；目录不在仓库时用 `--model-dir`。
- `--suite`：base（默认 154）/ degraded（55）/ all（209）；`--case`/`--limit` 的局部报告写 `report_partial*.json`；全量写 `logs\tests\report*.json`。
- 输出为 `logs\tests\case_<id>.json` 与 `logs\tests\evidence\<case>\`（本地，不入库）。数值召回不是语义正确率；真实 OCR 矩阵会写 `logs/tests`，未获许可不要跑全量。
- 旋转恢复：`ocr_job.py run` 在 evidence_ready 且 autoread 不 ready 时自动尝试 90/180/270°（记 `auto_rotation`）；也可手动 `ocr_job.py rotate-retry <job_id> [--degrees ...] [--upscale 2] --config <cfg>`。旋转候选不得清掉原未解决 issue；缺页（pages_total/selected_pages 不覆盖）会产生 blocking issue，不得 ready。

## 断言/产物

- metadata-only：manifest cases 非空、id 唯一、文件存在且 sha256 匹配、每 case 有期望坐标。
- run_tests：`ocr_evidence.build_evidence` → 保存 evidence/pages → 比对 token 数字与期望 x/y。
- 生成器与断言见 `scripts/generate_tests.py`、`scripts/generate_degraded_tests.py`、`scripts/test_degraded_dataset.py`。
