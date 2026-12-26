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
/AGENTS.md    描述本项目总体原则，禁止由 AI 编辑，不被构建至发行包内；
/README.md    给用户的简介，禁止由 AI 编辑，会被构建至发行包内；
/LICENSE    Apache 2.0 协议，会被构建至发行包内；
/NOTICE    声明文件，会被构建至发行包内；
/.gitignore    Git 所需文件，不被构建至发行包内；
/THIRD_PARTY_INVENTORY.csv    第三方声明，会被构建至发行包内；
/third_party_notices/    第三方声明，会被构建至发行包内；
/docs/    存放各类文档；
/docs/SKILL.md    技能文件本体，可以由 AI 编辑，会被构建至发行包内；
/docs/DEPLOYMENT.md    描述安装本技能的具体步骤和首次运行前的优化过程，可以由 AI 编辑，会被构建至发行包内；
/docs/TEST.md    描述如何运行 OCR 测试集的文档，可以由 AI 编辑，不被构建至发行包内；
/docs/BUILD.md    描述如何构建发行包的文档，可以由 AI 编辑，不被构建至发行包内；
/docs/MEMORY.md    仅用于构建阶段的记忆文件，可以由 AI 编辑，不被构建至发行包内，禁止写与实机或实际用地敏感的数据；
/docs/TASK.md    保存针对当前版本的审阅意见及改进计划，可以由 AI 编辑，不被构建至发行包内；
/logs/    存放构建过程、制作logo、运行测试的日志文件，不被构建至发行包内，也不应被 Git 追踪；
/assets/    存放 ACAD 2020 版 .dwg 文件模板，不包括绘图脚本；
/scripts/    存放用于生成 OCR 测试集、完成 OCR 测试、生成 .dwg 模板、绘制图形、构建发行包、安装发行包等各项工作的脚本；
/scripts/<用于生成 OCR 测试集的脚本>    仅用于构建阶段，不被构建至发行包内；
/scripts/<用于完成 OCR 测试的脚本>    仅用于构建阶段，不被构建至发行包内；
/scripts/<用于生成 .dwg 模板的脚本>    仅用于构建阶段，不被构建至发行包内；
/scripts/<用于绘制图形的脚本>    绘图脚本，会被构建至发行包内；
/scripts/<用于构建发行包的脚本>    仅用于构建阶段，不被构建至发行包内；
/scripts/<用于安装发行包的脚本>    安装脚本，会被构建至发行包内；
/scripts/<pyproject.toml><uv.lock><.python-version>    在构建阶段维护的 UV Python 虚拟环境解释器和依赖锁定文件；
/logo/    存放项目 logo 的生成脚本、字体、许可文本和产物，仅有产物会在构建发行包时被放在发行包顶层；
/build/    存放构建好的发行包；
/tests/    由脚本脱敏生成的测试数据集，不被构建至发行包内，用于测试的数据集应当被追踪。
```

**禁止** 同步任何日志文件到仓库。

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
description: 从图像或 PDF 识别、导出用地坐标 (X,Y) 并调用本机 AutoCAD 绘制用地红线。<version> <描述该版本的主要改进>。
description_zh: 从图像或 PDF 识别、导出用地坐标 (X,Y) 并调用本机 AutoCAD 绘制用地红线。<version> <描述该版本的主要改进>。
description_en: Identify and export land coordinates (X,Y) from images or PDFs and invoke local AutoCAD to draw land red line. <version> <major updates>.
version: <version>
author: 李靖康
allowed-tools: Bash, Read
examples_zh:
  - 识别这张宗地图里的坐标
  - 把识别结果导出为 CSV
  - 确认无误后绘制闭合红线 DWG
examples_en:
  - Recognize the coordinates in this parcel map
  - Export the recognized coordinates to CSV
  - Draw a closed redline DWG after I confirm the result
---
```

发行包遵循以下文件结构：
```
/README.md    给用户的简介；
/LICENSE    Apache 2.0 协议；
/NOTICE    声明文件；
/THIRD_PARTY_INVENTORY.csv    第三方声明；
/third_party_notices/    第三方声明；
/SKILL.md    技能文件本体；
/DEPLOYMENT.md    描述安装本技能具体步骤和首次运行前优化过程的文档；
/xyocr-avatar-512.png    项目 logo；
/scripts/    包含初始化安装所需的各项基础脚本；
/scripts/<pyproject.toml><uv.lock><.python-version>    用于锁定 UV Python 虚拟环境解释器和依赖的文件。
```

