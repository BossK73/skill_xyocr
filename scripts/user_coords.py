#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Import user-provided coordinate CSV/text straight into a reviewable xyocr result.

This bypasses OCR and vision entirely: the user already supplied the coordinates.
It only normalizes explicit user text (header-based CSV or 'point_id x y' lines)
into xyocr.reading.v2 with source=user, then reuses reading_submit's validation.
The result is still shown to the user and confirmed before draw_dwg (unless the
user explicitly preauthorized a ready, no-open-issue result).
"""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path


def _emit(obj, code=0):
    try: sys.stdout.reconfigure(encoding='utf-8')
    except Exception: pass
    print(json.dumps(obj, ensure_ascii=False))
    return code


def _col_kind(cell):
    t = re.sub(r'[\s()\[\]{}（）【】]', '', unicodedata.normalize('NFKC', str(cell or ''))).lower()
    t = t.replace('_', '').replace('-', '')
    if re.fullmatch(r'x(?:坐标(?:值)?)?(?:m|米)?', t) or t in ('xcoord', 'xcoordinate'):
        return 'x'
    if re.fullmatch(r'y(?:坐标(?:值)?)?(?:m|米)?', t) or t in ('ycoord', 'ycoordinate'):
        return 'y'
    if t in ('pointid', 'pointno', 'pointnumber', '点号', '界址点号', '点编号', '点位编号', '点名', 'id', '编号'):
        return 'point_id'
    if t in ('parcelid', 'parcel', '宗地', '宗地号', '宗地编号', '宗地id', '地块', '地块号', '地块编号'):
        return 'parcel'
    if t in ('page', '页码', '页'):
        return 'page'
    if t in ('order', '序号', '排序'):
        return 'order'
    return None


def _number(cell):
    s = unicodedata.normalize('NFKC', str(cell or '')).strip().replace(',', '')
    if not re.fullmatch(r'[+-]?\d+(?:\.\d+)?', s):
        return None
    try:
        return float(s)
    except Exception:
        return None


def _split_rows(text):
    norm = unicodedata.normalize('NFKC', str(text or '')).lstrip('\ufeff')
    lines = [ln for ln in norm.splitlines() if ln.strip() and not ln.lstrip().startswith('#')]
    if not lines:
        return []
    first = lines[0]
    if '\t' in first:
        delim = '\t'
    elif ',' in first:
        delim = ','
    elif ';' in first:
        delim = ';'
    else:
        delim = None
    if delim is None:
        return [[c for c in re.split(r'\s+', ln.strip()) if c] for ln in lines]
    rows = list(csv.reader(lines, delimiter=delim))
    return [[c.strip() for c in r] for r in rows if any(str(c).strip() for c in r)]


def parse_coordinate_text(text, default_parcel_name='用户坐标'):
    """Return (records, warnings); records carry x/y and optional point_id/page/parcel."""
    rows = _split_rows(text)
    if not rows:
        raise ValueError('empty coordinate input')
    header = rows[0]
    kinds = [_col_kind(c) for c in header]
    has_header = ('x' in kinds and 'y' in kinds)
    records = []
    if has_header:
        index = {}
        for i, k in enumerate(kinds):
            if k and k not in index:
                index[k] = i
        data = rows[1:]
    else:
        data = rows
        width = len(header)
        nums = [_number(c) is not None for c in header]
        if width >= 2 and all(nums[-2:]):
            # id/序号? x y  (or just x y)
            index = {'x': width - 2, 'y': width - 1}
            if width >= 3 and not nums[0]:
                index['point_id'] = 0
            if width >= 3 and nums[0]:
                index['order'] = 0
        else:
            raise ValueError('无法识别坐标表头；请用带 x,y 的 CSV 表头，或每行 点号 x y 文本')
    for rno, r in enumerate(data, 1):
        def cell(key):
            i = index.get(key)
            return r[i] if i is not None and i < len(r) else ''
        x = _number(cell('x')); y = _number(cell('y'))
        if x is None or y is None:
            raise ValueError('第 %d 行: x/y 不是数字: %r' % (rno, r))
        rec = {'x': x, 'y': y, 'point_id': str(cell('point_id') or '').strip(),
               'parcel': str(cell('parcel') or '').strip(),
               'page': cell('page'), 'order': str(cell('order') or '').strip(),
               'has_order': ('order' in index)}
        records.append(rec)
    if not records:
        raise ValueError('no data rows')
    return records, []


def build_user_reading(text, filename='user-coords.txt', default_parcel_name='用户坐标'):
    records, _ = parse_coordinate_text(text, default_parcel_name)
    groups = []
    by_key = {}
    for r in records:
        key = r.get('parcel') or ''
        if key not in by_key:
            by_key[key] = len(groups)
            groups.append([])
        groups[by_key[key]].append(r)
    parcels = []
    order_issues = []
    for gi, rs in enumerate(groups, 1):
        name = (rs[0].get('parcel') or '') or (default_parcel_name + ('_%d' % gi if len(groups) > 1 else ''))
        ordered = rs
        has_order = any(r.get('has_order') for r in rs)
        if has_order:
            vals = []
            valid = True
            if not all(r.get('has_order') for r in rs):
                order_issues.append({'id': 'user_order_%d_mixed' % gi, 'kind': 'user_order_invalid',
                                     'blocking': True, 'status': 'open', 'parcel': name,
                                     'message': '宗地 %s 的 order 列仅部分行存在；请为所有行提供整数序号。' % name})
                valid = False
            for rno, r in enumerate(rs, 1):
                raw = str(r.get('order') or '').strip()
                if not re.fullmatch(r'[+-]?\d+', raw):
                    order_issues.append({'id': 'user_order_%d_%d' % (gi, rno),
                                         'kind': 'user_order_invalid', 'blocking': True, 'status': 'open',
                                         'parcel': name,
                                         'message': '宗地 %s 第 %d 行的 order 不是整数: %r；请按 order 列填写整数序号。' % (name, rno, raw)})
                    valid = False
                else:
                    vals.append(int(raw))
            if valid:
                if len(vals) != len(set(vals)):
                    order_issues.append({'id': 'user_order_%d_duplicate' % gi, 'kind': 'user_order_duplicate',
                                         'blocking': True, 'status': 'open', 'parcel': name,
                                         'message': '宗地 %s 的 order 有重复值: %s。' % (name, sorted(v for v in set(vals) if vals.count(v) > 1))})
                    valid = False
                elif sorted(vals) != list(range(min(vals), min(vals) + len(vals))):
                    order_issues.append({'id': 'user_order_%d_gap' % gi, 'kind': 'user_order_invalid',
                                         'blocking': True, 'status': 'open', 'parcel': name,
                                         'message': '宗地 %s 的 order 不连续（缺号）: %s。' % (name, sorted(vals))})
                    valid = False
            if valid:
                ordered = sorted(rs, key=lambda r: int(str(r.get('order') or '').strip()))
        pts = []
        for j, r in enumerate(ordered, 1):
            try: page = int(str(r.get('page') or 0).strip() or 0)
            except Exception: page = 0
            pt = {'order': j, 'x': r['x'], 'y': r['y'], 'page': page,
                  'source': 'user', 'certainty': 'high', 'notes': 'user-provided coordinates'}
            if r.get('point_id'):
                pt['point_id'] = r['point_id']
            pts.append(pt)
        pages = sorted({int(p.get('page') or 0) for p in pts})
        parcels.append({'id': 'parcel_%02d' % gi, 'name': name, 'page': pages[0],
                        'pages': pages, 'points': pts})
    sha = hashlib.sha256(str(text).encode('utf-8')).hexdigest()
    return {'schema': 'xyocr.reading.v2', 'input_sha256': sha, 'source': 'user',
            'file': str(filename or 'user-coords.txt'), 'trusted': True,
            'parcels': parcels, 'issues': order_issues}


def main(argv=None):
    try: sys.stdout.reconfigure(encoding='utf-8')
    except Exception: pass
    ap = argparse.ArgumentParser(description='Import user-provided coordinate CSV/text without OCR and submit a reviewable xyocr result.')
    ap.add_argument('--input', required=True, help='coordinate CSV/text path, or - for stdin')
    ap.add_argument('--config', default=None, help='xyocr config.json')
    ap.add_argument('--note', default='', help='optional audit note')
    ap.add_argument('--show-review', action='store_true', help='print the review markdown + REVIEW_TOKEN')
    ap.add_argument('--preauthorize-ready', action='store_true')
    ap.add_argument('--preauthorize-note', default='')
    args = ap.parse_args(argv)
    try:
        from service_ctl import load_config, default_config_path
        from reading_submit import submit_to_outputs, emit
        from review_result import build_markdown
        if args.input == '-':
            text = sys.stdin.buffer.read().decode('utf-8-sig')
            fname = 'user-coords.txt'
        else:
            p = Path(args.input).expanduser()
            text = p.read_text(encoding='utf-8-sig')
            fname = p.name
        cfg = load_config(args.config or default_config_path())
        reading = build_user_reading(text, filename=fname)
        dest, doc = submit_to_outputs(reading, evidence=None, cfg=cfg, note=args.note)
        if args.preauthorize_ready:
            from result_store import record_preauthorization
            doc, _pa = record_preauthorization(cfg.get('outputDir') or str(dest.parent), dest, args.preauthorize_note)
        if args.show_review:
            print(build_markdown(doc))
            print()
            print('REVIEW_TOKEN=' + str(doc.get('review_token') or ''))
            return 0
        return emit({'ok': True, 'saved_to': str(dest), 'artifact_base': doc.get('artifact_base'),
                     'source': 'user', 'input_sha256': doc.get('input_sha256'),
                     'point_count': len(doc.get('points') or []),
                     'parcel_count': len(doc.get('parcels') or []),
                     'review_state': doc.get('review_state'), 'review_token': doc.get('review_token')})
    except Exception as exc:
        return emit({'ok': False, 'error': type(exc).__name__ + ': ' + str(exc),
                     'hint': 'CSV 需要 x,y 表头；无表头文本每行 点号 x y 或 x y（空格/逗号/制表符分隔）。'}, 1)


if __name__ == '__main__':
    raise SystemExit(main())
