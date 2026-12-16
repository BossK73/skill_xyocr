#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression check for the review/correction layer (no OCR needed).

Uses the saved missing-row stamped result from the synthetic suite, verifies that
the issue is surfaced to review, applies an EXPLICIT user correction patch, then
checks the new revision against the original expected checks.
"""
from __future__ import annotations
import copy
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TESTS = ROOT / 'tests'
RESULTS = ROOT / 'logs' / 'tests'
sys.path.insert(0, str(HERE))

from artifact_store import review_token
from apply_corrections import apply_patch
from review_result import build_markdown
from review_state import open_issues, refresh_review_state
import run_tests as rt

CASE = 'pdf_raster_multi_span2_table_gray_overlap'


def main():
    man = json.loads((TESTS / 'manifest.json').read_text(encoding='utf-8'))
    c = next(c for c in man['cases'] if c['id'] == CASE)
    src = RESULTS / ('case_' + CASE + '.json')
    raw_before = src.read_bytes(); sha = hashlib.sha256(raw_before).hexdigest()
    doc = json.loads(raw_before.decode('utf-8'))
    refresh_review_state(doc)
    assert doc['review_state']['status'] == 'needs_correction', doc['review_state']
    issue = next(i for i in doc['issues'] if i.get('kind') == 'table_row_unreadable')
    assert issue['blocking'] and issue['page'] == 1 and issue['seq'] == 4
    md = build_markdown(doc, 0)
    assert issue['id'] in md and '待核对问题' in md and '阻断' in md
    assert len(open_issues(doc, blocking_only=True)) == 1
    old_token = review_token(doc)
    patch = json.loads((RESULTS / 'correction_demo_patch.json').read_text(encoding='utf-8'))
    out = apply_patch(copy.deepcopy(doc), patch['corrections'], note=patch.get('note', ''))
    assert out['revision'] == 1
    assert out['review_state']['status'] == 'ready', out['review_state']
    assert out['issues'][0]['status'] == 'resolved'
    assert not open_issues(out, blocking_only=True)
    assert review_token(out) != old_token
    assert out['parcels'][0]['point_count'] == 6 and out['parcels'][0]['point_ids'] == ['A1', 'A2', 'A3', 'A4', 'A5', 'A6']
    assert abs(out['parcels'][0]['area_m2'] - c['parcels'][0]['area_m2']) < 0.02
    assert rt.check_case(c, out) == [], rt.check_case(c, out)[:4]
    assert hashlib.sha256(src.read_bytes()).hexdigest() == sha, 'correction mutated original result'
    # draw gate for unresolved issue is exercised by the caller with a real token; here assert the state that gates it
    print('PASS review workflow: need_correction -> manual add_point -> revision 1 ready, token changed, original intact')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