以上文件均会在运行阶段被安装到 WorkBuddy 技能的默认存放位置。

安装器必须按 `uv.lock` 锁定安装（`uv sync --locked`），不得临时安装未锁定的包。

发行包只从 `/logo/` 取 `xyocr-avatar-512.png` 并放在 zip 顶层；`/logo/` 在构建阶段的脚本、字体、OFL 文本、中间图像和日志不进入发行包。

生成发行包前，**务必** 剔除各文档、代码注释及测试数据集中的具体用地数据、实机运行及测试数据；确实需要体现这些数据时，必须进行脱敏和模糊化处理。

### 3. 运行阶段

用户将发行包安装至实机，开始使用的阶段。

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
4. 本地模型 OCR 识别图像；
5. 将识别结果返回到 Skill 业务层：
  - 粗看一遍有没有类似标题、表头或者用地红线图这样的东西，正常识别可识别的内容，遇到异常再探测，比如某页看起阿来像坐标但是确识别不出来，或者是把数字识别成了字母，通过这样的分层渐进架构，来优化速度和准确率；
  -  由业务层处理多文件、识别异常（将数字识别为字符、印章遮挡等）、同一用地坐标跨页、同一用地相邻或首尾坐标去重、单文件内存在多块用地等情况，为文件、用地、坐标建立缓存索引；
6. 用户确认或调整识别结果。如果用户直接提供了各坐标的文字或储存有坐标文件的具体文本的储存位置，按行列重新显示各坐标，让用户确认；
7. 确认后生成 `.dwg`、`.dxf`、`.csv`；
8. 记录 log，成功时只记录简要信息，遇到严重失败才详细记录，**禁止** WorkBuddy 写额外的 Markdown 日志；
9. 将 AutoCAD 的 `FILEDIA` 参数恢复为 1，以便用户正常使用。

## 二、运行时架构设计

技能运行时的架构按照下文设计：
- 用户：提供输入，更正数据，进行确认，在中途施加指令；
- 状态层：储存技能、大模型及实机环境状态；
- 缓存层：对已识别的文件进行缓存；
- 执行层：调用 accoreconsole 的脚本，本地安装的 OCR 引擎与针对 WorkBuddy SubAgent 的指令；
- 证据层：本地 OCR 识别得出的证据；
- 调度与交互层：由大模型负责
  1. 调度 本地 OCR 与 SubAgent Viewimage 竞速并行，存疑时互相参照的调度器；
  2. 与用户交互，进行数据筛选、分块，进行错误处理。

需要注意的是：
- OCR 引擎的异常识别结果 **不得** 阻塞流程运行，用户层先自我进行分层渐进的判断调整运行过程；
- 业务层无法决断的内容交由用户确认；
- 技能应能敏锐探测实机的 AutoCAD 的变化；
- OCR 与子代理 viewimage 并行竞速，仅在需要对比核实时等待，否则丢弃相对较慢的一方；
- 子代理不得承接重型任务，不得安装重型依赖，用后即焚；
- 用户确认后，应当检查用户给出的数据；
- 复核无误的信息应返回至缓存层进行更新；
- 进行最终绘制生成前，**必须** 由用户确认数据，但有用户显式声明提供预先授权的情况除外。例如，用户一次性提供了多个输入来源，同意直接绘制识别结果无异常的坐标，则仅要求用户确认存疑、遗漏或出错的识别结果，其余结果直接进入绘制。用户没有显式声明提供预先授权时，仍然需要向用户展示识别结果，获取用户确认。

