#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared xyocr cache contract: OCR engine identity and reading schema version."""
from __future__ import annotations

OCR_ENGINE_NAME = 'RapidOCRLite'
EVIDENCE_SCHEMA = 'xyocr.evidence.v1'
READING_SCHEMA = 'xyocr.reading.v2'
RESULT_SCHEMA = 'xyocr.result.v2'
READING_SCHEMA_VERSION = '2026-12-24-reading-2'
# Kept as an alias for code that still uses the historical name.
PARSER_VERSION = READING_SCHEMA_VERSION

# meta field -> (config key, default when the config omits it)
_OCR_META_CONFIG = (
    ('ocr_version', 'ocrVersion', 'PP-OCRv6'),
    ('ocr_det_model', 'ocrDetModel', 'PP-OCRv6_det_small'),
    ('ocr_rec_model', 'ocrRecModel', 'PP-OCRv6_rec_small'),
    ('ocr_dpi', 'ocrDpi', 200),
    ('ocr_det_limit_side_len', 'ocrDetLimitSideLen', 960),
    ('ocr_det_limit_type', 'ocrDetLimitType', 'max'),
    ('ocr_rec_batch_size', 'ocrRecBatchSize', 16),
)


def cache_meta_matches(meta, cfg):
    """Return True when cached OCR evidence matches the current OCR contract."""
    meta = meta or {}
    cfg = cfg or {}
    if str(meta.get('ocr_engine') or '') != OCR_ENGINE_NAME:
        return False
    for meta_key, cfg_key, default in _OCR_META_CONFIG:
        want = cfg.get(cfg_key, default)
        if want is None or str(want) == '':
            want = default
        got = meta.get(meta_key)
        if str(got if got is not None else '') != str(want):
            return False
    if str(meta.get('parser_version') or '') != READING_SCHEMA_VERSION:
        return False
    expected_engine_version = cfg.get('ocrEngineVersion')
    if expected_engine_version and str(meta.get('ocr_engine_version') or '') != str(expected_engine_version):
        return False
    return True


def result_meta_matches(doc, cfg=None):
    """Return True when a full reading result was produced by the current contract."""
    if not isinstance(doc, dict):
        return False
    if doc.get('reading_schema_version') != READING_SCHEMA_VERSION:
        return False
    if doc.get('schema') != RESULT_SCHEMA:
        return False
    if cfg is not None and not cache_meta_matches(doc.get('meta') or {}, cfg):
        return False
    return True
