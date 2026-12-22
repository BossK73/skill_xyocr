#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression for flexible headed X/Y tables using synthetic OCR geometry only.

No real document, point id or coordinate is used. The wide-table fixture mirrors
the structural hazards (an unlabelled id column, compound ids, extra numeric
columns) without using any data from a real customer screenshot.
"""
from __future__ import annotations
import os
import importlib.util
from pathlib import Path
from ocr_contract import PARSER_VERSION

HERE = Path(__file__).resolve().parent
os.environ['XYOCR_CONFIG'] = str(HERE / 'test-config.json')
spec = importlib.util.spec_from_file_location('xyocr_proxy_flexible_table_test', str(HERE / 'proxy.py'))
proxy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proxy)


def _item(text, box, page=0):
    return {'page': page, 'raw_text': text, 'bbox': box, 'confidence': 0.99, 'source': 'ocr_v6', 'component': 'ocr'}


def _wide_fixture():
    raw = [
        _item('大地坐标', [197, 1, 371, 39]), _item('施工坐标', [720, 3, 846, 38]),
        _item('测站', [25, 20, 87, 59]), _item('X', [143, 42, 201, 78]),
        _item('(m)', [193, 41, 252, 80]), _item('Y (m)', [313, 40, 426, 80]),
        _item('新测站高程', [460, 40, 616, 78]), _item('A (m)', [647, 45, 742, 78]),
        _item('B (m)', [808, 40, 906, 83]),
    ]
    ids = ['S-%02d' % i for i in range(1, 19)]
    expected = []
    for i, pid in enumerate(ids):
        cy = 100 + i * 39
        x = round(200000.0 + i * 13.37, 3)
        y = round(150000.0 + i * 7.11, 3)
        elev = round(-16.751 + i * 1.137, 3)
        aux_a = round(x + 2.345, 3)
        aux_b = round(y - 3.456, 3)
        expected.append((pid, x, y))
        raw.extend([
            _item(pid, [40, cy - 20, 95, cy + 20]),
            _item('%.3f' % x, [110, cy - 20, 275, cy + 20]),
            _item('%.3f' % y, [295, cy - 20, 455, cy + 20]),
            _item('%.3f' % elev, [470, cy - 20, 610, cy + 20]),
            _item('%.3f' % aux_a, [650, cy - 20, 745, cy + 20]),
            _item('%.3f' % aux_b, [805, cy - 20, 915, cy + 20]),
        ])
    return raw, expected


def test_wide_table_with_extra_columns():
    raw, expected = _wide_fixture()
    pages = [{'page': 0, 'label': 'IMAGE_OCR', 'route': 'image_ocr', 'pipeline': 'image_ocr', 'points_count': 0}]
    result = proxy._finalize(raw, pages, 1, 'synthetic_wide.png', 'image', 0.0)
    assert len(result['points']) == 18, len(result['points'])
    assert len(result['parcels']) == 1 and result['parcels'][0]['point_count'] == 18
    got = [(p['point_id'], p['x'], p['y']) for p in result['points']]
    assert got == expected, got
    assert result['review_state']['status'] == 'ready', result['review_state']
    assert result['issues'] == [], result['issues']
    assert result['meta']['parser_sources'] == ['boundary_table']
    assert result['meta']['parser_version'] == PARSER_VERSION


def test_header_variants_and_extra_numeric_columns():
    raw = [
        _item('测点', [10, 70, 80, 110]),
        _item('X坐标(m)', [150, 110, 330, 150]),
        _item('Y坐标(m)', [380, 110, 560, 150]),
        _item('高程', [600, 110, 680, 150]),
        _item('施工A', [740, 110, 830, 150]),
        _item('施工B', [850, 110, 940, 150]),
    ]
    rows = [('K-01-02', '12345.678', '23456.789', '1.234', '-12.345', '-67.890'),
            ('K-01-03', '12346.111', '23457.222', '2.345', '-11.111', '-66.222'),
            ('K-01-04', '12347.333', '23458.444', '3.456', '-10.000', '-65.111'),
            ('K-01-05', '12348.555', '23459.666', '4.567', '-9.000', '-64.000')]
    value_x = [180, 370, 600, 740, 850]
    for i, row in enumerate(rows):
        cy = 200 + i * 60
        raw.append(_item(row[0], [10, cy - 20, 120, cy + 20]))
        for text, x0 in zip(row[1:], value_x):
            raw.append(_item(text, [x0, cy - 20, x0 + 110, cy + 20]))
    parcels = proxy._extract_boundary_table_parcels(raw, [])
    assert len(parcels) == 1, parcels
    p = parcels[0]
    assert [r['point_id'] for r in p['rows']] == [r[0] for r in rows]
    assert [r['x'] for r in p['rows']] == [12345.678, 12346.111, 12347.333, 12348.555]
    assert [r['y'] for r in p['rows']] == [23456.789, 23457.222, 23458.444, 23459.666]


def test_survey_area_aliases_and_numeric_id_repair():
    assert proxy._axis_header_kind('纵坐标') == 'X'
    assert proxy._axis_header_kind('横坐标(m)') == 'Y'
    raw = [
        _item('点号', [50, 50, 130, 90]), _item('距离', [200, 50, 280, 90]),
        _item('纵坐标', [350, 50, 470, 90]), _item('横坐标', [550, 50, 670, 90]),
    ]
    rows = [('W101', '112233.44', '445566.77'), ('W102', '112235.10', '445560.80'),
            ('T205', '112240.00', '445550.20'), ('7204', '112241.70', '445555.55')]
    for i, (pid, x, y) in enumerate(rows):
        cy = 140 + i * 70
        raw.append(_item(pid, [50, cy - 15, 130, cy + 15]))
        raw.append(_item(x, [350, cy - 15, 470, cy + 15]))
        raw.append(_item(y, [550, cy - 15, 670, cy + 15]))
        raw.append(_item('18.88', [200, cy + 30, 280, cy + 60]))
    parcels = proxy._extract_boundary_table_parcels(raw, [])
    assert len(parcels) == 1, parcels
    p = parcels[0]
    assert [r['point_id'] for r in p['rows']] == ['W101', 'W102', 'T205', 'T204']
    assert [r['x'] for r in p['rows']] == [112233.44, 112235.10, 112240.00, 112241.70]
    assert [r['y'] for r in p['rows']] == [445566.77, 445560.80, 445550.2, 445555.55]


def main():
    test_wide_table_with_extra_columns()
    test_header_variants_and_extra_numeric_columns()
    test_survey_area_aliases_and_numeric_id_repair()
    print('PASS flexible XY table parser: synthetic wide-table rows, aliases, variants and numeric id repair')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())