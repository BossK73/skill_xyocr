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


def test_tempdir_import_contract():
    """Tests using TemporaryDirectory must import the build-stage temp shim."""
    scripts = ROOT / 'scripts'
    helper = scripts / 'xyocr_test_temp.py'
    assert helper.is_file(), 'missing build-stage temp helper'
    used = []
    for p in sorted(scripts.glob('test_*.py')):
        if p.resolve() == Path(__file__).resolve():
            continue
        text = p.read_text(encoding='utf-8')
        if 'TemporaryDirectory' not in text:
            continue
        used.append(p.name)
        assert re.search(r'^import xyocr_test_temp\b', text, re.M), (
            p.name + ' uses TemporaryDirectory without import xyocr_test_temp')
    assert used, 'no TemporaryDirectory-using test found'
    from build_skill import SKILL_SCRIPT_FILES
    assert 'xyocr_test_temp.py' not in SKILL_SCRIPT_FILES, 'temp helper must stay build-stage only'
    print('PASS temp-dir contract: TemporaryDirectory tests import xyocr_test_temp; helper is not shipped')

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
    test_tempdir_import_contract()
    user = getpass.getuser()
    blocked = re.compile(r'[A-Za-z]:[\\/]Users[\\/]|[\\/]Users[\\/]|[\\/]home[\\/]|E:[\\/]xyocr', re.I)
    files = subprocess.check_output(['git', 'ls-files', '--cached', '--others', '--exclude-standard'],
                                    cwd=str(ROOT), text=True, encoding='utf-8').splitlines()
    for f in files:
        # synthetic test data is generated and intentionally numeric; TASK_CURRENT_VERSION.md is the
        # build-only handoff log and may name local paths.
        if f.startswith('tests/') or f == 'docs/TASK_CURRENT_VERSION.md':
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