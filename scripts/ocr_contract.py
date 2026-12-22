#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared OCR cache contract: engine identity and parser version."""
from __future__ import annotations

OCR_ENGINE_NAME = 'RapidOCRLite'
PARSER_VERSION = '2026-12-23-imageocr-7'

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
    """Return True when a cached result matches the current OCR contract."""
    meta = meta or {}
    cfg = cfg or {}
    if not meta.get('parser_sources'):
        return False
    if str(meta.get('ocr_engine') or '') != OCR_ENGINE_NAME:
        return False
    for meta_key, cfg_key, default in _OCR_META_CONFIG:
        want = cfg.get(cfg_key, default)
        if want is None or str(want) == '':
            want = default
        if str(meta.get(meta_key) if meta.get(meta_key) is not None else '') != str(want):
            return False
    if str(meta.get('parser_version') or '') != PARSER_VERSION:
        return False
    expected_engine_version = cfg.get('ocrEngineVersion')
    if expected_engine_version and str(meta.get('ocr_engine_version') or '') != str(expected_engine_version):
        return False
    return True
