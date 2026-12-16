#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Recursively list xyocr-supported input files without running OCR."""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path

SUPPORTED = ('.pdf', '.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff')


def _emit(obj, code=0):
    try: sys.stdout.reconfigure(encoding='utf-8')
    except Exception: pass
    print(json.dumps(obj, ensure_ascii=False))
    return code


def main(argv=None):
    ap = argparse.ArgumentParser(description='List xyocr input images/PDFs under a file or folder (recursive).')
    ap.add_argument('path', help='input file or folder; all supported files below a folder are listed')
    args = ap.parse_args(argv)
    try:
        p = Path(args.path).expanduser()
        if p.is_file():
            if p.suffix.lower() not in SUPPORTED:
                return _emit({'ok': False, 'error': '不支持的文件类型: ' + p.suffix, 'supported': list(SUPPORTED)}, 1)
            return _emit({'ok': True, 'kind': 'file', 'root': str(p.resolve()), 'count': 1, 'files': [str(p.resolve())]})
        if not p.is_dir():
            return _emit({'ok': False, 'error': '路径不存在: ' + str(p)}, 1)
        files = sorted((q for q in p.rglob('*') if q.is_file() and q.suffix.lower() in SUPPORTED), key=lambda q: str(q).lower())
        return _emit({'ok': True, 'kind': 'directory', 'root': str(p.resolve()), 'count': len(files), 'files': [str(q.resolve()) for q in files]})
    except Exception as exc:
        return _emit({'ok': False, 'error': type(exc).__name__ + ': ' + str(exc)}, 1)


if __name__ == '__main__':
    raise SystemExit(main())
