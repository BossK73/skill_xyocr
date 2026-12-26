#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Contract guard for quiet background-OCR completion (1.2.2).

WorkBuddy re-wakes the model with a <task-notification> when a background shell
task finishes without a terminal TaskOutput read. In WorkBuddy 5.13.2, a terminal
TaskOutput result sets resultConsumed and the notifier/queue drops the pending
notification. SKILL.md must therefore tell the main agent to consume the OCR run
task before sending the coordinate table.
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
    for token in ('最终回复前消费后台OCR任务', 'TaskOutput(task_id=', 'block=true', 'timeout=300000'):
        assert token in compact, 'missing TaskOutput cleanup contract: ' + token
    for token in ('ocr_trusted', 'ocr_ready', 'vision_ready', 'both_untrusted'):
        assert token in text, 'cleanup rule must cover path: ' + token
    assert '批量表格发出前' in text, 'batch path must consume every background run task'
    assert 'task_id' in text and '不是 `job_id`' in text, 'host task_id must be distinguished from job_id'
    print('PASS background-notification contract: TaskOutput cleanup is documented for all OCR paths')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

