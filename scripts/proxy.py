# -*- coding: utf-8 -*-
# xyocr internal OCR service. Started on demand by the SKILL script; it is not a chat model.
from __future__ import annotations
import json
import os
from pathlib import Path


_SKILL_ROOT = Path(__file__).resolve().parents[1]


def _load_runtime_config():
    raw = os.environ.get('XYOCR_CONFIG')
    cfg_path = Path(raw).expanduser() if raw else (_SKILL_ROOT / 'config.json')
    if not cfg_path.is_file():
        raise RuntimeError('xyocr config not found: ' + str(cfg_path) + '; run install_skill.ps1 or set XYOCR_CONFIG')
    data = json.loads(cfg_path.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict):
        raise RuntimeError('xyocr config must be a JSON object')
    data['_configPath'] = str(cfg_path.resolve())
    return data


RUNTIME_CONFIG = _load_runtime_config()
_BASE_FALLBACK = _SKILL_ROOT


def _cfg_path(key, default_path):
    raw = RUNTIME_CONFIG.get(key)
    p = Path(str(raw)).expanduser() if raw else Path(default_path)
    if not p.is_absolute():
        p = _BASE_FALLBACK / p
    return p.resolve()


INSTALL_ROOT = _cfg_path('installRoot', _BASE_FALLBACK)
OUTPUT_DIR = _cfg_path('outputDir', INSTALL_ROOT / 'objects')
LOG_DIR = _cfg_path('logDir', INSTALL_ROOT / 'logs')
MODEL_DIR = _cfg_path('modelDir', INSTALL_ROOT / 'models' / 'ppocrv6')
for _d in (OUTPUT_DIR, LOG_DIR, MODEL_DIR):
    _d.mkdir(parents=True, exist_ok=True)

import base64
import hashlib
import io
import logging
import re
import tempfile
import threading
import time
import unicodedata
from collections import Counter
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import psutil


logger = logging.getLogger('xyocr')
logger.setLevel(logging.INFO)
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    logger.addHandler(_handler)
logger.propagate = False

CPU_THREADS = max(1, int(RUNTIME_CONFIG.get('cpuThreads') or psutil.cpu_count(logical=False) or os.cpu_count() or 4))
OCR_DPI = int(RUNTIME_CONFIG.get('ocrDpi') or 200)
OCR_VERSION = str(RUNTIME_CONFIG.get('ocrVersion') or 'PP-OCRv6')
OCR_DET_MODEL = str(RUNTIME_CONFIG.get('ocrDetModel') or 'PP-OCRv6_det_small')
OCR_REC_MODEL = str(RUNTIME_CONFIG.get('ocrRecModel') or 'PP-OCRv6_rec_small')
OCR_DET_LIMIT_SIDE_LEN = int(RUNTIME_CONFIG.get('ocrDetLimitSideLen') or 960)
OCR_DET_LIMIT_TYPE = str(RUNTIME_CONFIG.get('ocrDetLimitType') or 'max')
OCR_REC_BATCH_SIZE = int(RUNTIME_CONFIG.get('ocrRecBatchSize') or 16)
IMAGE_PIPELINE = 'image_ocr'
ENGINE_NAME = 'xyocr-internal'
from ocr_contract import OCR_ENGINE_NAME, PARSER_VERSION
from ocr_orientation import estimate_skew_angle, normalize_exif, rotate_and_trim
try:
    from importlib.metadata import version as _distribution_version
    OCR_ENGINE_VERSION = _distribution_version('rapidocrlite')
except Exception:
    OCR_ENGINE_VERSION = None
_OCR_ENGINE = None
_OCR_LOCK = threading.Lock()

def _rss_mb():
    try:
        return round(psutil.Process(os.getpid()).memory_info().rss / 1048576.0, 1)
    except Exception:
        return None


def get_ocr_engine():
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        with _OCR_LOCK:
            if _OCR_ENGINE is None:
                t0 = time.time()
                from ocr_models import ensure_models
                model_files = ensure_models(MODEL_DIR, OCR_DET_MODEL, OCR_REC_MODEL,
                                            log=lambda message: logger.info('%s', message))
                paths = {item['kind']: item['path'] for item in model_files}
                # Native RapidOCRLite tuning: its persistent SIMD pool reads
                # PPOCR_BENCH_THREADS; Global.use_cls=False avoids the extra
                # orientation model and PP-OCR_REC_FAST=0 keeps exact mode.
                os.environ['PPOCR_BENCH_THREADS'] = str(CPU_THREADS)
                os.environ['PPOCR_USE_CLS'] = '0'
                os.environ['PPOCR_REC_FAST'] = '0'
                from rapidocr import RapidOCR, __version__ as rapidocr_version
                logger.info('ENGINE_INIT name=RapidOCRLite version=%s ocr_version=%s det=%s rec=%s det_limit=%s/%s rec_batch=%s cpu_threads=%d', rapidocr_version, OCR_VERSION, OCR_DET_MODEL, OCR_REC_MODEL, OCR_DET_LIMIT_TYPE, OCR_DET_LIMIT_SIDE_LEN, OCR_REC_BATCH_SIZE, CPU_THREADS)
                _OCR_ENGINE = RapidOCR(params={
                    'Det.model_path': paths['det'],
                    'Rec.model_path': paths['rec'],
                    'Rec.rec_keys_path': paths['dict'],
                    'Global.use_cls': False,
                    'Global.log_level': 'warning',
                    'Det.limit_side_len': OCR_DET_LIMIT_SIDE_LEN,
                    'Det.limit_type': OCR_DET_LIMIT_TYPE,
                    'Rec.rec_batch_num': OCR_REC_BATCH_SIZE,
                    'Rec.fast_mode': False,
                })
                logger.info('ENGINE_READY name=RapidOCRLite seconds=%.2f rss_mb=%s', time.time() - t0, _rss_mb())
    return _OCR_ENGINE


def _num(v):
    try:
        return float(v)
    except Exception:
        return None


def _round(v, ndigits=3):
    try:
        f = float(v)
        return round(f, ndigits)
    except Exception:
        return v


def _round_box(box):
    if not box:
        return None
    return [round(float(x), 2) for x in box]


def _to_bbox(value):
    if value is None:
        return None
    if isinstance(value, np.ndarray):
        value = value.tolist()
    if isinstance(value, (list, tuple)) and len(value) == 4 and all(isinstance(v, (int, float, np.floating, np.integer)) for v in value):
        vals = [float(v) for v in value]
        return [min(vals[0], vals[2]), min(vals[1], vals[3]), max(vals[0], vals[2]), max(vals[1], vals[3])]
    pts = []
    if isinstance(value, (list, tuple)):
        for p in value:
            if isinstance(p, np.ndarray):
                p = p.tolist()
            if isinstance(p, (list, tuple)) and len(p) >= 2:
                x = _num(p[0]); y = _num(p[1])
                if x is not None and y is not None:
                    pts.append((x, y))
    if pts:
        return [min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)]
    return None


def _norm_compare(s):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(s))).lower()


def _ocr_items(fields, page_no, source, component):
    if fields is None:
        return []
    texts = fields.get('rec_texts')
    scores = fields.get('rec_scores')
    boxes = fields.get('rec_boxes')
    polys = fields.get('rec_polys')
    out = []
    if texts is None:
        return []
    try:
        n = len(texts)
    except Exception:
        return out
    for i in range(n):
        raw = str(texts[i]).strip()
        if not raw:
            continue
        bbox = None
        try:
            if boxes is not None and i < len(boxes):
                bbox = _to_bbox(boxes[i])
            if bbox is None and polys is not None and i < len(polys):
                bbox = _to_bbox(polys[i])
        except Exception:
            bbox = None
        conf = None
        try:
            if scores is not None and i < len(scores):
                conf = round(float(scores[i]), 6)
        except Exception:
            conf = None
        out.append({
            'page': page_no,
            'raw_text': raw,
            'bbox': _round_box(bbox),
            'confidence': conf,
            'source': source,
            'component': component,
        })
    return out


def _render_page(page, dpi):
    fd, name = tempfile.mkstemp(prefix='xyocr_render_', suffix='.png', dir=str(OUTPUT_DIR))
    os.close(fd)
    bitmap = page.render(scale=float(dpi) / 72.0)
    try:
        image = bitmap.to_pil()
        try:
            if image.mode != 'RGB': image = image.convert('RGB')
            image.save(name, format='PNG')
            width, height = image.size
        finally:
            image.close()
    finally:
        bitmap.close()
    return Path(name), int(width), int(height)


def _cleanup(path):
    try:
        Path(path).unlink()
    except Exception:
        pass


def _extract_ocr_path(path, page_no, source='ocr_v6', component='ocr'):
    res = get_ocr_engine()(str(path))
    if res is None:
        return []
    txts = getattr(res, 'txts', None)
    if not txts:
        return []
    raw_boxes = getattr(res, 'boxes', None)
    polys = []
    if raw_boxes is not None:
        for box in raw_boxes:
            polys.append(box.tolist() if hasattr(box, 'tolist') else box)
    fields = {
        'rec_texts': list(txts),
        'rec_scores': list(getattr(res, 'scores', None) or ()),
        'rec_polys': polys,
    }
    return _ocr_items(fields, page_no, source, component)


# Coordinate patterns operate on NFKC-normalized text; raw_text is never modified.
_NUMBER = r'[+-]?(?:\d+(?:\.\d+)?|\.\d+)'
_PAREN_RE = re.compile(r'\(\s*(' + _NUMBER + r')\s*[,;]\s*(' + _NUMBER + r')\s*\)')
_XY_RE = re.compile(r'[xX]\s*(?:坐标)?\s*[=:]\s*(' + _NUMBER + r')\s*[,;]?\s*[yY]\s*(?:坐标)?\s*[=:]\s*(' + _NUMBER + r')')
_YX_RE = re.compile(r'[yY]\s*(?:坐标)?\s*[=:]\s*(' + _NUMBER + r')\s*[,;]?\s*[xX]\s*(?:坐标)?\s*[=:]\s*(' + _NUMBER + r')')
_BARE_RE = re.compile(r'(?<![\d.])([+-]?\d+\.\d+)\s*[,;]\s*([+-]?\d+\.\d+)(?![\d.])')


