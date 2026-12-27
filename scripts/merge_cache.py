#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""User-confirmed merge relationships for multiple image inputs (xyocr 1.2.6).

A merge cache is only an ordered index of existing single-image result caches.
It stores SHA-256 links and snapshot pointers, never coordinates.  Single-image
revisions, corrections, review tokens and confirmation receipts remain owned by
the existing single-file result caches.  A result-cache hit still depends only
on input SHA-256 + scope; merge lookup is an extra action after such a hit.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from path_util import atomic_write_json, read_json, now_iso
from result_store import (
    MERGE_MARKER_KEYS, effective_input_type, is_current_revision, lookup,
    read_record, scope_of_doc, write_record,
)

MERGE_SCHEMA = 'xyocr.merge_cache.v1'
MERGE_DIRNAME = 'merges'
FULL_SCOPE = {'kind': 'full'}
_SHA_RE = re.compile(r'^[0-9a-f]{64}$')
_MERGE_ID_RE = re.compile(r'^merge-[0-9A-Za-z_.-]+$')


def merge_dir(output_dir):
    return Path(output_dir) / MERGE_DIRNAME


def merge_path(output_dir, merge_id):
    mid = str(merge_id or '')
    if not _MERGE_ID_RE.fullmatch(mid):
        raise ValueError('invalid merge_id')
    root = merge_dir(output_dir)
    path = root / (mid + '.json')
    if path.resolve().parent != root.resolve():
        raise ValueError('merge cache path escapes its directory')
    return path


def merge_id_for(image_shas):
    """Build an order-sensitive, human-readable id from ordered full hashes."""
    values = [str(x).lower() for x in (image_shas or [])]
    if len(values) < 2:
        raise ValueError('a merge needs at least two image inputs')
    if any(not _SHA_RE.fullmatch(x) for x in values) or len(set(values)) != len(values):
        raise ValueError('merge inputs must be distinct lowercase SHA-256 hashes')
    digest = hashlib.sha256('|'.join(values).encode('ascii')).hexdigest()[:8]
    readable = '__'.join('%d-%s' % (i, sha[:12]) for i, sha in enumerate(values, 1))
    if len(readable) > 90:
        readable = '%dimgs-%s' % (len(values), digest)
    return 'merge-' + readable + '-' + digest


def _order_preview(images):
    return [{'order': int(i.get('order') or 0), 'input_sha256': i.get('input_sha256'),
             'file': i.get('file')} for i in images if isinstance(i, dict)]


def load_merge(output_dir, merge_id):
    """Return a validated merge record, or None for absent/corrupt records."""
    try:
        path = merge_path(output_dir, merge_id)
        if not path.is_file():
            return None
        rec = read_json(path)
    except Exception:
        return None
    if not isinstance(rec, dict) or rec.get('schema') != MERGE_SCHEMA:
        return None
    if rec.get('merge_id') != merge_id or rec.get('input_type') != 'image':
        return None
    images = rec.get('images')
    if not isinstance(images, list) or len(images) < 2:
        return None
    shas = []
    for expected_order, item in enumerate(images, 1):
        if not isinstance(item, dict):
            return None
        try:
            order = int(item.get('order'))
        except Exception:
            return None
        sha = str(item.get('input_sha256') or '').lower()
        if order != expected_order or not _SHA_RE.fullmatch(sha) or sha in shas:
            return None
        if item.get('input_type') not in (None, 'image'):
            return None
        shas.append(sha)
    if rec.get('sha256_order') != shas:
        return None
    try:
        if merge_id_for(shas) != merge_id:
            return None
    except ValueError:
        return None
    return rec


def _marker_ids_for_sha(output_dir, sha):
    ids = []
    for tier in ('current', 'confirmed'):
        rec = read_record(output_dir, tier, sha, FULL_SCOPE)
        if not isinstance(rec, dict):
            continue
        mid = str(rec.get('merge_id') or '')
        if mid and mid not in ids:
            ids.append(mid)
    return ids


def _set_marker(output_dir, sha, merge_id, path, order, count):
    for tier in ('current', 'confirmed'):
        rec = read_record(output_dir, tier, sha, FULL_SCOPE)
        if not isinstance(rec, dict):
            continue
        rec.update({'merge_id': merge_id, 'merge_path': str(path),
                    'merge_order': int(order), 'merge_count': int(count)})
        write_record(output_dir, tier, sha, FULL_SCOPE, rec)


