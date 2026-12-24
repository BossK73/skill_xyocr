#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate the de-identified blur x perspective cross-compound suite.

The script derives every page from the synthetic 154-case baseline matrix.  It
never reads real parcel data.  It writes tests/degraded/manifest.json,
tests/degraded/files/* and tests/degraded/coverage_matrix.csv.

Design (all based on the previous coverage dimensions):
  * response grid   : 4 blur-only + 4 perspective-only + 16 blur x perspective
                      combinations on one fixed baseline case;
  * covering array  : a deterministic greedy pairwise covering array over
                      file_type, source_pdf_data_form, stamp_style, parcel_case,
                      page_span, coordinate_style, information_interference,
                      blur_level and perspective_level;
  * prior anchors   : the three cases that missed one expected number in the
                      previous 1.2.0 value-recall run, degraded lightly.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
TEST_ROOT = ROOT / 'tests'
BASE_MANIFEST = TEST_ROOT / 'manifest.json'
BASE_MANIFEST_PATH = BASE_MANIFEST
DEFAULT_OUT = TEST_ROOT / 'degraded'

PAGE_DPI = 200
FIT_PADDING = 0.012
PDF_JPEG_QUALITY = 92

BLUR_LEVELS = [('none', 0.0), ('light', 1.2), ('medium', 2.4), ('heavy', 3.4), ('severe', 4.4)]
PERSPECTIVE_LEVELS = [('none', 0.0), ('light', 10.0), ('medium', 18.0), ('strong', 26.0), ('extreme', 34.0)]
COVER_BLUR = ['light', 'medium', 'heavy', 'severe']
COVER_PERSPECTIVE = ['light', 'medium', 'strong', 'extreme']
PERSPECTIVE_MODES = ['yaw_pos', 'yaw_neg', 'pitch_pos', 'pitch_neg']
GRID_BASE = 'image_single_span1_table'
PRIOR_FAILURE_FOCUS = [
    'pdf_native_single_span2_table_red_overlap',
    'pdf_raster_multi_span2_map_red_overlap',
    'pdf_raster_multi_span2_map_gray_overlap',
]

PRIOR_FACTORS = [
    'file_type', 'source_pdf_data_form', 'stamp_style', 'parcel_case',
    'page_span', 'coordinate_style', 'information_interference',
]
COVER_FACTORS = PRIOR_FACTORS + ['blur_level', 'perspective_level']

BLUR_PX = dict(BLUR_LEVELS)
PERSPECTIVE_DEG = dict(PERSPECTIVE_LEVELS)
BLUR_BY_CODE = {('b%d' % i): name for i, (name, _v) in enumerate(BLUR_LEVELS)}
PERSP_BY_CODE = {('p%d' % i): name for i, (name, _v) in enumerate(PERSPECTIVE_LEVELS)}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def source_pdf_form(case: dict) -> str:
    return str(case.get('pdf_data_form'))


def factor_value(case: dict, blur_level: str, perspective_level: str, factor: str):
    if factor == 'blur_level':
        return blur_level
    if factor == 'perspective_level':
        return perspective_level
    if factor == 'source_pdf_data_form':
        return source_pdf_form(case)
    return str(case.get(factor))


def factor_pairs(values: dict) -> list:
    keys = sorted(values)
    out = []
    for i, ki in enumerate(keys):
        for kj in keys[i + 1:]:
            out.append(ki + '=' + values[ki] + '|' + kj + '=' + values[kj])
    return out


def covering_values(case: dict, blur_level: str, perspective_level: str) -> dict:
    vals = {name: factor_value(case, blur_level, perspective_level, name) for name in COVER_FACTORS}
    return vals


def greedy_pairwise_selection(cases: list) -> list:
    """Return [(case, blur_level, perspective_level)] covering every feasible pair once."""
    candidates = []
    universe = set()
    for ci, case in enumerate(cases):
        for bi, blur_level in enumerate(COVER_BLUR):
            for pi, perspective_level in enumerate(COVER_PERSPECTIVE):
                pairs = tuple(factor_pairs(covering_values(case, blur_level, perspective_level)))
                candidates.append((ci, bi, pi, pairs))
                universe.update(pairs)
    covered = set()
    used = Counter()
    chosen = []
    while len(covered) < len(universe):
        best = None
        best_new = []
        for ci, bi, pi, pairs in candidates:
            new = [p for p in pairs if p not in covered]
            if not new:
                continue
            key = (-len(new), used[ci], ci, bi, pi)
            if best is None or key < best[0]:
                best = (key, ci, bi, pi)
                best_new = new
        if best is None:
            raise RuntimeError('pairwise coverage stalled')
        _key, ci, bi, pi = best
        covered.update(best_new)
        used[ci] += 1
        chosen.append((cases[ci], COVER_BLUR[bi], COVER_PERSPECTIVE[pi]))
    return chosen, len(universe), len(covered)


def perspective_quad(width: int, height: int, angle_deg: float, mode: str):
    """Project the page plane after a pinhole-camera yaw/pitch rotation.

    Camera distance equals page width; focal length equals distance, so a zero
    angle is the identity.  Positive yaw magnifies the right edge; positive
    pitch magnifies the bottom edge (screen coordinates).  The projected quad
    is scaled uniformly to fit the original canvas with a small white margin.
    """
    if angle_deg <= 0.0:
        return [(0.0, 0.0), (float(width), 0.0), (float(width), float(height)), (0.0, float(height))]
    axis, sign = mode.rsplit('_', 1)
    theta = math.radians(float(angle_deg)) * (1.0 if sign == 'pos' else -1.0)
    ct = math.cos(theta); st = math.sin(theta)
    d = float(width)
    corners = [(-width / 2.0, -height / 2.0), (width / 2.0, -height / 2.0),
               (width / 2.0, height / 2.0), (-width / 2.0, height / 2.0)]
    quad = []
    for x, y in corners:
        if axis == 'yaw':
            xr = x * ct; yr = y; zr = x * st
        else:
            xr = x; yr = y * ct; zr = y * st
        den = d - zr
        quad.append((d * xr / den + width / 2.0, d * yr / den + height / 2.0))
    xs = [p[0] for p in quad]; ys = [p[1] for p in quad]
    scale = min(width * (1.0 - 2.0 * FIT_PADDING) / (max(xs) - min(xs)),
                height * (1.0 - 2.0 * FIT_PADDING) / (max(ys) - min(ys)))
    cx = (max(xs) + min(xs)) / 2.0; cy = (max(ys) + min(ys)) / 2.0
    return [((x - cx) * scale + width / 2.0, (y - cy) * scale + height / 2.0) for x, y in quad]


def _inverse_coefficients(dst_quad, src_quad):
    rows = []
    rhs = []
    for (x, y), (u, v) in zip(dst_quad, src_quad):
        rows.append([x, y, 1.0, 0.0, 0.0, 0.0, -u * x, -u * y]); rhs.append(u)
        rows.append([0.0, 0.0, 0.0, x, y, 1.0, -v * x, -v * y]); rhs.append(v)
    return np.linalg.solve(np.asarray(rows, dtype=float), np.asarray(rhs, dtype=float))


def degrade_page(image: Image.Image, blur_radius: float, perspective_deg: float, mode: str) -> Image.Image:
    if perspective_deg > 0.0:
        w, h = image.size
        dst = perspective_quad(w, h, perspective_deg, mode)
        src = [(0.0, 0.0), (float(w), 0.0), (float(w), float(h)), (0.0, float(h))]
        coeff = _inverse_coefficients(dst, src)
        image = image.transform((w, h), Image.Transform.PERSPECTIVE, tuple(float(v) for v in coeff),
                                resample=Image.Resampling.BICUBIC, fillcolor=(255, 255, 255))
    if blur_radius > 0.0:
        image = image.filter(ImageFilter.GaussianBlur(float(blur_radius)))
    return image


_SOURCE_PAGE_CACHE = {}


def load_source_pages(case: dict) -> list:
    key = case['id']
    if key in _SOURCE_PAGE_CACHE:
        return _SOURCE_PAGE_CACHE[key]
    path = TEST_ROOT / case['file']
    data = path.read_bytes()
    if case['file_type'] == 'pdf':
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(data)
        pages = []
        try:
            for i in range(len(pdf)):
                page = pdf[i]
                bitmap = page.render(scale=float(PAGE_DPI) / 72.0)
                try:
                    pages.append(bitmap.to_pil().convert('RGB'))
                finally:
                    bitmap.close(); page.close()
        finally:
            pdf.close()
    else:
        pages = [Image.open(io.BytesIO(data)).convert('RGB')]
    _SOURCE_PAGE_CACHE[key] = pages
    return pages


def save_pdf(pages: list, path: Path) -> None:
    first = pages[0]
    # Fixed dates keep regenerated PDF bytes identical (Pillow otherwise uses now).
    epoch = time.gmtime(0)
    first.save(path, format='PDF', resolution=float(PAGE_DPI), save_all=True,
               append_images=list(pages[1:]), quality=PDF_JPEG_QUALITY,
               creationDate=epoch, modDate=epoch)


def save_image(image: Image.Image, path: Path) -> None:
    image.save(path, format='PNG', optimize=True)


def mode_fields(mode: str) -> dict:
    if mode == 'none':
        return {'perspective_axis': 'none', 'perspective_sign': 0}
    axis, side = mode.rsplit('_', 1)
    return {'perspective_axis': axis, 'perspective_sign': 1 if side == 'pos' else -1}


def level_code(prefix: str, name: str, names: list) -> str:
    return '%s%d' % (prefix, names.index(name))


def make_case(base: dict, *, group: str, blur_level: str, perspective_level: str,
              mode: str, id_prefix: str, out_dir: Path, generated: list):
    blur_radius = BLUR_PX[blur_level]
    perspective_deg = PERSPECTIVE_DEG[perspective_level]
    if blur_radius <= 0.0 and perspective_deg <= 0.0:
        raise ValueError('a degraded case needs at least one non-zero transform')
    if perspective_deg <= 0.0:
        mode = 'none'
    code = '%s_%s_%s' % (level_code('b', blur_level, [n for n, _ in BLUR_LEVELS]),
                        level_code('p', perspective_level, [n for n, _ in PERSPECTIVE_LEVELS]),
                        base['id'])
    new_id = id_prefix + '_' + code
    ext = 'pdf' if base['file_type'] == 'pdf' else 'png'
    out_file = out_dir / 'files' / (new_id + '.' + ext)
    pages_src = load_source_pages(base)
    pages = [degrade_page(im.copy(), blur_radius, perspective_deg, mode) for im in pages_src]
    out_file.parent.mkdir(parents=True, exist_ok=True)
    if ext == 'pdf':
        save_pdf(pages, out_file)
    else:
        if len(pages) != 1:
            raise ValueError('image case must have exactly one page')
        save_image(pages[0], out_file)
    digest = sha256_file(out_file)
    entry = dict(base)
    entry.update({
        'id': new_id,
        'file': str(out_file.relative_to(TEST_ROOT)).replace('\\', '/'),
        'sha256': digest,
        'source_case': base['id'],
        'source_pdf_data_form': source_pdf_form(base),
        'pdf_data_form': 'raster' if base['file_type'] == 'pdf' else 'n/a',
        'degrade_group': group,
        'blur_level': blur_level,
        'blur_radius_px': blur_radius,
        'perspective_level': perspective_level,
        'perspective_angle_deg': perspective_deg,
        'perspective_mode': mode,
    })
    entry.update(mode_fields(mode))
    if entry.get('sha256') != digest:
        raise AssertionError('hash mismatch for ' + new_id)
    generated.append(entry)
    return entry


def build_suite(base_manifest: dict, out_dir: Path):
    cases = base_manifest['cases']
    by_id = {c['id']: c for c in cases}
    if GRID_BASE not in by_id:
        raise RuntimeError('missing grid base case ' + GRID_BASE)
    for cid in PRIOR_FAILURE_FOCUS:
        if cid not in by_id:
            raise RuntimeError('missing prior failure focus case ' + cid)

    out_dir.mkdir(parents=True, exist_ok=True)
    generated = []
    chosen, pair_total, pair_covered = greedy_pairwise_selection(cases)

    grid = by_id[GRID_BASE]
    for i, blur_level in enumerate(COVER_BLUR):
        make_case(grid, group='grid_blur_only', blur_level=blur_level, perspective_level='none',
                  mode='none', id_prefix='degraded_grid', out_dir=out_dir, generated=generated)
    for j, perspective_level in enumerate(COVER_PERSPECTIVE):
        make_case(grid, group='grid_perspective_only', blur_level='none', perspective_level=perspective_level,
                  mode=PERSPECTIVE_MODES[j], id_prefix='degraded_grid', out_dir=out_dir, generated=generated)
    for i, blur_level in enumerate(COVER_BLUR):
        for j, perspective_level in enumerate(COVER_PERSPECTIVE):
            make_case(grid, group='grid_combined', blur_level=blur_level, perspective_level=perspective_level,
                      mode=PERSPECTIVE_MODES[(i + j) % len(PERSPECTIVE_MODES)], id_prefix='degraded_grid',
                      out_dir=out_dir, generated=generated)
    for i, (base, blur_level, perspective_level) in enumerate(chosen):
        make_case(base, group='covering_array', blur_level=blur_level, perspective_level=perspective_level,
                  mode=PERSPECTIVE_MODES[i % len(PERSPECTIVE_MODES)], id_prefix='degraded_cross',
                  out_dir=out_dir, generated=generated)
    for i, cid in enumerate(PRIOR_FAILURE_FOCUS):
        make_case(by_id[cid], group='prior_failure_anchor', blur_level='light', perspective_level='light',
                  mode=PERSPECTIVE_MODES[(i + 1) % len(PERSPECTIVE_MODES)], id_prefix='degraded_prior',
                  out_dir=out_dir, generated=generated)

    ids = [c['id'] for c in generated]
    if len(set(ids)) != len(ids):
        raise AssertionError('duplicate degraded case ids')
    if any(c['id'] in by_id for c in generated):
        raise AssertionError('degraded id collides with baseline id')
    for entry in generated:
        src = by_id[entry['source_case']]
        if entry['parcels'] != src['parcels']:
            raise AssertionError('expected parcels changed for ' + entry['id'])
        if entry['page_count'] != src['page_count']:
            raise AssertionError('page count changed for ' + entry['id'])

    # A light structural self-check on page counts after the PDF round trip.
    checked_pdf = 0
    for entry in generated:
        if entry['file_type'] != 'pdf': continue
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument(str(TEST_ROOT / entry['file']))
        try:
            if len(doc) != entry['page_count']:
                raise AssertionError('PDF page count mismatch for ' + entry['id'])
        finally:
            doc.close()
        checked_pdf += 1

    # Pairwise coverage across the complete new suite (the covering array plus all
    # response-grid and prior anchors).
    vals_list = [covering_values(by_id[e['source_case']], e['blur_level'], e['perspective_level']) for e in generated]
    covered_pairs = set()
    for vals in vals_list:
        covered_pairs.update(factor_pairs(vals))
    universe = set()
    for c in cases:
        for b in COVER_BLUR:
            for p in COVER_PERSPECTIVE:
                universe.update(factor_pairs(covering_values(c, b, p)))
    missing = sorted(universe - covered_pairs)
    if missing:
        raise AssertionError('incomplete pairwise coverage: %s' % missing[:10])

    groups = Counter(e['degrade_group'] for e in generated)
    by_factor = {}
    for factor in ['blur_level', 'perspective_level', 'perspective_mode', 'file_type',
                   'source_pdf_data_form', 'stamp_style', 'parcel_case', 'page_span',
                   'coordinate_style', 'information_interference', 'degrade_group']:
        by_factor[factor] = dict(sorted(Counter(str(e.get(factor)) for e in generated).items()))

    manifest = {
        'schema': 1,
        'name': 'xyocr degraded blur x perspective cross-compound suite (de-identified)',
        'note': 'All images derive only from the script-generated synthetic baseline; no real parcel, name or area data is used.',
        'generator': 'scripts/generate_degraded_tests.py',
        'generated_at': datetime.now().astimezone().isoformat(timespec='seconds'),
        'base_manifest': {
            'path': 'manifest.json',
            'sha256': sha256_file(BASE_MANIFEST_PATH),
            'case_count': len(cases),
        },
        'dimensions': {
            'degrade_group': sorted(groups),
            'blur_level': [n for n, _v in BLUR_LEVELS],
            'perspective_level': [n for n, _v in PERSPECTIVE_LEVELS],
            'perspective_mode': PERSPECTIVE_MODES,
            'prior_dimensions': {k: base_manifest.get('dimensions', {}).get(k) for k in
                                ['file_type', 'parcel_case', 'page_span', 'coordinate_style', 'information_interference', 'pdf_data_form', 'stamp_style']},
        },
        'degradation': {
            'blur': {'kind': 'PIL GaussianBlur radius (standard deviation, pixels at 200 dpi)', 'levels': BLUR_PX},
            'perspective': {
                'kind': 'pinhole rotation about the page centre (camera distance = page width)',
                'levels_deg': PERSPECTIVE_DEG,
                'modes': PERSPECTIVE_MODES,
                'mode_sign': 'positive yaw magnifies the right edge; positive pitch magnifies the bottom edge',
                'fit_padding_fraction': FIT_PADDING,
            },
            'order': 'perspective, then Gaussian blur',
            'dpi': PAGE_DPI,
            'canvas': 'same pixel size as the 200-dpi baseline page',
            'pdf_output': 'raster pages with JPEG quality %d inside a PDF' % PDF_JPEG_QUALITY,
        },
        'design': {
            'strategy': 'response grid + deterministic greedy pairwise covering array (strength 2) + prior-failure anchors',
            'response_grid_base': GRID_BASE,
            'groups': dict(sorted(groups.items())),
            'pairwise': {'strength': 2, 'factor_count': len(COVER_FACTORS), 'feasible_pairs': len(universe),
                         'covered_pairs': len(covered_pairs & universe), 'covered_distinct_pairs': len(covered_pairs),
                         'uncovered_pairs': 0, 'factors': COVER_FACTORS},
            'prior_metric_focus': {'baseline_failed_cases': PRIOR_FAILURE_FOCUS,
                                   'note': 'The 1.2.0 baseline value-recall run missed one expected number in each of these three cases; each is anchored again with light degradation.'},
            'values': by_factor,
        },
        'cases': generated,
    }

    (out_dir / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n',
                                           encoding='utf-8', newline='\n')
    columns = ['id', 'degrade_group', 'source_case', 'blur_level', 'blur_radius_px',
               'perspective_level', 'perspective_angle_deg', 'perspective_mode',
               'file_type', 'pdf_data_form', 'source_pdf_data_form', 'stamp_style',
               'parcel_case', 'page_span', 'coordinate_style', 'information_interference',
               'page_count', 'point_count']
    with (out_dir / 'coverage_matrix.csv').open('w', encoding='utf-8', newline='') as fh:
        writer = csv.DictWriter(fh, fieldnames=columns, lineterminator='\n')
        writer.writeheader()
        for e in generated:
            writer.writerow({
                'id': e['id'], 'degrade_group': e['degrade_group'], 'source_case': e['source_case'],
                'blur_level': e['blur_level'], 'blur_radius_px': e['blur_radius_px'],
                'perspective_level': e['perspective_level'], 'perspective_angle_deg': e['perspective_angle_deg'],
                'perspective_mode': e['perspective_mode'], 'file_type': e['file_type'],
                'pdf_data_form': e['pdf_data_form'], 'source_pdf_data_form': e['source_pdf_data_form'],
                'stamp_style': e['stamp_style'], 'parcel_case': e['parcel_case'],
                'page_span': e['page_span'], 'coordinate_style': e['coordinate_style'],
                'information_interference': e['information_interference'],
                'page_count': e['page_count'],
                'point_count': sum(int(p['point_count']) for p in e['parcels']),
            })
    print('generated %d degraded cases from %d baseline cases -> %s' % (len(generated), len(cases), out_dir))
    print('groups', dict(sorted(groups.items())))
    print('pairwise coverage %d/%d (%d distinct pairs)' % (len(covered_pairs & universe), len(universe), len(covered_pairs)))
    print('blur', dict(sorted(Counter(e['blur_level'] for e in generated).items())))
    print('perspective', dict(sorted(Counter(e['perspective_level'] for e in generated).items())))
    print('checked pdf page counts', checked_pdf)
    return manifest


def main(argv=None):
    ap = argparse.ArgumentParser(description='Generate the de-identified blur/perspective degraded cross-compound suite.')
    ap.add_argument('--out', default=str(DEFAULT_OUT), help='output directory (default: tests/degraded)')
    ap.add_argument('--base-manifest', default=str(BASE_MANIFEST), help='baseline manifest path')
    args = ap.parse_args(argv)
    global BASE_MANIFEST_PATH
    BASE_MANIFEST_PATH = Path(args.base_manifest).resolve()
    base_manifest = json.loads(BASE_MANIFEST_PATH.read_text(encoding='utf-8'))
    if not base_manifest.get('cases'):
        raise SystemExit('base manifest has no cases')
    build_suite(base_manifest, Path(args.out).resolve())
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