def parse_coordinates(text):
    norm = unicodedata.normalize('NFKC', str(text)).replace('−', '-')
    found = []
    for m in _PAREN_RE.finditer(norm):
        found.append((m.start(), m.end(), float(m.group(1)), float(m.group(2))))
    for m in _XY_RE.finditer(norm):
        found.append((m.start(), m.end(), float(m.group(1)), float(m.group(2))))
    for m in _YX_RE.finditer(norm):
        found.append((m.start(), m.end(), float(m.group(2)), float(m.group(1))))
    found.sort(key=lambda t: (t[0], -(t[1] - t[0])))
    accepted = []
    for item in found:
        if any(not (item[1] <= a[0] or item[0] >= a[1]) for a in accepted):
            continue
        accepted.append(item)
    if not accepted:
        for m in _BARE_RE.finditer(norm):
            accepted.append((m.start(), m.end(), float(m.group(1)), float(m.group(2))))
    return accepted, norm


_CN_SEQ = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9, '十': 10}
_SEQ_LIKE_ONE = {'l', 'I', '|', '丨'}


def _table_center(bbox):
    if not bbox: return None
    return ((float(bbox[0]) + float(bbox[2])) / 2.0, (float(bbox[1]) + float(bbox[3])) / 2.0)


def _axis_header_kind(text):
    """Return X/Y for a header-like token, tolerating lost parentheses and case."""
    t = unicodedata.normalize('NFKC', str(text or '')).upper()
    t = re.sub(r'[\s()\[\]{}（）【】]', '', t)
    # OCR sometimes reads an X axis header as a multiplication sign (×(m)).
    t = t.replace('×', 'X').replace('✕', 'X').replace('╳', 'X')
    if re.fullmatch(r'[XY](?:坐标(?:值)?)?(?:M|米)?', t): return t[0]
    # Chinese surveying tables commonly use 纵坐标 (north = X) / 横坐标 (east = Y).
    if '纵坐标' in t or '纵轴线' in t or '纵轴' in t: return 'X'
    if '横坐标' in t or '横轴线' in t or '横轴' in t: return 'Y'
    return None


def _table_seq_value(text):
    s = re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(text)))
    if s.isdigit(): return int(s)
    if s in _CN_SEQ: return _CN_SEQ[s]
    if s in _SEQ_LIKE_ONE: return 1
    return None


def _table_decimal(text):
    s = re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(text)))
    # OCR occasionally reads the decimal point as a comma.
    if re.fullmatch(r'[+-]?\d+,\d+', s): s = s.replace(',', '.')
    else: s = s.replace(',', '')
    if re.fullmatch(r'[+-]?\d+(?:\.\d+)?', s) and '.' in s: return s
    # OCR digit/letter confusion probe: only for a dense numeric cell, before
    # the partial-substring recovery, so a bad token is not truncated to a suffix.
    if '.' in s and sum(ch.isdigit() for ch in s) >= 3:
        fixed = s.translate(str.maketrans({'O': '0', 'o': '0', 'D': '0', 'Q': '0', 'I': '1', 'l': '1', '|': '1', 'S': '5', 's': '5', 'B': '8', 'Z': '2', 'z': '2'}))
        if fixed != s and re.fullmatch(r'[+-]?\d+(?:\.\d+)?', fixed): return fixed
    # OCR may glue a stamp glyph to a numeric table cell.
    # Recover only when the cell contains exactly one decimal-number token.
    cand = [x for x in re.findall(r'[+-]?\d+(?:\.\d+)?', s) if '.' in x]
    if len(cand) == 1: return cand[0]
    return None


def _add_issue(issues, kind, message, page=None, blocking=True, severity=None, **detail):
    """Append a non-fatal, structured review issue (no user interaction in this layer)."""
    if issues is None: return None
    obj = {'kind': kind, 'message': str(message), 'page': page,
           'severity': severity or ('error' if blocking else 'warning'),
           'blocking': bool(blocking), 'status': 'open'}
    obj.update(detail)
    issues.append(obj)
    return obj


def _extract_conversion_parcels(raw_items, issues=None):
    '''Parse multi-parcel coordinate conversion tables from OCR text + geometry.

    A conversion table has one or more groups; every group restarts the 序号 column at 1,
    has an 原点号 and four decimal coordinate columns (old X/Y, converted X/Y), and
    carries its parcel label in the right-hand 备注 band. Returns one record per group.
    Returns [] when a document is not this table layout, so the usual text-pair
    coordinate extraction remains unchanged for screenshots and mixed reports.
    '''
    if not raw_items: return []
    pages = {}
    for it in raw_items:
        pages.setdefault(it.get('page', 0), []).append(it)
    parcels = []
    for page in sorted(pages):
        items = pages[page]
        joined = ''.join(_norm_compare(it.get('raw_text', '')) for it in items)
        header_ys = []
        for it in items:
            t = re.sub(r'\s+', '', str(it.get('raw_text', '')))
            if ('序号' in t or '原点号' in t):
                c = _table_center(it.get('bbox'))
                if c: header_ys.append(c[1])
        if not header_ys: continue
        header_y = min(header_ys)
        sequence = []
        for it in items:
            c = _table_center(it.get('bbox'))
            if not c: continue
            n = _table_seq_value(it.get('raw_text', ''))
            if n is None or c[1] <= header_y + 15 or c[0] >= 330: continue
            sequence.append((c[1], n, it))
        if not sequence: continue
        sequence.sort(key=lambda x: x[0])
        runs, cur = [], []
        for y, n, it in sequence:
            if n == 1 and cur:
                runs.append(cur); cur = []
            cur.append((y, n, it))
        if cur: runs.append(cur)
        coords_texts = [str(it.get('raw_text', '')) for it in items if '坐标系' in str(it.get('raw_text', ''))]
        coord_names = [t for t in coords_texts if ('2000' in t or '大地' in t)]
        coordinate_system = coord_names[0] if coord_names else None
        converted_system = coord_names[1] if len(coord_names) > 1 else None
        for run in runs:
            if len(run) < 2: continue
            rows = []; skipped = []
            for seq_y, seq_n, seq_item in run:
                row_items = []
                for it in items:
                    c = _table_center(it.get('bbox'))
                    if c and abs(c[1] - seq_y) < 45 and 300 < c[0] < 1620:
                        row_items.append(it)
                row_items.sort(key=lambda z: _table_center(z.get('bbox'))[0])
                nums = [it for it in row_items if _table_decimal(it.get('raw_text', '')) is not None]
                ids = [it for it in row_items if _table_decimal(it.get('raw_text', '')) is None]
                if len(nums) != 4 or not ids:
                    logger.warning('PARCEL_ROW_SKIP page=%s seq=%s numeric_cols=%d id_candidates=%d', page, seq_n, len(nums), len(ids))
                    _add_issue(issues, 'table_row_unreadable', '第%d页序号%s这一行未能完整识别：找到%d个数字列（应为4个），该行未计入。' % (page + 1, seq_n, len(nums)), page=page, seq=seq_n, numeric_cols=len(nums), id_candidates=len(ids), observed=[str(it.get('raw_text', '')) for it in row_items], bbox=seq_item.get('bbox'))
                    skipped.append(seq_n)
                    continue
                vals = [float(_table_decimal(it['raw_text'])) for it in nums]
                pt_id = unicodedata.normalize('NFKC', re.sub(r'\s+', '', str(ids[0].get('raw_text', '')))).strip(':：')
                boxes = [it.get('bbox') for it in row_items + [seq_item] if it.get('bbox')]
                merged_box = None
                if boxes:
                    merged_box = [min(float(b[0]) for b in boxes), min(float(b[1]) for b in boxes), max(float(b[2]) for b in boxes), max(float(b[3]) for b in boxes)]
                confs = []
                for it in nums:
                    q = it.get('confidence')
                    if isinstance(q, (int, float)): confs.append(float(q))
                confidence = round(sum(confs) / len(confs), 6) if confs else None
                rows.append({'point_id': pt_id, 'x': round(vals[0], 6), 'y': round(vals[1], 6), 'converted_x': round(vals[2], 6), 'converted_y': round(vals[3], 6), 'bbox': merged_box, 'confidence': confidence, 'raw_text': ' '.join([pt_id] + [it['raw_text'] for it in nums]), 'page': page, 'seq': seq_n})
            if not rows: continue
            lo = run[0][0] - 30.0; hi = run[-1][0] + 30.0
            label_items = []
            for it in items:
                c = _table_center(it.get('bbox'))
                if c and c[0] > 1600 and lo <= c[1] <= hi:
                    t = str(it.get('raw_text', '')).strip()
                    if t and '备注' not in t: label_items.append((c[1], t))
            label_items.sort(key=lambda z: z[0])
            name = re.sub(r'\s+', '', ''.join(t for _, t in label_items))
            parcels.append({'name': name, 'page': page, 'pages': [page], 'page_roles': ['start'], 'seq_start': run[0][1], 'seq_end': run[-1][1], 'source': 'conversion_table', 'coordinate_system': coordinate_system, 'converted_coordinate_system': converted_system, 'closed': True, 'rows': rows, 'incomplete': bool(skipped), 'missing_seqs': skipped})
            logger.info('PARCEL_TABLE page=%s parcel=%s points=%d', page, name or '(continued)', len(rows))

    return _merge_conversion_parcels(parcels)




def _parcel_coord_key(row):
    """Key for comparing repeating coordinate rows (6-decimal rounding)."""
    try: return (round(float(row.get('x')), 6), round(float(row.get('y')), 6))
    except Exception: return None


def _suffix_prefix_overlap(prev_rows, next_rows):
    """Longest k where the last k points of prev equal the first k of next."""
    limit = min(len(prev_rows), len(next_rows))
    for k in range(limit, 0, -1):
        if [_parcel_coord_key(r) for r in prev_rows[-k:]] == [_parcel_coord_key(r) for r in next_rows[:k]]:
            return k
    return 0


def _dedupe_parcel_rows(rows):
    """Remove consecutive duplicate coordinate rows and closing repeats of the first point."""
    out = []; adjacent = 0; closing = 0
    for r in rows:
        if out and _parcel_coord_key(out[-1]) == _parcel_coord_key(r):
            adjacent += 1; continue
        out.append(r)
    while len(out) > 1 and _parcel_coord_key(out[0]) == _parcel_coord_key(out[-1]):
        out.pop(); closing += 1
    return out, adjacent, closing


