#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression for the inherited 2x LANCZOS upscale-retry path on a degraded synthetic image."""
from __future__ import annotations
import io
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_tests as rt


def main():
    from PIL import Image
    runtime = rt.load_runtime()
    source = rt.TEST_ROOT / 'files' / 'image_single_span1_table.png'
    image = Image.open(source).convert('RGB')
    small = image.resize((image.width // 2, image.height // 2), Image.Resampling.LANCZOS)
    buf = io.BytesIO(); small.save(buf, format='PNG')
    doc = runtime._process_image(buf.getvalue(), 'degraded.png', 'image/png', time.perf_counter())
    up = (doc.get('meta') or {}).get('upscale') or {}
    assert up.get('attempted') is True, up
    assert up.get('factor') == 2, up
    assert up.get('used') is True, up
    assert (doc.get('review_state') or {}).get('status') == 'ready', doc.get('review_state')
    assert len(doc.get('points') or []) == 6, len(doc.get('points') or [])
    print('PASS upscale retry: degraded image -> 2x LANCZOS -> used=True -> review_state=ready, 6 points')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())