def _scan_member_shas(output_dir, merge_id):
    """Find every index record still naming a merge (used for robust cleanup)."""
    out = []
    root = Path(output_dir) / 'index'
    for tier in ('current', 'confirmed'):
        directory = root / tier
        if not directory.is_dir():
            continue
        for path in directory.glob('*.json'):
            try:
                rec = read_json(path)
            except Exception:
                continue
            if not isinstance(rec, dict) or str(rec.get('merge_id') or '') != merge_id:
                continue
            sha = str(rec.get('input_sha256') or '').lower()
            if _SHA_RE.fullmatch(sha) and sha not in out:
                out.append(sha)
    return out


def _drop_merge(output_dir, merge_id, reason=''):
    """Delete one merge file and clear its marker from every member result index."""
    path = merge_path(output_dir, merge_id)
    rec = load_merge(output_dir, merge_id)
    members = [x.get('input_sha256') for x in (rec or {}).get('images', [])
               if isinstance(x, dict) and x.get('input_sha256')]
    for sha in _scan_member_shas(output_dir, merge_id):
        if sha not in members:
            members.append(sha)
    existed = path.is_file()
    if existed:
        path.unlink()
    cleared = 0
    for sha in members:
        for tier in ('current', 'confirmed'):
            current = read_record(output_dir, tier, sha, FULL_SCOPE)
            if not isinstance(current, dict) or current.get('merge_id') != merge_id:
                continue
            changed = False
            for key in MERGE_MARKER_KEYS:
                if key in current:
                    current.pop(key, None)
                    changed = True
            if changed:
                write_record(output_dir, tier, sha, FULL_SCOPE, current)
                cleared += 1
    return {'ok': True, 'merge_id': merge_id, 'deleted': bool(existed),
            'already_absent': not existed, 'cleared_marker_count': cleared,
            'cleared_images': [{'input_sha256': sha} for sha in members],
            'reason': str(reason or '')}


def save_merge(output_dir, item_paths, note=''):
    """Create/replace one user-confirmed ordered image merge relationship.

    item_paths must be current full-scope single-image result documents in the
    exact order the user confirmed.  Calling this function is the confirmation
    write point; do not infer an order from filenames or directory listing.
    """
    out_dir = Path(output_dir)
    paths = list(item_paths or [])
    if len(paths) < 2:
        raise ValueError('a merge needs at least two single-image result paths')
    images = []
    shas = []
    seen = set()
    for position, raw in enumerate(paths, 1):
        p = Path(str(raw)).expanduser()
        if not p.is_file():
            raise ValueError('single-image result not found: ' + str(p))
        try:
            doc = read_json(p)
        except Exception as exc:
            raise ValueError('cannot read single-image result: %s' % exc)
        if not isinstance(doc, dict):
            raise ValueError('single-image result is not a JSON object: ' + str(p))
        if scope_of_doc(doc).get('kind') != 'full':
            raise ValueError('merge links require full-scope single-image results, not pages/parcel subsets')
        if not is_current_revision(out_dir, doc, p):
            raise ValueError('STALE_REVIEW_RESULT: merge links require current single-image revisions')
        sha = str(doc.get('input_sha256') or '').lower()
        if not _SHA_RE.fullmatch(sha):
            raise ValueError('single-image result has invalid input_sha256')
        if sha in seen:
            raise ValueError('duplicate image input in merge: ' + sha[:12])
        kind = effective_input_type(out_dir, sha, doc, read_record(out_dir, 'current', sha, FULL_SCOPE))
        if kind != 'image':
            raise ValueError('merge cache accepts image inputs only; got input_type=%s' % kind)
        seen.add(sha)
        shas.append(sha)
        images.append({'order': position, 'input_type': 'image', 'input_sha256': sha,
                       'file': str(doc.get('file') or p.name), 'result_json': str(p.resolve()),
                       'revision': int(doc.get('revision') or 0),
                       'review_token': doc.get('review_token')})
    merge_id = merge_id_for(shas)
    path = merge_path(out_dir, merge_id)
    replaced = []
    for sha in shas:
        for old_id in _marker_ids_for_sha(out_dir, sha):
            if old_id != merge_id and old_id not in replaced:
                replaced.append(old_id)
    for old_id in replaced:
        _drop_merge(out_dir, old_id, reason='replaced_by:' + merge_id)
    existing = load_merge(out_dir, merge_id)
    now = now_iso()
    record = {'schema': MERGE_SCHEMA, 'merge_id': merge_id, 'input_type': 'image',
              'sha256_order': shas, 'images': images,
              'created_at': (existing or {}).get('created_at') or now,
              'confirmed_at': now,
              'confirmation_count': int((existing or {}).get('confirmation_count') or 0) + 1,
              'confirmation_note': str(note or ''), 'order_source': 'user_confirmed'}
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, record)
    for item in images:
        _set_marker(out_dir, item['input_sha256'], merge_id, path,
                    item['order'], len(images))
    return {'ok': True, 'merge_id': merge_id, 'merge_path': str(path.resolve()),
            'input_type': 'image', 'member_count': len(images),
            'order': _order_preview(images), 'replaced_merge_ids': replaced,
            'confirmation_count': record['confirmation_count'],
            'confirmed_at': record['confirmed_at'], 'needs_confirmation': True}


