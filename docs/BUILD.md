# xyocr SKILL 构建指南

## 目标布局（AGENTS.md）

构建阶段仓库根：AGENTS.md、README.md、LICENSE、NOTICE、.gitignore、THIRD_PARTY_INVENTORY.csv、third_party_notices/、docs/、logs/、assets/、scripts/、logo/、build/；tests/ 是脚本生成的测试集（不进发行包）。logo/ 参与仓库且不被 .gitignore 排除；仅 xyocr-avatar-512.png 进入发行包。

- docs/SKILL.md、docs/DEPLOYMENT.md 进包；docs/TEST.md、docs/BUILD.md、docs/MEMORY.md 仅构建阶段。
- scripts/ 存放构建与运行脚本；只有白名单脚本及运行资源进包。
- assets/ 存 empty_r2010.dwg 模板与 assets/README.md 说明（都不是绘图脚本）。BatchPolyLine.lsp 是绘图脚本，位于 scripts/。
- logs/、build/、tests/ 不进发行包。

发行阶段（build/xyocr/ 与 zip 根一致，严格按 AGENTS.md）：
README.md、LICENSE、NOTICE、THIRD_PARTY_INVENTORY.csv、xyocr-avatar-512.png、third_party_notices/、SKILL.md、DEPLOYMENT.md、scripts/。
运行资源都在 scripts/ 下：proxy.py、ocr_models.py、ocr_contract.py、ocr_orientation.py、BatchPolyLine.lsp、empty_r2010.dwg、config.example.json、pyproject.toml、uv.lock、.python-version、requirements.lock.txt、VERSION、THIRD_PARTY_NOTICES.md。uv.lock 的依赖从 1.0.3 的 107 个包缩到 15 个：rapidocrlite 5.0.0a18 + pypdfium2 5.16.0 + openpyxl 3.1.5 + psutil 7.2.2 及其传递依赖。

## 命令

    $py = '<venv>\Scripts\python.exe'   # 当前运行时；任意带依赖的 Python 也可
    & $py '<repo>\scripts\build_skill.py'

脚本返回 BUILD_OK 并打印 zip 文件路径、文件数、大小和 sha256。
生成：build\xyocr-skill-<version>.zip、build\xyocr-skill-<version>.manifest.json、build\SHA256SUMS.txt、可检查的 stage 目录 build\xyocr\、日志 logs\build_skill.log。

## WorkBuddy 技能要求

按 WorkBuddy 开放平台 Skill 规范（https://open.workbuddy.cn/docs/skill）与 AGENTS.md：

- 技能是一个目录，根目录必须有 SKILL.md。
- SKILL.md 使用 YAML frontmatter + Markdown 正文。
- 必需 frontmatter 字段：name、display_name、display_name_en、description、description_zh、description_en、version、author；可选 allowed-tools、examples_zh/en 等。
- Skill 的资源目录和许可证资料均在技能目录内并由 SKILL.md 引用。本项目使用 scripts/（运行/绘图资源）、third_party_notices/ 与根级许可证资料。
- 压缩包是 flat zip：根层直接是 SKILL.md、DEPLOYMENT.md、README.md、LICENSE、NOTICE、scripts/ 等，**没有外层 xyocr/ 包裹目录**。
- 发行包总大小必须 ≤ 3 MiB（3145728 字节），由 build_skill.py 硬校验，超出则 BUILD_FAIL。
- name 必须是 xyocr；version 必须为 x.y.z（当前 1.1.0）。

## 源 → 包映射

build_skill.py 只从以下来源收集：

