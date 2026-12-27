# xyocr SKILL 构建指南

## 目标布局（AGENTS.md）

构建阶段仓库根：AGENTS.md、README.md、LICENSE、NOTICE、.gitignore、THIRD_PARTY_INVENTORY.csv、third_party_notices/、docs/、logs/、assets/、scripts/、logo/、build/；tests/ 是脚本生成的测试集（不进发行包）。logo/ 参与仓库且不被 .gitignore 排除；仅 xyocr-avatar-512.png 进入发行包。

- docs/SKILL.md、docs/DEPLOYMENT.md 进包；docs/TEST.md、docs/BUILD.md、docs/MEMORY.md、docs/TASK_CURRENT_VERSION.md 仅构建阶段。
- scripts/ 存放构建与运行脚本；只有白名单脚本及运行资源进包。
- assets/ 存 empty_r2010.dwg 模板（不是绘图脚本）。BatchPolyLine.lsp 位于 scripts/。
- logs/、build/、tests/ 不进发行包。

发行阶段（build/xyocr/ 与 zip 根一致，严格按 AGENTS.md）：
README.md、LICENSE、NOTICE、THIRD_PARTY_INVENTORY.csv、xyocr-avatar-512.png、third_party_notices/、SKILL.md、DEPLOYMENT.md、scripts/。
运行资源在 scripts/：ocr_evidence.py、ocr_job.py、reading_submit.py、result_store.py、merge_cache.py、merge_output.py、result_select.py、confirm_result.py、race_wait.py、readiness.py、ocr_contract.py、ocr_models.py、geometry_rules.py、path_util.py、upgrade_migrate.py、legacy_owned_files.json、install_manifest.json、BatchPolyLine.lsp、empty_r2010.dwg、config.example.json、pyproject.toml、uv.lock、.python-version、requirements.lock.txt、VERSION、THIRD_PARTY_NOTICES.md 等。**已删除** proxy.py、ocr_call.py、ocr_orientation.py（1.2.0 parser 退场）。

## 命令

    $py = '<venv>\Scripts\python.exe'   # 当前运行时；任意带依赖的 Python 也可
    & $py '<repo>\scripts\build_skill.py'

脚本返回 BUILD_OK 并打印 zip 文件路径、文件数、大小和 sha256。
生成：build\xyocr-skill-<version>.zip、build\xyocr-skill-<version>.manifest.json、build\SHA256SUMS.txt、可检查的 stage 目录 build\xyocr\、日志 logs\build_skill.log。
1.2.0 起 `assemble()` 还在 stage 生成 `scripts\install_manifest.json`（schema=xyocr.install_manifest.v1，version、files[{path,size,sha256}]，不含 manifest 自身），安装器读清单白名单复制到 stage、断言 stage 文件集合严格等于 manifest，并以旧/新清单差集清理旧自有文件；关键 native 步骤非零退出会 throw，只有全部成功才打印 INSTALL_OK。

## WorkBuddy 技能要求

按 WorkBuddy 开放平台 Skill 规范（https://open.workbuddy.cn/docs/skill）与 AGENTS.md：

- 技能是一个目录，根目录必须有 SKILL.md；YAML frontmatter + Markdown 正文。
- 必需 frontmatter：name、display_name、display_name_en、description、description_zh、description_en、version、author；可选 allowed-tools、examples_zh/en。allowed-tools 含 Bash, Read, Agent, TaskStop, ViewImage。
- 资源与许可证在技能目录内：scripts/、third_party_notices/、根级许可证。
- flat zip：根层直接 SKILL.md、DEPLOYMENT.md、README.md、LICENSE、NOTICE、scripts/ 等，无外层 xyocr/。
- 总大小 ≤ 3 MiB（3145728 字节），由 build_skill.py 硬校验。
- name 必须是 xyocr；version 必须是 x.y.z（当前 1.2.6）。

## 源 → 包映射

build_skill.py 只从以下来源收集：

| 包内路径 | 来源 |
|---|---|
| SKILL.md | docs\SKILL.md |
| DEPLOYMENT.md | docs\DEPLOYMENT.md |
| README.md、LICENSE、NOTICE | 仓库根同名文件 |
| THIRD_PARTY_INVENTORY.csv | 仓库根 |
| third_party_notices\*.txt | 仓库根 third_party_notices\ |
| scripts\*.py、scripts\install_skill.ps1 等 | scripts\（SKILL_SCRIPT_FILES 白名单） |
| scripts\BatchPolyLine.lsp | scripts\BatchPolyLine.lsp |
| scripts\empty_r2010.dwg | assets\empty_r2010.dwg |
| scripts\VERSION | docs\SKILL.md frontmatter.version |
| scripts\install_manifest.json | build 时自动生成（按 ZIP 同名文件列表） |
| xyocr-avatar-512.png | logo\xyocr-avatar-512.png |
| scripts\config.example.json、pyproject.toml、uv.lock、.python-version、requirements.lock.txt、THIRD_PARTY_NOTICES.md | scripts\ |

