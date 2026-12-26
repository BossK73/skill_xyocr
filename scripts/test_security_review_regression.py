#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression guard for the WorkBuddy tool-content-review false positive (1.2.2).

WorkBuddy once marked the Read result of SKILL.md as suspected/execution after
quoting the old Bash-vs-PowerShell sentence. That AI reviewer is nondeterministic;
this test locks the known trigger wording out of the shipped instructions and
keeps the release metadata aligned with scripts/VERSION.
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
    assert fm.get('version') == '1.2.3', fm.get('version')
    assert (ROOT / 'scripts' / 'VERSION').read_text(encoding='utf-8').strip() == '1.2.3'
    for key in ('description', 'description_zh', 'description_en'):
        assert '1.2.3' in fm.get(key, ''), key + ' is not updated for 1.2.3'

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

    print('PASS security-review regression: old flagged wording absent; silent/no-Markdown-log contract present; version metadata is 1.2.3')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
