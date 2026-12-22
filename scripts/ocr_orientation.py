#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Image preflight helpers: EXIF normalization and projection-based skew estimation."""
from __future__ import annotations
import numpy as np
from PIL import Image, ImageChops, ImageOps


def read_exif_orientation(image):
    try:
        return int(image.getexif().get(274) or 1)
    except Exception:
        return 1


def normalize_exif(image):
    """Return (possibly transposed image, original EXIF orientation value)."""
    orientation = read_exif_orientation(image)
    if orientation != 1:
        try:
            image = ImageOps.exif_transpose(image)
        except Exception:
            pass
    return image, orientation


def estimate_skew_angle(image, max_angle=30.0):
    """Return the CCW angle to apply to level a skewed page (0.0 if none)."""
    gray = image.convert('L')
    gray.thumbnail((800, 800), Image.Resampling.LANCZOS)
    def score(angle):
        arr = np.asarray(gray.rotate(float(angle), resample=Image.Resampling.BILINEAR, fillcolor=255))
        ink = arr < 160
        if not ink.any():
            return 0.0
        return float(ink.sum(axis=1).astype(np.float64).var())
    score0 = score(0.0)
    best_score, best_angle = score0, 0.0
    for angle in range(-int(max_angle), int(max_angle) + 1):
        if angle == 0:
            continue
        s = score(angle)
        if s > best_score:
            best_score, best_angle = s, float(angle)
    if best_angle == 0.0:
        return 0.0
    low = max(-max_angle, best_angle - 0.8)
    high = min(max_angle, best_angle + 0.8)
    for angle in np.arange(low, high + 1e-6, 0.25):
        s = score(float(angle))
        if s > best_score:
            best_score, best_angle = s, float(angle)
    if best_score <= score0 or abs(best_angle) < 0.5:
        return 0.0
    return round(float(best_angle), 2)


def rotate_and_trim(image, angle, pad=20, threshold=30):
    """Rotate an image by angle degrees CCW, expand, and crop excess white margin."""
    rgb = image.convert('RGB')
    rotated = rgb.rotate(float(angle), resample=Image.Resampling.BICUBIC, expand=True, fillcolor=(255, 255, 255))
    try:
        white = Image.new('RGB', rotated.size, (255, 255, 255))
        mask = ImageChops.difference(rotated, white).convert('L').point(lambda v: 255 if v > threshold else 0)
        bbox = mask.getbbox()
    except Exception:
        bbox = None
    if not bbox:
        return rotated
    left, top, right, bottom = bbox
    if (right - left) < 20 or (bottom - top) < 20:
        return rotated
    return rotated.crop((max(0, left - pad), max(0, top - pad), min(rotated.width, right + pad), min(rotated.height, bottom + pad)))
