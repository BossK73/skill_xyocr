# AGENTS.md

本文件禁止由 AI 修改。

skill-xyocr（简称 `xyocr`）从 PDF 或截图中提取用地坐标，导出坐标 `.csv` 文件，绘制用地红线 `.dwg` 及 `.dxf` 文件的 Windows WorkBuddy Skill。

输入的 图像通过本地 OCR 识别，输入的 PDF 被渲染成图像后通过本地 OCR 识别。

## 一、文件生命周期

本项目根据生命周期不同，文件归属可分为三个阶段：
1. 构建阶段；
2. 发行阶段；
3. 运行阶段。

### 1. 构建阶段

指源代码编辑阶段，遵循以下文件结构：
```
AGENTS.md    描述本项目总体原则，禁止由 AI 编辑，不被构建至发行包内；
README.md    给用户的简介，禁止由 AI 编辑，会被构建至发行包内；
LICENSE    Apache 2.0 协议，会被构建至发行包内；
NOTICE    声明文件，会被构建至发行包内；
.gitignore    Git 所需文件，不被构建至发行包内；
THIRD_PARTY_INVENTORY.csv    第三方声明，会被构建至发行包内；
/third_party_notices/    第三方声明，会被构建至发行包内；
docs/    存放各类文档；
docs/SKILL.md    技能文件本体，可以由 AI 编辑，会被构建至发行包内；
docs/DEPLOYMENT.md    描述安装本技能的具体步骤和首次运行前的优化过程，可以由 AI 编辑，会被构建至发行包内；
docs/TEST.md    描述如何运行 OCR 测试集的文档，可以由 AI 编辑，不被构建至发行包内；
docs/BUILD.md    描述如何构建发行包的文档，可以由 AI 编辑，不被构建至发行包内；
docs/MEMORY.md    仅构建阶段的跨版本工程记忆：只记仍约束后续修改的架构不变量、易错边界和关键资料入口；不记版本待办、事故经过、验收结果、测试清单或已由规范、代码、测试写明的细则；可以由 AI 编辑，不被构建至发行包内，禁止写与实机或实际用地敏感的数据；
docs/TASK_CURRENT_VERSION.md    保存当前版本的审阅意见、决定、改进计划与验收记录，新版本开始时归档并重置；问题关闭后，只将仍跨版本成立的不变量提炼进 MEMORY.md，已有规范、代码、测试写明的仅留索引；可以由 AI 编辑，不被构建至发行包内；
docs/VISUALIZATION.md       可视化分层与手动触发约定，不被构建至发行包内；
docs/VISUAL_CURRENT_VERSION.md    对应版本的可视化分析说明，不被构建至发行包内；
logs/    存放构建过程、制作logo、运行测试的日志文件，不被构建至发行包内，也不应被 Git 追踪；
assets/    存放 AutoCAD 2020 版 .dwg 文件模板，和构建过程中的临时资源，不包括绘图脚本；
assets/.npm-cache/    可视化 npm 缓存，不被构建至发行包内，也不被 Git 树追踪；
scripts/    存放用于生成测试集、执行测试、生成 .dwg 模板、绘制图形、构建发行包、安装发行包等各项工作的脚本；
scripts/<用于生成测试集的脚本>    仅用于构建阶段，不被构建至发行包内；
scripts/<用于执行测试的脚本>    仅用于构建阶段，不被构建至发行包内；
scripts/<用于生成 .dwg 模板的脚本>    仅用于构建阶段，不被构建至发行包内；
scripts/<用于绘制图形的脚本>    绘图脚本，会被构建至发行包内；
scripts/<用于构建发行包的脚本>    仅用于构建阶段，不被构建至发行包内；
scripts/<用于安装发行包的脚本>    安装脚本，会被构建至发行包内；
scripts/<pyproject.toml><uv.lock><.python-version>    在构建阶段维护的 UV Python 虚拟环境解释器和依赖锁定文件；
scripts/visualization/            可视化生成脚本、模板与依赖清单，不被构建至发行包内；
logo/    存放项目 logo 的生成脚本、字体、许可文本和产物，仅有产物会在构建发行包时被放在发行包顶层；
build/    存放构建好的发行包及代码可视化成果，不被追踪至 Git 树；
build/visualization/<version>/     按版本生成的可视化成果，不被构建至发行包内，也不被 Git 树追踪；
tests/    由脚本脱敏生成的测试数据集，不被构建至发行包内，用于测试的数据集应当被追踪。
```

