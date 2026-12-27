#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build the transient combined result view for a confirmed image merge.

The merge cache remains an ordered index of single-image caches.  This module
materializes that relationship on demand for output consumers (CSV / XLSX and
the DWG/DXF drawing) without writing a second result cache or copying coordinate
corrections back into the merge index.  It only reads current single-image
results, renumbers their concatenated points, deduplicates repeats at image
boundaries, and rebuilds one combined parcel view.
"""
from __future__ import annotations
import copy
import hashlib
from pathlib import Path

from geometry_rules import polygon_area
from merge_cache import load_merge, merge_path
from ocr_contract import READING_SCHEMA, RESULT_SCHEMA
from result_store import lookup, preauthorization_allows, scope_of_doc
from review_state import open_issues, refresh_review_state

FULL_SCOPE = {'kind': 'full'}


def _point_order(point, fallback):
    try:
        return int(point.get('order', fallback))
    except Exception:
        return fallback


def _ordered_points(doc):
    pts = [p for p in (doc.get('points') or []) if isinstance(p, dict)]
    return sorted(pts, key=lambda p: _point_order(p, 10 ** 12))


def _coord_key(point):
    try:
        return (round(float(point.get('x')), 6), round(float(point.get('y')), 6))
    except Exception:
        return None


def _dedupe_sequence(points):
    """Drop boundary duplicates using the same sequence rules as draw_dwg.

    Page numbers are made globally distinct per source image by the caller,
    so a shared suffix/prefix across an image boundary is detected too.
    """
    res = []
    adjacent = overlap = closing = 0
    i = 0
    while i < len(points):
        point = points[i]
        key = _coord_key(point)
        if res and _coord_key(res[-1]) == key:
            adjacent += 1
            i += 1
            continue
        if res and point.get('page') is not None and res[-1].get('page') is not None \
                and point.get('page') != res[-1].get('page'):
            max_k = min(len(res), len(points) - i)
            found = 0
            for k in range(max_k, 0, -1):
                if [_coord_key(q) for q in res[-k:]] == [_coord_key(q) for q in points[i:i + k]]:
                    found = k
                    break
            if found:
                overlap += found
                i += found
                continue
        res.append(point)
        i += 1
    while len(res) > 1 and _coord_key(res[0]) == _coord_key(res[-1]):
        res.pop()
        closing += 1
    return res, {'adjacent': adjacent, 'cross_page_overlap': overlap,
                  'closing': closing, 'total': adjacent + overlap + closing}


def _select_groups(members):
    """Return one combined parcel from single-parcel source images.

    The merge cache confirms that all images describe the SAME parcel.  It has
    no parcel-to-parcel mapping, so multi-parcel source documents are refused
    instead of guessing that identically named parcels should be joined.
    """
    docs = [m['doc'] for m in members]
    for index, doc in enumerate(docs, 1):
        count = len([p for p in (doc.get('parcels') or []) if isinstance(p, dict)])
        if count > 1:
            raise ValueError('MERGED_MULTI_PARCEL_UNSUPPORTED: 合并输出只支持每张单图结果各一个宗地；第 %d 张 (%s) 有 %d 个宗地，不能猜对应关系。' %
                             (index, doc.get('file') or '', count))
    first = next((p for d in docs for p in (d.get('parcels') or []) if isinstance(p, dict)), {})
    group = {'id': str(first.get('id') or 'parcel_01'),
             'name': str(first.get('name') or '合并宗地'), 'points': []}
    for member in members:
        for p in member['points']:
            group['points'].append(member['point_copies'][id(p)])
    return [group]


def _copy_point(point, page_offset):
    q = copy.deepcopy(point)
    try:
        page = int(q.get('page') or 0)
    except Exception:
        page = 0
    q['page'] = page_offset + page
    return q


def _reading_point(point):
    out = {'point_id': str(point.get('point_id') or ''), 'x': point.get('x'), 'y': point.get('y'),
           'page': int(point.get('page') or 0),
           'source': str(point.get('source') or 'merged'),
           'notes': str(point.get('notes') or '')}
    for key in ('converted_x', 'converted_y'):
        if point.get(key) is not None:
            out[key] = point[key]
    return out


def _member_rows(members):
    rows = []
    for m in members:
        hit = m['hit']; doc = m['doc']
        rows.append({'order': m['order'], 'input_sha256': m['sha'],
                     'file': str(doc.get('file') or ''),
                     'saved_to': hit['path'], 'revision': int(doc.get('revision') or 0),
                     'review_token': doc.get('review_token'), 'cache_tier': hit['tier']})
    return rows


def build_merged_document(output_dir, merge_id, require_confirmed=False):
    """Return one transient, result-shaped view for the ordered merge group.

    require_confirmed=True is the draw confirmation gate: every member must be
    an active confirmed single-image result (or carry a valid preauthorization)
    and the merge record itself must be a saved user-confirmed relationship.
    """
    out_dir = Path(output_dir)
    record = load_merge(out_dir, merge_id)
    if not isinstance(record, dict):
        raise ValueError('MERGE_CACHE_NOT_FOUND: 合并缓存不存在、已删除或无效: ' + str(merge_id))
    if require_confirmed and int(record.get('confirmation_count') or 0) < 1:
        raise ValueError('MERGE_UNCONFIRMED: 合并关系尚未由用户确认: ' + str(merge_id))
    members = []
    for i, item in enumerate(record.get('images') or [], 1):
        sha = str(item.get('input_sha256') or '').lower()
        hit = lookup(out_dir, sha, FULL_SCOPE)
        if not hit:
            raise ValueError('MERGE_MEMBER_CACHE_MISSING: 第 %d 张图的当前单图结果缓存缺失: %s' %
                             (i, item.get('file') or sha[:12]))
        doc = hit['doc']
        if scope_of_doc(doc).get('kind') != 'full':
            raise ValueError('MERGE_MEMBER_SCOPE_INVALID: 合并只引用单图当前 full 结果')
        if require_confirmed and hit['tier'] != 'confirmed' and not preauthorization_allows(doc):
            raise ValueError('MERGED_MEMBER_UNCONFIRMED: 合并成员 %d/%d 的当前单图结果尚未确认: %s' %
                             (i, len(record.get('images') or []), hit['path']))
        members.append({'order': i, 'sha': sha, 'hit': hit, 'doc': doc,
                        'points': _ordered_points(doc)})
    # Offset page numbers by source image so page-based cross-image overlap
    # detection is deterministic (images all start at page 0 in their own view).
    page_base = 0
    for member in members:
        pages = []
        for p in member['points']:
            try:
                pages.append(int(p.get('page') or 0))
            except Exception:
                pages.append(0)
        member['point_copies'] = {id(p): _copy_point(p, page_base) for p in member['points']}
        page_base += (max(pages) + 1) if pages else 1
    groups = _select_groups(members)
    reading_parcels = []
    source_points = []
    all_stats = {'adjacent': 0, 'cross_page_overlap': 0, 'closing': 0, 'total': 0}
    for group in groups:
        points, stats = _dedupe_sequence(group['points'])
        for key in all_stats:
            all_stats[key] += int(stats.get(key) or 0)
        if not points:
            raise ValueError('MERGED_VIEW_EMPTY: 合并结果没有可输出的坐标点')
        source_points.extend(points)
        reading_parcels.append({'id': group['id'], 'name': group['name'],
                                'points': [_reading_point(p) for p in points]})
    if not reading_parcels:
        raise ValueError('MERGED_VIEW_EMPTY: 合并结果没有可输出的宗地')
    fingerprint_parts = ['xyocr.merged_result.v1', str(merge_id)]
    for member in members:
        fingerprint_parts.append('%s:%s:%s' % (member['sha'],
                                                 int(member['doc'].get('revision') or 0),
                                                 member['doc'].get('review_token') or ''))
    merged_sha = hashlib.sha256('|'.join(fingerprint_parts).encode('utf-8')).hexdigest()
    file_label = ' + '.join(str(m['doc'].get('file') or '') for m in members)
    reading = {'schema': READING_SCHEMA, 'input_sha256': merged_sha, 'source': 'user',
               'trusted': True, 'file': file_label, 'parcels': reading_parcels, 'issues': []}
    from reading_submit import build_result
    doc = build_result(reading, None, artifact_base=str(merge_id), filename=file_label)
    # build_result is used for order/area/geometry validation.  Do not turn a
    # previously accepted low-certainty source point into a brand-new blocking
    # issue; restore the original per-point metadata after validation.
    built_points = doc.get('points') or []
    if len(built_points) == len(source_points):
        for built, source in zip(built_points, source_points):
            for key in ('certainty', 'confidence', 'raw_text', 'bbox', 'evidence_refs', 'point_id_source'):
                if key in source:
                    built[key] = copy.deepcopy(source[key])
    doc['source'] = 'merged'
    for parcel in doc.get('parcels') or []:
        parcel['source'] = 'merged'
    doc['merge_id'] = str(merge_id)
    doc['merge_path'] = str(merge_path(out_dir, merge_id).resolve())
    doc['derived_from_merge'] = {'merge_id': str(merge_id),
                                 'merge_path': str(merge_path(out_dir, merge_id).resolve()),
                                 'sha256_order': list(record.get('sha256_order') or []),
                                 'confirmation_count': int(record.get('confirmation_count') or 0),
                                 'members': _member_rows(members)}
    doc['merge_dedupe'] = all_stats
    doc['input_type'] = 'image'
    doc['artifact_base'] = str(merge_id)
    refresh_review_state(doc)
    if require_confirmed:
        blocked = open_issues(doc, blocking_only=True)
        if blocked:
            messages = '；'.join(str(i.get('message') or i.get('kind') or '?') for i in blocked[:4])
            raise ValueError('MERGED_VIEW_BLOCKED: 合并后的宗地出现 %d 个新的未决阻断项：%s。请先核对并更正单图后重新确认，不能直接绘制。' %
                             (len(blocked), messages))
    return doc
