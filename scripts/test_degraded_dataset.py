#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline integrity checks for the de-identified blur/perspective cross-compound set."""
from __future__ import annotations
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TEST_ROOT = ROOT / 'tests'
sys.path.insert(0, str(HERE))
import generate_degraded_tests as gen


def main():
    base = json.loads((TEST_ROOT / 'manifest.json').read_text(encoding='utf-8'))
    deg = json.loads((TEST_ROOT / 'degraded' / 'manifest.json').read_text(encoding='utf-8'))
    base_by_id = {c['id']: c for c in base['cases']}
    cases = deg['cases']
    assert len(cases) == 55, len(cases)
    ids = [c['id'] for c in cases]
    assert len(ids) == len(set(ids))
    assert not (set(ids) & set(base_by_id))
    assert all(c['file'].startswith('degraded/files/') for c in cases)
    assert all(c.get('sha256') == hashlib.sha256((TEST_ROOT / c['file']).read_bytes()).hexdigest() for c in cases)

    grid_groups = Counter(c['degrade_group'] for c in cases)
    assert grid_groups['grid_blur_only'] == 4 and grid_groups['grid_perspective_only'] == 4
    assert grid_groups['grid_combined'] == 16 and grid_groups['covering_array'] == 28
    assert grid_groups['prior_failure_anchor'] == 3
    assert all(c['source_case'] in base_by_id for c in cases)
    for c in cases:
        src = base_by_id[c['source_case']]
        assert c['parcels'] == src['parcels'], c['id']
        assert c['page_count'] == src['page_count'], c['id']
        assert c['file_type'] == src['file_type'] and c['stamp_style'] == src['stamp_style']
        assert c['page_span'] == src['page_span'] and c['coordinate_style'] == src['coordinate_style']
        assert c['information_interference'] == src['information_interference']
        assert c['source_pdf_data_form'] == src['pdf_data_form']
        assert c['pdf_data_form'] == ('raster' if c['file_type'] == 'pdf' else 'n/a')
        assert c['blur_radius_px'] == gen.BLUR_PX[c['blur_level']]
        assert c['perspective_angle_deg'] == gen.PERSPECTIVE_DEG[c['perspective_level']]
        assert c['blur_level'] != 'none' or c['perspective_level'] != 'none'
        if c['perspective_level'] == 'none':
            assert c['perspective_mode'] == 'none' and c['perspective_axis'] == 'none' and c['perspective_sign'] == 0
        else:
            assert c['perspective_mode'] in gen.PERSPECTIVE_MODES
            assert c['perspective_mode'] == c['perspective_axis'] + ('_pos' if c['perspective_sign'] == 1 else '_neg')
    assert set(c['source_case'] for c in cases if c['degrade_group'] == 'prior_failure_anchor') == set(gen.PRIOR_FAILURE_FOCUS)
    assert set(gen.PRIOR_FAILURE_FOCUS) <= set(c['source_case'] for c in cases)

    # Every feasible level pair from the previous matrix is exercised with both new factors.
    levels = {}
    for factor in gen.COVER_FACTORS:
        levels[factor] = sorted({gen.factor_value(base_by_id[c['source_case']], c['blur_level'], c['perspective_level'], factor) for c in cases})
    assert set(levels['blur_level']) == set(gen.COVER_BLUR) | {'none'}
    assert set(levels['perspective_level']) == set(gen.COVER_PERSPECTIVE) | {'none'}
    assert set(levels['blur_level']) - {'none'} == set(gen.COVER_BLUR)
    assert set(levels['perspective_level']) - {'none'} == set(gen.COVER_PERSPECTIVE)
    covered = set()
    for c in cases:
        covered.update(gen.factor_pairs(gen.covering_values(base_by_id[c['source_case']], c['blur_level'], c['perspective_level'])))
    universe = set()
    for src in base['cases']:
        for b in gen.COVER_BLUR:
            for p in gen.COVER_PERSPECTIVE:
                universe.update(gen.factor_pairs(gen.covering_values(src, b, p)))
    assert len(universe) == 361 and len(universe - covered) == 0, sorted(universe - covered)[:10]
    assert deg['design']['pairwise']['covered_pairs'] == len(universe)
    assert deg['design']['pairwise']['uncovered_pairs'] == 0

    # Magic and page-count spot checks without OCR.
    assert all((TEST_ROOT / c['file']).read_bytes()[:4] == (b'%PDF' if c['file_type'] == 'pdf' else b'\x89PNG') for c in cases)
    try:
        import pypdfium2 as pdfium
        for c in cases:
            if c['file_type'] != 'pdf': continue
            doc = pdfium.PdfDocument(str(TEST_ROOT / c['file']))
            try: assert len(doc) == c['page_count'], c['id']
            finally: doc.close()
    except ImportError:
        pass
    print('PASS degraded dataset: 55 cases, sha256/expected points, 16-cell blur x perspective grid, 361/361 feasible pairs, 3 prior-failure anchors')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
