#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Run the xyocr image-OCR pipeline against the de-identified synthetic matrix.

No network/service is used. The runtime proxy source at scripts/proxy.py is imported
directly with the isolated test-config.json (results/logs are written to logs/tests).
Use --metadata-only to validate only file hashes and the covering matrix.
"""
from __future__ import annotations
import argparse
import base64
import json
import os
import sys
import time
from datetime import datetime
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent                  # repository root
TEST_ROOT = ROOT / 'tests'
CONFIG = HERE / 'test-config.json'
MANIFEST = TEST_ROOT / 'manifest.json'
RUNTIME = HERE / 'proxy.py'
RESULTS = ROOT / 'logs' / 'tests'


def load_runtime():
    os.environ['XYOCR_CONFIG'] = str(CONFIG)
    import importlib.util
    spec = importlib.util.spec_from_file_location('xyocr_synthetic_runtime', str(RUNTIME))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


LEGACY_STAMP_STYLES = ('none', 'red_overlap', 'gray_overlap', 'red_translucent', 'gray_translucent')
NON_NONE_STAMPS = LEGACY_STAMP_STYLES[1:]
AUX_BASES = {'pdf_%s_single_span%d_aux_table' % (src, span) for src in ('native', 'raster') for span in (1, 2, 3)} | {'image_single_span1_aux_table'}
AREA_BASES = {'pdf_%s_single_span%d_area_table' % (src, span) for src in ('native', 'raster') for span in (1, 2, 3)} | {'image_single_span1_area_table'}


def validate_manifest(man):
    errs = []
    cases = man.get('cases') or []
    ids = [c['id'] for c in cases]
    bases = {'pdf_%s_%s_span%d_%s' % x for x in product(('native', 'raster'), ('single', 'multi'), (1, 2, 3), ('table', 'map'))}
    bases |= {'image_%s_span1_%s' % x for x in product(('single', 'multi'), ('table', 'map'))}
    expected = set()
    for bid in bases:
        expected.add(bid)
        for st in NON_NONE_STAMPS:
            expected.add(bid + '_' + st)
    expected |= AUX_BASES | AREA_BASES
    if len(ids) != len(expected) or set(ids) != expected:
        errs.append('matrix coverage mismatch: count %d expected %d missing=%d unexpected=%d' % (len(ids), len(expected), len(expected - set(ids)), len(set(ids) - expected)))
    styles = [c.get('stamp_style') for c in cases]
    for st in LEGACY_STAMP_STYLES:
        wanted = 28 + ((len(AUX_BASES) + len(AREA_BASES)) if st == 'none' else 0)
        if styles.count(st) != wanted: errs.append('stamp_style %s count expected %d got %d' % (st, wanted, styles.count(st)))
    by_id = {c['id']: c for c in cases}
    for c in cases:
        f = TEST_ROOT / c['file']
        if not f.is_file(): errs.append('missing file ' + c['file']); continue
        import hashlib
        if hashlib.sha256(f.read_bytes()).hexdigest() != c['sha256']: errs.append('sha mismatch ' + c['id'])
        if len(c.get('parcels', [])) != c.get('parcel_count'): errs.append('manifest parcel count ' + c['id'])
        allpt = [p for pa in c.get('parcels', []) for p in pa.get('points', [])]
        if not allpt: errs.append('no expected points ' + c['id'])
        logs = c.get('stamp_logs') or []
        if c.get('stamp_style') == 'none':
            if logs: errs.append('none-stamp case has stamp logs: ' + c['id'])
        else:
            if len(logs) != c.get('page_count'): errs.append('stamp page logs expected %d got %d: %s' % (c.get('page_count'), len(logs), c['id']))
            if any(x.get('overlaps_text_count', 0) < 1 for x in logs): errs.append('stamp with no text overlap: ' + c['id'])
            base_id = c['id'].rsplit('_' + c['stamp_style'], 1)[0]
            base = by_id.get(base_id)
            if not base: errs.append('stamped case missing base counterpart: ' + c['id'])
            elif base.get('parcels') != c.get('parcels'): errs.append('stamped case expectations differ from base: ' + c['id'])
            if c.get('stamp_style') in ('red_translucent', 'gray_translucent'):
                over = by_id.get(base_id + '_' + c['stamp_style'].replace('_translucent', '_overlap'))
                if not over: errs.append('translucent case missing its overlap counterpart: ' + c['id'])
                elif over.get('stamp_logs') != logs: errs.append('translucent stamp placement should equal overlap counterpart: ' + c['id'])
    for c in cases:
        style = c.get('stamp_style')
        is_stamp = any(c['id'].endswith('_' + st) for st in NON_NONE_STAMPS)
        if is_stamp and style == 'none': errs.append('stamp suffix but style none: ' + c['id'])
        if not is_stamp and style != 'none': errs.append('base id with stamp style: ' + c['id'])
        if c['file_type'] == 'image' and c['page_span'] != 1: errs.append('image span must be 1: ' + c['id'])
        if c.get('coordinate_style') in ('aux_table', 'area_table'):
            want_marker = 'extra_columns' if c['coordinate_style'] == 'aux_table' else 'distance_column'
            if c.get('information_interference') != want_marker: errs.append('%s missing %s marker: %s' % (c['coordinate_style'], want_marker, c['id']))
            if c.get('parcel_case') != 'single' or c.get('stamp_style') != 'none': errs.append('%s must be single/no-seal: %s' % (c['coordinate_style'], c['id']))
            if any(p.get('source') != 'boundary_table' for p in c.get('parcels', [])): errs.append('%s source must be boundary_table: %s' % (c['coordinate_style'], c['id']))
    return errs

def near(a, b, tol=0.0005):
    try: return abs(float(a) - float(b)) <= tol
    except Exception: return False


def check_case(c, doc):
    errs = []
    exp_ps = c['parcels']; act_ps = doc.get('parcels') or []
    if len(act_ps) != len(exp_ps): return ['parcel count expected %d got %d' % (len(exp_ps), len(act_ps))]
    if len(doc.get('pages') or []) != c['page_count']: errs.append('page count expected %d got %d' % (c['page_count'], len(doc.get('pages') or [])))
    act_pts = doc.get('points') or []
    exp_pts = [p for pa in exp_ps for p in pa['points']]
    if len(act_pts) != len(exp_pts): errs.append('point count expected %d got %d' % (len(exp_pts), len(act_pts)))
    for i, (ep, ap) in enumerate(zip(exp_ps, act_ps)):
        pid = 'parcel_%02d' % (i + 1)
        if ap.get('id') != pid: errs.append('%s id got %r' % (pid, ap.get('id')))
        if ap.get('name') != ep['name']: errs.append('%s name got %r expected %r' % (pid, ap.get('name'), ep['name']))
        if ap.get('point_count') != ep['point_count']: errs.append('%s point_count %r != %r' % (pid, ap.get('point_count'), ep['point_count']))
        if ap.get('point_ids') != ep['point_ids']: errs.append('%s point_ids got %r' % (pid, ap.get('point_ids')))
        if ap.get('point_orders') != ep['point_orders']: errs.append('%s point_orders got %r expected %r' % (pid, ap.get('point_orders'), ep['point_orders']))
        if ap.get('pages') != ep['pages']: errs.append('%s pages got %r expected %r' % (pid, ap.get('pages'), ep['pages']))
        if ap.get('page_roles') != ep['page_roles']: errs.append('%s page_roles got %r' % (pid, ap.get('page_roles')))
        if ap.get('source') != ep['source']: errs.append('%s source got %r expected %r' % (pid, ap.get('source'), ep['source']))
        if not near(ap.get('area_m2'), ep['area_m2'], 0.02): errs.append('%s area %r != %r' % (pid, ap.get('area_m2'), ep['area_m2']))
    for i, (ep, ap) in enumerate(zip(exp_pts, act_pts)):
        for key, tol in (('x', 0.0005), ('y', 0.0005)):
            if not near(ap.get(key), ep[key], tol): errs.append('point[%d].%s got %r expected %r' % (i, key, ap.get(key), ep[key]))
        for key in ('order', 'point_id', 'page'):
            if ap.get(key) != ep[key]: errs.append('point[%d].%s got %r expected %r' % (i, key, ap.get(key), ep[key]))
        if c['coordinate_style'] == 'table':
            if not near(ap.get('converted_x'), ep.get('converted_x'), 0.0005): errs.append('point[%d].converted_x got %r' % (i, ap.get('converted_x')))
            if not near(ap.get('converted_y'), ep.get('converted_y'), 0.0005): errs.append('point[%d].converted_y got %r' % (i, ap.get('converted_y')))
        elif c.get('coordinate_style') in ('aux_table', 'area_table'):
            if ap.get('converted_x') is not None or ap.get('converted_y') is not None: errs.append('point[%d] %s must not have converted coords' % (i, c['coordinate_style']))
    # page_index coverage and roles
    idx = {x['page']: x for x in (doc.get('page_index') or [])}
    for i, ep in enumerate(exp_ps):
        pid = 'parcel_%02d' % (i + 1)
        for j, pg in enumerate(ep['pages']):
            row = idx.get(pg)
            if not row: errs.append('page_index missing page %s' % pg); continue
            if pid not in row.get('parcel_ids', []): errs.append('page_index missing %s at %s' % (pid, pg))
            if row.get('roles', {}).get(pid) != ep['page_roles'][j]: errs.append('page_index role %s@%s got %r' % (pid, pg, row.get('roles', {}).get(pid)))
    meta = doc.get('meta') or {}
    if meta.get('ocr_pipeline') != 'image_ocr': errs.append('meta ocr_pipeline not image_ocr')
    if meta.get('ocr_engine') != 'RapidOCRLite': errs.append('meta ocr_engine not RapidOCRLite: %r' % meta.get('ocr_engine'))
    if meta.get('ocr_version') != 'PP-OCRv6': errs.append('meta ocr_version not PP-OCRv6')
    if any(it.get('source') != 'ocr_v6' for it in (doc.get('raw_items') or [])): errs.append('raw_items source not ocr_v6')
    if c.get('coordinate_style') in ('aux_table', 'area_table') and (doc.get('review_state') or {}).get('status') != 'ready':
        errs.append('%s review_state not ready: %r' % (c['coordinate_style'], (doc.get('review_state') or {}).get('status')))
    return errs


def main(argv=None):
    ap = argparse.ArgumentParser(description='Test xyocr against de-identified synthetic OCR matrix.')
    ap.add_argument('--metadata-only', action='store_true', help='validate manifest/file hashes/coverage only, no OCR')
    ap.add_argument('--case', default=None, help='only run case ids containing this substring')
    ap.add_argument('--verbose', action='store_true')
    args = ap.parse_args(argv)
    start = time.time()
    man = json.loads(MANIFEST.read_text(encoding='utf-8'))
    errs = validate_manifest(man)
    if errs:
        print('MANIFEST FAIL', json.dumps(errs, ensure_ascii=False)); return 1
    cases = [c for c in man['cases'] if not args.case or args.case in c['id']]
    if args.metadata_only:
        print('METADATA OK: %d cases, full matrix coverage, hashes match' % len(man['cases'])); return 0
    RESULTS.mkdir(parents=True, exist_ok=True)
    if not args.case:
        for old in RESULTS.glob('case_*.json'):
            try: old.unlink()
            except Exception: pass
    rt = load_runtime()
    report = {'started': datetime.now().astimezone().isoformat(timespec='seconds'), 'cases': [], 'failures': []}
    passed = 0
    for n, c in enumerate(cases, 1):
        f = TEST_ROOT / c['file']; data = f.read_bytes()
        t0 = time.perf_counter()
        try:
            if c['file_type'] == 'pdf':
                doc = rt._process_pdf(data, f.name, t0, None)
            else:
                doc = rt._process_image(data, f.name, 'image/png', t0)
            ae = check_case(c, doc)
            if ae: report['failures'].append({'id': c['id'], 'errors': ae[:20], 'error_count': len(ae)})
            if not ae: passed += 1
            outp = RESULTS / ('case_' + c['id'] + '.json')
            outp.write_text(json.dumps(doc, ensure_ascii=False, default=rt._json_default, indent=2) + '\n', encoding='utf-8')
        except Exception as e:
            ae = [type(e).__name__ + ': ' + str(e)]
            report['failures'].append({'id': c['id'], 'errors': ae})
        report['cases'].append({'id': c['id'], 'stamp_style': c.get('stamp_style'), 'ok': not ae, 'seconds': round(time.perf_counter() - t0, 2), 'errors': ae[:5], 'result_file': 'logs/tests/case_' + c['id'] + '.json'})
        print(('PASS ' if not ae else 'FAIL ') + c['id'] + (' (%.1fs)' % (time.perf_counter() - t0)) + ('' if not ae else ' :: ' + ae[0][:180]))
        if args.verbose and ae: print('\n'.join('  - ' + z for z in ae))
    report['passed'] = passed; report['total'] = len(cases); report['ok'] = passed == len(cases); report['seconds'] = round(time.time() - start, 1)
    report['by_stamp'] = {s: {'total': sum(1 for x in report['cases'] if x.get('stamp_style') == s), 'passed': sum(1 for x in report['cases'] if x.get('stamp_style') == s and x['ok'])} for s in ('none', 'red_overlap', 'gray_overlap', 'red_translucent', 'gray_translucent')}
    report['by_coordinate_style'] = {s: {'total': sum(1 for x in report['cases'] if (next((c.get('coordinate_style') for c in cases if c['id'] == x['id']), None)) == s), 'passed': sum(1 for x in report['cases'] if (next((c.get('coordinate_style') for c in cases if c['id'] == x['id']), None)) == s and x['ok'])} for s in ('table', 'map', 'aux_table', 'area_table')}
    rp = RESULTS / ('report.json' if not args.case else ('report_' + ''.join(ch if ch.isalnum() else '_' for ch in args.case) + '.json'))
    rp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('SUMMARY %d/%d passed in %.1fs -> %s' % (passed, len(cases), report['seconds'], rp))
    return 0 if passed == len(cases) else 1


if __name__ == '__main__':
    raise SystemExit(main())
