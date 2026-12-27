#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Scope-aware result index: current revisions, confirmed cache, confirmation receipts.

The result files are immutable revision snapshots.  This module keeps small index
pointers under <outputDir>/index/{current,confirmed}/ keyed by input SHA-256 + scope.
"""
from __future__ import annotations
import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path

from path_util import atomic_write_json, read_json, now_iso

INDEX_SCHEMA = 'xyocr.index.v1'
CONFIRMATION_SCHEMA = 'xyocr.confirmation.v1'
MERGE_MARKER_KEYS = ('merge_id', 'merge_path', 'merge_order', 'merge_count')
_IMAGE_SUFFIXES = ('.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff')


def _sha_ok(sha):
    return isinstance(sha, str) and bool(re.fullmatch(r'[0-9a-f]{64}', sha))


def _sha_slug(sha):
    # Never put attacker-controlled text directly into a receipt filename.
    return hashlib.sha256(str(sha).encode('utf-8')).hexdigest()[:12]


def normalize_input_type(value):
    """Return image/pdf/explicit unknown, or None for a missing/legacy value."""
    s = str(value or '').strip().lower()
    return s if s in ('image', 'pdf', 'unknown') else None


def filename_input_type(filename):
    suffix = Path(str(filename or '')).suffix.lower()
    if suffix == '.pdf':
        return 'pdf'
    if suffix in _IMAGE_SUFFIXES:
        return 'image'
    return None


def effective_input_type(output_dir, sha256, doc=None, record=None):
    """Classify image/PDF for new and 1.2.5 caches without changing hit validity.

    New records carry input_type. Legacy records may only have a page source,
    a stored source copy, or an original filename; infer from those in that
    order. Unknown is deliberately not treated as an eligible merged image.
    """
    doc = doc if isinstance(doc, dict) else {}
    record = record if isinstance(record, dict) else {}
    for value in (doc.get('input_type'), record.get('input_type')):
        kind = normalize_input_type(value)
        if kind:
            return kind
    pages = doc.get('pages') if isinstance(doc.get('pages'), list) else []
    page_sources = {str(p.get('source') or '') for p in pages if isinstance(p, dict)}
    if 'pdf_render' in page_sources:
        return 'pdf'
    if 'input_image' in page_sources:
        return 'image'
    try:
        index_path = Path(output_dir) / 'sources' / 'index.json'
        if index_path.is_file():
            index = json.loads(index_path.read_text(encoding='utf-8-sig'))
            item = index.get(str(sha256).lower()) if isinstance(index, dict) else None
            if isinstance(item, dict):
                source_path = Path(str(item.get('path') or ''))
                if source_path.is_file():
                    from ocr_call_helpers import detect_mime
                    _mime, kind = detect_mime(source_path, source_path.read_bytes(), None)
                    kind = normalize_input_type(kind)
                    if kind:
                        return kind
                kind = filename_input_type(item.get('original_name') or item.get('name'))
                if kind:
                    return kind
    except Exception:
        pass
    kind = filename_input_type(doc.get('file'))
    return kind or 'unknown'


def _norm_scope(scope):
    scope = scope or {'kind': 'full'}
    kind = scope.get('kind') or 'full'
    if kind == 'pages':
        pages = sorted({int(x) for x in (scope.get('pages') or [])})
        if not pages:
            return {'kind': 'full'}
        return {'kind': 'pages', 'pages': pages}
    if kind == 'parcel':
        ids = sorted({str(x) for x in (scope.get('parcel_ids') or []) if str(x)})
        return {'kind': 'parcel', 'parcel_ids': ids}
    return {'kind': 'full'}


def scope_of_doc(doc):
    """Infer the scope key from a result document."""
    sel = doc.get('selection') if isinstance(doc, dict) else None
    if sel:
        return _norm_scope({'kind': 'parcel', 'parcel_ids': sel.get('matched_parcel_ids') or []})
    meta = (doc.get('meta') or {}) if isinstance(doc, dict) else {}
    sp = meta.get('selected_pages')
    if sp:
        return _norm_scope({'kind': 'pages', 'pages': sp})
    return {'kind': 'full'}


def request_scope(selected_pages=None):
    if selected_pages:
        return _norm_scope({'kind': 'pages', 'pages': selected_pages})
    return {'kind': 'full'}


def scope_key(scope):
    scope = _norm_scope(scope)
    if scope['kind'] == 'pages':
        return 'pages:' + ','.join(str(x) for x in scope['pages'])
    if scope['kind'] == 'parcel':
        return 'parcel:' + ','.join(scope['parcel_ids'])
    return 'full'


def scope_slug(scope):
    key = scope_key(scope)
    raw = key.encode('utf-8')
    safe = ''.join(ch if ch.isalnum() or ch in '_,.-' else '_' for ch in key)
    if len(safe) > 60:
        safe = safe[:60] + '-' + hashlib.sha256(raw).hexdigest()[:10]
    return safe or 'full'


def _index_root(output_dir):
    return Path(output_dir) / 'index'


def record_path(output_dir, tier, sha256, scope):
    digest = hashlib.sha256((str(sha256).lower() + '|' + scope_key(scope)).encode('utf-8')).hexdigest()[:24]
    return _index_root(output_dir) / tier / (digest + '.json')


def read_record(output_dir, tier, sha256, scope):
    p = record_path(output_dir, tier, sha256, scope)
    if not p.is_file():
        return None
    try:
        rec = read_json(p)
    except Exception:
        return None
    if not isinstance(rec, dict):
        return None
    if str(rec.get('input_sha256') or '') != str(sha256).lower():
        return None
    if rec.get('scope_key') != scope_key(scope):
        return None
    return rec


def write_record(output_dir, tier, sha256, scope, record):
    record = dict(record)
    record['schema'] = INDEX_SCHEMA
    record['tier'] = tier
    record['input_sha256'] = str(sha256).lower()
    record['scope'] = _norm_scope(scope)
    record['scope_key'] = scope_key(scope)
    record['updated_at'] = now_iso()
    p = record_path(output_dir, tier, sha256, scope)
    atomic_write_json(p, record)
    return p


def _doc_ok(doc, sha256, scope):
    if not isinstance(doc, dict):
        return False
    from ocr_contract import READING_SCHEMA_VERSION, RESULT_SCHEMA
    if doc.get('reading_schema_version') != READING_SCHEMA_VERSION:
        return False
    if doc.get('schema') not in (None, RESULT_SCHEMA):
        return False
    if str(doc.get('input_sha256') or '') != str(sha256).lower():
        return False
    return scope_key(scope_of_doc(doc)) == scope_key(scope)


def lookup(output_dir, sha256, scope, cfg=None):
    """Return {doc, path, tier, record} from confirmed, else current, or None.

    A hit means a completed result exists for this exact source hash and scope.
    The cfg argument is retained for callers; OCR engine/model/DPI/tuning values
    do not invalidate that result (the user still confirms its displayed table).
    """
    scope = _norm_scope(scope)
    for tier in ('confirmed', 'current'):
        rec = read_record(output_dir, tier, sha256, scope)
        if not rec:
            continue
        if tier == 'confirmed' and rec.get('stale'):
            continue
        path = Path(str(rec.get('result_json') or ''))
        if not path.is_file():
            continue
        try:
            doc = read_json(path)
        except Exception:
            continue
        if not _doc_ok(doc, sha256, scope):
            continue
        # The result is an already-completed reading for this exact input SHA and
        # scope.  OCR engine/models/DPI/tuning are provenance only; the user still
        # confirms the displayed table.  _doc_ok enforces readable schema + hash.
        # A parcel subset is valid only while the result it was derived from is
        # still that scope's current revision (same review_token / revision).
        if not derivation_still_current(output_dir, doc):
            continue
        return {'doc': doc, 'path': str(path), 'tier': tier, 'record': rec}
    return None


def register_current(output_dir, doc, path, sha256=None):
    """Point the current index at a new revision and supersede older confirmations."""
    sha = str(sha256 or doc.get('input_sha256') or '').lower()
    scope = scope_of_doc(doc)
    oldcur = read_record(output_dir, 'current', sha, scope)
    oldc = read_record(output_dir, 'confirmed', sha, scope)
    if oldc and (str(oldc.get('result_json') or '') != str(path) or oldc.get('review_token') != doc.get('review_token')):
        oldc['stale'] = True
        oldc['superseded_by'] = str(path)
        oldc['superseded_at'] = now_iso()
        write_record(output_dir, 'confirmed', sha, scope, oldc)
    rec = {'revision': int(doc.get('revision') or 0), 'result_json': str(Path(path).resolve()),
           'review_token': doc.get('review_token'), 'saved_at': now_iso()}
    # A correction creates a new current revision/file for the same image.  Its
    # merge membership belongs to that image, not to a result revision, so carry
    # the marker across until the user explicitly drops or replaces the merge.
    for source in (oldcur, oldc):
        if not isinstance(source, dict):
            continue
        for key in MERGE_MARKER_KEYS:
            if key in source and key not in rec:
                rec[key] = source[key]
    rec['input_type'] = (normalize_input_type(doc.get('input_type'))
                         or effective_input_type(output_dir, sha, doc, oldcur))
    return write_record(output_dir, 'current', sha, scope, rec)


def confirm_result(output_dir, doc_path, token=None, note=''):
    """Record an explicit user confirmation receipt and update the confirmed index."""
    from artifact_store import review_token
    from review_state import is_open
    p = Path(doc_path).expanduser().resolve()
    doc = read_json(p)
    current_token = review_token(doc)
    if token is not None and str(token).strip() != current_token:
        raise ValueError('STALE_REVIEW_RESULT: review_token does not match the current document')
    sha = str(doc.get('input_sha256') or '').lower()
    if not _sha_ok(sha):
        raise ValueError('invalid input_sha256: must be 64 lowercase hex characters')
    scope = scope_of_doc(doc)
    rec = read_record(output_dir, 'current', sha, scope)
    if not rec or Path(str(rec.get('result_json') or '')).resolve() != p:
        raise ValueError('STALE_REVIEW_RESULT: this document is not the current revision for its scope')
    if not derivation_still_current(output_dir, doc):
        raise ValueError('STALE_REVIEW_RESULT: the result this subset was derived from is no longer current')
    def write_confirmed_index(receipt_doc, receipt_path):
        crecord = dict(rec)
        crecord.update({'confirmed_at': receipt_doc['confirmed_at'],
                        'revision': int(receipt_doc.get('revision') or 0),
                        'review_token': current_token, 'result_json': str(p),
                        'accepted_blocking_issue_ids': receipt_doc.get('accepted_blocking_issue_ids') or [],
                        'confirmation_receipt': str(receipt_path), 'stale': False})
        if scope['kind'] != 'full':
            df = doc.get('derived_from') if isinstance(doc.get('derived_from'), dict) else {}
            if df.get('revision') is not None:
                crecord['parent_full_revision'] = df.get('revision')
        write_record(output_dir, 'confirmed', sha, scope, crecord)
    # The same token on the same current revision is the same user confirmation:
    # return the original receipt and keep its timestamp instead of writing a
    # duplicate (draw_dwg.py calls confirm_result after a prior confirm_result.py).
    prev = doc.get('confirmation')
    if isinstance(prev, dict) and str(prev.get('review_token') or '') == current_token:
        prev_path = Path(str(prev.get('receipt') or ''))
        prev_receipt = None
        if prev_path.is_file():
            try:
                prev_receipt = read_json(prev_path)
            except Exception:
                prev_receipt = None
        if (isinstance(prev_receipt, dict) and prev_receipt.get('schema') == CONFIRMATION_SCHEMA
                and str(prev_receipt.get('review_token') or '') == current_token
                and int(prev_receipt.get('revision') or 0) == int(doc.get('revision') or 0)):
            write_confirmed_index(prev_receipt, prev_path)
            return prev_receipt
    confirmed_at = now_iso()
    accepted = [i.get('id') for i in (doc.get('issues') or []) if isinstance(i, dict) and i.get('blocking') and is_open(i)]
    receipt = {'schema': CONFIRMATION_SCHEMA, 'input_sha256': sha, 'scope': scope,
               'result_json': str(p), 'revision': int(doc.get('revision') or 0),
               'review_token': current_token, 'confirmed_at': confirmed_at,
               'accepted_blocking_issue_ids': accepted, 'note': str(note or '')}
    conf_dir = Path(output_dir) / 'confirmations'
    conf_dir.mkdir(parents=True, exist_ok=True)
    rp = conf_dir / ('%s-r%02d-%s.json' % (_sha_slug(sha), receipt['revision'], datetime.now().strftime('%Y%m%d-%H%M%S-%f')))
    if rp.resolve().parent != conf_dir.resolve():
        raise ValueError('confirmation receipt path escapes the confirmations directory')
    atomic_write_json(rp, receipt)
    doc['confirmation'] = {'confirmed_at': confirmed_at, 'review_token': current_token,
                           'revision': receipt['revision'], 'accepted_blocking_issue_ids': accepted,
                           'note': str(note or ''), 'receipt': str(rp)}
    atomic_write_json(p, doc)
    write_confirmed_index(receipt, rp)
    if scope['kind'] == 'full':
        write_latest(output_dir, doc)
    return receipt


PREAUTHORIZATION_SCHEMA = 'xyocr.preauthorization.v1'


def preauthorization_allows(doc):
    """User's explicit preauthorization only exempts a ready, no-open-issue document."""
    if not isinstance(doc, dict) or doc.get('preauthorize_ready') is not True:
        return False
    pa = doc.get('preauthorization')
    if not isinstance(pa, dict) or pa.get('schema') != PREAUTHORIZATION_SCHEMA:
        return False
    from review_state import open_issues
    if open_issues(doc):
        return False
    from artifact_store import review_token
    sha = str(doc.get('input_sha256') or '').lower()
    if not _sha_ok(sha):
        return False
    scope = scope_of_doc(doc)
    token = review_token(doc)
    try:
        if str(pa.get('input_sha256') or '').lower() != sha:
            return False
        if pa.get('scope_key') != scope_key(scope):
            return False
        if _norm_scope(pa.get('scope') or {}) != scope:
            return False
        if int(pa.get('revision') if pa.get('revision') is not None else -1) != int(doc.get('revision') or 0):
            return False
        if str(pa.get('review_token') or '') != token:
            return False
        if str(doc.get('review_token') or '') != token:
            return False
        rp = Path(str(pa.get('receipt') or ''))
        if not rp.is_file():
            return False
        rec = read_json(rp)
        if not isinstance(rec, dict) or rec.get('schema') != PREAUTHORIZATION_SCHEMA:
            return False
        if str(rec.get('input_sha256') or '').lower() != sha:
            return False
        if rec.get('scope_key') != scope_key(scope) or _norm_scope(rec.get('scope') or {}) != scope:
            return False
        if int(rec.get('revision') if rec.get('revision') is not None else -1) != int(doc.get('revision') or 0):
            return False
        if str(rec.get('review_token') or '') != token:
            return False
    except Exception:
        return False
    return True