def _merge_conversion_parcels(groups):
    """Merge a continuation across pages and dedupe the parcel point sequence.

    Continuation if 序号 is continuous (seq_start == prev seq_end+1, not 1), OR if the
    next page's leading coordinate rows repeat a suffix from the previous page (even
    when 序号 was rewritten). After combining, adjacent identical coordinate rows and
    a repeated first point appended at the end are removed for drawing."""
    merged = []
    for g in groups:
        prev = merged[-1] if merged else None
        overlap = 0
        page_continues = bool(prev and g.get('page') != (prev.get('pages') or [prev.get('page')])[-1])
        if page_continues:
            overlap = _suffix_prefix_overlap(prev.get('rows') or [], g.get('rows') or [])
        seq_cont = bool(prev and page_continues and g.get('seq_start') == (prev.get('seq_end') or 0) + 1 and g.get('seq_start') != 1)
        name_ok = bool(not g.get('name') or not prev.get('name') or g.get('name') == prev.get('name')) if prev else False
        overlap_cont = bool(prev and overlap > 0 and name_ok)
        if seq_cont or overlap_cont:
            skip = overlap if overlap_cont else 0
            prev['rows'].extend(g['rows'][skip:])
            prev['pages'].append(g['page'])
            prev['page_roles'].append('continue')
            prev['seq_end'] = g.get('seq_end', prev.get('seq_end'))
            if g.get('incomplete'): prev['incomplete'] = True; prev.setdefault('missing_seqs', []).extend(g.get('missing_seqs') or [])
            if not prev.get('name') and g.get('name'): prev['name'] = g['name']
            stats = prev.setdefault('dedupe_counts', {'cross_page_overlap': 0, 'adjacent': 0, 'closing': 0})
            stats['cross_page_overlap'] += skip
            logger.info('PARCEL_CONTINUED from_page=%s to_page=%s seq=%s..%s overlap_removed=%s total_points_now=%d', prev['pages'][-2], g['page'], g.get('seq_start'), g.get('seq_end'), skip, len(prev['rows']))
        else:
            g.setdefault('dedupe_counts', {'cross_page_overlap': 0, 'adjacent': 0, 'closing': 0})
            if not g.get('name'): g['name'] = 'parcel_%02d' % (len(merged) + 1)
            merged.append(g)
    for i, g in enumerate(merged, 1):
        g['order'] = i; g['id'] = 'parcel_%02d' % i
        rows, adjacent, closing = _dedupe_parcel_rows(g.get('rows') or [])
        g['rows'] = rows
        stats = g.setdefault('dedupe_counts', {'cross_page_overlap': 0, 'adjacent': 0, 'closing': 0})
        stats['adjacent'] = adjacent; stats['closing'] = closing; stats['total'] = sum(int(stats.get(k) or 0) for k in ('cross_page_overlap','adjacent','closing'))
        g['duplicates_removed'] = stats['total']
        if stats['total']: logger.info('PARCEL_DEDUPE parcel=%s removed=%s detail=%s points_after=%d', g['id'], stats['total'], stats, len(rows))
    return merged


def _process_pdf(data, filename, t_start, selected_pages=None):
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(data)
    rendered = []
    try:
        total = len(doc)
        if total < 1:
            raise ValueError('PDF has no pages')
        selected_set = None
        if selected_pages is not None:
            try: selected_set = sorted({int(x) for x in selected_pages})
            except Exception: raise ValueError('pages must be a list of 0-based page indices')
            if not selected_set: raise ValueError('pages list is empty')
            bad = [p for p in selected_set if p < 0 or p >= total]
            if bad: raise ValueError('page indices out of range: %s (total=%d)' % (bad, total))
            logger.info('PAGE_SELECT total=%d selected=%s', total, selected_set)
        # Single image-OCR pipeline: render every selected PDF page to an as-is raster FIRST.
        # No vector/native-text/structure routing: PDF pages and screenshots both go through OCR on images.
        render_t0 = time.perf_counter()
        for i in range(total):
            if selected_set is not None and i not in selected_set:
                continue
            page = doc[i]
            try:
                png, w, h = _render_page(page, OCR_DPI)
            finally:
                page.close()
            rendered.append((i, png, w, h))
            logger.info('IMAGE_RENDER page=%d/%d dpi=%d width=%d height=%d', i, total - 1, OCR_DPI, w, h)
        render_ms = int(round((time.perf_counter() - render_t0) * 1000))
        logger.info('IMAGE_RENDER_ALL pages=%d render_ms=%d', len(rendered), render_ms)
        pages_meta = [{'page': i, 'label': 'IMAGE_OCR', 'route': 'image_ocr', 'pipeline': 'image_ocr', 'points_count': 0, 'render': {'dpi': OCR_DPI, 'width': w, 'height': h}} for i, _png, w, h in rendered]
        raw_items = []
        page_issues = []
        ocr_t0 = time.perf_counter()
        for i, png, _w, _h in rendered:
            pt0 = time.perf_counter()
            try:
                raw = _extract_ocr_path(png, i)
            except Exception as exc:
                logger.exception('IMAGE_OCR_PAGE_FAILED page=%s', i)
                raw = []
                detail = '%s: %s' % (type(exc).__name__, str(exc)[:500])
                _add_issue(page_issues, 'ocr_page_failed', '第%d页 OCR 识别失败（%s）；已继续处理其它页，本页结果可能有缺失。' % (i + 1, detail), page=i, error=detail)
                for pm in pages_meta:
                    if pm.get('page') == i: pm['ocr_error'] = detail
            raw_items.extend(raw)
            logger.info('IMAGE_OCR page=%d/%d items=%d seconds=%.2f', i, total - 1, len(raw), time.perf_counter() - pt0)
        ocr_ms = int(round((time.perf_counter() - ocr_t0) * 1000))
        result = _finalize(raw_items, pages_meta, total, filename, 'pdf', t_start, pre_issues=page_issues)
        try:
            result = _recover_pdf_orientations(rendered, result, raw_items, pages_meta, filename, total, t_start, page_issues)
        except Exception as exc:
            logger.warning('ORIENTATION_PDF_RECOVERY_FAILED %s: %s', type(exc).__name__, str(exc)[:200])
        result.setdefault('meta', {})['render_ms'] = render_ms
        result['meta']['ocr_ms'] = ocr_ms
        if selected_set is not None:
            result['meta']['selected_pages'] = selected_set
            result['meta']['pages_processed'] = len(pages_meta)
        return result
    finally:
        for _i, png, _w, _h in rendered:
            _cleanup(png)
        doc.close()


def _image_size(data):
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        return int(im.width), int(im.height)
    except Exception:
        return None, None


def _img_quality(res, items):
    cf = [float(it.get('confidence')) for it in items if isinstance(it.get('confidence'), (int, float))]
    mean_cf = sum(cf) / len(cf) if cf else 0.0
    st = res.get('review_state') or {}
    rank = {'ready': 2, 'needs_review': 1, 'needs_correction': 0}.get(st.get('status'), 0)
    pt_cf = [float(p.get('confidence')) for p in (res.get('points') or []) if isinstance(p.get('confidence'), (int, float))]
    min_pt_cf = min(pt_cf) if pt_cf else 0.0
    return (rank, -int(st.get('blocking_open_count') or 0), mean_cf, min_pt_cf)


def _orientation_score(res, items):
    rank, neg_block, mean_cf, min_pt_cf = _img_quality(res, items)
    return (1 if rank == 2 else 0, mean_cf, len(res.get('points') or []), rank, neg_block, min_pt_cf)


def _extract_ocr_pil(image, page_no):
    fd, name = tempfile.mkstemp(prefix='xyocr_orient_', suffix='.png', dir=str(OUTPUT_DIR))
    os.close(fd)
    try:
        image.save(name, format='PNG')
        return _extract_ocr_path(name, page_no)
    finally:
        _cleanup(name)


def _quarter_turn(image, angle):
    from PIL import Image
    table = {90: Image.Transpose.ROTATE_90, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_270}
    return image.transpose(table[angle])


