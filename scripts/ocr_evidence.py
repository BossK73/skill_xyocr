#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Render input pages and collect raw OCR token evidence.

This module performs no coordinate interpretation: it only outputs page image paths,
OCR text, bounding boxes and confidences.  The semantic reading is submitted by the
model through reading_submit.py.
"""
from __future__ import annotations
import base64
import hashlib
import io
import os
import time
from datetime import datetime
from pathlib import Path

from ocr_contract import OCR_ENGINE_NAME, EVIDENCE_SCHEMA, READING_SCHEMA_VERSION
from path_util import atomic_write_json, atomic_write_text

_ENGINES = {}


def _ocr_engine_version():
    try:
        from importlib.metadata import version
        return version('rapidocrlite')
    except Exception:
        return ''


def _engine_key(cfg):
    return (cfg.get('modelDir'), cfg.get('ocrDetModel'), cfg.get('ocrRecModel'),
            int(cfg.get('ocrDetLimitSideLen') or 960), str(cfg.get('ocrDetLimitType') or 'max'),
            int(cfg.get('ocrRecBatchSize') or 16), int(cfg.get('cpuThreads') or 0))


def get_ocr_engine(cfg):
    """Lazily construct the RapidOCRLite engine (Apache-2.0 PP-OCRv6 models only)."""
    key = _engine_key(cfg)
    eng = _ENGINES.get(key)
    if eng is not None:
        return eng
    from ocr_models import ensure_models
    model_dir = str(cfg.get('modelDir'))
    det = cfg.get('ocrDetModel') or 'PP-OCRv6_det_small'
    rec = cfg.get('ocrRecModel') or 'PP-OCRv6_rec_small'
    files = ensure_models(model_dir, det, rec)
    paths = {item['kind']: item['path'] for item in files}
    threads = int(cfg.get('cpuThreads') or 0)
    if threads <= 0:
        try:
            import psutil
            threads = int(psutil.cpu_count(logical=False) or os.cpu_count() or 4)
        except Exception:
            threads = os.cpu_count() or 4
    os.environ['PPOCR_BENCH_THREADS'] = str(threads)
    os.environ['PPOCR_USE_CLS'] = '0'
    os.environ['PPOCR_REC_FAST'] = '0'
    from rapidocr import RapidOCR
    eng = RapidOCR(params={
        'Det.model_path': paths['det'],
        'Rec.model_path': paths['rec'],
        'Rec.rec_keys_path': paths['dict'],
        'Global.use_cls': False,
        'Global.log_level': 'warning',
        'Det.limit_side_len': int(cfg.get('ocrDetLimitSideLen') or 960),
        'Det.limit_type': str(cfg.get('ocrDetLimitType') or 'max'),
        'Rec.rec_batch_num': int(cfg.get('ocrRecBatchSize') or 16),
        'Rec.fast_mode': False,
    })
    _ENGINES[key] = eng
    return eng


def _to_bbox(box):
    """Normalise a polygon / 4-number bbox to [x0,y0,x1,y1]."""
    try:
        if hasattr(box, 'tolist'):
            box = box.tolist()
        if isinstance(box, (list, tuple)) and len(box) == 4 and all(isinstance(v, (int, float)) for v in box):
            return [min(box[0], box[2]), min(box[1], box[3]), max(box[0], box[2]), max(box[1], box[3])]
        xs = []; ys = []
        for p in (box or []):
            if hasattr(p, 'tolist'): p = p.tolist()
            if isinstance(p, (list, tuple)) and len(p) >= 2:
                xs.append(float(p[0])); ys.append(float(p[1]))
        if xs and ys:
            return [min(xs), min(ys), max(xs), max(ys)]
    except Exception:
        return None
    return None


def extract_page_tokens(cfg, image_path, page_no):
    """Return raw OCR tokens for one page; never interprets them."""
    res = get_ocr_engine(cfg)(str(image_path))
    if res is None:
        return []
    tv = getattr(res, 'txts', None); sv = getattr(res, 'scores', None); bv = getattr(res, 'boxes', None)
    txts = list(tv) if tv is not None else []
    scores = list(sv) if sv is not None else []
    boxes = list(bv) if bv is not None else []
    out = []
    for i, text in enumerate(txts):
        raw = str(text).strip()
        if not raw:
            continue
        bbox = _to_bbox(boxes[i]) if i < len(boxes) else None
        conf = None
        try:
            if i < len(scores): conf = round(float(scores[i]), 6)
        except Exception:
            conf = None
        out.append({'page': int(page_no), 'text': raw,
                    'bbox': [round(float(v), 2) for v in bbox] if bbox else None,
                    'confidence': conf})
    # Display order only (top-to-bottom, left-to-right); never a semantic conclusion.
    out.sort(key=lambda t: ((t['bbox'] or [0, 0, 0, 0])[1], (t['bbox'] or [0, 0, 0, 0])[0]))
    return out


def _now_iso():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def evidence_dir_for(cfg, sha256, selected_pages=None):
    out = Path(cfg.get('outputDir') or '.') / 'evidence'
    tag = 'full'
    if selected_pages:
        tag = 'p' + '-'.join(str(int(x)) for x in sorted(selected_pages))
        if len(tag) > 60:
            tag = tag[:50] + '-' + hashlib.sha256(tag.encode('utf-8')).hexdigest()[:8]
    return out / (str(sha256)[:12] + '-' + tag)


def render_pages(cfg, data, filename, mime, selected_pages=None, evidence_dir=None):
    """Render page images only (no OCR); shared by prepare prewarm and build_evidence."""
    t_start = time.perf_counter()
    sha = hashlib.sha256(data).hexdigest()
    mime = str(mime or '').lower()
    is_pdf = data[:4] == b'%PDF' or mime == 'application/pdf' or str(filename).lower().endswith('.pdf')
    if evidence_dir is None:
        evidence_dir = evidence_dir_for(cfg, sha, selected_pages)
    evidence_dir = Path(evidence_dir); pages_dir = evidence_dir / 'pages'
    pages_dir.mkdir(parents=True, exist_ok=True)
    pages = []
    issues = []
    render_ms = 0
    from PIL import Image, ImageOps
    t_start = time.perf_counter()
    sha = hashlib.sha256(data).hexdigest()
    mime = str(mime or '').lower()
    is_pdf = data[:4] == b'%PDF' or mime == 'application/pdf' or str(filename).lower().endswith('.pdf')
    if evidence_dir is None:
        evidence_dir = evidence_dir_for(cfg, sha, selected_pages)
    evidence_dir = Path(evidence_dir); pages_dir = evidence_dir / 'pages'
    pages_dir.mkdir(parents=True, exist_ok=True)
    pages = []
    issues = []
    tokens = []
    render_ms = 0
    ocr_ms = 0
    if is_pdf:
        if not data.startswith(b'%PDF'):
            raise ValueError('payload is not a valid PDF')
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(data)
        try:
            total = len(pdf)
            if total < 1:
                raise ValueError('PDF has no pages')
            selected_set = None
            if selected_pages is not None:
                selected_set = sorted({int(x) for x in selected_pages})
                bad = [p for p in selected_set if p < 0 or p >= total]
                if bad:
                    raise ValueError('page indices out of range: %s (total=%d)' % (bad, total))
            dpi = int(cfg.get('ocrDpi') or 200)
            render_t0 = time.perf_counter()
            for i in range(total):
                if selected_set is not None and i not in selected_set:
                    continue
                page = pdf[i]
                try:
                    bitmap = page.render(scale=float(dpi) / 72.0)
                    try:
                        image = bitmap.to_pil()
                        if image.mode != 'RGB': image = image.convert('RGB')
                        name = 'page-%03d.png' % (i + 1)
                        dest = pages_dir / name
                        tmp = dest.with_suffix('.png.tmp.png')
                        image.save(tmp, format='PNG', dpi=(dpi, dpi))
                        w, h = image.size
                        os.replace(str(tmp), str(dest))
                        image.close()
                    finally:
                        bitmap.close()
                except Exception as exc:
                    issues.append({'kind': 'page_render_failed', 'blocking': False, 'page': i,
                                   'message': '第%d页渲染失败（%s）；该页无图像证据。' % (i + 1, exc)})
                    continue
                finally:
                    page.close()
                pages.append({'id': 'page-%03d' % (i + 1), 'page': i, 'image': str(dest),
                              'width': int(w), 'height': int(h), 'dpi': dpi, 'source': 'pdf_render'})
            render_ms = int(round((time.perf_counter() - render_t0) * 1000))
        finally:
            pdf.close()
        meta_selected = selected_set or []
    else:
        try:
            image = Image.open(io.BytesIO(data))
            image.load()
            image = ImageOps.exif_transpose(image)
            if image.mode not in ('RGB', 'RGBA', 'L'): image = image.convert('RGB')
            dest = pages_dir / 'page-001.png'
            tmp = dest.with_suffix('.png.tmp.png')
            image.save(tmp, format='PNG')
            w, h = image.size
            os.replace(str(tmp), str(dest))
            image.close()
            pages.append({'id': 'page-001', 'page': 0, 'image': str(dest),
                          'width': int(w), 'height': int(h), 'dpi': None, 'source': 'input_image'})
        except Exception as exc:
            raise ValueError('cannot decode input image: %s' % exc)
        total = 1
        meta_selected = []
    return pages, issues, int(total), meta_selected, render_ms


def build_evidence(cfg, data, filename, mime, selected_pages=None, evidence_dir=None,
                   artifact_base=None, on_stage=None, prepared=None, should_cancel=None):
    """Render pages (or reuse prepared pages), run local OCR and return the evidence document (unsaved)."""
    t_start = time.perf_counter()
    sha = hashlib.sha256(data).hexdigest()
    mime = str(mime or '').lower()
    if evidence_dir is None:
        evidence_dir = evidence_dir_for(cfg, sha, selected_pages)
    evidence_dir = Path(evidence_dir)
    tokens = []
    ocr_ms = 0
    if prepared is not None:
        pages = list(prepared.get('pages') or [])
        issues = list(prepared.get('render_issues') or [])
        total = int(prepared.get('pages_total') or 0)
        meta_selected = list(prepared.get('selected_pages') or [])
        render_ms = int(prepared.get('render_ms') or 0)
    else:
        pages, issues, total, meta_selected, render_ms = render_pages(
            cfg, data, filename, mime, selected_pages=selected_pages, evidence_dir=evidence_dir)
    if should_cancel and should_cancel():
        raise RuntimeError('OCR job cancelled')
    if on_stage:
        try: on_stage('pages', {'pages': pages})
        except Exception: pass
    ocr_t0 = time.perf_counter()
    for page_idx, pg in enumerate(pages, 1):
        if should_cancel and should_cancel():
            raise RuntimeError('OCR job cancelled')
        try:
            ptoks = extract_page_tokens(cfg, pg['image'], pg['page'])
        except Exception as exc:
            pg['ocr_error'] = '%s: %s' % (type(exc).__name__, str(exc)[:500])
            issues.append({'kind': 'ocr_page_failed', 'blocking': False, 'page': pg['page'],
                           'message': '第%d页 OCR 识别失败（%s）；已继续处理其它页。' % (pg['page'] + 1, pg['ocr_error'])})
            continue
        tokens.extend(ptoks)
        if on_stage:
            try:
                on_stage('page_done', {'page': pg['page'], 'pages_done': page_idx,
                                         'pages_total': len(pages)})
            except Exception:
                pass
    ocr_ms = int(round((time.perf_counter() - ocr_t0) * 1000))
    for i, t in enumerate(tokens, 1):
        t['id'] = 'ocr:t%04d' % i
    if not tokens:
        issues.append({'kind': 'no_ocr_text', 'blocking': False, 'page': None,
                       'message': '未在本输入的 OCR 证据中取得任何文字；可尝试更清晰的截图或由视觉读数处理。'})
    meta = {
        'input_sha256': sha,
        'input_bytes': len(data),
        'input_type': ('pdf' if (mime == 'application/pdf' or str(filename).lower().endswith('.pdf')
                                or data[:4] == b'%PDF') else 'image'),
        'ocr_engine': OCR_ENGINE_NAME,
        'ocr_engine_version': _ocr_engine_version(),
        'ocr_version': str(cfg.get('ocrVersion') or 'PP-OCRv6'),
        'ocr_det_model': str(cfg.get('ocrDetModel') or 'PP-OCRv6_det_small'),
        'ocr_rec_model': str(cfg.get('ocrRecModel') or 'PP-OCRv6_rec_small'),
        'ocr_dpi': int(cfg.get('ocrDpi') or 200),
        'ocr_det_limit_side_len': int(cfg.get('ocrDetLimitSideLen') or 960),
        'ocr_det_limit_type': str(cfg.get('ocrDetLimitType') or 'max'),
        'ocr_rec_batch_size': int(cfg.get('ocrRecBatchSize') or 16),
        'ocr_pipeline': 'image_ocr',
        'parser_version': READING_SCHEMA_VERSION,
        'reading_schema_version': READING_SCHEMA_VERSION,
        'pages_total': int(total),
        'selected_pages': meta_selected,
        'pages_processed': len(pages),
        'render_ms': render_ms,
        'ocr_ms': ocr_ms,
        'elapsed_ms': int(round((time.perf_counter() - t_start) * 1000)),
    }
    ev = {
        'schema': EVIDENCE_SCHEMA,
        'input_sha256': sha,
        'file': str(filename),
        'created_at': _now_iso(),
        'pages': pages,
        'tokens': tokens,
        'issues': issues,
        'meta': meta,
    }
    if artifact_base:
        ev['artifact_base'] = str(artifact_base)
    return ev


def save_evidence(evidence_dir, ev):
    path = Path(evidence_dir) / 'evidence.json'
    atomic_write_json(path, ev)
    return path


def load_evidence(path):
    import json
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def evidence_cached_ok(ev, cfg, sha256, selected_pages=None):
    """Check whether an existing evidence file can be reused for this request."""
    from ocr_contract import cache_meta_matches
    if not isinstance(ev, dict) or ev.get('schema') != EVIDENCE_SCHEMA:
        return False
    if str(ev.get('input_sha256') or '') != str(sha256).lower():
        return False
    if not cache_meta_matches(ev.get('meta') or {}, cfg):
        return False
    got = sorted(ev.get('meta', {}).get('selected_pages') or [])
    want = sorted(selected_pages or [])
    if got != want:
        return False
    for pg in ev.get('pages') or []:
        if not Path(pg.get('image') or '').is_file():
            return False
    return True