不会进入包：docs\TEST.md、docs\BUILD.md、docs\MEMORY.md、docs\TASK_CURRENT_VERSION.md、tests\、logs\、build 本身、logo\ 除 xyocr-avatar-512.png 外的生成脚本/字体/OFL/中间图像、旧 archive、开发用 generate_tests.py / run_tests.py / test_*.py / build_skill.py / generate_dwg_template.ps1 / test-config.json、__pycache__ 和本机 config.json。

## 校验（build_skill.py 自动）

- docs\SKILL.md 必需 frontmatter 字段齐全；name == xyocr；version x.y.z。
- zip 根层必须有 SKILL.md，不得有 xyocr/ 包裹；目录层级最多两级（根文件或 `顶层目录/文件`）；顶层恰好 README.md、LICENSE、NOTICE、THIRD_PARTY_INVENTORY.csv、third_party_notices/、SKILL.md、DEPLOYMENT.md、xyocr-avatar-512.png、scripts/。
- REQUIRED_RELEASE_ENTRIES 必须包含关键新模块（ocr_evidence/ocr_job/reading_submit/result_store/result_select/race_wait/readiness/geometry_rules/path_util/upgrade_migrate/install_manifest.json 等）。
- zip 禁止出现 scripts/proxy.py、scripts/ocr_call.py、scripts/ocr_orientation.py（旧 parser 入口）——残留即 BUILD_FAIL。
- zip 必须含 scripts/install_manifest.json，且其 files[].path 排序后 == zip 条目（除 manifest 自身）；manifest version == SKILL.md version。
- 不得含 __pycache__/*.pyc、logo/ 源目录；THIRD_PARTY_INVENTORY.csv 非空；条目均为相对路径，无 .. 或绝对路径；zip ≤ 3145728 字节。
- build manifest 记 version、zip 名、size、sha256、builtAt、files[]、entrypoint、package_root（空=zip 根）、release_layout、upload_layout、size_limit_bytes、within_size_limit 等；SHA256SUMS.txt 与实际一致。

## 其它生成脚本

- 生成测试集：scripts\generate_tests.py → tests\files + manifest.json + coverage_matrix.csv（1.2.0 数据未变）；scripts\generate_degraded_tests.py → tests\degraded\（模糊×透视交叉复合 55 case，详见 docs\TEST.md）。旧 tests\orientation 已随 orientation parser 退场删除。
- 离线测试：scripts\run_tests.py → logs\tests\...；单元测试见 docs\TEST.md。
- 生成 DWG 模板：scripts\generate_dwg_template.ps1 → assets\empty_r2010.dwg（需要本机 AutoCAD COM；改模板后重跑 build_skill.py 才能更新 scripts\empty_r2010.dwg）。
- 安装：解压 flat zip，运行 scripts\install_skill.ps1（默认 InstallRoot=SkillDir；-VenvDir/-ModelDir/-RuntimeDataDir 可另指，后者的 logs/objects 默认在 SkillDir 上级的 .xyocr-data）；见 docs\DEPLOYMENT.md。
- 生成 logo：`powershell.exe -NoProfile -ExecutionPolicy Bypass -File logo\scripts\build_avatar.ps1`；输出 logo\build\xyocr-avatar-1536.png 与 logo\xyocr-avatar-512.png，仅后者进包；日志写 logs\logo_build.log。

## 修改流程

1. 只改 docs 或 scripts（AGENTS.md 禁改；README 仅在用户要求时更新，保持极简）。
2. 需重生成测试集：scripts\generate_tests.py，随后 scripts\generate_degraded_tests.py（依赖旧 manifest）；改依赖：在 scripts 下用 uv lock 重新生成 uv.lock 并同步 requirements.lock.txt。
3. 运行 scripts\build_skill.py，确认 BUILD_OK 与 zip 顶层合规。
4. 查看 build\xyocr-skill-<version>.manifest.json 与 SHA256SUMS.txt。
5. 保留 build\xyocr\ 与 zip，不要手改。
