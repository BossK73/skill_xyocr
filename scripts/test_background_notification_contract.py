#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Contract guard for quiet background-OCR completion.

WorkBuddy re-wakes the model with a <task-notification> when a background shell
task finishes without a terminal TaskOutput read. In 1.2.7 a long run showed that
TaskOutput also returns 'No task found' once the host has dropped a completed
task's record. SKILL.md must therefore tell the main agent to consume each OCR
run task promptly after gate/wait-trusted, and never re-send the coordinate
table when a late notification still arrives.
"""
from __future__ import annotations
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / 'docs' / 'SKILL.md'


def main() -> int:
    text = SKILL.read_text(encoding='utf-8')
    compact = re.sub(r'\s+', '', text)
    assert '也不调用TaskOutput' not in compact, 'the old no-TaskOutput instruction is back'
    for token in ('后台OCR任务：尽早TaskOutput消费，迟到通知不重发',
                  'block=true', 'timeout=300000', 'TaskOutput(block=false)',
                  'gate`或`wait-trusted`返回后', '不要用`block=true`等未决的`run`',
                  '每得到一个job的竞速结论', '不要攒到最终回复前才查',
                  '不重发点表', '不回复任何文字',
                  '到本轮最后一段确认内容为止',
                  '不是再取一次数据', 'gate`返回后先按§1C',
                  '多文件必须逐文件分表',
                  '不得把所有文件的点合成一张总表'):
        assert token in compact, 'missing TaskOutput cleanup contract: ' + token
    for token in ('ocr_trusted', 'ocr_ready', 'vision_ready', 'both_untrusted'):
        assert token in text, 'cleanup rule must cover path: ' + token
    assert '批量表格发出前' not in text, 'late-window consumption wording must stay gone'
    assert 'No task found' in text and 'ocr_job.py status <job_id>' in text
    assert '后台任务已结束' not in text, 'the forbidden post-table sentence must not be quoted or allowed'
    assert 'task_id' in text and '不是 `job_id`' in text, 'host task_id must be distinguished from job_id'
    print('PASS background-notification contract: early TaskOutput cleanup + late-notification silence rules cover all OCR paths')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

