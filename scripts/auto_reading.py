#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic fast-reading builder for clean OCR measured-table evidence.

When OCR evidence is clean, a standard 《实测成果表》 page set already contains
point ids, X/Y values and confidence.  This module converts those OCR tokens
into a xyocr.reading.v2 reading without another model round-trip.  It is only a
candidate generator: reading_submit still validates it.  If the layout is not
recognized, return ok=False and the caller uses the normal model-authored path.

Fail-closed: every point-id / coordinate candidate on a recognized table page
must reconcile to a complete row.  Incomplete rows, coordinate values without a
point id, or point ids without coordinates make the candidate fail (the caller
falls back to the model path) instead of silently dropping them.
"""
from __future__ import annotations
import math
import re
import unicodedata

_MEASURED_ID_RE = re.compile(r'^[A-Za-z\u4e00-\u9fff]{0,4}\d{1,3}$')
_NUM_RE = re.compile(r'[+-]?\d+(?:\.\d+)?')
_LEADING_NUM_RE = re.compile(r'[+-]?\d+(?:\.\d+)?')

# The auto path may only adopt OCR rows whose ID and both coordinate tokens are
# all above this confidence.  Anything below is marked certainty=low so that
# reading_submit raises a blocking issue and race_wait does not stop vision.
AUTOREAD_MIN_CONFIDENCE = 0.90
_ANNOTATION_WORDS = ('边长', '距离', '长度', '面积', '亩', '高程', '备注', '平距', '间距', '高差')


def _min_confidence(*values):
    nums = []
    for v in values:
        if v is None:
            continue
        try:
            nums.append(float(v))
        except Exception:
            continue
    return min(nums) if nums else None


def _norm_compare(s):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(s or ''))).lower()


def _nfkc(s):
    return unicodedata.normalize('NFKC', str(s or ''))


def _compact(s):
    return re.sub(r'\s+', '', _nfkc(s))


def _center(bbox):
    if not bbox or len(bbox) < 4:
        return None
    try:
        return ((float(bbox[0]) + float(bbox[2])) / 2.0,
                (float(bbox[1]) + float(bbox[3])) / 2.0)
    except Exception:
        return None


def _height(bbox):
    try:
        return float(bbox[3]) - float(bbox[1])
    except Exception:
        return 0.0


def _median(vals):
    vals = sorted(v for v in vals if v is not None)
    if not vals:
        return 0.0
    n = len(vals)
    return float(vals[n // 2]) if n % 2 else (float(vals[n // 2 - 1]) + float(vals[n // 2])) / 2.0


def _axis_header_kind(text):
    t = unicodedata.normalize('NFKC', str(text or '')).upper()
    t = re.sub(r'[\s()\[\]{}（）【】]', '', t)
    t = t.replace('×', 'X').replace('✕', 'X').replace('╳', 'X')
    if re.fullmatch(r'[XY](?:坐标(?:值)?)?(?:M|米)?', t):
        return t[0]
    if '纵坐标' in t or '纵轴线' in t or '纵轴' in t:
        return 'X'
    if '横坐标' in t or '横轴线' in t or '横轴' in t:
        return 'Y'
    return None


def _num_value(text):
    """Strict single-number cell: no units, no letters."""
    s = _compact(text).replace(',', '')
    if not _NUM_RE.fullmatch(s):
        return None
    try:
        v = float(s)
    except Exception:
        return None
    return v if math.isfinite(v) else None


def _split_xy(text):
    """Split a merged X/Y pair; reject text that is not purely numeric.

    Supported: "123456.789 654321.123", "123456.789654321.123" (OCR joins the
    two numbers) and the same with signs.  "S=53333.33 平方米 合80.000亩" or an
    edge length is NOT a coordinate pair and returns None.
    """
    norm = _nfkc(text).strip()
    if not norm:
        return None
    if not re.fullmatch(r'[0-9+\-.\s,]+', norm):
        return None
    parts = [p.replace(',', '') for p in norm.split()]
    if len(parts) == 2 and all(_NUM_RE.fullmatch(p) for p in parts):
        try:
            a, b = float(parts[0]), float(parts[1])
        except Exception:
            return None
        return (a, b) if math.isfinite(a) and math.isfinite(b) else None
    if len(parts) != 1:
        return None
    compact = parts[0]
    if _NUM_RE.fullmatch(compact):
        return None
    cands = []
    for i in range(1, len(compact)):
        a, b = compact[:i], compact[i:]
        if not _NUM_RE.fullmatch(a) or not _NUM_RE.fullmatch(b):
            continue
        if '.' not in a or '.' not in b:
            continue
        ai = a.lstrip('+-').split('.')[0]
        bi = b.lstrip('+-').split('.')[0]
        if len(ai) < 4 or len(bi) < 4:
            continue
        score = (min(len(ai), len(bi)),
                 -abs(len(a.split('.')[1]) - 3) - abs(len(b.split('.')[1]) - 3))
        cands.append((score, a, b))
    if not cands:
        return None
    cands.sort(key=lambda t: t[0], reverse=True)
    return float(cands[0][1]), float(cands[0][2])


def _leading_id_and_rest(text):
    """Return (point-id, rest) for a token that starts with a point id."""
    m = re.match(r'^\s*([A-Za-z\u4e00-\u9fff]{0,4}\d{1,3})\s+(.+)$', _nfkc(text).strip())
    if not m:
        return None
    return _compact(m.group(1)), m.group(2).strip()


def _parse_merged_row(text):
    """Parse an OCR token that merges point-id and X/Y pair, or None."""
    lead = _leading_id_and_rest(text)
    if not lead:
        return None
    ident, rest = lead
    xy = _split_xy(rest)
    if xy is None:
        return None
    return ident, xy[0], xy[1]


def _coord_key(row):
    return (round(float(row['x']), 6), round(float(row['y']), 6))


def _dedupe_rows(rows):
    out = []
    adjacent = 0
    closing = 0
    for r in rows:
        if out and _coord_key(out[-1]) == _coord_key(r):
            adjacent += 1
            continue
        out.append(r)
    while len(out) > 1 and _coord_key(out[0]) == _coord_key(out[-1]):
        out.pop()
        closing += 1
    return out, adjacent, closing


def _has_measured_title(items):
    """Recognise a measured-table heading (used to allow column-only pages)."""
    for it in items:
        s = _nfkc(it.get('text', ''))
        if '实测成果表' in s or '界址点' in s:
            return True
    return False


def _axis_columns(items):
    """Locate an X/Y header pair and its column centers; None if no header."""
    xs = []
    ys = []
    for it in items:
        c = _center(it.get('bbox'))
        if not c:
            continue
        kind = _axis_header_kind(it.get('text', ''))
        if kind == 'X':
            xs.append((c, it))
        elif kind == 'Y':
            ys.append((c, it))
    if not xs or not ys:
        return None
    best = None
    for cx, xi in xs:
        for cy, yi in ys:
            d = abs(cx[1] - cy[1])
            if best is None or d < best[0]:
                best = (d, cx[1], cy[1])
    heights = [_height(it.get('bbox')) for _, it in xs + ys]
    tol = max(8.0, 0.8 * _median(heights))
    if best[0] > max(tol, 12.0):
        return None
    hx = [c[0] for c, _ in xs if abs(c[1] - best[1]) <= tol]
    hy = [c[0] for c, _ in ys if abs(c[1] - best[2]) <= tol]
    if not hx or not hy:
        return None
    # Several side-by-side X columns (e.g. a coordinate-conversion table with
    # original + transformed coordinates) are NOT a measured table layout.
    if max(hx) - min(hx) > max(20.0, 0.25 * abs(sum(hy) / len(hy) - sum(hx) / len(hx))):
        return None
    if max(hy) - min(hy) > max(20.0, 0.25 * abs(sum(hy) / len(hy) - sum(hx) / len(hx))):
        return None
    return {'x': sum(hx) / len(hx), 'y': sum(hy) / len(hy),
            'header_y': (best[1] + best[2]) / 2.0}


def _page_atoms(items, cols):
    """Turn page tokens into id / xy / row / x / y candidate atoms."""
    xc, yc = cols['x'], cols['y']
    dx = abs(xc - yc)
    col_tol = max(8.0, 0.35 * dx)
    left_edge = min(xc, yc)
    atoms = []
    for it in items:
        c = _center(it.get('bbox'))
        if not c:
            continue
        if c[1] <= cols['header_y'] + 2.0:
            continue
        text = _nfkc(it.get('text', '')).strip()
        if not text:
            continue
        atom = {'text': text, 'cx': c[0], 'cy': c[1],
                'h': _height(it.get('bbox')),
                'page': int(it.get('page') or 0),
                'conf': it.get('confidence'), 'ref': it.get('id')}
        # An id cell must be ONE compact id token: 'J1 27' is an id followed
        # by stray digits (a garbled row), not the point id 'J127'.
        if _MEASURED_ID_RE.fullmatch(text.strip()) and c[0] < left_edge:
            atoms.append(dict(atom, kind='id'))
            continue
        lead = _leading_id_and_rest(text)
        if lead:
            atoms.append(dict(atom, kind='row'))
            continue
        xy = _split_xy(text)
        if xy is not None:
            atoms.append(dict(atom, kind='xy', value=xy))
            continue
        v = _num_value(text)
        if v is None:
            continue
        if abs(c[0] - xc) <= abs(c[0] - yc) and abs(c[0] - xc) <= col_tol:
            atoms.append(dict(atom, kind='x', value=v))
        elif abs(c[0] - yc) < abs(c[0] - xc) and abs(c[0] - yc) <= col_tol:
            atoms.append(dict(atom, kind='y', value=v))
    return atoms

def _cluster_atoms(atoms):
    """Cluster candidate atoms into text rows by vertical center."""
    if not atoms:
        return []
    tol = max(6.0, 0.45 * _median([a.get('h') for a in atoms]))
    ordered = sorted(atoms, key=lambda a: (a['cy'], a['cx']))
    clusters = []
    cur = []
    total = 0.0
    for a in ordered:
        if cur and abs(a['cy'] - total / len(cur)) > tol:
            clusters.append(cur)
            cur = []
            total = 0.0
        cur.append(a)
        total += a['cy']
    if cur:
        clusters.append(cur)
    return clusters


def _row_from_atoms(ids, xs, ys):
    a = xs[0]
    b = ys[0]
    ida = ids[0]
    refs = [a.get('ref'), b.get('ref'), ida.get('ref')]
    confidence = _min_confidence(ida.get('conf'), a.get('conf'), b.get('conf'))
    return {'point_id': _compact(ida['text']),
            'x': round(float(a['value']), 6), 'y': round(float(b['value']), 6),
            'page': int(a.get('page') or 0),
            'confidence': confidence,
            'refs': [r for r in refs if r], 'y_center': a['cy'], 'h': max(a.get('h') or 0, b.get('h') or 0)}


def _row_from_xy(pair, ida):
    x, y = pair['value']
    refs = [pair.get('ref'), ida.get('ref')]
    confidence = _min_confidence(ida.get('conf'), pair.get('conf'))
    return {'point_id': _compact(ida['text']), 'x': round(float(x), 6),
            'y': round(float(y), 6), 'page': int(pair.get('page') or 0),
            'confidence': confidence,
            'refs': [r for r in refs if r], 'y_center': pair['cy'], 'h': pair.get('h') or 0}


def _row_from_full(full):
    parsed = _parse_merged_row(full['text'])
    if parsed is None:
        return None
    ident, x, y = parsed
    return {'point_id': ident, 'x': round(x, 6), 'y': round(y, 6),
            'page': int(full.get('page') or 0), 'confidence': full.get('conf'),
            'refs': [full.get('ref')] if full.get('ref') else [],
            'y_center': full['cy'], 'h': full.get('h') or 0}


def _bad_entry(page, point_id, text, reason, xs=None, ys=None):
    return {'page': int(page or 0), 'point_id': point_id, 'text': text,
            'reason': reason, 'x_texts': [a['text'] for a in (xs or [])],
            'y_texts': [a['text'] for a in (ys or [])]}


def _axis_header_row_count(items):
    """Number of distinct axis-header lines (more than one => repeated table)."""
    ys = []
    for it in items:
        if _axis_header_kind(it.get('text', '')) is None:
            continue
        c = _center(it.get('bbox'))
        if not c:
            continue
        tol = max(6.0, 0.8 * _height(it.get('bbox')))
        if not ys or all(abs(c[1] - y) > tol for y in ys):
            ys.append(c[1])
    return len(ys)


def _is_area_summary_text(text):
    t = _nfkc(text)
    return ('亩' in t or '平方米' in t or '㎡' in t or '面积' in t or
            'S=' in t or 'S＝' in t or '边长' in t or '距离' in t or '长度' in t)


def _is_annotation_header(text):
    """A non-coordinate header column (distance/height/area/notes)."""
    t = re.sub(r'\s+', '', _nfkc(text)).upper()
    if any(w in t for w in _ANNOTATION_WORDS):
        return True
    return re.fullmatch(r'(?:D|H|L)(?:\(?M\)?)?', t) is not None or t in ('平距', '间距', '高差')


def _looks_like_coordinate_candidate(text):
    """Digits that could be an unresolved coordinate/point-id token.

    Dates, page labels, stamps, drawing codes and mixed stamp/coordinate text
    carry digits too, but they are not coordinate candidates.  Pure numbers,
    point ids and glued point-id+numeric tokens remain fail-closed candidates.
    """
    s = _nfkc(text).strip().replace(',', '')
    if _num_value(s) is not None:
        return True
    if _MEASURED_ID_RE.fullmatch(s):
        return True
    return re.fullmatch(r'[A-Za-z\u4e00-\u9fff]{0,4}\d[0-9.+\-\s]*', s) is not None


def _extract_page_rows(items, cols):
    """Return (rows, bad) for one measured-table page."""
    atoms = _page_atoms(items, cols)
    clusters = _cluster_atoms(atoms)
    rows = []
    bad = []
    for cl in clusters:
        ids = [a for a in cl if a['kind'] == 'id']
        xs = [a for a in cl if a['kind'] == 'x']
        ys = [a for a in cl if a['kind'] == 'y']
        pairs = [a for a in cl if a['kind'] == 'xy']
        fulls = [a for a in cl if a['kind'] == 'row']
        page = int(cl[0].get('page') or 0)
        text = ' | '.join(a['text'] for a in cl)
        if fulls:
            for f in fulls:
                row = _row_from_full(f)
                if row is not None:
                    rows.append(row)
                else:
                    lead = _leading_id_and_rest(f['text'])
                    bad.append(_bad_entry(page, lead[0] if lead else None, f['text'],
                                          'unparseable point row', xs, ys))
            if ids or xs or ys or pairs:
                bad.append(_bad_entry(page, None, text, 'mixed row representations', xs, ys))
            continue
        if pairs:
            if len(pairs) == 1 and len(ids) == 1 and not xs and not ys:
                rows.append(_row_from_xy(pairs[0], ids[0]))
            elif len(pairs) == 1 and not ids and not xs and not ys:
                bad.append(_bad_entry(page, None, text, 'coordinate pair without point id'))
            else:
                bad.append(_bad_entry(page,
                                      _compact(ids[0]['text']) if ids else None,
                                      text, 'ambiguous point row', xs, ys))
            continue
        if xs and ys and ids and len(xs) == 1 and len(ys) == 1 and len(ids) == 1:
            rows.append(_row_from_atoms(ids, xs, ys))
        elif xs or ys or ids:
            bad.append(_bad_entry(page,
                                  _compact(ids[0]['text']) if ids else None,
                                  text,
                                  ('ambiguous point row' if (xs and ys and ids)
                                   else 'incomplete point row'), xs, ys))
    # Full token accounting: any numeric / point-id-like token on a recognized
    # table page that was not consumed by a complete row is unresolved.  The old
    # check only looked at long decimals outside the columns, so a garbled
    # "J4..." row or a short out-of-column number disappeared silently.
    used_refs = {a.get('ref') for a in atoms if a.get('ref') is not None}
    header_y = cols['header_y']
    xc = cols['x']; yc = cols['y']
    dx = abs(xc - yc)
    col_tol = max(8.0, 0.35 * dx)
    annotation_x = []
    for it in items:
        c = _center(it.get('bbox'))
        if not c or c[1] > header_y + 2.0:
            continue
        s = _nfkc(it.get('text', ''))
        if _is_annotation_header(s):
            annotation_x.append(c[0])
    for it in items:
        c = _center(it.get('bbox'))
        if not c or c[1] <= header_y + 2.0:
            continue
        if it.get('id') in used_refs:
            continue
        s = _nfkc(it.get('text', '')).strip()
        if not any(ch.isdigit() for ch in s):
            continue
        if _is_area_summary_text(s):
            continue
        if annotation_x and any(abs(c[0] - ax) <= col_tol for ax in annotation_x):
            continue
        if any(w in s for w in ('年', '月', '日', '页', '专用章', '作废', '地块')):
            continue  # dates, page labels, stamps and cadastral footnotes
        if not _looks_like_coordinate_candidate(s):
            continue
        bad.append(_bad_entry(int(it.get('page') or 0), None, s,
                              'unconsumed numeric token on recognized table page'))
    rows.sort(key=lambda r: (r['y_center'], r['x']))
    return rows, bad

def _digits_only(s):
    return re.sub(r'\D', '', _nfkc(s))


def _text_matches_number(text, expected):
    """Loose numeric match used only to explain a duplicate-id bad row."""
    s = _compact(text).replace(',', '')
    m = _LEADING_NUM_RE.match(s)
    if not m:
        return False
    try:
        v = float(m.group(0))
        e = float(expected)
    except Exception:
        return False
    if math.isfinite(v) and abs(v - e) <= 1e-6 * max(1.0, abs(e)):
        return True
    got = _digits_only(m.group(0))
    exp = _digits_only(str(e))
    if len(got) >= 4 and (exp.startswith(got) or exp.endswith(got)):
        return True
    return False


def _bad_matches_row(bad, row):
    for t in bad.get('x_texts') or []:
        if not _text_matches_number(t, row['x']):
            return False
    for t in bad.get('y_texts') or []:
        if not _text_matches_number(t, row['y']):
            return False
    return True


def _resolve_bad_rows(rows, bad):
    """Drop bad candidates explained as duplicates of a complete row."""
    by_id = {}
    for r in rows:
        by_id.setdefault(str(r['point_id']), []).append(r)
    unresolved = []
    for b in bad:
        pid = b.get('point_id')
        cands = by_id.get(str(pid)) if pid else None
        if cands and any(_bad_matches_row(b, r) for r in cands):
            continue
        unresolved.append(b)
    return unresolved


def _id_ordinal(pid):
    m = re.fullmatch(r'(.*?)(\d+)', str(pid or ''))
    if not m:
        return None
    return m.group(1), int(m.group(2))


def _continues(prev, nxt):
    """Evidence that the next page continues the same measured-table parcel."""
    a = _id_ordinal(prev.get('point_id'))
    b = _id_ordinal(nxt.get('point_id'))
    if a and b and a[0] == b[0] and b[1] == a[1] + 1:
        return True
    # Explicit overlap point: same point id and the same coordinates.
    if str(prev.get('point_id')) == str(nxt.get('point_id')) and _coord_key(prev) == _coord_key(nxt):
        return True
    return False


def _group_rows(rows):
    groups = []
    cur = []
    for r in rows:
        if not cur:
            cur = [r]
            continue
        prev = cur[-1]
        if r['page'] != prev['page'] and not _continues(prev, r):
            groups.append(cur)
            cur = [r]
        else:
            cur.append(r)
    if cur:
        groups.append(cur)
    return groups


def _page_name(texts):
    for s in texts:
        if '实测成果表' in s or '成果表' in s:
            continue
        if '范围' in s and '小计' not in s:
            return re.sub(r'\s+', '', _nfkc(s)).rstrip('：:')
    return ''


def _page_range_names(items):
    names = []
    for it in items:
        s = _nfkc(it.get('text', '')).strip()
        if '范围' in s and '小计' not in s:
            n = re.sub(r'\s+', '', s).rstrip('：:')
            if n and n not in names:
                names.append(n)
    return names


def _page_scope_names(items, header_y=None):
    """Names above the table header: explicit range title, else table title.

    LT4-style summary pages list all four range names in a right-hand legend
    after the header; only text above the header line can be the table's scope
    name.  If a document has no separate range name, use the repeated measured
    table title (e.g. 界址点及面积成果表) so same-title continuation pages group.
    """
    names = []
    titles = []
    for it in items:
        c = _center(it.get('bbox'))
        if header_y is not None and (not c or c[1] > header_y + 2.0):
            continue
        s = _nfkc(it.get('text', '')).strip()
        if not s:
            continue
        if '范围' in s and '小计' not in s:
            n = re.sub(r'\s+', '', s).rstrip('：:')
            if n and n not in names:
                names.append(n)
        elif ('成果表' in s or '界址点' in s or '实测' in s) and len(s) >= 4:
            n = re.sub(r'\s+', '', s).rstrip('：:')
            if n not in titles:
                titles.append(n)
    return names or titles


def _has_mixed_prefix_blocks(rows):
    """Reject ambiguous same-page prefix blocks only when both are substantial.

    Real tables can mix point-id styles (e.g. T12...T11 plus 20,32).  Two runs
    of at least three rows each with different prefixes (A1-A4 then B1-B4) are
    evidence of a second table block and remain fail-closed.
    """
    runs = []
    cur = None
    n = 0
    for r in rows:
        o = _id_ordinal(r.get('point_id'))
        pref = (o[0].lower() if o else None)
        if pref is None:
            continue
        if pref == cur:
            n += 1
        else:
            if cur is not None:
                runs.append((cur, n))
            cur = pref
            n = 1
    if cur is not None:
        runs.append((cur, n))
    return sum(1 for _p, count in runs if count >= 3) >= 2



def _vertical_gap_problem(rows):
    """A large blank band between rows is an unproven multi-table boundary."""
    if len(rows) < 2:
        return None
    ys = [float(r.get('y_center') or 0) for r in rows]
    hs = [float(r.get('h') or 0) for r in rows]
    gaps = [ys[i + 1] - ys[i] for i in range(len(ys) - 1) if ys[i + 1] > ys[i]]
    if not gaps:
        return None
    mg = _median(gaps)
    mh = _median(hs)
    for g in gaps:
        if g > max(3.0 * max(mh, 1.0), 2.5 * mg):
            return 'vertical gap suggests multiple table blocks'
    return None


def _page_coverage_problem(evidence, token_pages):
    """Validate pages_total/selected_pages/pages[] against the pages with tokens."""
    meta = evidence.get('meta') or {}
    raw_pages = evidence.get('pages') or []
    page_set = set()
    for p in raw_pages:
        if isinstance(p, dict) and p.get('page') is not None:
            try:
                page_set.add(int(p.get('page')))
            except Exception:
                pass
    tok = sorted(set(int(x) for x in token_pages))
    total = meta.get('pages_total')
    selected = []
    for x in (meta.get('selected_pages') or []):
        try:
            selected.append(int(x))
        except Exception:
            return 'invalid selected_pages in evidence meta'
    selected = sorted(set(selected))
    if total is not None:
        try:
            total = int(total)
        except Exception:
            return 'invalid pages_total in evidence meta'
        if total < 1:
            return 'pages_total is empty'
        if selected:
            if any(x < 0 or x >= total for x in selected):
                return 'selected_pages is outside pages_total'
            expected = selected
        else:
            expected = list(range(total))
        if page_set != set(expected):
            return ('evidence pages[] does not match pages_total/selected_pages '
                    '(expected %s, got %s)' % (expected, sorted(page_set)))
        missing = sorted(set(expected) - set(tok))
        extra = sorted(set(tok) - set(expected))
        if missing or extra:
            return ('token page coverage mismatch (missing %s, unexpected %s)' % (missing, extra))
        return None
    if page_set:
        if sorted(page_set) != tok:
            return ('token page coverage mismatch (evidence pages %s, token pages %s)'
                    % (sorted(page_set), tok))
        return None
    # Minimal legacy/synthetic evidence without page metadata: still require
    # consecutive page numbers (a missing middle page must not disappear).
    if tok and tok != list(range(tok[0], tok[-1] + 1)):
        return 'non-consecutive token pages: %s' % tok
    return None


def reading_from_evidence(evidence):
    """Build a reading candidate from clean evidence, or return {ok: false, reason}."""
    if not isinstance(evidence, dict):
        return {'ok': False, 'reason': 'evidence is not a JSON object'}
    if evidence.get('issues'):
        return {'ok': False, 'reason': 'evidence has issues; use the normal model reading path'}
    tokens = evidence.get('tokens') or []
    if not tokens:
        return {'ok': False, 'reason': 'no OCR tokens'}
    pages = {}
    for t in tokens:
        if not isinstance(t, dict) or not t.get('text'):
            continue
        pages.setdefault(int(t.get('page') or 0), []).append(t)

    blocks = []
    bad = []
    table_pages = []
    for page in sorted(pages):
        items = pages[page]
        cols = _axis_columns(items)
        if not cols:
            continue
        table_pages.append(page)
        if _axis_header_row_count(items) > 1:
            return {'ok': False,
                    'reason': 'multiple axis-header blocks on page %d; layout ambiguous' % (page + 1)}
        names = _page_scope_names(items, cols['header_y'])
        if len(names) > 1:
            return {'ok': False,
                    'reason': 'multiple range titles on page %d; parcel boundary is ambiguous' % (page + 1)}
        prow, pbad = _extract_page_rows(items, cols)
        bad.extend(pbad)
        if not prow:
            continue
        gap = _vertical_gap_problem(prow)
        if gap:
            return {'ok': False, 'reason': 'page %d: %s' % (page + 1, gap)}
        if _has_mixed_prefix_blocks(prow):
            return {'ok': False,
                    'reason': 'mixed point-id prefixes on page %d suggest multiple table blocks' % (page + 1)}
        blocks.append({'page': page, 'rows': prow,
                       'name': names[0] if names else '',
                       'continued': any('续表' in _nfkc(x.get('text', '')) or '续页' in _nfkc(x.get('text', ''))
                                        for x in items)})
    if not blocks:
        return {'ok': False, 'reason': 'no measured-table layout recognized'}

    coverage = _page_coverage_problem(evidence, sorted(pages))
    if coverage:
        return {'ok': False, 'reason': coverage}
    block_pages = sorted({b['page'] for b in blocks})
    if block_pages != sorted(table_pages):
        missing = sorted(set(table_pages) - set(block_pages))
        return {'ok': False,
                'reason': 'page(s) %s have a recognized table header but no reconciled point rows' % missing}

    all_rows = []
    for b in blocks:
        all_rows.extend(b['rows'])
    unresolved = _resolve_bad_rows(all_rows, bad)
    if unresolved:
        examples = ['%s p%d %s: %s' % (b.get('point_id') or '-', int(b.get('page') or 0),
                                             b.get('reason'), str(b.get('text') or '')[:80])
                    for b in unresolved[:3]]
        return {'ok': False,
                'reason': 'measured-table reconciliation failed: %d unresolved row candidate(s): %s'
                          % (len(unresolved), '; '.join(examples))}

    # Per-page exact-duplicate removal first: a closing row that repeats the
    # first point (or an adjacent repeated coordinate) is a table convention.
    total_dupes = 0
    for b in blocks:
        deduped, adj, clo = _dedupe_rows(b['rows'])
        b['rows'] = deduped
        total_dupes += adj + clo

    # Parcel boundaries come from explicit range titles (same title across pages
    # is a continuation; a different title starts a new parcel; a 续表 marker can
    # also continue an unnamed page).  Bare point-id arithmetic is NOT evidence.
    grouped = []
    cur = []
    cur_name = ''
    for b in blocks:
        rs = b['rows']
        if not rs:
            continue
        name = b.get('name') or ''
        if cur:
            if name and cur_name:
                same = _norm_compare(name) == _norm_compare(cur_name)
            elif b.get('continued'):
                same = True
            else:
                return {'ok': False,
                        'reason': 'parcel grouping is ambiguous between pages %s and %s: missing or changed range title'
                                  % (int(cur[-1]['page']) + 1, int(rs[0]['page']) + 1)}
            if not same:
                grouped.append({'name': cur_name, 'rows': cur})
                cur = []
        if not cur:
            cur_name = name
        cur.extend(rs)
    if cur:
        grouped.append({'name': cur_name, 'rows': cur})

    parcels = []
    for gi, g in enumerate(grouped, 1):
        group, adjacent, closing = _dedupe_rows(g['rows'])
        total_dupes += adjacent + closing
        if len(group) < 3:
            return {'ok': False,
                    'reason': 'measured table page %s has fewer than 3 points' % (int(group[0]['page']) + 1)}
        seen = {}
        for r in group:
            pid = str(r['point_id'])
            if pid in seen:
                return {'ok': False,
                        'reason': 'conflicting duplicate point id in measured table: %s' % pid}
            seen[pid] = r
        pages_in = sorted({int(r['page']) for r in group})
        name = g.get('name') or '实测成果表_page_%d' % (pages_in[0] + 1)
        points = []
        for i, r in enumerate(group, 1):
            conf = r.get('confidence')
            try:
                confident = conf is not None and float(conf) >= AUTOREAD_MIN_CONFIDENCE
            except Exception:
                confident = False
            points.append({'order': i, 'point_id': r['point_id'], 'x': r['x'], 'y': r['y'],
                           'page': int(r['page']), 'source': 'ocr_text',
                           'certainty': 'high' if confident else 'low',
                           'evidence_refs': [x for x in r.get('refs') or [] if x], 'notes': ''})
        parcels.append({'id': 'parcel_%02d' % (len(parcels) + 1), 'name': name,
                        'page': pages_in[0], 'pages': pages_in, 'points': points,
                        'duplicate_removed': 0})
    if total_dupes:
        parcels[0]['duplicate_removed'] = total_dupes
    reading = {'schema': 'xyocr.reading.v2', 'input_sha256': evidence.get('input_sha256'),
               'source': 'ocr_text', 'trusted': True,
               'file': evidence.get('file') or '',
               'artifact_base': evidence.get('artifact_base') or '',
               'parcels': parcels, 'issues': []}
    return {'ok': True, 'reading': reading, 'parcel_count': len(parcels),
            'point_count': sum(len(p['points']) for p in parcels)}
