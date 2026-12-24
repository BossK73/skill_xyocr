#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Input mime/page-spec helpers shared by ocr_job.py (no OCR code here)."""
from __future__ import annotations
from pathlib import Path


def detect_mime(path, data, requested=None):
    ext = Path(path).suffix.lower()
    if requested == "pdf" or ext == ".pdf":
        return "application/pdf", "pdf"
    allowed = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff")
    if requested not in (None, "image") and ext not in allowed:
        return None, None
    if data[:8] == b"\x89PNG\r\n\x1a\n": mime = "image/png"
    elif data[:3] == b"\xff\xd8\xff": mime = "image/jpeg"
    elif data[:6] in (b"GIF87a", b"GIF89a"): mime = "image/gif"
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP": mime = "image/webp"
    elif data[:2] == b"BM": mime = "image/bmp"
    elif data[:4] in (b"II*\x00", b"MM\x00*"): mime = "image/tiff"
    else:
        by_ext = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                  ".webp": "image/webp", ".bmp": "image/bmp", ".gif": "image/gif",
                  ".tif": "image/tiff", ".tiff": "image/tiff"}.get(ext)
        if by_ext is None:
            return None, None
        mime = by_ext
    if requested == "pdf":
        return mime, None
    return mime, "image"


def parse_page_spec(spec):
    """Parse a 1-based user page spec (6 / 5,6 / 5-7) -> sorted 0-based indices."""
    if spec is None:
        return None
    s = str(spec).replace("，", ",").strip()
    if not s:
        raise ValueError("--page must not be empty")
    out = set()
    for token in s.split(","):
        token = token.strip()
        if not token:
            continue
        if "-" in token:
            a, b = token.split("-", 1)
            a = int(a.strip()); b = int(b.strip())
            if a > b:
                raise ValueError("invalid --page range: " + token)
            if b - a > 100:
                raise ValueError("--page range too large: " + token)
            out.update(range(a, b + 1))
        else:
            out.add(int(token))
    if not out:
        raise ValueError("--page produced no page numbers")
    if any(x < 1 for x in out):
        raise ValueError("--page is 1-based")
    return sorted(x - 1 for x in out)


def find_existing_input(path):
    p = Path(path).expanduser()
    if p.is_file():
        return p
    return None