def confirm_merge(output_dir, merge_id, note=''):
    """Record that the user re-confirmed this already stored relation/order."""
    out_dir = Path(output_dir)
    rec = load_merge(out_dir, merge_id)
    if rec is None:
        raise ValueError('merge cache not found or invalid: ' + str(merge_id))
    missing = [x.get('input_sha256') for x in rec.get('images', [])
               if not lookup(out_dir, x.get('input_sha256'), FULL_SCOPE)]
    if missing:
        raise ValueError('single-image cache missing for merge members: ' + ', '.join(str(x) for x in missing))
    rec['confirmed_at'] = now_iso()
    rec['confirmation_count'] = int(rec.get('confirmation_count') or 0) + 1
    rec['confirmation_note'] = str(note or '')
    atomic_write_json(merge_path(out_dir, merge_id), rec)
    return {'ok': True, 'merge_id': merge_id, 'confirmed': True,
            'confirmation_count': rec['confirmation_count'], 'confirmed_at': rec['confirmed_at'],
            'order': _order_preview(rec.get('images') or [])}


def drop_merge(output_dir, merge_id, reason=''):
    """User confirmed merging is no longer wanted: remove relationship + markers."""
    return _drop_merge(output_dir, merge_id, reason=reason)


def hint_for_record(output_dir, record):
    """Small lookup-hit pointer for the main agent; never contains coordinates."""
    if not isinstance(record, dict):
        return None
    mid = str(record.get('merge_id') or '')
    if not mid:
        return None
    rec = load_merge(output_dir, mid)
    if rec is None:
        return None
    sha = str(record.get('input_sha256') or '').lower()
    if sha and sha not in rec.get('sha256_order', []):
        return None
    try:
        merge_order = int(record.get('merge_order') or 0)
    except Exception:
        merge_order = 0
    return {'merge_id': mid, 'merge_path': str(merge_path(output_dir, mid).resolve()),
            'merge_order': merge_order, 'merge_count': len(rec.get('images') or []),
            'order': _order_preview(rec.get('images') or []),
            'confirmation_count': int(rec.get('confirmation_count') or 0),
            'confirmed_at': rec.get('confirmed_at'), 'needs_confirmation': True}


def _input_view(out_dir, path):
    data = path.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    from ocr_call_helpers import detect_mime
    _mime, kind = detect_mime(path, data, None)
    hit = lookup(out_dir, sha, FULL_SCOPE)
    view = {'file': str(path), 'name': path.name, 'input_sha256': sha,
            'input_type': kind or 'unknown', 'cache_hit': bool(hit)}
    if hit:
        doc = hit['doc']
        view.update({'saved_to': hit['path'], 'cache_tier': hit['tier'],
                     'revision': doc.get('revision', 0), 'review_token': doc.get('review_token'),
                     'review_state': doc.get('review_state')})
    return view


