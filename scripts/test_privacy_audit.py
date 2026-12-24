#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Guard the shipped docs: no usernames, machine paths, measured outcomes or OCR model names in README."""
from __future__ import annotations
import getpass
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ['README.md', 'NOTICE', 'docs/SKILL.md', 'docs/DEPLOYMENT.md', 'docs/TEST.md',
        'docs/BUILD.md', 'docs/MEMORY.md', 'scripts/THIRD_PARTY_NOTICES.md']
MEASURED = re.compile(r'150/154|141/154|664\.1|327\.4|139\.7|108\.5|8\.14|7\.48' +
                      r'|17\s?ms|100279|207791|34530843')
MODEL_NAMES = re.compile(r'RapidOCR|PP-OCR|PaddleOCR|pypdfium2|PyMuPDF', re.I)


def main():
    doc_paths = [ROOT / p for p in DOCS]
    for p in doc_paths:
        t = p.read_text(encoding='utf-8')
        assert len(t.splitlines()) <= 200, (p, 'over 200 lines')
        assert not MEASURED.search(t), (p, MEASURED.search(t).group(0))
    dep = (ROOT / 'docs' / 'DEPLOYMENT.md').read_text(encoding='utf-8')
    for phrase in ('## 并行竞速', '## 常用命令', '## 关键约定', 'race_wait.py', 'reading_submit.py', 'review_result.py'):
        assert phrase not in dep, 'DEPLOYMENT is installation-only; move runtime content out: ' + phrase
    assert not MODEL_NAMES.search((ROOT / 'README.md').read_text(encoding='utf-8'))
    assert not re.search(r'\d', (ROOT / 'README.md').read_text(encoding='utf-8')), 'README contains digits'
    user = getpass.getuser()
    blocked = re.compile(r'[A-Za-z]:[\\/]Users[\\/]|[\\/]Users[\\/]|[\\/]home[\\/]|E:[\\/]xyocr', re.I)
    files = subprocess.check_output(['git', 'ls-files', '--cached', '--others', '--exclude-standard'],
                                    cwd=str(ROOT), text=True, encoding='utf-8').splitlines()
    for f in files:
        # synthetic test data is generated and intentionally numeric; TASK.md is the
        # build-only handoff log and may name local paths.
        if f.startswith('tests/') or f == 'docs/TASK.md':
            continue
        p = ROOT / f
        if not p.is_file() or p.suffix.lower() not in ('.md', '.txt', '.py', '.json', '.ps1', '.lsp', '.toml', '.csv'):
            continue
        try: t = p.read_text(encoding='utf-8')
        except Exception: continue
        if blocked.search(t) or (user and re.search(r'(?i)\b' + re.escape(user) + r'\b', t)):
            raise AssertionError('machine-specific data in ' + f + ': ' + (blocked.search(t) or user))
    print('PASS privacy audit: docs/comments have no machine paths/usernames/measured figures; README stays abstract')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())