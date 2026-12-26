# xyocr 1.2.3 行为流程图谱

> 构建阶段审计资料，不在发行包。依据当前工作区 `docs/SKILL.md`、`docs/DEPLOYMENT.md`、`scripts/` 实现与回归测试整理（2026-12-26）。文案与代码不一致时按代码路径画，并把差异列在文末。
>
> 可视化是非主线的可选工作，**仅在用户明确要求生成时手动执行**；不参与技能运行、测试或默认构建。

打开 **[build/visualization/1.2.3/xyocr-flowchart.html](../build/visualization/1.2.3/xyocr-flowchart.html)** 查看全部 12 张可缩放矢量流程图。它是自包含单文件，离线可用：图内可横向滚动，工具栏可缩放 / 适应 / 大图、下载 SVG 或 PNG；侧栏搜索会高亮说明文字、要点和事件表。

[`../build/visualization/1.2.3/flowchart-images/`](../build/visualization/1.2.3/flowchart-images/) 另存了每张图的 1800px 宽 PNG 与原始 SVG，便于快速浏览或在别处引用。生成方式见 [VISUALIZATION.md](VISUALIZATION.md)。

## 图目录

| 图 | 主题 | 主要回答 |
|---:|---|---|
| 01 | 全局主干 | 从请求到交付的阶段、入口、胜出门与确认门 |
| 02 | 入口缓存路由 | §0 Bash 快查、PowerShell 兜底、env_ready、miss 后三标志分流 |
| 03 | 首次 / 损坏初始化 | BootstrapOnly → prepare --vision-first → Viewimage 先行 → 后台完整补装 |
| 04 | OCR 启动 · wait-trusted | 受管后台 run、心跳/宽限/stall、五个返回事件、自动旋转/放大重试 |
| 05 | 竞速裁决 | race_wait 固定判定顺序、各事件条件、主代理 ViewImage 硬门 |
| 06 | 多文件批量 | prepare-dir/files、gate、select 式 race-wait、独立 token/确认 |
| 07 | 复核 / 更正 / 确认 | review_state 三态、确认回执、4 个 correction action、选宗地派生 scope |
| 08 | draw_dwg 门禁 | token/预授权、预检、分组去重、CAD 调用、FILEDIA、成功/失败尾态 |
| 09 | CSV / XLSX 导出 | 不进确认门的导出旁路、--parcel、覆盖命名、默认路径 |
| 10 | AutoCAD 状态机 | unknown / selected / needs_choice / not_found 的切换与显式 probe |
| 11 | 绘图预检 | 绑定当前 exe、--force、加载 LISP、FILEDIA 恢复与失败清门 |
| 12 | 缓存与修订落盘 | 结果缓存键与校验、scope、confirmed/current、stale、派生与目录 |

## 最该先对照的硬门

- OCR 胜出：`state=evidence_ready` 且 `evidence_issue_count=0` 且 `autoread_ready is True`。
- 视觉胜出：`trusted is True`、sha 匹配、`viewed_images` 非空且存在、`build_result(evidence=None)` 为 `ready`。
- 主代理 ViewImage 仅限：`both_untrusted`（needs_main_vision:true）或 `vision_unavailable` 且 OCR 有 issue/存疑；`timeout` 永远不是许可。
- 确认：用户可显式接受 blocking issue，无需先 dismiss/patch；更正或选宗地后旧 token 立即失效，必须重新确认。
- 预授权只能在 ready 且没有任何未决 issue（含 warning）时免确认，并绑定 sha / scope / revision / token / receipt。
- 绘图还要求 current revision、selected accoreconsole、与当前 exe 绑定的成功预检；draw_dwg 通过 token 后还会再写一份确认回执。

## 交互图里有什么

- 每图下方的"要点"给关键分支；竞速一张另有 `race_wait 事件 → 主代理动作` 速查表，复核一张有 4 个 correction action 表。
- 图尾标出源码锚点（文件 / 函数 / 行范围）；页面最上有 7 个硬门禁速查。
- 文末"对照源码：8 个值得确认的当前行为细节"均为代码可见行为，不是缺陷结论。

## 当前代码的 8 个核验提示（简版）

1. SKILL §0c 写 `prepare --show-review --skip-cache-lookup` 未命中后"若命中→§4"，但该 flag 下 `cmd_prepare` 不会 lookup，也不可能返回缓存表；只能得到 job JSON。
2. `--vision-first` 只是 JSON 的 `vision_first:true` 标记；它自己不创建子代理、不启动 OCR。实际 vision-first 是 SKILL 的编排指示。
3. `record_preauthorization` 不检查未决 issue（有 warning/blocking 也能写回执），而 `preauthorization_allows` 会检查无未决 issue；"有预授权"≠"当前可免确认"。
4. `draw_dwg` 在 token 通过后先写确认回执，再做 `--parcel` 唯一性、`--order`、分组等校验；这些后续失败也会留下确认与 confirmed 索引。若已先 `confirm_result.py`，draw 内还会再写一份回执。
5. FILEDIA 两次恢复都失败时，draw_dwg 返回 `ok:false · FILEDIA_NOT_RESTORED`，但已写出的 DWG/DXF 会保留（success 已置 true，finally 不删）。
6. `export_coords.py` 不检查 current revision 或确认，任何可读的 result JSON 都能导出 CSV/XLSX；`--parcel` 只是内存子集、不注册 scope。
7. `--skip-cache-lookup` 只跳过 result lookup，仍会复用 by_key / evidence；`--force` 也不打断仍存活的旧 worker。
8. 模型被删但 `config_exists / pythonExeExists / hostProbeDone` 全 true 时不会进 §0c 的 BootstrapOnly；先走 §1A prepare，得到 `ocr_ready:false` 后才走缺依赖快路。

完整说明与源码位置见 [build/visualization/1.2.3/xyocr-flowchart.html](../build/visualization/1.2.3/xyocr-flowchart.html) 的“对照源码”一节。