def check_inputs(output_dir, input_paths, merge_ids=None):
    """Compare current uploaded images with every previously confirmed merge."""
    out_dir = Path(output_dir)
    inputs = []
    seen = set()
    for raw in input_paths or []:
        p = Path(str(raw)).expanduser()
        if not p.is_file():
            raise ValueError('input file not found: ' + str(p))
        info = _input_view(out_dir, p)
        if info['input_sha256'] in seen:
            continue
        seen.add(info['input_sha256'])
        inputs.append(info)
    image_inputs = [x for x in inputs if x.get('input_type') == 'image']
    image_shas = {x['input_sha256'] for x in image_inputs}
    merge_ids_found = []
    for info in inputs:
        if info.get('input_type') != 'image':
            continue
        for mid in _marker_ids_for_sha(out_dir, info['input_sha256']):
            if mid not in merge_ids_found:
                merge_ids_found.append(mid)
    for mid in merge_ids or []:
        if mid not in merge_ids_found:
            merge_ids_found.append(mid)
    matches = []
    invalid = []
    loaded = []
    for mid in merge_ids_found:
        rec = load_merge(out_dir, mid)
        if rec is None:
            invalid.append(mid)
            continue
        loaded.append((mid, rec))
    # Do not call an image from another confirmed merge a new candidate for
    # this group: a batch may contain several independent parcels.
    all_member_shas = set()
    for _mid, rec in loaded:
        all_member_shas.update(rec.get('sha256_order') or [])
    for mid, rec in loaded:
        members = []
        for item in rec.get('images') or []:
            msha = item.get('input_sha256')
            hit = lookup(out_dir, msha, FULL_SCOPE)
            row = {'order': int(item.get('order') or 0), 'input_sha256': msha,
                   'file': item.get('file') or '', 'present': msha in image_shas,
                   'single_cache_available': bool(hit)}
            if hit:
                row.update({'saved_to': hit['path'], 'revision': hit['doc'].get('revision', 0),
                            'review_token': hit['doc'].get('review_token'),
                            'review_state': hit['doc'].get('review_state')})
            members.append(row)
        missing = [x for x in members if not x['present']]
        unavailable = [x for x in members if not x['single_cache_available']]
        new_inputs = []
        for info in image_inputs:
            if info['input_sha256'] in all_member_shas:
                continue
            new_inputs.append({'file': info['file'], 'name': info['name'],
                               'input_sha256': info['input_sha256'], 'cache_hit': info['cache_hit'],
                               'saved_to': info.get('saved_to'), 'revision': info.get('revision'),
                               'review_token': info.get('review_token')})
        if unavailable:
            status = 'single_cache_unavailable'
        elif missing and new_inputs:
            status = 'missing_and_new'
        elif missing:
            status = 'missing_members'
        elif new_inputs:
            status = 'new_inputs'
        else:
            status = 'complete'
        matches.append({'merge_id': mid, 'merge_path': str(merge_path(out_dir, mid).resolve()),
                        'input_type': 'image', 'order': members,
                        'missing_inputs': missing, 'new_inputs': new_inputs,
                        'unavailable_inputs': unavailable,
                        'single_caches_available': not unavailable,
                        'missing_count': len(missing), 'new_count': len(new_inputs),
                        'membership_matches': not missing and not new_inputs,
                        'status': status,
                        'needs_confirmation': True, 'confirmed_at': rec.get('confirmed_at'),
                        'confirmation_count': int(rec.get('confirmation_count') or 0)})
    in_any_merge = {m.get('input_sha256') for x in matches for m in x.get('order') or []}
    unmatched = [{'file': x['file'], 'name': x['name'], 'input_sha256': x['input_sha256']}
                 for x in image_inputs if x['input_sha256'] not in in_any_merge]
    return {'ok': True, 'input_count': len(inputs), 'inputs': inputs,
            'has_merge_history': bool(matches), 'matches': matches,
            'unmatched_image_inputs': unmatched, 'invalid_merge_ids': invalid}


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    ap = argparse.ArgumentParser(description='xyocr ordered merge cache for multiple image inputs')
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('save', help='save/replace a user-confirmed ordered image merge')
    s.add_argument('--item', action='append', default=[], help='current single-image result JSON; repeat in confirmed order')
    s.add_argument('--note', default='')
    s.add_argument('--config', default=None)
    c = sub.add_parser('check', help='compare current uploaded images with previous merge caches')
    c.add_argument('--image', action='append', default=[], help='an image input path from this upload; repeat as needed')
    c.add_argument('--merge-id', action='append', default=[], help='also inspect a known earlier merge id')
    c.add_argument('--config', default=None)
    f = sub.add_parser('confirm', help='record user confirmation that the stored relation/order still applies')
    f.add_argument('--merge-id', required=True)
    f.add_argument('--note', default='')
    f.add_argument('--config', default=None)
    d = sub.add_parser('drop', help='user no longer wants the merge: delete it and clear single-cache markers')
    d.add_argument('--merge-id', required=True)
    d.add_argument('--reason', default='')
    d.add_argument('--config', default=None)
    args = ap.parse_args(argv)
    try:
        from service_ctl import load_config, default_config_path
        cfg = load_config(args.config or default_config_path())
        output_dir = cfg.get('outputDir')
        if not output_dir:
            raise ValueError('config has no outputDir')
        if args.cmd == 'save':
            out = save_merge(output_dir, args.item, note=args.note)
        elif args.cmd == 'check':
            out = check_inputs(output_dir, args.image, merge_ids=args.merge_id)
        elif args.cmd == 'confirm':
            out = confirm_merge(output_dir, args.merge_id, note=args.note)
        elif args.cmd == 'drop':
            out = drop_merge(output_dir, args.merge_id, reason=args.reason)
        else:
            raise ValueError('unknown command')
    except Exception as exc:
        out = {'ok': False, 'error': type(exc).__name__ + ': ' + str(exc)}
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out.get('ok') else 1


if __name__ == '__main__':
    raise SystemExit(main())