def record_preauthorization(output_dir, doc_path, note=''):
    """Record an auditable explicit user preauthorization for a result document."""
    from artifact_store import review_token
    p = Path(doc_path).expanduser().resolve()
    doc = read_json(p)
    sha = str(doc.get('input_sha256') or '').lower()
    if not _sha_ok(sha):
        raise ValueError('invalid input_sha256: must be 64 lowercase hex characters')
    if not is_current_revision(Path(output_dir), doc, p):
        raise ValueError('STALE_REVIEW_RESULT: can only preauthorize the current revision')
    scope = scope_of_doc(doc)
    token = review_token(doc)
    receipt = {'schema': PREAUTHORIZATION_SCHEMA,
               'input_sha256': str(doc.get('input_sha256') or '').lower(),
               'scope': scope, 'scope_key': scope_key(scope),
               'revision': int(doc.get('revision') or 0),
               'review_token': token,
               'granted_at': now_iso(),
               'note': str(note or ''),
               'source': 'user_explicit_preauthorization'}
    pd = Path(output_dir) / 'preauthorizations'
    pd.mkdir(parents=True, exist_ok=True)
    rp = pd / ('%s-r%02d-%s.json' % (_sha_slug(receipt['input_sha256']), receipt['revision'],
                                      datetime.now().strftime('%Y%m%d-%H%M%S-%f')))
    if rp.resolve().parent != pd.resolve():
        raise ValueError('preauthorization receipt path escapes the preauthorizations directory')
    atomic_write_json(rp, receipt)
    doc['preauthorize_ready'] = True
    doc['preauthorization'] = dict(receipt, receipt=str(rp),
                                    applied_revisions=[receipt['revision']])
    atomic_write_json(p, doc)
    return doc, receipt


