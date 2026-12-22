#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for the conservative map decimal-loss repair."""
from __future__ import annotations
import copy
import os
import importlib.util
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.environ['XYOCR_CONFIG'] = str(HERE / 'test-config.json')
spec = importlib.util.spec_from_file_location('xyocr_proxy_decimal_test', str(HERE / 'proxy.py'))
proxy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proxy)


def main():
    # OCR drops the decimal point for one coordinate on one map label.
    rows = [
        {'x': 101607.802, 'y': 207791333},
        {'x': 101601.480, 'y': 207818.788},
        {'x': 101575.754, 'y': 207824.932},
        {'x': 101588.889, 'y': 207770.399},
        {'x': 101562.712, 'y': 207779.407},
        {'x': 101551.967, 'y': 207807.925},
    ]
    assert proxy._repair_map_decimal_loss(rows) == 1
    assert rows[0]['y'] == 207791.333
    assert proxy._repair_map_decimal_loss(rows) == 0

    # A legitimate integer coordinate crossing a digit boundary must not be scaled.
    rows2 = [
        {'x': 99999.123, 'y': 1234.5},
        {'x': 99998.456, 'y': 1234.6},
        {'x': 99997.789, 'y': 1234.7},
        {'x': 100000, 'y': 1234.8},
    ]
    before = copy.deepcopy(rows2)
    assert proxy._repair_map_decimal_loss(rows2) == 0
    assert rows2 == before

    # No repair when there are too few decimal peers to establish a typical magnitude.
    rows3 = [{'x': 123.4, 'y': 207791333}]
    assert proxy._repair_map_decimal_loss(rows3) == 0
    print('PASS decimal-loss repair: fixes lost-point value; ignores boundary integer and sparse peers')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())