def _process_image(data, filename, mime, t_start):
    image = None
    exif_orientation = 1
    try:
        from PIL import Image as _PILOpenImage
        image = _PILOpenImage.open(io.BytesIO(data))
        image.load()
        image, exif_orientation = normalize_exif(image)
        if image.mode not in ('RGB', 'RGBA', 'L'): image = image.convert('RGB')
        width, height = image.size
        if exif_orientation != 1:
            buf = io.BytesIO(); image.save(buf, format='PNG'); data = buf.getvalue()
    except Exception:
        image = None
        exif_orientation = 1
        width, height = _image_size(data)
    ext = {
        'image/png': '.png', 'image/jpeg': '.jpg', 'image/jpg': '.jpg',
        'image/webp': '.webp', 'image/bmp': '.bmp', 'image/tiff': '.tif',
    }.get((mime or '').lower(), '')
    if not ext:
        if data[:8] == b'\x89PNG\r\n\x1a\n': ext = '.png'
        elif data[:3] == b'\xff\xd8\xff': ext = '.jpg'
        elif data[:6] in (b'GIF87a', b'GIF89a'): ext = '.gif'
        else: ext = '.png'
    if exif_orientation != 1: ext = '.png'
    fd, name = tempfile.mkstemp(prefix='xyocr_input_', suffix=ext, dir=str(OUTPUT_DIR))
    os.close(fd)
    page_issues = []; ocr_error = None
    try:
        Path(name).write_bytes(data)
        ocr_t0 = time.perf_counter()
        try:
            raw = _extract_ocr_path(name, 0)
        except Exception as exc:
            logger.exception('IMAGE_OCR_PAGE_FAILED page=0')
            raw = []; ocr_error = '%s: %s' % (type(exc).__name__, str(exc)[:500])
            _add_issue(page_issues, 'ocr_page_failed', '图像 OCR 识别失败（%s）。' % ocr_error, page=0, error=ocr_error)
        ocr_ms = int(round((time.perf_counter() - ocr_t0) * 1000))
    finally:
        _cleanup(name)
    pages_meta = [{'page': 0, 'label': 'IMAGE_OCR', 'route': 'image_ocr', 'pipeline': 'image_ocr', 'points_count': 0, 'render': {'width': width, 'height': height, 'source': 'input_image'}}]
    if ocr_error: pages_meta[0]['ocr_error'] = ocr_error
    logger.info('IMAGE_OCR page=0/0 source=screenshot width=%s height=%s', width, height)
    result = _finalize(raw, pages_meta, 1, filename, 'image', t_start, pre_issues=page_issues)
    result.setdefault('meta', {})['ocr_ms'] = ocr_ms
    # If the first screenshot OCR looks weak (blocking issue or low mean
    # confidence), retry once after a 2x LANCZOS upscale. Keep the better result.
    first_quality = _img_quality(result, raw)
    first_conf = first_quality[2]
    first_min_conf = first_quality[3]
    first_block = int((result.get('review_state') or {}).get('blocking_open_count') or 0)
    # A high mean can hide one weak coordinate cell. A parsed page with any
    # low-confidence point also gets the existing 2x recheck so a plausible
    # parse never suppresses the retry that corrects a marginal cell.
    if (first_block > 0 or first_conf < 0.90 or (result.get('points') and first_min_conf < 0.95)) and width and height and width * height <= 4000000:
        try:
            from PIL import Image as _PILImage
            im = _PILImage.open(io.BytesIO(data))
            im.load()
            if im.mode not in ('RGB', 'RGBA', 'L'): im = im.convert('RGB')
            up = im.resize((int(round(width * 2)), int(round(height * 2))), _PILImage.Resampling.LANCZOS)
            buf = io.BytesIO(); up.save(buf, format='PNG'); up_bytes = buf.getvalue()
            fd2, name2 = tempfile.mkstemp(prefix='xyocr_input_', suffix='.png', dir=str(OUTPUT_DIR)); os.close(fd2)
            try:
                Path(name2).write_bytes(up_bytes)
                up_t0 = time.perf_counter()
                try:
                    raw2 = _extract_ocr_path(name2, 0)
                except Exception as exc:
                    logger.exception('BLUR_UPSCALE_OCR_FAILED')
                    raw2 = []; up_err = '%s: %s' % (type(exc).__name__, str(exc)[:500])
                    up_issues = []
                    _add_issue(up_issues, 'ocr_page_failed', '图像放大后 OCR 识别失败（%s）。' % up_err, page=0, error=up_err)
                else:
                    up_issues = []
                up_ms = int(round((time.perf_counter() - up_t0) * 1000))
            finally:
                _cleanup(name2)
            pm2 = [{'page': 0, 'label': 'IMAGE_OCR', 'route': 'image_ocr', 'pipeline': 'image_ocr', 'points_count': 0,
                    'render': {'width': width * 2, 'height': height * 2, 'source': 'input_image', 'upscale': 2}}]
            up_result = _finalize(raw2, pm2, 1, filename, 'image', t_start, pre_issues=up_issues)
            up_result.setdefault('meta', {})['ocr_ms'] = up_ms
            first_rank = _img_quality(result, raw)
            up_rank = _img_quality(up_result, raw2)
            up_used = up_rank > first_rank
            info = {'attempted': True, 'factor': 2, 'before_confidence': round(first_conf, 4),
                    'before_status': (result.get('review_state') or {}).get('status'),
                    'after_confidence': round(up_rank[2], 4),
                    'before_min_confidence': round(first_min_conf, 4),
                    'after_min_confidence': round(up_rank[3], 4),
                    'after_status': (up_result.get('review_state') or {}).get('status'),
                    'used': bool(up_used)}
            if up_used:
                if result.get('meta', {}).get('ocr_ms') is not None:
                    up_result['meta']['ocr_ms'] = int(result['meta']['ocr_ms']) + int(up_ms)
                result = up_result
            result.setdefault('meta', {})['upscale'] = info
            logger.info('BLUR_UPSCALE %s', info)
        except Exception as exc:
            logger.warning('BLUR_UPSCALE_FAILED %s: %s', type(exc).__name__, str(exc)[:200])
    # Auto-recover page orientation after the ordinary pass (and upscale retry):
    # first try the three right-angle rotations, then a projection-based deskew.
    if (result.get('review_state') or {}).get('status') != 'ready' and image is not None:
        ori_t0 = time.perf_counter()
        try:
            base_im = image
            prev_ocr_ms = int((result.get('meta') or {}).get('ocr_ms') or 0)
            prev_upscale = (result.get('meta') or {}).get('upscale')
            best = {'score': _orientation_score(result, raw), 'result': result, 'raw': raw,
                    'image': base_im, 'rotation': 0, 'skew': 0.0}
            attempts = []
            for deg in (90, 180, 270):
                if best['score'][0]:
                    break
                try:
                    rot = _quarter_turn(base_im, deg)
                    raw2 = _extract_ocr_pil(rot, 0)
                    pm2 = [{'page': 0, 'label': 'IMAGE_OCR', 'route': 'image_ocr', 'pipeline': 'image_ocr', 'points_count': 0,
                            'render': {'width': rot.width, 'height': rot.height, 'source': 'input_image', 'orientation_rotation': deg}}]
                    res2 = _finalize(raw2, pm2, 1, filename, 'image', t_start)
                    sc2 = _orientation_score(res2, raw2)
                    attempts.append({'kind': 'rotation', 'angle_ccw_deg': deg,
                                     'status': (res2.get('review_state') or {}).get('status'),
                                     'points': len(res2.get('points') or []), 'confidence': round(sc2[1], 4)})
                    if sc2 > best['score']:
                        best = {'score': sc2, 'result': res2, 'raw': raw2, 'image': rot, 'rotation': deg, 'skew': 0.0}
                except Exception as exc:
                    logger.warning('ORIENTATION_ROTATION_FAILED angle=%s %s: %s', deg, type(exc).__name__, str(exc)[:200])
            if best['score'][0] == 0:
                angle = estimate_skew_angle(best['image'])
                if abs(angle) >= 0.5:
                    try:
                        deskewed = rotate_and_trim(best['image'], angle)
                        raw3 = _extract_ocr_pil(deskewed, 0)
                        pm3 = [{'page': 0, 'label': 'IMAGE_OCR', 'route': 'image_ocr', 'pipeline': 'image_ocr', 'points_count': 0,
                                'render': {'width': deskewed.width, 'height': deskewed.height, 'source': 'input_image', 'orientation_skew': angle}}]
                        res3 = _finalize(raw3, pm3, 1, filename, 'image', t_start)
                        sc3 = _orientation_score(res3, raw3)
                        attempts.append({'kind': 'skew', 'angle_ccw_deg': round(float(angle), 2),
                                         'status': (res3.get('review_state') or {}).get('status'),
                                         'points': len(res3.get('points') or []), 'confidence': round(sc3[1], 4)})
                        if sc3 > best['score']:
                            best = {'score': sc3, 'result': res3, 'raw': raw3, 'image': deskewed,
                                    'rotation': best['rotation'], 'skew': float(angle)}
                    except Exception as exc:
                        logger.warning('ORIENTATION_SKEW_FAILED angle=%s %s: %s', angle, type(exc).__name__, str(exc)[:200])
            used = best['result'] is not result
            orientation_ms = int(round((time.perf_counter() - ori_t0) * 1000))
            if used:
                result = best['result']
                result.setdefault('meta', {})['ocr_ms'] = prev_ocr_ms + orientation_ms
                if prev_upscale is not None:
                    result['meta'].setdefault('upscale', prev_upscale)
            result.setdefault('meta', {})['orientation_ms'] = orientation_ms
            info = {'attempted': True, 'used': bool(used), 'exif_orientation': exif_orientation,
                    'rotation_ccw_deg': int(best['rotation']) if used else 0,
                    'skew_ccw_deg': round(float(best['skew']), 2) if used else 0.0,
                    'attempts': attempts}
            result['meta']['orientation'] = info
            logger.info('ORIENTATION_RECOVERY %s', info)
        except Exception as exc:
            logger.warning('ORIENTATION_RECOVERY_FAILED %s: %s', type(exc).__name__, str(exc)[:200])
    elif exif_orientation != 1:
        result.setdefault('meta', {})['orientation'] = {'attempted': False, 'used': False,
                                                        'exif_orientation': exif_orientation,
                                                        'rotation_ccw_deg': 0, 'skew_ccw_deg': 0.0,
                                                        'attempts': []}
    return result


def _pdf_page_probe(raw_items, page_no, width, height, total, filename, t_start):
    pm = {'page': page_no, 'label': 'IMAGE_OCR', 'route': 'image_ocr', 'pipeline': 'image_ocr',
          'points_count': 0, 'render': {'dpi': OCR_DPI, 'width': width, 'height': height}}
    return _finalize(list(raw_items), [pm], total, filename, 'pdf', t_start)


