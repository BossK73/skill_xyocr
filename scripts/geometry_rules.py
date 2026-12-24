#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic geometry checks shared by reading_submit and apply_corrections."""
from __future__ import annotations
import math

COORD_LIMIT = 1e9


def coord_ok(x, y):
    try:
        fx = float(x); fy = float(y)
    except Exception:
        return False
    return math.isfinite(fx) and math.isfinite(fy) and abs(fx) <= COORD_LIMIT and abs(fy) <= COORD_LIMIT


def coord_key(p):
    return (round(float(p.get('x')), 6), round(float(p.get('y')), 6))


def dedupe_points(points):
    """Drop adjacent duplicate coordinates and a closing duplicate; return counts."""
    res = []
    adj = closing = 0
    for p in points:
        if res and coord_key(res[-1]) == coord_key(p):
            adj += 1
            continue
        res.append(p)
    while len(res) > 1 and coord_key(res[0]) == coord_key(res[-1]):
        res.pop(); closing += 1
    return res, {'adjacent': adj, 'closing': closing, 'cross_page_overlap': 0,
                 'total': adj + closing}


def polygon_area_raw(points):
    try:
        xy = [(float(p['x']), float(p['y'])) for p in points]
    except Exception:
        return 0.0
    if len(xy) < 3:
        return 0.0
    # Shoelace in coordinates relative to the first vertex.  Using absolute
    # coordinates loses most of the precision (and is not translation invariant)
    # when a parcel is stored in a projected coordinate system with large offsets.
    ox, oy = xy[0]
    local = [(x - ox, y - oy) for x, y in xy]
    n = len(local)
    twice = math.fsum(local[i][0] * local[(i + 1) % n][1] - local[(i + 1) % n][0] * local[i][1]
                      for i in range(n))
    return abs(twice) / 2.0


def polygon_area(points):
    return round(polygon_area_raw(points), 2)


