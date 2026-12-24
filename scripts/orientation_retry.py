#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Rotation/scale retry helpers for OCR evidence (90/180/270 degrees, optional upscale).

OCR often mis-reads text rotated by a quarter turn (point ids become garbage) even
though numeric values look plausible.  These helpers build alternative evidence
documents from rotated page images so the caller can compare them.  They do not
decide semantic correctness: callers still run auto_reading + reading_submit.
"""
from __future__ import annotations
import copy
from pathlib import Path


def candidate_score(ev):
    """Rank retry candidates without writing anything: (complete_rows, token_count)."""
    try:
        import auto_reading as ar
        by_page = {}
        for t in ev.get('tokens') or []:
            by_page.setdefault(int(t.get('page') or 0), []).append(t)
        row_count = 0
        for pg, items in by_page.items():
            cols = ar._axis_columns(items)
            if not cols:
                continue
            rows, _bad = ar._extract_page_rows(items, cols)
            row_count += len(rows)
        return (row_count, len(ev.get('tokens') or []))
    except Exception:
        return (0, 0)


def build_candidate(cfg, ev, degrees=90, scale=1.0, out_dir=None):
    """Rotate page images, OCR them again, return a candidate evidence document."""
    from PIL import Image
    from ocr_evidence import extract_page_tokens
    deg = int(degrees) % 360
    scale = float(scale or 1.0)
    out_dir = Path(out_dir) if out_dir else Path(str(ev.get('evidence_dir') or '.')) / 'retry'
    out_dir.mkdir(parents=True, exist_ok=True)
    pages = []
    for pg in ev.get('pages') or []:
        src = Path(pg.get('image') or '')
        if not src.is_file():
            raise FileNotFoundError('page image missing: ' + str(src))
        im = Image.open(src)
        im.load()
        if deg:
            im = im.rotate(deg, expand=True)
        if abs(scale - 1.0) > 0.01:
            im = im.resize((max(1, int(round(im.width * scale))), max(1, int(round(im.height * scale)))), Image.LANCZOS)
        name = 'rot%03d_s%s-%s' % (deg, str(scale).replace('.', '_'), src.name)
        dest = out_dir / name
        im.save(dest, format='PNG')
        q = dict(pg)
        q['image'] = str(dest)
        q['width'] = int(im.width); q['height'] = int(im.height)
        q['orientation_retry'] = {'degrees': deg, 'scale': scale}
        pages.append(q)
        im.close()
    tokens = []
    succeeded_pages = set()
    for pg in pages:
        ptoks = extract_page_tokens(cfg, pg['image'], pg['page'])
        tokens.extend(ptoks)
        if ptoks:
            succeeded_pages.add(int(pg.get('page') or 0))
    for i, t in enumerate(tokens, 1):
        t['id'] = 'ocr:t%04d' % i
    ev2 = copy.deepcopy(ev)
    ev2['pages'] = pages
    ev2['tokens'] = tokens
    # Rotation retries only the pages that were rendered successfully.  Keep
    # every original issue that the retry did not actually resolve (especially
    # page_render_failed for a page that still is not in pages[]): clearing the
    # issues wholesale let a 1-page rotated candidate masquerade as complete.
    kept = []
    for it in ev.get('issues') or []:
        if not isinstance(it, dict):
            kept.append(it)
            continue
        kind = str(it.get('kind') or '')
        try:
            pgno = int(it.get('page')) if it.get('page') is not None else None
        except Exception:
            pgno = None
        if kind == 'ocr_page_failed' and pgno in succeeded_pages:
            continue
        if kind == 'no_ocr_text' and tokens:
            continue
        kept.append(copy.deepcopy(it))
    ev2['issues'] = kept
    meta = dict(ev2.get('meta') or {})
    meta['orientation_retry'] = {'degrees': deg, 'scale': scale}
    ev2['meta'] = meta
    # A rotated candidate must cover the same expected page set; missing pages
    # become a blocking issue rather than disappearing with the old issue list.
    try:
        import auto_reading as _ar
        coverage = _ar._page_coverage_problem(ev2, sorted({int(t.get('page') or 0) for t in tokens}))
    except Exception:
        coverage = None
    if coverage:
        ev2['issues'].append({'kind': 'page_coverage_incomplete', 'blocking': True, 'page': None,
                              'message': '旋转重试后的证据页不完整: ' + coverage,
                              'source': 'orientation_retry'})
    return ev2