def _recover_pdf_orientations(rendered, result, raw_items, pages_meta, filename, total, t_start, page_issues):
    """Retry only weak PDF pages after right-angle rotation or small skew correction."""
    from PIL import Image
    started = time.perf_counter()
    if (result.get('review_state') or {}).get('status') == 'ready':
        return result
    raw_by_page = {}
    for it in raw_items:
        raw_by_page.setdefault(it.get('page', 0), []).append(it)
    blocking_pages = {it.get('page') for it in (result.get('issues') or []) if it.get('blocking') and it.get('page') is not None}
    records = []
    changed = False
    for i, png, w, h in rendered:
        page_meta = next((p for p in pages_meta if p.get('page') == i), None)
        if page_meta is None:
            continue
        suspect = i in blocking_pages or (int(page_meta.get('points_count') or 0) == 0 and raw_by_page.get(i))
        if not suspect:
            continue
        try:
            im = Image.open(png); im.load(); im = im.convert('RGB')
        except Exception:
            continue
        old_raw = raw_by_page.get(i, [])
        try:
            base_res = _pdf_page_probe(old_raw, i, w, h, total, filename, t_start)
            best = {'score': _orientation_score(base_res, old_raw), 'raw': old_raw, 'image': im, 'rotation': 0, 'skew': 0.0}
            attempts = []
            for deg in (90, 180, 270):
                try:
                    rot = _quarter_turn(im, deg)
                    raw2 = _extract_ocr_pil(rot, i)
                    res2 = _pdf_page_probe(raw2, i, rot.width, rot.height, total, filename, t_start)
                    sc2 = _orientation_score(res2, raw2)
                    attempts.append({'kind': 'rotation', 'angle_ccw_deg': deg,
                                     'status': (res2.get('review_state') or {}).get('status'),
                                     'points': len(res2.get('points') or []), 'confidence': round(sc2[1], 4)})
                    if sc2 > best['score']:
                        best = {'score': sc2, 'raw': raw2, 'image': rot, 'rotation': deg, 'skew': 0.0}
                    if sc2[0]:
                        break
                except Exception as exc:
                    logger.warning('ORIENTATION_ROTATION_FAILED page=%s angle=%s %s: %s', i, deg, type(exc).__name__, str(exc)[:200])
            if best['score'][0] == 0:
                angle = estimate_skew_angle(best['image'])
                if abs(angle) >= 0.5:
                    try:
                        deskewed = rotate_and_trim(best['image'], angle)
                        raw3 = _extract_ocr_pil(deskewed, i)
                        res3 = _pdf_page_probe(raw3, i, deskewed.width, deskewed.height, total, filename, t_start)
                        sc3 = _orientation_score(res3, raw3)
                        attempts.append({'kind': 'skew', 'angle_ccw_deg': round(float(angle), 2),
                                         'status': (res3.get('review_state') or {}).get('status'),
                                         'points': len(res3.get('points') or []), 'confidence': round(sc3[1], 4)})
                        if sc3 > best['score']:
                            best = {'score': sc3, 'raw': raw3, 'image': deskewed,
                                    'rotation': best['rotation'], 'skew': float(angle)}
                    except Exception as exc:
                        logger.warning('ORIENTATION_SKEW_FAILED page=%s angle=%s %s: %s', i, angle, type(exc).__name__, str(exc)[:200])
            used = best['raw'] is not old_raw
            if used:
                raw_by_page[i] = best['raw']
                changed = True
            records.append({'page': i, 'attempted': True, 'used': bool(used),
                            'rotation_ccw_deg': int(best['rotation']) if used else 0,
                            'skew_ccw_deg': round(float(best['skew']), 2) if used else 0.0,
                            'attempts': attempts})
        except Exception as exc:
            logger.warning('ORIENTATION_PAGE_FAILED page=%s %s: %s', i, type(exc).__name__, str(exc)[:200])
    orientation_ms = int(round((time.perf_counter() - started) * 1000))
    if not changed:
        if records:
            result.setdefault('meta', {})['orientation_pages'] = records
            result['meta']['orientation_ms'] = orientation_ms
        return result
    new_raw = []
    for i, _png, _w, _h in rendered:
        new_raw.extend(raw_by_page.get(i, []))
    old_by_page = {p.get('page'): p for p in (result.get('pages') or [])}
    new_pages = [{'page': i, 'label': 'IMAGE_OCR', 'route': 'image_ocr', 'pipeline': 'image_ocr', 'points_count': 0,
                  'render': {'dpi': OCR_DPI, 'width': w, 'height': h}} for i, _png, w, h in rendered]
    for p in new_pages:
        oldp = old_by_page.get(p['page']) or {}
        if oldp.get('ocr_error'):
            p['ocr_error'] = oldp['ocr_error']
    new_result = _finalize(new_raw, new_pages, total, filename, 'pdf', t_start, pre_issues=page_issues)
    by_page = {r['page']: r for r in records}
    for p in new_pages:
        if p['page'] in by_page:
            p['orientation'] = by_page[p['page']]
    new_result['meta']['orientation_pages'] = records
    new_result['meta']['orientation_ms'] = orientation_ms
    logger.info('ORIENTATION_PDF_RECOVERY pages=%s', [r['page'] for r in records])
    return new_result