def write_latest(output_dir, doc):
    out = Path(output_dir) / 'latest.json'
    atomic_write_json(out, doc)
    return out


def write_latest_if_complete(output_dir, doc):
    if scope_of_doc(doc)['kind'] != 'full':
        return None
    return write_latest(output_dir, doc)


def derivation_still_current(output_dir, doc, _seen=None):
    """Whether a derived scope (parcel subset) still matches its current parent.

    A subset without a derived_from record cannot prove where it came from, so it
    is conservatively treated as stale (re-run result_select to get a fresh one).
    Page scopes are independent OCR requests, not derived scopes.
    """
    if not isinstance(doc, dict):
        return False
    if scope_of_doc(doc)['kind'] != 'parcel':
        return True
    d = doc.get('derived_from')
    if not isinstance(d, dict):
        return False
    raw_path = str(d.get('result_json') or '')
    if not raw_path:
        return False
    try:
        p = Path(raw_path).expanduser().resolve()
    except Exception:
        return False
    seen = set(_seen or ())
    key = os.path.normcase(str(p))
    if key in seen:
        return False
    seen.add(key)
    if not p.is_file():
        return False
    try:
        parent = read_json(p)
    except Exception:
        return False
    if not isinstance(parent, dict):
        return False
    if str(parent.get('review_token') or '') != str(d.get('review_token') or ''):
        return False
    try:
        if int(parent.get('revision') or 0) != int(d.get('revision') or 0):
            return False
    except Exception:
        return False
    if d.get('scope_key') and d.get('scope_key') != scope_key(scope_of_doc(parent)):
        return False
    return is_current_revision(output_dir, parent, p, seen)


def is_current_revision(output_dir, doc, doc_path, _seen=None):
    sha = str(doc.get('input_sha256') or '').lower()
    scope = scope_of_doc(doc)
    rec = read_record(output_dir, 'current', sha, scope)
    if not rec:
        return False
    try:
        if Path(str(rec.get('result_json') or '')).resolve() != Path(doc_path).expanduser().resolve():
            return False
    except Exception:
        return False
    return derivation_still_current(output_dir, doc, _seen)


def snapshot_scope(output_dir, sha256, scope):
    rec = read_record(output_dir, 'current', sha256, scope)
    return rec
