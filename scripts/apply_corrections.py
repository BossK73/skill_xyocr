#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Apply explicit user corrections to a saved xyocr review draft.

This is a review/orchestration-layer script. It never changes the original OCR
result: it writes a new revision JSON, re-computes derived values, updates issue
status, and returns the new review_token for the normal draw confirmation gate.

Patch JSON: a list of operations, or {"note": "...", "corrections": [...]}.
Examples:
  {"action":"set_point","order":3,"x":105333.527,"y":202394.952,"issue_id":"issue_0001"}
  {"action":"add_point","parcel_id":"parcel_01","point_id":"A5","page":1,
   "after_point_id":"A4","x":105333.527,"y":202394.952,"issue_id":"issue_0002"}
  {"action":"delete_point","order":12,"issue_id":"issue_0003"}
  {"action":"dismiss_issue","issue_id":"issue_0004","note":"用户确认这是图签页"}
All numbers are taken literally from the user/correction patch; this script never
invents a replacement value.
"""
from __future__ import annotations
import argparse
import copy
import json
import math
import sys
from datetime import datetime
from pathlib import Path

from artifact_store import review_token, write_coords_csv
from review_state import refresh_review_state, is_open


def emit(obj, code=0):
    try: sys.stdout.reconfigure(encoding='utf-8')
    except Exception: pass
    print(json.dumps(obj, ensure_ascii=False))
    return code


def _num(v, name):
    try:
        f = float(v)
    except Exception:
        raise ValueError('%s 必须是数字: %r' % (name, v))
    if not math.isfinite(f): raise ValueError('%s 不是有限数字: %r' % (name, v))
    return f


def _issue(doc, issue_id):
    for it in doc.get('issues') or []:
        if it.get('id') == issue_id: return it
    raise ValueError('issue_id 不存在: %s' % issue_id)


def _find_point(doc, op):
    pts = doc.get('points') or []
    if op.get('order') is not None:
        try: order = int(op['order'])
        except Exception: raise ValueError('order 必须是整数: %r' % op.get('order'))
        hit = [p for p in pts if p.get('order') == order]
        if not hit: raise ValueError('找不到 order=%s 的点' % order)
        return hit[0]
    pid = op.get('point_id'); parid = op.get('parcel_id')
    hit = [p for p in pts if (not pid or p.get('point_id') == pid) and (not parid or p.get('parcel_id') == parid)]
    if len(hit) != 1: raise ValueError('set_point/delete_point 需要唯一的 order，或 parcel_id+point_id；匹配到 %d 个点' % len(hit))
    return hit[0]


def _parcel(doc, op):
    parid = op.get('parcel_id'); hint = op.get('parcel_hint') or op.get('parcel')
    arr = doc.get('parcels') or []
    hit = [p for p in arr if (not parid or p.get('id') == parid) and (not hint or (hint in str(p.get('name') or '') or hint == p.get('id')))]
    if len(hit) != 1: raise ValueError('add_point 需要唯一的 parcel_id 或 parcel_hint；匹配到 %d 个宗地' % len(hit))
    return hit[0]


def _recalc(doc):
    """Recompute all order/pipe values derived from the corrected point list."""
    pts = doc.get('points') or []
    for i, p in enumerate(pts, 1):
        p['order'] = i
        p['id'] = 'pt_%04d' % i
    for par in doc.get('parcels') or []:
        kids = [p for p in pts if p.get('parcel_id') == par.get('id')]
        par['point_orders'] = [p['order'] for p in kids]
        par['point_ids'] = [p.get('point_id') for p in kids]
        par['point_count'] = len(kids)
        xy = [(float(p['x']), float(p['y'])) for p in kids]
        if xy:
            twice = abs(sum(xy[i][0] * xy[(i + 1) % len(xy)][1] - xy[(i + 1) % len(xy)][0] * xy[i][1] for i in range(len(xy))))
            area = round(twice / 2.0, 2)
            par['area_m2'] = area; par['area_mu'] = round(area / 666.6666667, 3)
            if par.get('declared_area_m2') is not None:
                par['area_delta_m2'] = round(area - par['declared_area_m2'], 2)
            pages = sorted(set(int(p.get('page') or 0) for p in kids))
            par['pages'] = pages; par['page_roles'] = ['start'] + ['continue'] * (len(pages) - 1); par['page'] = pages[0]
    for pm in doc.get('pages') or []:
        pm['points_count'] = sum(1 for p in pts if p.get('page') == pm.get('page'))
    page_index = []
    for pm in doc.get('pages') or []:
        hits = [p for p in (doc.get('parcels') or []) if pm.get('page') in (p.get('pages') or [p.get('page', 0)])]
        if hits:
            page_index.append({'page': pm.get('page'), 'parcel_ids': [p.get('id') for p in hits], 'roles': {str(p.get('id')): ('start' if pm.get('page') == (p.get('pages') or [p.get('page')])[0] else 'continue') for p in hits}})
    doc['page_index'] = page_index
    (doc.setdefault('meta', {}))['parcel_count'] = len(doc.get('parcels') or [])
    return doc


def apply_patch(doc, ops, note=''):
    """Return a corrected deep copy. Operations are validated before writing."""
    if not isinstance(ops, list) or not ops: raise ValueError('补丁 corrections 必须是非空数组')
    out = copy.deepcopy(doc)
    for idx, op in enumerate(ops, 1):
        if not isinstance(op, dict): raise ValueError('corrections[%d] 不是对象' % idx)
        action = str(op.get('action') or 'set_point')
        issue_id = op.get('issue_id')
        if issue_id: _issue(out, issue_id)
        if action == 'set_point':
            p = _find_point(out, op)
            fields = [k for k in ('x', 'y', 'page', 'point_id', 'converted_x', 'converted_y') if k in op]
            if not fields: raise ValueError('set_point 至少提供 x 或 y')
            for k in fields:
                if k in ('x', 'y', 'converted_x', 'converted_y'):
                    v = _num(op[k], k)
                    if k in ('x', 'y') and not (-1e9 <= v <= 1e9): raise ValueError('%s 数值范围异常' % k)
                    p[k] = round(v, 6)
                elif k == 'page':
                    p['page'] = max(0, int(op[k]))
                elif k == 'point_id':
                    p['point_id'] = str(op[k])
            if issue_id: _issue(out, issue_id)['status'] = 'resolved'
        elif action == 'add_point':
            par = _parcel(out, op)
            if not op.get('point_id'): raise ValueError('add_point 缺少 point_id')
            if any(p.get('parcel_id') == par.get('id') and p.get('point_id') == op['point_id'] for p in out['points']):
                raise ValueError('该宗地已存在 point_id=%s；如要改值请用 set_point' % op['point_id'])
            x = _num(op.get('x'), 'x'); y = _num(op.get('y'), 'y')
            page = int(op.get('page') if op.get('page') is not None else (par.get('pages') or [par.get('page', 0)])[0])
            cxn = round(_num(op['converted_x'], 'converted_x'), 6) if op.get('converted_x') is not None else None
            cyn = round(_num(op['converted_y'], 'converted_y'), 6) if op.get('converted_y') is not None else None
            newp = {'id': '', 'order': None, 'parcel_id': par.get('id'), 'parcel_name': par.get('name'), 'parcel_order': par.get('order'), 'point_id': str(op['point_id']), 'x': round(x, 6), 'y': round(y, 6), 'converted_x': cxn, 'converted_y': cyn, 'page': page, 'source': 'manual_correction', 'confidence': None, 'bbox': None, 'raw_text': 'manual correction', 'manual': True, 'issue_id': issue_id}
            pts = out['points']; after = op.get('after_point_id')
            if after:
                hit = [p for p in pts if p.get('parcel_id') == par.get('id') and p.get('point_id') == after]
                if not hit: raise ValueError('after_point_id 不存在: %s' % after)
                pos = pts.index(hit[0]) + 1
            else:
                same = [i for i, p in enumerate(pts) if p.get('parcel_id') == par.get('id')]
                pos = (same[-1] + 1) if same else len(pts)
            pts.insert(pos, newp)
            if issue_id: _issue(out, issue_id)['status'] = 'resolved'
        elif action == 'delete_point':
            p = _find_point(out, op); out['points'].remove(p)
            if issue_id: _issue(out, issue_id)['status'] = 'resolved'
        elif action == 'dismiss_issue':
            it = _issue(out, issue_id); it['status'] = 'waived'
            it['resolution_note'] = str(op.get('note') or note or 'user dismissed')
        else:
            raise ValueError('不支持的 correction action: %s' % action)
        if issue_id:
            it = _issue(out, issue_id)
            it['resolution_note'] = str(op.get('note') or note or '')
            it['resolved_revision'] = int(out.get('revision') or 0) + 1
    _recalc(out)
    # Update review state after issue changes and recompute the token below.
    refresh_review_state(out)
    out['revision'] = int(doc.get('revision') or 0) + 1
    out['review_state']['revision'] = out['revision']
    hist = list(out.get('correction_history') or [])
    hist.append({'revision': out['revision'], 'applied_at': datetime.now().astimezone().isoformat(timespec='seconds'), 'note': str(note or ''), 'operations': copy.deepcopy(ops)})
    out['correction_history'] = hist
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description='Apply explicit user correction patch to a saved xyocr result and create a new revision (original untouched).')
    ap.add_argument('--input', required=True, help='saved xyocr result JSON (saved_to)')
    ap.add_argument('--patch', required=True, help='JSON operation list or {"note","corrections"} object')
    ap.add_argument('--note', default='', help='optional audit note for this correction revision')
    ap.add_argument('--out', default=None, help='optional path for new result JSON; default sibling *_rNN.json')
    args = ap.parse_args(argv)
    try:
        src = Path(args.input).expanduser(); doc = json.loads(src.read_text(encoding='utf-8-sig'))
        patch = json.loads(Path(args.patch).expanduser().read_text(encoding='utf-8-sig'))
        if isinstance(patch, dict):
            ops = patch.get('corrections') or patch.get('changes') or patch.get('operations') or []
            note = args.note or patch.get('note') or ''
        else:
            ops = patch; note = args.note
        out = apply_patch(doc, ops, note=note)
        rev = out['revision']
        if args.out:
            dest = Path(args.out).expanduser()
            if dest.resolve() == src.resolve(): raise ValueError('--out 不能覆盖原始识别结果')
            dest.parent.mkdir(parents=True, exist_ok=True)
        else:
            dest = src.with_name(src.stem + '-r%02d' % rev + '.json')
            n = 2
            while dest.exists():
                dest = src.with_name(src.stem + '-r%02d-%d.json' % (rev, n)); n += 1
        # derived CSV sibling, never overwrite the original OCR coordinate CSV
        arts = dict(out.get('artifacts') or {})
        oldcsv = Path(arts.get('coords_csv') or (dest.with_suffix('.csv')))
        csvpath = oldcsv.with_name(oldcsv.stem + '-r%02d' % rev + '.csv')
        try: write_coords_csv(out, csvpath); arts['coords_csv'] = str(csvpath)
        except Exception: pass
        arts['result_json'] = str(dest); out['artifacts'] = arts
        out['revision_parent'] = str(src); out['saved_to'] = str(dest)
        out['review_token'] = review_token(out)
        out['ok'] = True
        dest.write_text(json.dumps(out, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')
        # Keep latest.json consistent only if it refers to the same source hash.
        try:
            lp = dest.parent / 'latest.json'
            if lp.is_file():
                ld = json.loads(lp.read_text(encoding='utf-8-sig'))
                if ld.get('input_sha256') and ld.get('input_sha256') == out.get('input_sha256') and not ld.get('selection'):
                    lp.write_text(json.dumps(out, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')
        except Exception: pass
        return emit({'ok': True, 'saved_to': str(dest), 'revision': out['revision'], 'review_state': out['review_state'], 'review_token': out['review_token'], 'issue_count': len(out.get('issues') or []), 'issue_summary': [{'id': i.get('id'), 'status': i.get('status')} for i in (out.get('issues') or [])]})
    except Exception as exc:
        return emit({'ok': False, 'error': type(exc).__name__ + ': ' + str(exc), 'hint': '请检查 --input 与 --patch JSON；原识别结果不会被修改。'}, 1)


if __name__ == '__main__':
    raise SystemExit(main())