def _extract_boundary_table_parcels(raw_items, issues=None):
    '''Parse headed X/Y column tables, including boundary point tables.

    X/Y column windows come from the column headers and OCR geometry. The title,
    first-column label (点号/测站/...) and point-id shape are not prerequisites.
    Other numeric columns (elevation, construction A/B, edge length S(m), ...)
    are outside those windows and do not participate in row pairing. Joins
    continuation pages, removes duplicate points, and returns [] when no such
    layout is present. The source label stays boundary_table for compatibility.
    '''
    if not raw_items: return []
    pages = {}
    for it in raw_items: pages.setdefault(it.get('page', 0), []).append(it)
    all_rows = []
    page_list = []
    cross_overlap = 0
    coord_system = None
    declared_area_m2 = None
    for page in sorted(pages):
        items = pages[page]
        joined = ''.join(_norm_compare(it.get('raw_text', '')) for it in items)
        def _hcenter(names):
            xs = []
            for it in items:
                t = unicodedata.normalize('NFKC', str(it.get('raw_text', ''))).replace(' ', '').upper()
                if t in names:
                    c = _table_center(it.get('bbox'))
                    if c: xs.append(c[0])
            return sum(xs) / len(xs) if xs else None
        xheaders, yheaders = [], []
        for it in items:
            axis = _axis_header_kind(it.get('raw_text', ''))
            c = _table_center(it.get('bbox'))
            if not c: continue
            if axis == 'X': xheaders.append((c[0], c[1], it))
            elif axis == 'Y': yheaders.append((c[0], c[1], it))
        if not xheaders or not yheaders: continue
        xcol = sum(z[0] for z in xheaders) / len(xheaders)
        ycol = sum(z[0] for z in yheaders) / len(yheaders)
        header_bottom = max(float(z[2]['bbox'][3]) for z in xheaders + yheaders)
        # Geometry and column headers decide where to read; the table title and
        # the first-column label (点号/界址点/测站/...) are not prerequisites.
        # Any non-numeric label left of X is an id, including compound ids
        # such as Q-03-A. Extra numeric columns belong to other headers and are
        # outside the X/Y column windows, so their presence cannot reject a row.
        cand = []
        for it in items:
            c = _table_center(it.get('bbox'))
            if not c or c[0] >= xcol - 5 or c[1] <= header_bottom: continue
            t = re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(it.get('raw_text', '')))).strip(':：')
            if not t or _table_decimal(t) is not None: continue
            if re.fullmatch(r'[A-Za-z\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff._/\-]{0,23}', t):
                cand.append([c[1], t, it, False])
            elif re.fullmatch(r'\d{1,6}', t):
                # A purely numeric id is valid (for example 20 or 32); it is
                # also what remains when OCR loses the alphabetic prefix.
                cand.append([c[1], t, it, False])
            else:
                m = re.fullmatch(r'\d{1,2}([A-Za-z\u4e00-\u9fff]{1,4})(\d{1,3})', t)
                if m: cand.append([c[1], m.group(1) + m.group(2), it, True])
        # OCR can turn the leading Z of a point id into a digit (ZJ73 -> 2J73).
        # Recover the dominant alphabetic prefix for those leading-digit rows only.
        pref = Counter()
        for q in cand:
            if not q[3]:
                mm = re.match(r'^([^\d]+)', q[1])
                if mm: pref[mm.group(1)] += 1
        modal_prefix = pref.most_common(1)[0][0] if pref else ''
        fixed = []
        for cy, pid, it, lead_digit in cand:
            if lead_digit and modal_prefix and not pid.startswith(modal_prefix):
                alpha = re.match(r'^[^\d]+', pid).group(0)
                digits = re.search(r'\d+$', pid).group(0)
                if modal_prefix.endswith(alpha): pid = modal_prefix + digits
            fixed.append((cy, pid, it))
        cand = fixed
        cand.sort(key=lambda q: q[0])
        # Recover a dropped/unreadable alphabetic id prefix only when replacing
        # its equal-width leading digit yields a consecutive suffix after the
        # preceding simple id in the same column.
        repaired = []
        prev_simple = ''
        for cy, pid, it in cand:
            if pid.isdigit() and prev_simple:
                mm = re.fullmatch(r'([A-Za-z\u4e00-\u9fff]+)(\d+)', prev_simple)
                if mm and len(pid) == len(prev_simple):
                    guess = mm.group(1) + pid[1:]
                    if abs(int(guess[len(mm.group(1)):]) - int(mm.group(2))) == 1:
                        logger.info('POINT_ID_REPAIR raw=%s repaired=%s', pid, guess)
                        pid = guess
            if re.fullmatch(r'[A-Za-z\u4e00-\u9fff]+\d+', pid):
                prev_simple = pid
            repaired.append((cy, pid, it))
        cand = repaired
        id_ys = sorted(float(q[0]) for q in cand)
        row_gaps = [id_ys[i + 1] - id_ys[i] for i in range(len(id_ys) - 1) if id_ys[i + 1] > id_ys[i]]
        row_tol = min(40.0, sorted(row_gaps)[len(row_gaps) // 2] * 0.45) if row_gaps else 40.0
        scol = _hcenter({'S(M)', 'S(米)', 'S'})
        anchors = sorted(v for v in (xcol, ycol, scol) if v is not None)
        col_gaps = [anchors[i + 1] - anchors[i] for i in range(len(anchors) - 1) if anchors[i + 1] > anchors[i]]
        col_tol = min(120.0, min(col_gaps) * 0.45) if col_gaps else 120.0
        page_rows = []
        trial_issues = []
        for cy, pt_id, idit in cand:
            xcells = [z for z in items if abs(_table_center(z['bbox'])[1] - cy) <= row_tol and abs(_table_center(z['bbox'])[0] - xcol) <= col_tol and _table_decimal(z.get('raw_text', '')) is not None]
            ycells = [z for z in items if abs(_table_center(z['bbox'])[1] - cy) <= row_tol and abs(_table_center(z['bbox'])[0] - ycol) <= col_tol and _table_decimal(z.get('raw_text', '')) is not None]
            if len(xcells) != 1 or len(ycells) != 1:
                logger.warning('BOUNDARY_ROW_SKIP page=%s point=%s xcells=%d ycells=%d', page, pt_id, len(xcells), len(ycells))
                _add_issue(trial_issues, 'boundary_row_unreadable', '第%d页界址点 %s 的 X/Y 未成对识别（X列%d个，Y列%d个）。' % (page + 1, pt_id, len(xcells), len(ycells)), page=page, point_id=pt_id, xcells=len(xcells), ycells=len(ycells))
                continue
            x = float(_table_decimal(xcells[0]['raw_text'])); y = float(_table_decimal(ycells[0]['raw_text']))
            boxes = [q.get('bbox') for q in (idit, xcells[0], ycells[0]) if q.get('bbox')]
            merged_box = [min(float(b[0]) for b in boxes), min(float(b[1]) for b in boxes), max(float(b[2]) for b in boxes), max(float(b[3]) for b in boxes)] if boxes else None
            confs = [q.get('confidence') for q in (idit, xcells[0], ycells[0]) if isinstance(q.get('confidence'), (int, float))]
            page_rows.append({'point_id': pt_id, 'x': round(x, 6), 'y': round(y, 6), 'converted_x': None, 'converted_y': None, 'bbox': merged_box, 'confidence': round(sum(confs) / len(confs), 6) if confs else None, 'raw_text': ' '.join([pt_id, xcells[0]['raw_text'], ycells[0]['raw_text']]), 'page': page})
        if page_rows:
            issues.extend(trial_issues)
        else:
            issues.extend(trial_issues)
            continue
        m = re.search(r'\(([^()]{1,30}坐标系)\)', joined)
        if m and not coord_system: coord_system = m.group(1)
        if all_rows:
            ov = _suffix_prefix_overlap(all_rows, page_rows)
            if ov: cross_overlap += ov; logger.info('BOUNDARY_OVERLAP page=%s overlap=%d', page, ov)
            all_rows.extend(page_rows[ov:])
        else:
            all_rows.extend(page_rows)
        page_list.append(page)
    if not all_rows:
        return []
    alljoined = ''.join(_norm_compare(it.get('raw_text', '')) for it in raw_items)
    am = re.search(r'宗地面积:?([0-9]+(?:\.[0-9]+)?)平方米', alljoined)
    if am:
        try: declared_area_m2 = float(am.group(1))
        except Exception: pass
    all_rows, adjacent, closing = _dedupe_parcel_rows(all_rows)
    # A skipped row is already repaired when a later page has the same point_id with complete X/Y.
    for it in issues:
        if it.get('kind') != 'boundary_row_unreadable' or not it.get('point_id'): continue
        if it.get('status') in ('resolved', 'waived'): continue
        ip = it.get('page')
        for row in all_rows:
            if row.get('point_id') == it.get('point_id') and (ip is None or row.get('page', -1) > ip):
                it['status'] = 'resolved'
                it['resolved_by'] = 'later_page_same_point_id'
                it['resolved_by_page'] = row.get('page')
                it['message'] = str(it.get('message') or '').rstrip('。') + '；已由第%d页同点号的完整 X/Y 补齐。' % (row.get('page', 0) + 1)
                logger.info('BOUNDARY_ROW_RECOVERED point=%s from_page=%s to_page=%s', it.get('point_id'), ip, row.get('page'))
                break
    dedupe_counts = {'cross_page_overlap': cross_overlap, 'adjacent': adjacent, 'closing': closing}
    dedupe_counts['total'] = sum(int(v) for v in dedupe_counts.values())
    if len(all_rows) < 3:
        _add_issue(issues, 'boundary_too_few_points', '界址点及面积成果表只解析出 %d 个点（至少需要 3 个才能闭合）。' % len(all_rows), page=page_list[0] if page_list else None)
        return []
    roles = ['start'] + ['continue'] * (len(page_list) - 1)
    logger.info('BOUNDARY_TABLE_PARCEL points=%d pages=%s dedupe=%s', len(all_rows), page_list, dedupe_counts)
    p = {'order': 1, 'id': 'parcel_01', 'name': '宗地红线', 'page': page_list[0], 'pages': page_list, 'page_roles': roles, 'source': 'boundary_table', 'coordinate_system': coord_system, 'converted_coordinate_system': None, 'closed': True, 'rows': all_rows, 'duplicates_removed': dedupe_counts['total'], 'dedupe_counts': dedupe_counts}
    if declared_area_m2 is not None: p['declared_area_m2'] = declared_area_m2
    return [p]




_MEASURED_ID_RE = re.compile(r'^[A-Za-z\u4e00-\u9fff]{0,4}\d{1,3}$')


def _split_measured_xy(text):
    """Split a measured-table X/Y cell pair (OCR may join the two numbers)."""
    norm = unicodedata.normalize('NFKC', str(text or '')).strip()
    nums = re.findall(r'[+-]?\d+\.\d+', norm)
    if len(nums) == 2:
        return float(nums[0]), float(nums[1])
    compact = re.sub(r'\s+', '', norm)
    cands = []
    for i in range(1, len(compact)):
        a, b = compact[:i], compact[i:]
        if not re.fullmatch(r'[+-]?\d+\.\d+', a) or not re.fullmatch(r'[+-]?\d+\.\d+', b):
            continue
        ai = a.split('.')[0].lstrip('+-'); bi = b.split('.')[0].lstrip('+-')
        if len(ai) < 4 or len(bi) < 4: continue
        cands.append((min(len(ai), len(bi)), -abs(len(a.split('.')[1]) - 3), float(a), float(b)))
    if not cands: return None
    cands.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return cands[0][2], cands[0][3]


def _extract_measured_table_parcels(raw_items, issues=None):
    """Parse 《实测成果表》 pages (点号 + X + Y + D columns), one parcel per page.

    Unlike a coordinate conversion table there is no 序号 group column.
    OCR may merge the X and Y numbers into one text box, so split them by a
    best-fit numeric boundary. These pages often duplicate the later conversion
    table; keep both candidates for the orchestration/review layer to resolve.
    """
    if not raw_items: return []
    pages = {}
    for it in raw_items: pages.setdefault(it.get('page', 0), []).append(it)
    out = []
    for page in sorted(pages):
        items = pages[page]
        joined = ''.join(_norm_compare(it.get('raw_text', '')) for it in items)
        hx = []; hy = []
        for it in items:
            c = _table_center(it.get('bbox'))
            if not c: continue
            ax = _axis_header_kind(it.get('raw_text', ''))
            if ax == 'X': hx.append(c[1])
            elif ax == 'Y': hy.append(c[1])
        if not hx or not hy: continue
        header_y = min(hx + hy)
        rows = []
        for it in items:
            c = _table_center(it.get('bbox'))
            if not c or c[1] <= header_y + 15: continue
            xy = _split_measured_xy(it.get('raw_text', ''))
            if xy is None: continue
            ids = []
            for q in items:
                qc = _table_center(q.get('bbox'))
                if not qc or abs(qc[1] - c[1]) > 35 or qc[0] >= c[0]: continue
                qt = re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(q.get('raw_text', '')))).strip(':：')
                if _MEASURED_ID_RE.fullmatch(qt): ids.append((abs(qc[1] - c[1]), -qc[0], qt, q))
            if not ids: continue
            ids.sort(key=lambda z: (z[0], z[1]))
            pt_id = ids[0][2]
            boxes = [it.get('bbox')] + ([ids[0][3].get('bbox')] if ids[0][3].get('bbox') else [])
            merged_box = [min(float(b[0]) for b in boxes), min(float(b[1]) for b in boxes), max(float(b[2]) for b in boxes), max(float(b[3]) for b in boxes)] if boxes else None
            confs = [q.get('confidence') for q in (it, ids[0][3]) if isinstance(q.get('confidence'), (int, float))]
            rows.append({'point_id': pt_id, 'x': round(xy[0], 6), 'y': round(xy[1], 6),
                         'converted_x': None, 'converted_y': None, 'bbox': merged_box,
                         'confidence': round(sum(confs) / len(confs), 6) if confs else None,
                         'raw_text': pt_id + ' ' + str(it.get('raw_text', '')), 'page': page})
        if not rows: continue
        rows, adjacent, closing = _dedupe_parcel_rows(rows)
        if len(rows) < 3:
            _add_issue(issues, 'measured_table_too_few_points', '第%d页实测成果表只解析出 %d 个有效点。' % (page + 1, len(rows)), page=page)
            continue
        top = [it for it in items if (_table_center(it.get('bbox')) or (0, header_y))[1] < header_y]
        top.sort(key=lambda it: (_table_center(it.get('bbox')) or (0, 0))[1])
        name = ''
        for it in top:
            s = str(it.get('raw_text', '')).strip().rstrip(':：')
            if '范围' in s and '小计' not in s:
                name = re.sub(r'\s+', '', s); break
        area_mu = None
        for it in top:
            m = re.search(r'(\d+(?:\.\d+)?)\s*亩', unicodedata.normalize('NFKC', str(it.get('raw_text', ''))))
            if m:
                try: area_mu = float(m.group(1))
                except Exception: pass
                break
        dd = {'cross_page_overlap': 0, 'adjacent': adjacent, 'closing': closing}
        dd['total'] = sum(dd.values())
        p = {'order': len(out) + 1, 'id': 'parcel_%02d' % (len(out) + 1),
             'name': name or '实测成果表_%d' % (page + 1), 'page': page, 'pages': [page],
             'page_roles': ['start'], 'source': 'measured_table', 'coordinate_system': None,
             'converted_coordinate_system': None, 'closed': True, 'rows': rows,
             'duplicates_removed': dd['total'], 'dedupe_counts': dd}
        if area_mu is not None: p['declared_area_m2'] = round(area_mu * 666.6666667, 2)
        out.append(p)
        logger.info('MEASURED_TABLE page=%s points=%d name=%s dedupe=%s', page, len(rows), p['name'], dd)
    return out



_MAP_LABEL_RE = re.compile(r'([A-Za-z])[_-]?\s*(\d{1,3})\s*[,:：]?\s*X\s*=', re.IGNORECASE)


