#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Run xyocr against the de-identified orientation/skew fixture suite."""
from __future__ import annotations
import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TEST_ROOT = ROOT / 'tests'
ORIENT = TEST_ROOT / 'orientation'
sys.path.insert(0, str(HERE))
import run_tests


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(description='Run de-identified synthetic orientation/skew tests.')
    ap.add_argument('--case', default=None)
    args = ap.parse_args(argv)
    main_manifest = json.loads((TEST_ROOT / 'manifest.json').read_text(encoding='utf-8'))
    by_id = {c['id']: c for c in main_manifest['cases']}
    manifest = json.loads((ORIENT / 'manifest.json').read_text(encoding='utf-8'))
    cases = [c for c in manifest['cases'] if not args.case or args.case in c['id']]
    for c in cases:
        assert sha256(ORIENT / c['file']) == c['sha256'], c['id']
    runtime = run_tests.load_runtime()
    failures = []
    started = time.perf_counter()
    for n, c in enumerate(cases, 1):
        data = (ORIENT / c['file']).read_bytes()
        t0 = time.perf_counter()
        if c['file_type'] == 'image':
            mime = 'image/jpeg' if c['file'].lower().endswith(('.jpg', '.jpeg')) else 'image/png'
            doc = runtime._process_image(data, Path(c['file']).name, mime, t0)
        else:
            doc = runtime._process_pdf(data, Path(c['file']).name, t0)
        expected = by_id[c['expected_case']]
        errs = list(run_tests.check_case(expected, doc))
        st = (doc.get('review_state') or {}).get('status')
        if st != 'ready':
            errs.append('review_state ' + str(st))
        if c['file_type'] == 'image':
            ori = (doc.get('meta') or {}).get('orientation') or {}
            if 'expect_rotation_ccw_deg' in c and ori.get('rotation_ccw_deg') != c['expect_rotation_ccw_deg']:
                errs.append('orientation rotation ' + str(ori.get('rotation_ccw_deg')))
            if 'expect_skew_ccw_deg' in c and abs(float(ori.get('skew_ccw_deg') or 0) - c['expect_skew_ccw_deg']) > 0.8:
                errs.append('orientation skew ' + str(ori.get('skew_ccw_deg')))
            if 'expect_exif_orientation' in c and ori.get('exif_orientation') != c['expect_exif_orientation']:
                errs.append('exif_orientation ' + str(ori.get('exif_orientation')))
        else:
            pages = doc.get('pages') or []
            recs = [p.get('orientation') for p in pages if p.get('orientation')]
            if 'expect_rotation_ccw_deg' in c and not any(r.get('rotation_ccw_deg') == c['expect_rotation_ccw_deg'] for r in recs):
                errs.append('pdf orientation rotation missing')
            if 'expect_skew_ccw_deg' in c and not any(abs(float(r.get('skew_ccw_deg') or 0) - c['expect_skew_ccw_deg']) <= 0.8 for r in recs):
                errs.append('pdf orientation skew missing')
        if errs:
            failures.append((c['id'], errs[:8]))
            print('FAIL', c['id'], '; '.join(errs[:8]))
        else:
            print('PASS', c['id'])
    report = {'passed': len(cases) - len(failures), 'total': len(cases), 'elapsed_s': round(time.perf_counter() - started, 2), 'failures': [{'id': i, 'errors': e} for i, e in failures]}
    rp = ROOT / 'logs' / 'tests' / 'orientation_report.json'
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('ORIENTATION SUMMARY %d/%d passed' % (len(cases) - len(failures), len(cases)))
    return 1 if failures else 0


if __name__ == '__main__':
    raise SystemExit(main())