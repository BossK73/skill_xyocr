#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared artifact naming, coordinate CSV writing and review-token helpers."""
from __future__ import annotations
import csv
import hashlib
import json
import os
import re
import shutil
import unicodedata
from datetime import datetime
from pathlib import Path

COORD_HEADERS = ['order', 'parcel_id', 'parcel_name', 'parcel_order', 'point_id', 'x', 'y', 'converted_x', 'converted_y', 'page', 'source', 'confidence', 'raw_text']


def default_delivery_dir():
    """WorkBuddy session workspace (cwd), unless the host supplies the project dir."""
    for key in ('CODEBUDDY_PROJECT_DIR', 'CLAUDE_PROJECT_DIR'):
        value = os.environ.get(key)
        if value:
            p = Path(value).expanduser()
            if p.is_dir(): return p
    return Path.cwd()


def short_source_stem(filename, limit=32):
    stem = Path(str(filename or 'upload')).stem
    stem = unicodedata.normalize('NFKC', stem)
    stem = re.sub(r'[^\w.-]+', '_', stem, flags=re.UNICODE).strip('._-') or 'upload'
    if len(stem) > limit:
        stem = stem[:limit].rstrip('._-') or 'upload'
    return stem


def make_artifact_base(sha256, filename, when=None):
    """Return YYYYMMDD-HHMMSS-<sha8>-<short source stem>."""
    when = when or datetime.now()
    ts = when.strftime('%Y%m%d-%H%M%S')
    h = str(sha256 or '').lower()[:8] or 'nohash'
    return '%s-%s-%s' % (ts, h, short_source_stem(filename))


def next_available(path):
    p = Path(path)
    if not p.exists(): return p
    n = 2
    while True:
        q = p.with_name(p.stem + '-' + str(n) + p.suffix)
        if not q.exists(): return q
        n += 1


def write_coords_csv(doc, path):
    p = Path(path); p.parent.mkdir(parents=True, exist_ok=True)
    pts = doc.get('points') or []
    with open(p, 'w', newline='', encoding='utf-8-sig') as fp:
        w = csv.writer(fp); w.writerow(COORD_HEADERS)
        for pt in pts: w.writerow([pt.get(k) for k in COORD_HEADERS])
    return p


def review_token(doc):
    """Stable token binding a draw to the exact result rows the user was shown."""
    pts = doc.get('points') or []
    parcels = doc.get('parcels') or []
    payload = {
        'input_sha256': doc.get('input_sha256') or (doc.get('meta') or {}).get('input_sha256'),
        'artifact_base': doc.get('artifact_base'),
        'revision': doc.get('revision') or 0,
        'issue_state': [[i.get('id'), i.get('status') or 'open', bool(i.get('blocking'))] for i in (doc.get('issues') or [])],
        'points': [[p.get('order'), p.get('point_id'), p.get('x'), p.get('y'), p.get('page')] for p in pts],
        'parcels': [[q.get('id'), q.get('point_count'), q.get('area_m2'), q.get('point_orders')] for q in parcels],
        'selection': (doc.get('selection') or {}).get('matched_parcel_ids'),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return 'xy-' + hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]


def audit_log(log_dir, file_name, sha256, outputs):
    """Append one minimal success record: time, file name, sha256, output types."""
    try:
        if not log_dir: return
        d = Path(log_dir); d.mkdir(parents=True, exist_ok=True)
        kinds = []
        for item in outputs or []:
            s = str(item).strip().lower().lstrip('.')
            if s and s not in kinds: kinds.append(s)
        rec = {'time': datetime.now().astimezone().isoformat(timespec='seconds'),
               'file': Path(str(file_name or '')).name,
               'sha256': str(sha256 or '').lower(),
               'outputs': kinds}
        with (d / 'activity.log').open('a', encoding='utf-8') as fp:
            fp.write(json.dumps(rec, ensure_ascii=False) + '\n')
    except Exception:
        pass


def store_source_copy(output_dir, data, filename):
    """Store a user-provided input in objects/sources, deduped by full sha256.

    The canonical file name starts with the first 12 hex chars of the sha256, e.g.
    'b50838f41acd-d409...jpeg'.  sources/index.json maps the full sha256 to the
    canonical path so the same content is stored once regardless of how it is named.
    """
    sha = hashlib.sha256(data).hexdigest()
    sdir = Path(output_dir) / 'sources'
    sdir.mkdir(parents=True, exist_ok=True)
    ip = sdir / 'index.json'
    idx = {}
    try:
        if ip.is_file():
            idx = json.loads(ip.read_text(encoding='utf-8-sig'))
        if not isinstance(idx, dict):
            idx = {}
    except Exception:
        idx = {}
    rec = idx.get(sha)
    if isinstance(rec, dict):
        p = Path(str(rec.get('path') or ''))
        if p.is_file():
            return str(p)
    stem = short_source_stem(filename)
    suffix = re.sub(r'[^\w.]', '', Path(str(filename or '')).suffix)[:16]
    dest = sdir / ('%s-%s%s' % (sha[:12], stem, suffix))
    n = 2
    while dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest() != sha:
        dest = sdir / ('%s-%s-%d%s' % (sha[:12], stem, n, suffix))
        n += 1
    if not dest.exists():
        tmp = dest.with_name('.' + dest.name + '.tmp')
        tmp.write_bytes(data)
        os.replace(str(tmp), str(dest))
    idx[sha] = {'path': str(dest), 'name': dest.name, 'size': len(data),
                'original_name': Path(str(filename or '')).name,
                'stored_at': datetime.now().astimezone().isoformat(timespec='seconds')}
    try:
        from path_util import atomic_write_json
        atomic_write_json(ip, idx)
    except Exception:
        pass
    return str(dest)


def copy_paths_to_dir(paths, dest_dir):
    dest = Path(dest_dir).expanduser()
    dest.mkdir(parents=True, exist_ok=True)
    out = []
    for src in paths:
        src = Path(src)
        if not src.is_file(): continue
        target = dest / src.name
        if target.exists():
            try:
                if target.resolve() == src.resolve(): out.append(str(target)); continue
                if target.read_bytes() == src.read_bytes(): out.append(str(target)); continue
            except Exception: pass
            target = next_available(target)
        shutil.copy2(str(src), str(target))
        out.append(str(target))
    return out