def _extract_map_annotation_parcels(raw_items, issues=None):
    """Fallback for a 宗地图 with point-id X=... Y=... labels beside each vertex.

    Synthetic/real map annotations may be read by OCR in geometric order instead of
    point-id order. Group by the point-id letter prefix (a prefix per parcel in the
    annotated-map convention), sort by numeric suffix, then reuse dedupe/area logic.
    """
    if not raw_items: return []
    joined = ''.join(_norm_compare(it.get('raw_text', '')) for it in raw_items)
    buckets = {}
    for it in raw_items:
        text = unicodedata.normalize('NFKC', str(it.get('raw_text', ''))).strip()
        if not text: continue
        mm = _MAP_LABEL_RE.search(text)
        if not mm: continue
        matches, _norm = parse_coordinates(text)
        if not matches: continue
        chosen = None
        for mt in matches:
            if mt[0] >= mm.end() - 2:
                chosen = mt; break
        if chosen is None: chosen = matches[0]
        prefix = mm.group(1).upper(); seq = int(mm.group(2))
        pt_id = prefix + str(seq)
        buckets.setdefault(prefix, []).append({
            'point_id': pt_id, 'x': round(float(chosen[2]), 6), 'y': round(float(chosen[3]), 6),
            'converted_x': None, 'converted_y': None, 'bbox': it.get('bbox'),
            'confidence': it.get('confidence'), 'raw_text': text, 'page': it.get('page', 0), '_seq': seq,
        })
    if not buckets: return []
    coord_system = '2000国家大地坐标系' if ('2000' in joined and '坐标系' in joined) else None
    parcels = []
    for prefix in sorted(buckets):
        rows = sorted(buckets[prefix], key=lambda r: (r['_seq'], r['page']))
        _repair_map_decimal_loss(rows)
        seqs = sorted({r['_seq'] for r in rows})
        for r in rows: r.pop('_seq', None)
        rows, adjacent, closing = _dedupe_parcel_rows(rows)
        pages = sorted(set(r['page'] for r in rows))
        if seqs:
            missing_seqs = [n for n in range(min(seqs), max(seqs) + 1) if n not in seqs]
            for n in missing_seqs:
                _add_issue(issues, 'map_missing_point', '宗地图点号缺号：%s%s 未识别到；请核对原图并补录该点。' % (prefix, n), page=None, point_id=prefix + str(n), parcel_hint='宗地' + prefix, pages=pages, missing_seq=n)
        if len(rows) < 3:
            _add_issue(issues, 'map_parcel_too_few_points', '宗地图宗地%s只解析出 %d 个点（至少需要 3 个）。' % (prefix, len(rows)), page=pages[0] if pages else None, parcel_hint='宗地' + prefix)
            continue
        roles = ['start'] + ['continue'] * (len(pages) - 1)
        dd = {'cross_page_overlap': 0, 'adjacent': adjacent, 'closing': closing}
        dd['total'] = sum(dd.values())
        order = len(parcels) + 1
        parcels.append({'order': order, 'id': 'parcel_%02d' % order, 'name': '宗地' + prefix,
                        'page': pages[0], 'pages': pages, 'page_roles': roles,
                        'source': 'map_annotation', 'coordinate_system': coord_system,
                        'converted_coordinate_system': None, 'closed': True, 'rows': rows,
                        'duplicates_removed': dd['total'], 'dedupe_counts': dd})
        logger.info('MAP_PARCEL name=%s points=%d pages=%s dedupe=%s', '宗地' + prefix, len(rows), pages, dd)
    return parcels


def _repair_map_decimal_loss(rows):
    """Conservatively repair a decimal point dropped by OCR on map labels.

    Only an integer-looking axis value with more digits than the median
    integer-digit count of the other rows on the same axis is scaled down
    by a power of ten. The scaled value must also fall inside the observed
    range of that axis, which rejects boundary-digit false positives. Values
    that already carry decimals are left untouched.
    """
    fixed = 0
    for axis in ('x', 'y'):
        decimal_rows = [r for r in rows if isinstance(r.get(axis), (int, float))
                        and float(r[axis]) != int(float(r[axis]))]
        if len(decimal_rows) < 2:
            continue
        counts = sorted(len(str(abs(int(float(r[axis]))))) for r in decimal_rows)
        typical = counts[len(counts) // 2]
        if typical < 4:
            continue
        lo = min(float(r[axis]) for r in decimal_rows)
        hi = max(float(r[axis]) for r in decimal_rows)
        for r in rows:
            try:
                v = float(r.get(axis) or 0)
            except Exception:
                continue
            if v == int(v) and v != 0:
                extra = len(str(abs(int(v)))) - typical
                if 1 <= extra <= 3:
                    candidate = v / (10 ** extra)
                    if lo <= candidate <= hi:
                        r[axis] = round(candidate, 6)
                        fixed += 1
    if fixed:
        logger.info('MAP_DECIMAL_REPAIR rows=%d fields=%d', len(rows), fixed)
    return fixed


def _coordinate_page_evidence(items):
    """Cheap structure hints for a user-facing unparsed-page warning (never a parse gate)."""
    axes = set(); numeric = 0; large = 0; pairs = 0
    for it in items:
        t = it.get('raw_text', '')
        ax = _axis_header_kind(t)
        if ax: axes.add(ax)
        d = _table_decimal(t)
        if d is not None:
            numeric += 1
            try:
                if abs(float(d)) >= 1000: large += 1
            except Exception: pass
        if parse_coordinates(t)[0]: pairs += 1
    joined = ''.join(_norm_compare(it.get('raw_text', '')) for it in items)
    words = [w for w in ('界址点', '成果表', '坐标', '坐标表', '红线', '宗地图', '测量', '测绘', '点号', '点名', '序号') if w in joined]
    return {'coordinate_like': bool(pairs or axes >= {'X', 'Y'} or (large >= 4 and words) or large >= 6), 'xy_headers': sorted(axes), 'decimal_tokens': numeric, 'large_decimal_tokens': large, 'coordinate_pairs': pairs, 'keywords': words[:6]}


def _finalize(raw_items, pages_meta, total, filename, input_type, t_start, pre_issues=None):
    for i, raw in enumerate(raw_items, 1):
        raw['raw_item_id'] = 'ri_%04d' % i
        m = list(parse_coordinates(raw.get('raw_text', ''))[0])
        # Store match summaries in raw_items so unmatched text is retained too.
        raw['matched'] = bool(m)
        raw['matches'] = [{'x': a[2], 'y': a[3]} for a in m]
    counts = Counter()
    points = []
    order = 0
    parcels = []
    table_parcels = []
    issues = list(pre_issues or [])
    try:
        table_parcels = _extract_conversion_parcels(raw_items, issues)
    except Exception as exc:
        logger.exception('PARCEL_PARSE_FAILED type=%s', type(exc).__name__)
        table_parcels = []
    if not table_parcels:
        # Fallback 1: boundary-point table with separate X/Y columns (no comma/equals pairs).
        try:
            table_parcels = _extract_boundary_table_parcels(raw_items, issues)
        except Exception as exc:
            logger.exception('BOUNDARY_PARSE_FAILED type=%s', type(exc).__name__)
            table_parcels = []
    if not table_parcels:
        # Fallback 2: 宗地图 labels beside vertices (point-id prefix groups parcels).
        try:
            table_parcels = _extract_map_annotation_parcels(raw_items, issues)
        except Exception as exc:
            logger.exception('MAP_PARSE_FAILED type=%s', type(exc).__name__)
            table_parcels = []
    measured_parcels = []
    try:
        measured_parcels = _extract_measured_table_parcels(raw_items, issues)
    except Exception as exc:
        logger.exception('MEASURED_PARSE_FAILED type=%s', type(exc).__name__)
    earlier_table = list(table_parcels)
    if measured_parcels:
        table_parcels = earlier_table + measured_parcels
    if table_parcels:
        for i, p in enumerate(table_parcels, 1):
            p['order'] = i
            p['id'] = 'parcel_%02d' % i
    if measured_parcels and earlier_table:
        def _coord_key(p):
            return frozenset((round(float(r.get('x')), 6), round(float(r.get('y')), 6)) for r in (p.get('rows') or []))
        known = {_coord_key(p): p for p in earlier_table}
        for m in measured_parcels:
            hit = known.get(_coord_key(m))
            if hit is not None:
                hit['duplicate_of'] = m['id']
                m['duplicate_of'] = hit['id']
                if str(hit.get('name') or '').startswith('parcel_'):
                    hit['name'] = m.get('name') or hit['name']
                _add_issue(issues, 'duplicate_parcel_candidate', '第%d页《实测成果表》与 %s 的坐标完全一致（%d 点），两份来源均已保留供确认。' % (int(m.get('page') or 0) + 1, hit['id'], len(m.get('rows') or [])), page=m.get('page'), blocking=False, duplicate_of=hit['id'], parcel_id=m['id'])

    if table_parcels:
        for p in table_parcels:
            point_orders = []
            for pi, rp in enumerate(p['rows'], 1):
                order += 1
                point_orders.append(order)
                counts[rp.get('page', p['page'])] += 1
                points.append({
                    'id': 'pt_%04d' % order,
                    'page': rp.get('page', p['page']),
                    'order': order,
                    'parcel_id': p['id'],
                    'parcel_name': p['name'],
                    'parcel_order': pi,
                    'point_id': rp['point_id'],
                    'raw_text': rp['raw_text'],
                    'x': rp['x'],
                    'y': rp['y'],
                    'converted_x': rp['converted_x'],
                    'converted_y': rp['converted_y'],
                    'bbox': rp['bbox'],
                    'source': p['source'],
                    'confidence': rp['confidence'],
                })
            xy = [(float(r['x']), float(r['y'])) for r in p['rows']]
            twice_area = abs(sum(xy[i][0] * xy[(i + 1) % len(xy)][1] - xy[(i + 1) % len(xy)][0] * xy[i][1] for i in range(len(xy))))
            area_m2 = round(twice_area / 2.0, 2)
            par = {'id': p['id'], 'order': p['order'], 'name': p['name'], 'page': p['page'], 'source': p['source'], 'coordinate_system': p.get('coordinate_system'), 'converted_coordinate_system': p.get('converted_coordinate_system'), 'closed': True, 'point_count': len(point_orders), 'point_orders': point_orders, 'point_ids': [r['point_id'] for r in p['rows']], 'area_m2': area_m2, 'area_mu': round(area_m2 / 666.6666667, 3), 'pages': p.get('pages', [p['page']]), 'page_roles': p.get('page_roles', ['start']), 'duplicates_removed': p.get('duplicates_removed', 0), 'dedupe_counts': p.get('dedupe_counts', {})}
            if p.get('declared_area_m2') is not None:
                par['declared_area_m2'] = p['declared_area_m2']; par['area_delta_m2'] = round(area_m2 - p['declared_area_m2'], 2)
            if p.get('duplicate_of'):
                par['duplicate_of'] = p['duplicate_of']
            if p.get('incomplete'):
                par['incomplete'] = True; par['missing_seqs'] = p.get('missing_seqs') or []
            parcels.append(par)
    else:
        for raw in raw_items:
            matches, norm = parse_coordinates(raw.get('raw_text', ''))
            for start, end, x, y in matches:
                order += 1
                counts[raw.get('page', 0)] += 1
                points.append({
                    'id': 'pt_%04d' % order,
                    'page': raw.get('page', 0),
                    'order': order,
                    'raw_text': norm[start:end].strip(),
                    'x': round(x, 6),
                    'y': round(y, 6),
                    'bbox': raw.get('bbox'),
                    'source': raw.get('source'),
                    'confidence': raw.get('confidence'),
                })
    if not points:
        _add_issue(issues, 'no_coordinates_recognized', '未从本文件识别到任何坐标点；请检查清晰度、遮挡或源文件。')
    else:
        for par in parcels:
            if int(par.get('point_count') or 0) < 3:
                _add_issue(issues, 'parcel_too_few_points', '%s 只有 %s 个点；闭合宗地至少需要 3 个点。' % (par.get('name') or par.get('id'), par.get('point_count') or 0), page=par.get('page'), parcel_id=par.get('id'), point_count=par.get('point_count'))
        point_pages = {p.get('page') for p in points}
        if len(pages_meta) > 1:
            for pm in pages_meta:
                if pm['page'] not in point_pages:
                    _add_issue(issues, 'page_without_points', '第%d页没有解析出任何坐标点（该页可能只有说明/图签，或该页识别失败，请确认）。' % (pm['page'] + 1), page=pm['page'], blocking=False)
    for pm in pages_meta:
        pm['points_count'] = int(counts.get(pm['page'], 0))
    _by_page = {}
    for it in raw_items: _by_page.setdefault(it.get('page', 0), []).append(it)
    for pm in pages_meta:
        if int(pm.get('points_count') or 0) > 0: continue
        ev = _coordinate_page_evidence(_by_page.get(pm.get('page', 0), []))
        if ev.get('coordinate_like'):
            _add_issue(issues, 'coordinate_like_page_unparsed', '第%d页有坐标数据迹象（X/Y表头=%s，大数项=%d，坐标对=%d），但暂未解析出坐标点；请核对原图或补充更正。' % (pm.get('page', 0) + 1, '/'.join(ev['xy_headers']) or '无', ev['large_decimal_tokens'], ev['coordinate_pairs']), page=pm.get('page'), evidence=ev)
    page_index = []
    for pm in pages_meta:
        hits = [p for p in parcels if pm['page'] in (p.get('pages') or [p.get('page', 0)])]
        if hits:
            page_index.append({'page': pm['page'], 'parcel_ids': [p.get('id') for p in hits], 'roles': {str(p.get('id')): ('start' if pm['page'] == (p.get('pages') or [p.get('page')])[0] else 'continue') for p in hits}})
    elapsed_ms = int(round((time.perf_counter() - t_start) * 1000))
    result = {
        'schema_version': '1.0',
        'file': filename,
        'created_at': datetime.now().astimezone().isoformat(timespec='seconds'),
        'input_type': input_type,
        'pages_total': total,
        'points': points,
        'parcels': parcels,
        'page_index': page_index,
        'raw_items': raw_items,
        'pages': pages_meta,
        'meta': {
            'elapsed_ms': elapsed_ms,
            'engine': ENGINE_NAME,
            'ocr_version': OCR_VERSION,
            'ocr_engine': OCR_ENGINE_NAME,
            'ocr_engine_version': OCR_ENGINE_VERSION,
            'cpu_only': True,
            'cpu_threads': CPU_THREADS,
            'ocr_dpi': OCR_DPI,
            'ocr_pipeline': IMAGE_PIPELINE,
            'ocr_det_model': OCR_DET_MODEL,
            'ocr_rec_model': OCR_REC_MODEL,
            'ocr_det_limit_side_len': OCR_DET_LIMIT_SIDE_LEN,
            'ocr_det_limit_type': OCR_DET_LIMIT_TYPE,
            'ocr_rec_batch_size': OCR_REC_BATCH_SIZE,
            'parcel_count': len(parcels),
            'duplicates_removed_total': sum(int(p.get('duplicates_removed') or 0) for p in parcels),
            'parser_version': PARSER_VERSION,
            'parser_strategy': 'boundary_table' if any(p.get('source') == 'boundary_table' for p in parcels) else ('conversion_table' if table_parcels else 'generic_coordinate_pairs'),
            'parser_sources': sorted({p.get('source') for p in parcels if p.get('source')}),
        },
    }
    for i, it in enumerate(issues, 1):
        it['id'] = 'issue_%04d' % i
        it.setdefault('status', 'open')
    open_issues = [it for it in issues if it.get('status') not in ('resolved', 'waived')]
    blocking_open = [it for it in open_issues if it.get('blocking')]
    result['revision'] = 0
    result['issues'] = issues
    result['review_state'] = {'status': 'needs_correction' if blocking_open else ('needs_review' if open_issues else 'ready'), 'issue_count': len(issues), 'open_issue_count': len(open_issues), 'blocking_open_count': len(blocking_open), 'revision': 0}
    return result


def _sanitize_stem(name):
    p = Path(str(name or 'upload')).name
    stem = p.rsplit('.', 1)[0] if '.' in p else p
    stem = re.sub(r'[^\w.-]+', '_', unicodedata.normalize('NFKC', stem), flags=re.UNICODE).strip('._-')
    return stem[:32].rstrip('._-') or 'upload'


def _save_document(doc):
    now = datetime.now()
    raw_base = str(doc.get('artifact_base') or '').strip()
    if not raw_base:
        safe = _sanitize_stem(doc.get('file'))
        raw_base = now.strftime('%Y%m%d-%H%M%S') + '-' + (str(doc.get('input_sha256') or '')[:8].lower() or 'nohash') + '-' + safe
    raw_base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', raw_base).strip(' .') or now.strftime('%Y%m%d-%H%M%S')
    candidate = OUTPUT_DIR / (raw_base + '.json')
    n = 2
    while candidate.exists():
        candidate = OUTPUT_DIR / (raw_base + '-' + str(n) + '.json')
        n += 1
    doc['artifact_base'] = candidate.stem
    payload = json.dumps(doc, ensure_ascii=False, indent=2, default=_json_default)
    candidate.write_text(payload + '\n', encoding='utf-8', newline='\n')
    latest = OUTPUT_DIR / 'latest.json'
    tmp = OUTPUT_DIR / ('.latest.' + str(os.getpid()) + '.tmp')
    tmp.write_text(payload + '\n', encoding='utf-8', newline='\n')
    os.replace(str(tmp), str(latest))
    return candidate


def _json_default(o):
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, Path):
        return str(o)
    return str(o)