| 包内路径 | 来源 |
|---|---|
| SKILL.md | docs\SKILL.md |
| DEPLOYMENT.md | docs\DEPLOYMENT.md |
| README.md、LICENSE、NOTICE | 仓库根同名文件 |
| THIRD_PARTY_INVENTORY.csv | 仓库根 |
| third_party_notices\*.txt | 仓库根 third_party_notices\ |
| scripts\*.py、scripts\install_skill.ps1、scripts\first_run.py | scripts\（白名单：识别/复核/导出/绘图/服务/安装/首次运行） |
| scripts\proxy.py | scripts\ |
| scripts\BatchPolyLine.lsp | scripts\BatchPolyLine.lsp |
| scripts\empty_r2010.dwg | assets\empty_r2010.dwg |
| scripts\VERSION | docs\SKILL.md frontmatter.version |
| xyocr-avatar-512.png | logo\xyocr-avatar-512.png |
| scripts\config.example.json、pyproject.toml、uv.lock、.python-version、requirements.lock.txt、THIRD_PARTY_NOTICES.md | scripts\ |

不会进入包：docs\TEST.md、docs\BUILD.md、docs\MEMORY.md、tests\、logs\、build 本身、旧 archive、开发用的 generate_tests.py / run_tests.py / test_review_workflow.py / build_skill.py / generate_dwg_template.ps1 / test-config.json、__pycache__ 和本机 config.json。

## 校验（build_skill.py 自动）

- docs\SKILL.md 的 frontmatter 必须通过必需字段校验，否则 BUILD_FAIL
- name == xyocr；version 符合 x.y.z
- zip 根层必须有 SKILL.md，且不得出现 xyocr/ 包裹目录
- zip 目录层级最多两级：根目录文件，或 `顶层目录/文件`；不得再有 `scripts/runtime/app/...` 这类三级嵌套
- zip 顶层必须恰好是 AGENTS.md 发行阶段列出的 README.md、LICENSE、NOTICE、THIRD_PARTY_INVENTORY.csv、third_party_notices/、SKILL.md、DEPLOYMENT.md、scripts/
- zip 中必须有 xyocr-avatar-512.png、scripts/install_skill.ps1、scripts/first_run.py、scripts/draw_dwg.py、scripts/BatchPolyLine.lsp、scripts/empty_r2010.dwg、scripts/proxy.py、scripts/ocr_models.py、scripts/pyproject.toml、scripts/uv.lock、scripts/.python-version，不得含 __pycache__/.pyc、logo/ 源目录
- zip 必须包含非空的 THIRD_PARTY_INVENTORY.csv，否则 BUILD_FAIL
- 所有 zip 条目均为相对路径，无 ../ 或绝对路径；zip 文件大小 ≤ 3145728 字节
- manifest 记 version、zip 名、size、sha256、builtAt、files[]、entrypoint、package_root（空=zip 根）、release_layout、upload_layout、size_limit_bytes、within_size_limit 等
- SHA256SUMS.txt 与 zip 的实际 sha256 一致

## 其它生成脚本

- 生成测试集：scripts\generate_tests.py → tests\files + manifest.json + coverage_matrix.csv
- 完成测试：scripts\run_tests.py → logs\tests\...
- 生成 DWG 模板：scripts\generate_dwg_template.ps1 → assets\empty_r2010.dwg（需要本机 AutoCAD COM；改模板后必须重跑 build_skill.py，才能更新 scripts\empty_r2010.dwg）
- 安装 skill 发行包：scripts\install_skill.ps1（在解压后的技能包 scripts 目录运行；默认 InstallRoot=SkillDir，-VenvDir/-ModelDir 可另指）
- 生成 logo：`powershell.exe -NoProfile -ExecutionPolicy Bypass -File logo\scripts\build_avatar.ps1`（路径相对脚本自身，可在任意 cwd/含中文和空格的路径执行）；输出 logo\build\xyocr-avatar-1536.png 与 logo\xyocr-avatar-512.png，仅后者进包

## 修改流程

1. 只改 docs 或 scripts（AGENTS.md、README.md 禁改）
2. 需重生成测试集：运行 scripts\generate_tests.py；需改 DWG 模板：运行 scripts\generate_dwg_template.ps1；改依赖：在 scripts 下用 uv lock 重生成 uv.lock（并同步 requirements.lock.txt）
3. 运行 scripts\build_skill.py，确认 BUILD_OK 与 zip 顶层合规
4. 查看 build\xyocr-skill-<version>.manifest.json 与 SHA256SUMS.txt
5. 保留 build\xyocr\ 与 zip；不要再手改它们
