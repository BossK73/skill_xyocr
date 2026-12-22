#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression: cache hits must match the current OCR engine/models/DPI/parser."""
from __future__ import annotations
import json
import tempfile
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import ocr_call
from ocr_contract import PARSER_VERSION

SHA = 'a' * 64
CFG = {
    'ocrVersion': 'PP-OCRv6', 'ocrDetModel': 'PP-OCRv6_det_small',
    'ocrRecModel': 'PP-OCRv6_rec_small', 'ocrDpi': 200,
    'ocrDetLimitSideLen': 960, 'ocrDetLimitType': 'max', 'ocrRecBatchSize': 16,
    'ocrEngineVersion': '5.0.0a18',
}
META = {
    'parser_sources': ['conversion_table'], 'ocr_engine': 'RapidOCRLite',
    'ocr_engine_version': '5.0.0a18', 'ocr_version': 'PP-OCRv6',
    'ocr_det_model': 'PP-OCRv6_det_small', 'ocr_rec_model': 'PP-OCRv6_rec_small',
    'ocr_dpi': 200, 'ocr_det_limit_side_len': 960, 'ocr_det_limit_type': 'max',
    'ocr_rec_batch_size': 16, 'parser_version': PARSER_VERSION,
}


def _write(tmp, meta):
    p = Path(tmp) / 'result.json'
    p.write_text(json.dumps({'input_sha256': SHA, 'points': [{'x': 1.0, 'y': 2.0}], 'meta': meta}), encoding='utf-8')
    return p


def _expect(tmp, meta, ok):
    _write(tmp, meta)
    got = ocr_call.load_cached_full(tmp, SHA, CFG)
    assert (got is not None) == ok, (ok, meta)


def main():
    with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as td:
        base = ROOT / 'logs'
        with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as t0:
            _expect(t0, dict(META), True)
        for key, bad in (('ocr_engine', 'PaddleOCR'), ('ocr_version', 'PP-OCRv5'),
                         ('ocr_det_model', 'PP-OCRv5_mobile_det'),
                         ('ocr_dpi', 300), ('parser_version', 'old'),
                         ('ocr_engine_version', '0.0.0')):
            m = dict(META); m[key] = bad
            with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as t1:
                _expect(t1, m, False)
        legacy = dict(META); legacy.pop('ocr_engine'); legacy.pop('ocr_engine_version')
        legacy['parser_version'] = '2026-12-22-imageocr-4'
        with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as t2:
            _expect(t2, legacy, False)
        noparser = dict(META); noparser.pop('parser_sources')
        with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as t3:
            _expect(t3, noparser, False)
    print('PASS cache versioning: valid contract hits; old 1.0.x / model / DPI / parser / engine-version variants miss')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())