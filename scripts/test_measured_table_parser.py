#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression for the 《实测成果表》 (point id + X + Y + D) parser."""
from __future__ import annotations
import os
import sys
import importlib.util
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.environ['XYOCR_CONFIG'] = str(HERE / 'test-config.json')
spec = importlib.util.spec_from_file_location('xyocr_proxy_measured_test', str(HERE / 'proxy.py'))
proxy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proxy)


def _item(text, box, page=0):
    return {'page': page, 'raw_text': text, 'bbox': box, 'confidence': 0.99, 'source': 'ocr_v6', 'component': 'ocr'}


def build_page():
    items = [
        _item('合成测试测绘院实测成果表', [400, 150, 1200, 210]),
        _item('2.468亩', [840, 480, 980, 540]),
        _item('合成测试用地范围', [400, 553, 600, 585]),
        _item('X', [380, 587, 420, 623]),
        _item('Y', [546, 587, 584, 626]),
        _item('D', [696, 587, 731, 623]),
    ]
    rows = [('T12', '123393.649231645.505', 660), ('T6', '123396.050 231775.213', 725),
            ('T7', '123386.048 231775.221', 790), ('T11', '123387.270 231841.232', 855),
            ('20', '123377.271 231841.337', 915), ('32', '123373.644231645.428', 980)]
    for pid, xy, cy in rows:
        items.append(_item(pid, [185, cy - 20, 245, cy + 20]))
        items.append(_item(xy, [280, cy - 20, 620, cy + 20]))
    return items


def main():
    raw = build_page()
    parcels = proxy._extract_measured_table_parcels(raw)
    assert len(parcels) == 1, parcels
    p = parcels[0]
    assert p['source'] == 'measured_table'
    assert p['name'] == '合成测试用地范围', p['name']
    assert [r['point_id'] for r in p['rows']] == ['T12', 'T6', 'T7', 'T11', '20', '32']
    assert [r['x'] for r in p['rows']][:2] == [123393.649, 123396.05]
    assert [r['y'] for r in p['rows']][:2] == [231645.505, 231775.213]
    pages = [{'page': 0, 'label': 'IMAGE_OCR', 'route': 'image_ocr', 'pipeline': 'image_ocr', 'points_count': 0}]
    result = proxy._finalize(raw, pages, 1, 'synthetic_measured.pdf', 'pdf', 0.0)
    assert len(result['parcels']) == 1 and result['parcels'][0]['point_count'] == 6
    assert result['pages'][0]['points_count'] == 6
    assert result['meta'].get('parser_sources') == ['measured_table']
    assert not [i for i in result['issues'] if i['kind'] == 'page_without_points']
    print('PASS measured-table parser: fused X/Y + separate X/Y -> 6 points, 1 parcel')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
