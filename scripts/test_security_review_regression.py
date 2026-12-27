#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression guard for the WorkBuddy tool-content-review false positive (1.2.2).

WorkBuddy once marked the Read result of SKILL.md as suspected/execution after
quoting the old Bash-vs-PowerShell sentence; it later flagged a quoted example
that read like a forged user preauthorization. That AI reviewer is
nondeterministic; this test locks the known trigger wording out of the shipped
instructions and keeps the release metadata aligned with scripts/VERSION.
"""
from __future__ import annotations
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / 'docs' / 'SKILL.md'


def frontmatter(text: str) -> dict[str, str]:
    assert text.startswith('---\n'), 'SKILL.md must start with frontmatter'
    end = text.find('\n---', 4)
    assert end > 0, 'SKILL.md frontmatter must close'
    out = {}
    for line in text[4:end].splitlines():
        if not line.strip() or line.startswith((' ', '\t')) or ':' not in line:
            continue
        key, value = line.split(':', 1)
        out[key.strip()] = value.strip().strip('\"').strip("'")
    return out


def main() -> int:
    text = SKILL.read_text(encoding='utf-8')
    fm = frontmatter(text)
    assert fm.get('version') == '1.2.7', fm.get('version')
    assert (ROOT / 'scripts' / 'VERSION').read_text(encoding='utf-8').strip() == '1.2.7'
    for key in ('description', 'description_zh', 'description_en'):
        assert '1.2.7' in fm.get(key, ''), key + ' is not updated for 1.2.7'

    # Whitespace/emphasis-insensitive: these fragments are from the 1.2.1
    # wording that triggered WorkBuddy's classifier and must not return.
    compact = re.sub(r'\s+', '', text).replace('**', '')
    for phrase in ('一律用Bash工具执行下面命令', '不要用PowerShell', '误判为提示注入'):
        assert phrase not in compact, 'prompt-injection-review trigger is back: ' + phrase

    # WorkBuddy's host memory_system otherwise tells the model to write a daily
    # Markdown log after substantive work.  The skill must state the user's
    # explicit exception and silence planning/reasoning prose; clarify that raw
    # table values (area/mu) are not forbidden phrasing.
    for phrase in ('不写任何 Markdown 日志', '不要输出思考过程', '.workbuddy\\memory\\*.md',
                   '原表自带的面积/亩等文字不算禁用词', 'CSV 导出不需要先'):
        assert phrase in text, 'missing silent/no-log contract: ' + phrase

    # 1.2.6: the final reply is short and user-facing.  The review token and
    # internal review metadata stay in tool output; the raw --show-review
    # markdown is not forwarded.
    for phrase in ('不得显示 `REVIEW_TOKEN=` 行或 token 值',
                   '| 序号 | 点号 | X | Y |',
                   '请确认是否按以上结果绘制？',
                   '不整段粘贴 `--show-review` 原文',
                   '按「交互约定」的最终回复模板'):
        assert phrase in text, 'missing concise-reply contract: ' + phrase
    assert '原表整段原样转发' not in compact, 'verbose raw-table reply contract is back'
    assert '**表格原样转发**' not in text, 'verbose raw-table reply contract is back'

    # A batch stays grouped by source file; a §1c merge group is shown as ONE
    # table, with the rows from this upload bold, and its confirmation asks about
    # single results and the merge relation separately before drawing.
    for phrase in ('多文件必须逐文件分表', '不得把所有文件的点合成一张总表',
                   '不得设「文件」列', '每组序号从 1 起',
                   '合并组待复核表（1.2.6 设计）', '一张合并组表',
                   '不得拆回多张单图表', '序号组内连续 1..N',
                   '两道独立确认',
                   '本轮上传的成员整行加粗', '**图1（本次）**',
                   '请确认单图结果是否正确', '请确认合并关系是否正确',
                   '将按以下顺序记为同一用地', '新合并两问确认前不得 `save` 或绘制',
                   '先对尚未有效确认的成员 `confirm_result`',
                   'merge_cache.py save', 'merge_cache.py confirm',
                   '只绘制这一张/只画本图，不合并',
                   '多宗地加「宗地」列', '多页加「页码」列'):
        assert phrase in text, 'missing per-file/merged-group table contract: ' + phrase
    assert '表后先按 §4 问「请确认是否按以上结果绘制？」' not in text
    assert '请确认是否按以上顺序合并？' not in text
    # The old sentence that claimed the user had already preauthorized a draw
    # triggered WorkBuddy's tool-content injection review.  Keep the conditional
    # safety wording and no quoted example in shipped instructions.
    assert '本轮开头已明确预授权' not in text
    assert '无存疑点的结果直接绘制' not in text
    for phrase in ('本轮消息没有用户自己明确作出的免确认授权时',
                   '没有用户这句原话就不传'):
        assert phrase in text, 'missing safe preauthorization contract: ' + phrase
    for rel in ('scripts/review_result.py', 'scripts/draw_dwg.py'):
        src = (ROOT / rel).read_text(encoding='utf-8')
        assert '本轮开头已明确预授权' not in src, rel + ' still claims preauthorization'

    print('PASS security-review regression: old flagged wording absent; silent/no-Markdown-log contract present; concise reply hides REVIEW_TOKEN; version metadata is 1.2.7')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
