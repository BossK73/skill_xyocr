#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Contract test for the 1.1.0 RapidOCRLite + PP-OCRv6 execution layer.

Uses only synthetic result objects and the model manifest: no OCR inference,
no network download. The model files in test-config.json modelDir must already
exist (first_run.py models downloads and verifies them).
"""
from __future__ import annotations
import importlib.util
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ['XYOCR_CONFIG'] = str(HERE / 'test-config.json')
spec = importlib.util.spec_from_file_location('xyocr_proxy_ocr_contract_test', str(HERE / 'proxy.py'))
proxy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proxy)
import ocr_models
from ocr_contract import PARSER_VERSION


def test_manifest():
    specs = ocr_models.model_specs('PP-OCRv6_det_small', 'PP-OCRv6_rec_small')
    assert [s['kind'] for s in specs] == ['det', 'rec', 'dict']
    assert all(s['license'] == 'Apache-2.0' for s in specs)
    assert specs[0]['file'] == 'PP-OCRv6_det_small.onnx'
    assert specs[1]['file'] == 'PP-OCRv6_rec_small.onnx'
    assert specs[2]['file'] == 'ppocrv6_dict.txt'
    assert all('lite' not in s['url'].lower() and 'lite' not in s['file'].lower() for s in specs)
    tiny = ocr_models.model_specs('PP-OCRv6_det_tiny', 'PP-OCRv6_rec_tiny')
    assert tiny[2]['file'] == 'ppocrv6_tiny_dict.txt'
    try:
        ocr_models.model_specs('PP-OCRv5_mobile_det', 'PP-OCRv6_rec_small')
        raise AssertionError('legacy PP-OCRv5 name should be rejected')
    except ValueError:
        pass
    m = ocr_models.manifest()
    assert m['license'] == 'Apache-2.0' and len(m['models']) == 3
    return specs


def test_model_files(specs):
    cfg = json.loads((HERE / 'test-config.json').read_text(encoding='utf-8'))
    root = Path(cfg['modelDir'])
    for s in specs:
        p = root / s['file']
        assert p.is_file(), 'model file missing: ' + str(p)
        assert ocr_models.verify_file(p, s), 'model hash/size mismatch: ' + str(p)
    return root


class _FakeResult:
    def __init__(self):
        import numpy as np
        self.txts = ('合成测试', 'A1 100000.000 200000.000')
        self.scores = (0.987654321, 0.812345)
        self.boxes = np.asarray([[[10, 20], [80, 20], [80, 40], [10, 40]],
                                 [[100, 60], [300, 60], [300, 80], [100, 80]]], dtype=np.float32)


class _FakeEngine:
    def __call__(self, path):
        return _FakeResult()


def test_adapter_mapping():
    old = proxy._OCR_ENGINE
    try:
        proxy._OCR_ENGINE = _FakeEngine()
        items = proxy._extract_ocr_path('unused.png', 0)
    finally:
        proxy._OCR_ENGINE = old
    assert len(items) == 2
    it = items[0]
    assert it['raw_text'] == '合成测试' and it['page'] == 0
    assert it['source'] == 'ocr_v6' and it['component'] == 'ocr'
    assert it['confidence'] == 0.987654
    assert it['bbox'] == [10.0, 20.0, 80.0, 40.0]
    return items


def test_meta(items):
    pages = [{'page': 0, 'label': 'IMAGE_OCR', 'route': 'image_ocr', 'pipeline': 'image_ocr', 'points_count': 0}]
    doc = proxy._finalize(items, pages, 1, 'contract.png', 'image', 0.0)
    m = doc['meta']
    assert m['ocr_engine'] == 'RapidOCRLite'
    assert m['ocr_engine_version'] == '5.0.0a18'
    assert m['ocr_version'] == 'PP-OCRv6'
    assert m['ocr_det_model'] == 'PP-OCRv6_det_small'
    assert m['ocr_rec_model'] == 'PP-OCRv6_rec_small'
    assert m['ocr_pipeline'] == 'image_ocr'
    assert m['parser_version'] == PARSER_VERSION


def main():
    specs = test_manifest()
    root = test_model_files(specs)
    items = test_adapter_mapping()
    test_meta(items)
    print('PASS ocr engine contract: Apache-2.0 manifest, verified model files, RapidOCRLite adapter -> raw_items/meta')
    print('  modelDir:', root)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())