主流程：
```
flowchart TD
    U["用户输入：PDF / 截图"] --> S0["每次入口：sync_accoreconsole(cfg)<br/>只核对 AutoCAD 状态，不阻塞 OCR"]
    S0 --> C{"按 input_sha256 + scope<br/>查当前结果缓存？"}
    C -->|"命中 current / confirmed"| RV["review_result 展示<br/>（仍须本轮确认）"]
    C -->|"未命中"| K{"当前会话具备<br/>可用图像观察能力？"}

    K -->|"否：仅 OCR"| P0["准备页图 / OCR 运行时<br/>未就绪则显示初始化并等待"]
    P0 --> O0["ocr_job start → OCR evidence"]
    O0 --> M0["主模型读 OCR token<br/>提交候选读数与 issues"]
    M0 --> JS

    K -->|"是"| RJ["并行竞速（见子图 8.2）"]
    RJ --> JS

    JS["reading_submit.py<br/>schema + 数值 / 几何 / 面积校验"] --> JV{"校验通过？"}
    JV -->|"否"| JI["写 blocking issue<br/>不得静默改数"]
    JI --> RS
    JV -->|"是"| RS["refresh_review_state<br/>生成 review_token"]
    RS --> RV

    RV --> A{"用户动作"}
    A -->|"更正 / 提供坐标文本"| PC["apply_corrections / reading_submit<br/>生成新 revision；全量重校验；写 revision 文件"]
    PC --> SR["二次复核：review_result 展示新表 + 改动 diff<br/>+ issues + 新 review_token；旧 token 失效"]
    SR --> RV

    A -->|"确认当前展示结果"| CONF["写 confirmation 回执<br/>更新 input_sha+scope 的 confirmed 索引<br/>完整结果才更新 latest.json"]
    CONF --> DR["draw_dwg.py --confirm-token"]
    DR --> G{"drawingPreflightDone<br/>绑定当前 exe？"}
    G -->|"否"| PF["first_run.py preflight"] --> G
    G -->|"是"| D["build_groups：去重 / 闭合校验<br/>accoreconsole + BatchPolyLine.lsp"]
    D --> OK{"成功？"}
    OK -->|"是"| DONE["闭合 DWG + DXF，审计日志"]
    OK -->|"否"| ERR["JSON ok:false + error<br/>退出码 1；清理半成品"]
```

并行竞速：
```
flowchart TD
    S["已算 input_sha256、页图路径<br/>当前 scope 缓存未命中"] --> R{"ocrReady？"}
    R -->|"否；有视觉能力"| V0["仅启动视觉子代理<br/>同时后台 prepare_ocr（非子代理，不等待）"]
    R -->|"否；无视觉能力"| W0["显示初始化提示与进度<br/>prepare_ocr 并等待完成"] --> O1["ocr_job start"]
    R -->|"是"| BOTH["同时启动：<br/>① ocr_job start → 后台 OCR<br/>② Agent(run_in_background) → ViewImage"]

    V0 --> RW["race_wait：等待 OCR evidence_ready<br/>或 vision/reading.json"]
    BOTH --> RW
    O1 --> MR

    RW -->|"vision/reading.json 先到"| VQ{"视觉读数完整、可信<br/>无 blocking、校验通过？"}
    VQ -->|"是"| VWIN["ocr_job cancel<br/>winner = vision"]
    VQ -->|"否"| VWAIT["继续等 OCR evidence（有界）"]

    RW -->|"OCR evidence 先到"| MR["主模型读 OCR token<br/>提交候选读数"]
    MR --> MQ{"文本读数可信完整？"}
    MQ -->|"是"| TWIN["TaskStop(视觉子代理)<br/>winner = ocr_text"]
    MQ -->|"否"| OWAIT["继续等 vision reading（有界）"]

    VWAIT --> BOTHREADY["两路证据齐全<br/>主模型综合"]
    OWAIT --> BOTHREADY
    BOTHREADY --> CONF{"数值 / 点号冲突？"}
    CONF -->|"是"| ISSUE["blocking issue<br/>不得按置信度硬选"]
    CONF -->|"否"| FIN
    ISSUE --> FIN

    RW -->|"超时"| TMO["用已到结果 + 未决 issue<br/>无任何结果则报告并停止重试"]
    TMO --> FIN

    VWIN --> FIN["统一 reading 提交<br/>reading_submit.py → 校验"]
    TWIN --> FIN
    FIN --> NEXT["进入 review_result / 用户确认"]
```