**禁止** 追踪任何日志文件到 Git 树。

构建阶段 **仅修改文档和脚本**，其他内容均由文档指导，再由脚本生成或处理。

构建阶段还维护 Python 运行依赖的 uv 锁定文件，均在 `/scripts/` 文件夹下：
- `pyproject.toml` 声明运行时依赖；
- `.python-version` 固定解释器版本（3.12.16）；
- `uv.lock` 固定全部直接/间接依赖的版本、来源与校验哈希；
- 依赖或 Python 版本变更时必须用 uv 重新生成 `uv.lock`（`uv lock`）并一起提交。

### 2. 发行阶段

该阶段在构建得到发行包之后，用户实际安装前。

被构建的发行包必须满足 WorkBuddy 开放平台对 SKILL 的打包要求（`https://open.workbuddy.cn/docs/skill`）：
- 技能是一个目录，根目录必须有 `SKILL.md`；
- SKILL.md 使用 `YAML frontmatter` + `Markdown` 正文；
- 必需 frontmatter 字段：`name`、`display_name`、`display_name_en`、`description`、`description_zh`、`description_en`、`version`、`author`；
- 可选 frontmatter 字段：`allowed-tools`、`examples_zh/en` 等；
- Skill 的资源目录和许可证资料均在技能目录内并由 `SKILL.md` 引用；
- 压缩包是 **flat zip**：根层直接是 SKILL.md；
- 发行包总大小必须 ≤ **3 MiB**（3145728 字节）；
- version 必须为 **x.y.z**；
- 嵌套目录不得超过 **2** 层。

以下是 `SKILL.md` 头部 `YAML frontmatter` 的样板：
```
---
name: xyocr
display_name: xyocr 绘制用地红线
display_name_en: xyocr identify and draw land red line
description: 从图像或 PDF 识别、导出用地坐标 (X,Y) 并调用本机 AutoCAD 绘制用地红线。<version> <用通俗简洁的语言描述该版本的主要改进>。
description_zh: 从图像或 PDF 识别、导出用地坐标 (X,Y) 并调用本机 AutoCAD 绘制用地红线。<version> <用通俗简洁的语言描述该版本的主要改进>。
description_en: Identify and export land coordinates (X,Y) from images or PDFs and invoke local AutoCAD to draw land red line. <version> <Summarize what's new in this version in plain language>.
version: <version>
author: 李靖康
allowed-tools: Bash, Read, Agent, TaskStop, ViewImage, PowerShell
examples_zh:
  - 识别这张宗地图里的坐标
  - 把识别结果导出为 CSV
  - 绘制闭合红线 DWG
examples_en:
  - Recognize the coordinates in this parcel map
  - Export the recognized coordinates to CSV
  - Draw a closed redline DWG
---
```

发行包遵循以下文件结构：
```
README.md    给用户的简介；
LICENSE    Apache 2.0 协议；
NOTICE    声明文件；
THIRD_PARTY_INVENTORY.csv    第三方声明；
/third_party_notices/    第三方声明；
SKILL.md    技能文件本体；
DEPLOYMENT.md    描述安装本技能具体步骤和首次运行前优化过程的文档；
xyocr-avatar-512.png    项目 logo；
scripts/    包含初始化安装所需的各项基础脚本；
scripts/<pyproject.toml><uv.lock><.python-version>    用于锁定 UV Python 虚拟环境解释器和依赖的文件。
```
以上文件均会在运行阶段被安装到 WorkBuddy 技能的默认存放位置。

安装器必须按 `uv.lock` 锁定安装（`uv sync --locked`），不得临时安装未锁定的包。

发行包只从 `logo/` 取 `xyocr-avatar-512.png` 并放在 zip 顶层；`logo/` 在构建阶段的脚本、字体、OFL 文本、中间图像和日志不进入发行包。

生成发行包前，**务必** 剔除各文档、代码注释及测试数据集中的具体用地数据、实机运行及测试数据；确实需要体现这些数据时，必须进行脱敏和模糊化处理。

### 3. 运行阶段

用户将发行包安装至实机，实际使用的阶段。

