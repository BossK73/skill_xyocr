# -*- coding: utf-8 -*-
"""Match user parcel criteria against xyocr parcels[] (no OCR / no network)."""
from __future__ import annotations
import copy
import re
import unicodedata


_CN = {'零': 0, '〇': 0, '一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}
_TAIL_OK = {'', '地', '用地', '地块', '宗地', '红线', '用地红线', '宗地红线', '地块红线', '用地地块', '宗地地块'}


def _norm(s):
    return unicodedata.normalize('NFKC', str(s or '')).strip().lower()


def _compact(s):
    return re.sub(r'[\s，,。;；:："\'“”]', '', _norm(s))


def _cn_int(s):
    s = s.strip()
    if s.isdigit(): return int(s)
    if s in _CN: return _CN[s]
    if '十' in s:
        a, _, b = s.partition('十')
        tens = _CN.get(a, 1) if a else 1
        ones = _CN.get(b, 0) if b else 0
        return tens * 10 + ones
    return None


def _as_ordinal(text):
    s = _compact(text)
    m = re.match(r'^第?([0-9]+|[零〇一二三四五六七八九十]+)(?:块|宗|个|号)?', s)
    if not m: return None
    n = _cn_int(m.group(1))
    if n is None or n < 1: return None
    tail = s[m.end():]
    if tail in _TAIL_OK: return n
    return None


def _sorted_parcels(doc):
    ps = list(doc.get('parcels') or [])
    try: return sorted(ps, key=lambda p: (int(p.get('order') or 0), str(p.get('id') or '')))
    except Exception: return ps


def match_parcels(doc, criterion):
    """Return parcel dicts matching an ordinal/name/id/point-id/area criterion."""
    ps = _sorted_parcels(doc)
    raw = _compact(criterion)
    if not raw or not ps: return []

    # Exact parcel id has the highest priority (e.g. parcel_01).
    hit = [p for p in ps if str(p.get('id') or '').lower() == raw]
    if hit: return hit

    # Area criterion must mention an area keyword or carry an area unit.
    if any(k in raw for k in ('面积', '亩', '平方米', '平方', '㎡', 'm2', 'm²')):
        m = re.search(r'(\d+(?:\.\d+)?)', raw)
        if not m: return []
        val = float(m.group(1))
        use_m2 = any(k in raw for k in ('平方米', '平方', '㎡', 'm2', 'm²'))
        out = []
        for p in ps:
            v = p.get('area_m2') if use_m2 else p.get('area_mu')
            try: v = float(v)
            except Exception: continue
            tol = max(0.01, abs(val) * 0.002)
            if abs(v - val) <= tol: out.append(p)
        return out

    # Document order: first parcel / parcel number / numbered plot expressions.
    o = _as_ordinal(raw)
    if o is not None:
        hit = [p for p in ps if int(p.get('order') or 0) == o]
        if hit: return hit
        return []

    # Point/parcel number: tolerate optional number-related prefix/suffix words.
    token = raw.replace('编号', '').strip('号:：')
    hit = [p for p in ps if any(str(pid).lower() in (token, token + '号') for pid in (p.get('point_ids') or []))]
    if hit: return hit

    # Parcel name substring, for example a range keyword or color keyword.
    hit = []
    for p in ps:
        nm = _compact(p.get('name') or '')
        if nm and (raw in nm or nm in raw): hit.append(p)
    if hit: return hit

    hit = [p for p in ps if raw in str(p.get('id') or '').lower()]
    return hit


def parcel_summary(p):
    return {k: p.get(k) for k in ('id', 'order', 'name', 'page', 'pages', 'page_roles', 'point_count', 'area_mu', 'area_m2', 'point_ids') if k in p}


def select_subset(doc, matched, criterion, source_saved_to=None):
    """Return a deep copy restricted to matched parcels; keep original global orders."""
    ids = {str(p.get('id')) for p in matched}
    out = copy.deepcopy(doc)
    for k in ('ok', 'saved_to', 'summary', 'review_token', 'confirmation',
              'last_diff', 'derived_from', 'revision_parent',
              'preauthorize_ready', 'preauthorization'):
        out.pop(k, None)
    pts = [p for p in (doc.get('points') or []) if str(p.get('parcel_id')) in ids]
    parcels = [p for p in (doc.get('parcels') or []) if str(p.get('id')) in ids]
    if not pts: raise ValueError('matched parcels contain no points')
    if not parcels: raise ValueError('document has no parcel metadata to select from')
    out['points'] = copy.deepcopy(pts)
    out['parcels'] = copy.deepcopy(parcels)
    sel_pages = {int(p.get('page') or 0) for p in pts}
    sel_point_ids = {str(p.get('point_id')) for p in pts}
    kept_issues = []
    for it in doc.get('issues') or []:
        if not isinstance(it, dict):
            continue
        q = copy.deepcopy(it)
        par = it.get('parcel_id'); pid = it.get('point_id'); pg = it.get('page')
        keep = False; scope = 'selected'
        if par is not None:
            keep = str(par) in ids
        elif pid is not None:
            if str(pid) in sel_point_ids:
                keep = True
            elif pg is not None and int(pg) in sel_pages:
                keep = True; scope = 'related_page'
            elif pg is None:
                keep = True; scope = 'document'
        elif pg is not None:
            keep = int(pg) in sel_pages
        else:
            keep = True; scope = 'document'
        if keep:
            q['scope'] = scope
            if scope != 'selected':
                q['related_parcel_ids'] = list(ids)
            kept_issues.append(q)
    out['issues'] = kept_issues
    new_pages = []
    by_page = {}
    for p in pts:
        by_page[int(p.get('page') or 0)] = by_page.get(int(p.get('page') or 0), 0) + 1
    for pg in doc.get('pages') or []:
        page_no = int(pg.get('page') or 0)
        if page_no not in sel_pages:
            continue
        q = copy.deepcopy(pg); q['points_count'] = by_page.get(page_no, 0); new_pages.append(q)
    out['pages'] = new_pages
    page_index = []
    for pg in new_pages:
        page_no = int(pg.get('page') or 0)
        hits = [p for p in parcels if page_no in (p.get('pages') or [p.get('page', 0)])]
        if hits:
            page_index.append({'page': page_no, 'parcel_ids': [p.get('id') for p in hits],
                               'roles': {str(p.get('id')): ('start' if page_no == (p.get('pages') or [p.get('page', 0)])[0] else 'continue') for p in hits}})
    out['page_index'] = page_index
    out['source_saved_to'] = source_saved_to or doc.get('saved_to')
    out['selection'] = {'criterion': str(criterion), 'matched_parcel_ids': [p.get('id') for p in parcels],
                        'matched_count': len(parcels), 'source_points_total': len(doc.get('points', []))}
    m = copy.deepcopy(doc.get('meta') or {})
    m['parcel_count'] = len(parcels); m['selected_parcel_count'] = len(parcels); m['selected_points_count'] = len(pts)
    out['meta'] = m
    try:
        from review_state import refresh_review_state
        refresh_review_state(out)
    except Exception:
        pass
    return out
