# 可视化分析（可选，仅手动触发）

本文件与 `AGENTS.md` 的目录约定配套，说明可选的 xyocr 行为可视化生成步骤。它不是技能主线：**只有用户明确手动要求时才运行生成器**；不要接入 `build_skill.py`、`run_tests.py`、安装器、首次运行、技能入口或任何自动流程，也不要因为版本变化自动重画。

## 目录约定（与 AGENTS.md 一致）

| 位置 | 内容 | Git / 发行包 |
|---|---|---|
| `docs/VISUALIZATION.md` | 本约定和手动生成步骤 | 追踪；不进入发行包 |
| `docs/VISUAL_CURRENT_VERSION.md` | 对应版本的可视化分析说明（图目录、硬门、源码核验提示） | 追踪；不进入发行包 |
| `scripts/visualization/` | 生成脚本、页面模板、依赖清单 | 追踪；不进入发行包 |
| `build/visualization/<version>/` | 生成的 `xyocr-flowchart.html`、`flowchart-images/`、`manifest.json` | 不追踪；不进入发行包 |
| `assets/.npm-cache/` | 只给可视化生成器用的 npm 缓存 | 不追踪；不进入发行包 |

`.gitignore` 已有显式条目 `assets/.npm-cache/` 和 `build/visualization/`；发行包由 `scripts/build_skill.py` 的显式白名单生成，不含可视化文件。

## 当前版本（1.2.3）

- 说明：`docs/VISUAL_CURRENT_VERSION.md`（当前为 1.2.3；新版本归档或重置由用户手动决定）
- 生成脚本：`scripts/visualization/build_flowchart.py`
- 手动生成后的报告：`build/visualization/1.2.3/xyocr-flowchart.html`
- 图素材：`build/visualization/1.2.3/flowchart-images/`（12 对 1800px 宽 PNG + SVG）

## 手动生成

在仓库根目录执行：

```powershell
& .\scripts\.venv\Scripts\python.exe .\scripts\visualization\build_flowchart.py
```

- 版本取自 `scripts/VERSION`（当前 1.2.3）；生成器会先检查 `docs/VISUAL_CURRENT_VERSION.md` 存在。
- 生成器从 `scripts/visualization/flowchart_template.html` 取出 12 张内联 SVG → 写 `build/visualization/<version>/flowchart-images/*.svg` → 用 Node 包 `@resvg/resvg-js` 转 PNG → 写 `manifest.json`。
- npm 依赖装在 `build/visualization/.deps/`（忽略），下载缓存固定传到 `assets/.npm-cache/`；不会全局安装，也不会安装浏览器 / Chromium / Playwright。
- 生成器只复制模板为最终 HTML、重导图片和清单；不会自动改写说明或模板。版本升级时先有用户明确要求，再更新模板和 `docs/VISUAL_CURRENT_VERSION.md`。