首次运行，Agent 根据被 `SKILL.md` 引用的部署文档，利用安装脚本向用户指定位置或存放 WorkBuddy 技能的默认位置展开安装。

初次安装时，应完成以下准备工作：
- 向用户显示 "xyocr 正在初始化，将花费时间下载 OCR 模型及配套环境，请耐心等待"，这一步至关重要，可以让用户获得直观的反馈，避免让用户在下载期间认为技能没有正常工作；
- 建立初始化阶段的任务列表，向用户展示，以便用户可以实时了解初始化进度；
- 建立运行阶段的文件结构；
- 探测 UV 等基础组件，补齐缺少的部分；
- 部署 Python 虚拟环境；
- 下载 OCR 模型；
- 探测本机硬件配置，正确配置 OCR 引擎的运行参数；
- 探测本机 WorkBuddy 技能的默认安装位置；
- 探测本机 `accoreconsle.exe` 的所有版本和所在位置，存在多个版本时，请用户指定要使用的版本，将结论应用于配置参数。不存在 `accoreconsle.exe` 时，技能不执行最后的 `.dwg`、`.dxf` 生成，但仍然可以执行这之前的步骤；
- 探测 `accoreconsle.exe` 有无阻碍后续绘图的系统参数，予以更正；

除发行阶段已存在的文件结构外，运行阶段还需要以下文件结构：
```
- SkillDir / InstallRoot 下的 `/config.json`、`/venv/`、`/models/`。
- RuntimeDataDir 下的 `/logs/`（`logDir`）与 `/objects/`（`outputDir`）。
```

默认 `RuntimeDataDir=%USERPROFILE%\.workbuddy\skills\.xyocr-data`，即 `%USERPROFILE%\.workbuddy\skills\.xyocr-data\logs` 与 `...\objects`，位于 xyocr 技能目录之外。安装时可用 `-RuntimeDataDir <目录>` 覆盖；已有 config.json 中的 `logDir`、`outputDir` 保持不变。`/venv/`、`/models/`、`/config.json` 默认仍在 `SkillDir`，可分别用 `-VenvDir`、`-ModelDir`、`-InstallRoot` 另指。

运行阶段遵循以下工作流程：
1. （仅在首次运行）初始化；
2. 获取用户输入的图像或 PDF，查找缓存；
3. （仅针对 PDF）渲染为图像；
4. 本地 OCR 与子代理 ViewImage 并行竞速识别图像并自检；
5. 由接入的 AI 模型分层渐进式地处理识别结果，应对识别异常（将数字识别为字符、印章遮挡等）、同一用地坐标跨页、同一用地相邻或首尾坐标去重、单文件内存在多块用地、多文件批处理等情况：
6. 用户确认或调整识别结果。如果用户直接提供了各坐标的文字或储存有坐标文件的具体文本的储存位置，按行列重新显示各坐标，让用户确认；
7. 检查用户的反馈，检查无误后生成 `.dwg`、`.dxf`、`.csv`；
8. 记录 log，成功时只记录简要信息，遇到严重失败才详细记录，**禁止** WorkBuddy 写任何额外的 Markdown 日志；
9. 将 AutoCAD 的 `FILEDIA` 参数恢复为 `1`，以便用户正常使用。

## 二、运行时架构设计

技能运行时的架构按照下文设计，具体流程、命令和状态转换以 `docs/SKILL.md`、`scripts/` 实现和回归测试为准：
- 用户：提供输入，更正数据，进行确认，在中途施加指令；
- 状态层：储存技能、大模型及实机环境状态，出现更新后需立即回拨 mtime 以确保 WorkBuddy 显示的技能来源不产生变化；
- 证据与缓存层：此部分位于技能目录之外，用于缓存已识别的文件，记录识别数据及日志；
- 执行层：指调用 accoreconsole 的脚本，本地安装的 OCR 引擎与针对 WorkBuddy SubAgent 的指令，用于执行具体动作；
- 调度与交互层：由大模型负责。
  1. 调度本地 OCR 与 SubAgent Viewimage 竞速并行；
  2. 与用户交互，进行数据筛选、分块，进行错误处理。