def _process_ocr_payload(body):
    t_start = time.perf_counter()
    if not isinstance(body, dict):
        return {'ok': False, 'error': 'request body must be a JSON object', 'hint': 'Use the ocr_call.py client.'}
    b64 = body.get('data_base64')
    if not isinstance(b64, str) or not b64:
        return {'ok': False, 'error': 'data_base64 is required', 'hint': 'Use the ocr_call.py client.'}
    try:
        data = base64.b64decode(b64, validate=False)
    except Exception as exc:
        return {'ok': False, 'error': 'invalid base64: ' + str(exc), 'hint': 'Use the ocr_call.py client.'}
    if not data:
        return {'ok': False, 'error': 'empty media payload', 'hint': 'Send a non-empty PDF or image.'}
    filename = Path(str(body.get('filename') or 'upload')).name
    mime = str(body.get('mime') or '').lower()
    sha256 = hashlib.sha256(data).hexdigest()
    is_pdf = data[:4] == b'%PDF' or mime == 'application/pdf' or filename.lower().endswith('.pdf')
    selected_pages = body.get('pages')
    if selected_pages is not None and not isinstance(selected_pages, list):
        return {'ok': False, 'error': 'pages must be a JSON array of 0-based page indices', 'hint': 'Or call ocr_call.py --page N (1-based).'}
    logger.info('OCR_REQUEST bytes=%d filename=%s mime=%s sha256=%s pages=%s', len(data), filename, mime, sha256[:16], selected_pages)
    if is_pdf:
        if not data.startswith(b'%PDF'):
            return {'ok': False, 'error': 'payload is not a valid PDF', 'hint': 'Re-export the PDF and retry.'}
        if not mime: mime = 'application/pdf'
        doc = _process_pdf(data, filename, t_start, selected_pages)
    else:
        if not (mime.startswith('image/') or data[:8] == b'\x89PNG\r\n\x1a\n' or data[:3] == b'\xff\xd8\xff'):
            return {'ok': False, 'error': 'unsupported input type', 'hint': 'Send a PDF or a raster screenshot (PNG/JPEG/WEBP/BMP/TIFF/GIF).'}
        doc = _process_image(data, filename, mime, t_start)
    doc['input_sha256'] = sha256
    doc.setdefault('meta', {})['input_sha256'] = sha256
    doc['meta']['input_bytes'] = len(data)
    ab = body.get('artifact_base')
    if isinstance(ab, str) and ab.strip(): doc['artifact_base'] = ab.strip()
    saved = _save_document(doc)
    pages = doc.get('pages', [])
    points = doc.get('points', [])
    hit_pages = sum(1 for p in pages if p.get('points_count', 0) > 0)
    summary = '识别到 %d 个坐标点，分布在 %d 页' % (len(points), hit_pages)
    logger.info('SAVED file=%s points=%d hit_pages=%d elapsed_ms=%s rss_mb=%s', saved.name, len(points), hit_pages, doc.get('meta', {}).get('elapsed_ms'), _rss_mb())
    return {'ok': True, 'saved_to': str(saved), 'summary': summary, 'points_count': len(points), 'pages': [{'page': p.get('page'), 'route': p.get('route'), 'points_count': p.get('points_count', 0)} for p in pages]}