确认、二次复核与缓存回写：
```
flowchart TD
    D0["初始读数 / 用户数据<br/>生成 revision r"] --> W["原子写 objects/…-rNN.json<br/>（既有 revision 永不覆盖）"]
    W --> RV["review_result 展示完整表 + token"]
    RV --> Q{"用户动作"}

    Q -->|"给出更正 / 用户坐标文本"| P["apply_corrections / reading_submit<br/>全量重算 + 几何复验<br/>生成 revision r+1 + diff"]
    P --> W
    P --> X["旧 revision 的 confirmed 指针<br/>标 superseded；旧 token 失效"]
    X --> RV

    Q -->|"明确确认当前 revision"| R["写 confirmation 回执<br/>revision + review_token + accepted issue ids"]
    R --> IDX["confirmed 索引：input_sha256 + scope<br/>→ 当前 revision + result_json"]
    IDX --> HIT["下次同输入同 scope：cache hit<br/>返回该 revision（不再 OCR）<br/>仍须本轮展示 + 确认"]
    R --> DR["draw_dwg --confirm-token"]
    DR --> ST{"当前 revision + token 有效？"}
    ST -->|"否"| STALE["拒绝：STALE_REVIEW_RESULT<br/>重新展示当前 revision"]
    ST -->|"是"| GO["通过几何 / 预检门禁后绘图"]
```

AutoCAD 状态机：
```
flowchart TD
    E["每次对外入口开头<br/>sync_accoreconsole(cfg)"] --> A{"顶层 accoreConsoleExe 已写<br/>且文件可用？"}
    A -->|"是"| SELD["selected：不枚举<br/>只做可用性检查"]
    A -->|"否：缺失 / 失效"| X["清 exe 选择<br/>drawingPreflightDone = false"]

    X --> P{"当前已是 needs_choice<br/>且候选列表存在？"}
    P -->|"是"| ASK["展示候选、等用户选择<br/>绝不自动选第一个"]
    P -->|"否"| D["同步枚举候选：<br/>配置 / ENV / PATH → 注册表 → 常见目录 → 全盘按文件名"]
    D --> N{"可用候选数"}

    N -->|"0 个"| NF["写 not_found + lastCheckedAt<br/>OCR 照常成功；下次入口再探测"]
    N -->|"1 个"| ONE["写 accoreConsoleExe<br/>selectedBy = single candidate<br/>state = selected；清预检"]
    N -->|"多于 1 个"| MANY["写 accoreConsoleCandidates<br/>needsChoice = true<br/>exe = ''；state = needs_choice"]
    MANY --> ASK

    ASK --> SEL["用户运行 select-accore(path)<br/>校验文件 → 写 exe / selectedBy = user"]
    SEL --> SELP["needsChoice = false<br/>清 drawingPreflightDone"]
    ONE --> SELP
    SELP --> PGATE
    SELD --> PGATE{"draw_dwg 且<br/>drawingPreflightDone 属于当前 exe？"}
    PGATE -->|"否"| PF["first_run.py preflight"]
    PF --> POK{"通过？"}
    POK -->|"是"| PGS["drawingPreflightDone = true"] --> PGATE
    POK -->|"否：exe 失效"| X
    POK -->|"否：环境设置问题"| KEEP["保留选择；提示修复后重试"]
    PGATE -->|"是"| DRAW["build_groups → accoreconsole → 绘图"]
```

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
- `SKILL.md` 等 Markdown 文档必须尽可能简短，直击要害，除 `TASK.md` 外，每个 Markdown 总量控制在 **200** 行以内，如果追加的内容超过了这个限制，应摒弃无关、无用及废弃的信息，并将关键点落实到代码里；
- 当实机安装了旧的技能包时，新版本技能包应能妥善处理旧版本残余，但升级时仍保留本机 `accoreconsole.exe` 探测结果、技能配置、虚拟环境、OCR 模型、识别过的历史文件及其索引。除非技能架构发生了重大改动，或是实机环境发生了重大改动，否则只清理和替换必要的文件。

## 四、绘图标准

- 用地红线所在的图层，图层颜色索引为 1，图层名称名为 `arch-site`；
- 绘制的用地红线使用 `ACAD_ISO05W100` 线型，即 `ISO long-dash-double-dot`；
- 绘制的用地红线必须闭合；
- 宗地坐标的 `(X,Y)` 互相置换后，得到 AutoCAD 绘制时各点的 `(X,Y)`。