### 运行时关键机制：
- 技能应能敏锐探测实机的 AutoCAD 的变化；
- OCR 与子代理 viewimage 并行竞速，仅在需要对比核实时等待，否则丢弃相对较慢的一方；
- OCR 引擎的异常识别结果 **不得** 阻塞流程运行，出现异常后，业OCR 链路先自我复核，经复核仍存疑时提交反馈；
- 子代理不得承接重型任务，不得安装重型依赖，用后即焚，但可自主复核 Viewimage 结果，经复核仍存疑时反馈给主代理；
- 业务层需对双链路信息进行分层渐进式的判断和处理，无法决断的内容交由用户确认；
- 业务层需要用图像复核时，应复用子代理的图像，以减少 Token 消耗；
- 用户确认后，应当检查用户给出的数据；
- 复核无误的信息应返回至缓存层进行更新；
- 进行最终绘制生成前，**必须** 由用户确认数据，但有用户显式声明提供预先授权的情况除外。例如，用户一次性提供了多个输入来源，同意直接绘制识别结果无异常的坐标，则仅要求用户确认存疑、遗漏或出错的识别结果，其余结果直接进入绘制。用户没有显式声明提供预先授权时，仍然需要向用户展示识别结果，获取用户确认。

## 三、全生命周期代码约束

- .ps1 脚本仅使用兼容 `Windows PowerShell 5.1` 的语法，并且 **强制** 使用 Windows PowerShell 5.1 执行；
- 各脚本内的路径均按 **相对路径或外置参数** 编写；
- 脚本内的注释必须是纯英文；
- Python、PowerShell、Autolisp 代码及其运行环境必须使用 `ANSI`，以避免意外的错误；
- AutoLisp 脚本内禁止出现非 ANSI 字符，即使是作者名字也不行，以避免执行时因编码导致出错；
- 如果脚本所在路径出现了非 ANSI 字符，拷贝一份到纯 ASNI 临时路径之后再执行；
- `BatchPolyLine.lsp` 内与 `https://github.com/BossK73/AutoPolyLineLisp` 不同的每一行，都应该按照 Apache 2.0 协议的规定注明改动内容、原因及日期；
- 中文等 Unicode 字符以外置参数的形式储存；
- 绘图时静默调用 `accoreconsole.exe`，不得干扰用户的前台工作；
- `SKILL.md` 等 Markdown 文档必须尽可能简短，直击要害，除 `TASK_CURRENT_VERSION.md` 外，每个 Markdown 总量控制在 **200** 行以内，如果追加的内容超过了这个限制，应摒弃无关、无用及废弃的信息，并将关键点落实到代码里；
- 文档单一事实源：SKILL.md、代码与回归测试是运行规范的唯一来源；TEST.md、BUILD.md 分别维护测试与构建步骤；TASK_CURRENT_VERSION.md 只记当前版本账本，MEMORY.md 只记跨版本不变量和索引。同一事实只写一处，其余引用；
- 使用虚拟环境内的 Python 进行测试，对于仅被测试需要而实际运行不需要的库和组件，都不纳入 uv 锁定范围，以防技能安装和初始化时引入不必要的组件；
- 未获用户显式许可时，Agent 不得代为向 Git 树进行 commit、pull 等操作；确有获得用户授权可提交时，必须使用 GPG 签名；
- 当实机安装了旧的技能包时，新版本技能包应能妥善处理旧版本残余，但升级时仍保留本机 `accoreconsole.exe` 探测结果、技能配置、虚拟环境、OCR 模型、识别过的历史文件及其索引。除非技能架构发生了重大改动，或是实机环境发生了重大改动，否则只清理和替换必要的文件；
- 可视化分析属可选的非主线工作，仅在用户明确手动要求时生成；说明放 docs/VISUAL_CURRENT_VERSION.md，脚本放 scripts/visualization/，成果放 build/visualization/<version>/；不得加入安装、运行、测试或默认构建，不进入发行包；npm 缓存只放 assets/.npm-cache/ 且不追踪。

## 四、绘图标准

- 用地红线所在的图层，图层颜色索引为 1，图层名称名为 `arch-site`；
- 绘制的用地红线使用 `ACAD_ISO05W100` 线型，即 `ISO long-dash-double-dot`；
- 绘制的用地红线必须闭合；
- 宗地坐标的 `(X,Y)` 互相置换后，得到 AutoCAD 绘制时各点的 `(X,Y)`。