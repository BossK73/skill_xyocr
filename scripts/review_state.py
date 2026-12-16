#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared review-state helpers for the xyocr skill/orchestration layer.

The OCR/parser layer emits structured issues but never blocks or asks questions.
This module only summarises those issues and decides whether drawing is gated.
"""
from __future__ import annotations

RESOLVED_STATUSES = ('resolved', 'waived')


def is_open(issue):
    return str((issue or {}).get('status') or 'open') not in RESOLVED_STATUSES


def open_issues(doc, blocking_only=False):
    out = []
    for it in doc.get('issues') or []:
        if not isinstance(it, dict) or not is_open(it): continue
        if blocking_only and not it.get('blocking'): continue
        out.append(it)
    return out


def refresh_review_state(doc):
    issues = doc.get('issues') or []
    opened = [it for it in issues if isinstance(it, dict) and is_open(it)]
    blocking = [it for it in opened if it.get('blocking')]
    state = 'needs_correction' if blocking else ('needs_review' if opened else 'ready')
    doc['review_state'] = {
        'status': state,
        'issue_count': len(issues),
        'open_issue_count': len(opened),
        'blocking_open_count': len(blocking),
        'revision': int(doc.get('revision') or 0),
    }
    return doc['review_state']


def issue_brief(issue):
    """Compact, stable shape for user-facing output."""
    out = {'id': issue.get('id'), 'kind': issue.get('kind'), 'page': issue.get('page'),
           'blocking': bool(issue.get('blocking')), 'status': issue.get('status') or 'open',
           'message': issue.get('message')}
    for k in ('point_id', 'parcel_id', 'parcel_hint', 'seq', 'missing_seq'):
        if issue.get(k) is not None: out[k] = issue.get(k)
    return out
