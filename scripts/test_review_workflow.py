#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression check for the review/correction layer (no OCR needed).

1.1.0 no longer leaves a blocking issue in the old hard-coded case (the
PP-OCRv6 engine reads it correctly). This test therefore starts from a
current all-ready result and simulates the review gap explicitly: one
mapping point is absent + a blocking table_row_unreadable issue. It then
verifies the issue is surfaced to review, applies an EXPLICIT user add_point
correction, and checks the new revision against the manifest expectations.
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
from apply_corrections import apply_patch, _recalc
from review_result import build_markdown
from review_state import open_issues, refresh_review_state
import run_tests as rt

CASE = 'pdf_raster_multi_span2_table_gray_overlap'


def main():
    man = json.loads((TESTS / 'manifest.json').read_text(encoding='utf-8'))
    c = next(x for x in man['cases'] if x['id'] == CASE)
    src = RESULTS / ('case_' + CASE + '.json')
    raw_before = src.read_bytes(); sha = hashlib.sha256(raw_before).hexdigest()
    doc = json.loads(raw_before.decode('utf-8'))
    assert doc['review_state']['status'] == 'ready', doc['review_state']
    assert doc['points'][3]['point_id'] == 'A4' and doc['points'][3]['page'] == 1
    p4 = copy.deepcopy(doc['points'][3])

    # Simulate the review gap without changing the expectations: remove A4 and
    # surface a blocking issue for that row; the user will add it back by patch.
    doc = copy.deepcopy(doc)
    doc['points'] = [p for p in doc['points'] if p.get('point_id') != 'A4']
    doc['issues'] = [{
        'id': 'issue_0001', 'kind': 'table_row_unreadable',
        'message': '合成回归：模拟 A4 点行不可读，请用户核对后补录。',
        'page': 1, 'severity': 'error', 'blocking': True, 'status': 'open',
        'seq': 4, 'point_id': 'A4',
    }]
    _recalc(doc)
    refresh_review_state(doc)
    assert doc['review_state']['status'] == 'needs_correction', doc['review_state']
    issue = next(i for i in doc['issues'] if i.get('kind') == 'table_row_unreadable')
    assert issue['blocking'] and issue['page'] == 1 and issue['seq'] == 4
    md = build_markdown(doc, 0)
    assert issue['id'] in md and '待核对问题' in md and '阻断' in md
    assert len(open_issues(doc, blocking_only=True)) == 1
    old_token = review_token(doc)

    patch = {'note': '用户核对原件，补录 A4', 'corrections': [{
        'action': 'add_point', 'parcel_id': 'parcel_01', 'point_id': 'A4',
        'page': 1, 'after_point_id': 'A3', 'x': p4['x'], 'y': p4['y'],
        'converted_x': p4.get('converted_x'), 'converted_y': p4.get('converted_y'),
        'issue_id': 'issue_0001',
    }]}
    (RESULTS / 'correction_demo_patch.json').write_text(json.dumps(patch, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    out = apply_patch(copy.deepcopy(doc), patch['corrections'], note=patch['note'])
    assert out['revision'] == 1
    assert out['review_state']['status'] == 'ready', out['review_state']
    assert out['issues'][0]['status'] == 'resolved'
    assert not open_issues(out, blocking_only=True)
    assert review_token(out) != old_token
    assert out['parcels'][0]['point_count'] == 6 and out['parcels'][0]['point_ids'] == ['A1', 'A2', 'A3', 'A4', 'A5', 'A6']
    assert abs(out['parcels'][0]['area_m2'] - c['parcels'][0]['area_m2']) < 0.02
    assert rt.check_case(c, out) == [], rt.check_case(c, out)[:4]
    assert hashlib.sha256(src.read_bytes()).hexdigest() == sha, 'correction mutated original result'
    print('PASS review workflow: synthetic blocking issue -> manual add_point -> revision 1 ready, token changed, original intact')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())