def _cross(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _local_coords(xy):
    """Translate a polygon near the origin before orientation/area arithmetic."""
    if not xy:
        return []
    ox, oy = xy[0]
    return [(x - ox, y - oy) for x, y in xy]


def _local_eps(local):
    """Orientation tolerance from the LOCAL extent (never from absolute coords)."""
    span = max([abs(c) for p in local for c in p] + [1.0])
    return 1e-12 * span * span


def _on_segment(a, b, p, eps):
    if abs(_cross(a, b, p)) > eps:
        return False
    pad = 1e-12 * max([1.0, abs(a[0]), abs(a[1]), abs(b[0]), abs(b[1]), abs(p[0]), abs(p[1])])
    return (min(a[0], b[0]) - pad <= p[0] <= max(a[0], b[0]) + pad and
            min(a[1], b[1]) - pad <= p[1] <= max(a[1], b[1]) + pad)


def _segments_intersect(a, b, c, d, eps):
    o1 = _cross(a, b, c); o2 = _cross(a, b, d)
    o3 = _cross(c, d, a); o4 = _cross(c, d, b)
    e = eps
    s1 = 1 if o1 > e else (-1 if o1 < -e else 0)
    s2 = 1 if o2 > e else (-1 if o2 < -e else 0)
    s3 = 1 if o3 > e else (-1 if o3 < -e else 0)
    s4 = 1 if o4 > e else (-1 if o4 < -e else 0)
    if s1 * s2 < 0 and s3 * s4 < 0:
        return True
    if s1 == 0 and _on_segment(a, b, c, e):
        return True
    if s2 == 0 and _on_segment(a, b, d, e):
        return True
    if s3 == 0 and _on_segment(c, d, a, e):
        return True
    if s4 == 0 and _on_segment(c, d, b, e):
        return True
    return False


def _polygon_shape_conditions(pid, kids):
    """Deterministic topology checks: duplicates, zero-length edges, self-crossing."""
    out = []
    try:
        xy = [(float(p['x']), float(p['y'])) for p in kids]
    except Exception:
        return out
    n = len(xy)
    if n < 3:
        return out
    xy = _local_coords(xy)
    eps = _local_eps(xy)
    seen = {}
    dup_pairs = []
    for i, p in enumerate(xy):
        k = (round(p[0], 6), round(p[1], 6))
        if k in seen:
            dup_pairs.append((seen[k], i))
        else:
            seen[k] = i
    if dup_pairs:
        a, b = dup_pairs[0]
        out.append({'kind': 'duplicate_vertex', 'parcel_id': pid, 'blocking': True,
                    'message': '地块 %s 的第 %d 与第 %d 个顶点坐标重复（或相邻零长度边），请核对点序并删除重复点。' % (pid, a + 1, b + 1)})
    hit = None
    for i in range(n):
        a = xy[i]; b = xy[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            c = xy[j]; d = xy[(j + 1) % n]
            if _segments_intersect(a, b, c, d, eps):
                hit = (i + 1, j + 1)
                break
        if hit:
            break
    if hit is None:
        # Adjacent edges must only share their endpoint; a collinear backtrack
        # overlaps rather than merely touching and is not a simple polygon.
        for i in range(n):
            prev = xy[(i - 1) % n]; cur = xy[i]; nxt = xy[(i + 1) % n]
            if prev == cur or cur == nxt:
                continue
            if _on_segment(prev, cur, nxt, eps) or _on_segment(cur, nxt, prev, eps):
                hit = (i, i + 1)
                break
    if hit:
        out.append({'kind': 'parcel_self_intersects', 'parcel_id': pid, 'blocking': True,
                    'message': '地块 %s 的边界线自相交（第 %d 条边与第 %d 条边），请核对点序。' % (pid, hit[0], hit[1])})
    return out


def geometry_conditions(doc):
    """Return a list of {kind, parcel_id, blocking, message} for current geometry."""
    conds = []
    pts = doc.get('points') or []
    parcels = doc.get('parcels') or []
    if parcels:
        by_order = {}
        for p in pts:
            try:
                by_order[int(p.get('order'))] = p
            except Exception:
                pass
        for par in parcels:
            pid = str(par.get('id') or '')
            orders = par.get('point_orders')
            if isinstance(orders, list):
                # Membership comes from the parcel's own point_orders list, never
                # from a parcel_id join (duplicate ids must not merge two parcels).
                kids = []
                for o in orders:
                    try:
                        k = by_order.get(int(o))
                    except Exception:
                        k = None
                    if k is not None:
                        kids.append(k)
            else:
                po = par.get('order')
                kids = [p for p in pts if po is not None and p.get('parcel_order') == po]
                if not kids:
                    kids = [p for p in pts if str(p.get('parcel_id')) == pid]
            c = len(kids)
            # These checks must look at POST-dedupe points.  Dedupe removes a
            # closing/adjacent repeat by coordinate, so a historically repeated
            # point_id must not leave an obsolete blocking issue behind.
            id_counts = {}
            for k in kids:
                kpid = str(k.get('point_id') or '')
                if kpid:
                    id_counts[kpid] = id_counts.get(kpid, 0) + 1
            dup_ids = sorted([kpid for kpid, n in id_counts.items() if n > 1])
            if dup_ids:
                conds.append({'kind': 'duplicate_point_id', 'parcel_id': pid, 'blocking': True,
                              'point_id': dup_ids[0],
                              'message': '%s 内 point_id=%s 重复，请核对。' % (pid, '、'.join(dup_ids[:5]))})
            try:
                declared = float(par.get('declared_area_m2')) if par.get('declared_area_m2') is not None else None
            except Exception:
                declared = None
            if declared is not None and declared > 0 and c >= 3:
                area_now = polygon_area(kids)
                if abs(area_now - declared) / declared > 0.02:
                    conds.append({'kind': 'area_mismatch', 'parcel_id': pid, 'blocking': False,
                                  'message': '地块 %s 图注面积 %s m² 与顶点计算面积 %s m² 相差超过 2%%。'
                                             % (pid, declared, area_now)})
            if c < 3:
                conds.append({'kind': 'parcel_too_few_points', 'parcel_id': pid, 'blocking': True,
                              'message': '地块 %s 去重后只有 %d 个顶点，闭合用地红线至少需要 3 个唯一点。' % (pid, c)})
            elif polygon_area_raw(kids) <= 0:
                conds.append({'kind': 'parcel_zero_area', 'parcel_id': pid, 'blocking': True,
                              'message': '地块 %s 的坐标围成面积为 0，请核对点序或坐标。' % pid})
            if c >= 2:
                conds.extend(_polygon_shape_conditions(pid, kids))
    else:
        c = len(pts)
        if c < 3:
            conds.append({'kind': 'parcel_too_few_points', 'parcel_id': 'single', 'blocking': True,
                          'message': '去重后只有 %d 个顶点，闭合用地红线至少需要 3 个唯一点。' % c})
        elif polygon_area_raw(pts) <= 0:
            conds.append({'kind': 'parcel_zero_area', 'parcel_id': 'single', 'blocking': True,
                          'message': '坐标围成面积为 0，请核对点序或坐标。'})
        if c >= 2:
            conds.extend(_polygon_shape_conditions('single', pts))
    return conds

def sync_geometry_issues(doc, next_revision=None):
    """Insert/reopen/resolve source=geometry_check issues to match current geometry."""
    from review_state import is_open
    issues = doc.setdefault('issues', [])
    rev = int(next_revision if next_revision is not None else (doc.get('revision') or 0))
    existing = {}
    for it in issues:
        if isinstance(it, dict) and it.get('source') == 'geometry_check':
            existing[(it.get('kind'), str(it.get('parcel_id') or ''))] = it
    conds = geometry_conditions(doc)
    wanted = set()
    changed = []
    for c in conds:
        key = (c['kind'], c['parcel_id'])
        wanted.add(key)
        it = existing.get(key)
        if it is None:
            ident = 'geo-%s-%s' % (c['kind'], c['parcel_id'])
            if any(i.get('id') == ident for i in issues):
                n = 2
                while any(i.get('id') == ident + '-%d' % n for i in issues):
                    n += 1
                ident = ident + '-%d' % n
            it = {'id': ident, 'kind': c['kind'], 'parcel_id': c['parcel_id'], 'blocking': bool(c['blocking']),
                  'status': 'open', 'message': c['message'], 'source': 'geometry_check', 'auto': True}
            if c.get('point_id') is not None:
                it['point_id'] = c['point_id']
            issues.append(it); changed.append(ident)
        elif it.get('status') == 'waived':
            pass  # never reopen an explicitly waived geometry issue
        elif it.get('status') == 'resolved':
            it['status'] = 'open'; it['reopened_revision'] = rev
            it['message'] = c['message']; changed.append(it.get('id'))
        elif not is_open(it):
            it['status'] = 'open'; changed.append(it.get('id'))
        else:
            it['message'] = c['message']
    for key, it in existing.items():
        if key not in wanted and it.get('status') not in ('resolved', 'waived'):
            it['status'] = 'resolved'
            it['resolved_revision'] = rev
            it['resolution_note'] = 'geometry check: condition cleared'
            changed.append(it.get('id'))
    return changed
