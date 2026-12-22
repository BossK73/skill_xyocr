#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate a deterministic, fully synthetic (de-identified) matrix for xyocr.

Dimensions covered
  file_type          : pdf | image
  parcel_case        : single | multi (2 parcels)
  page_span          : 1 | 2 | 3 pages per parcel (images: 1 only)
  coordinate_style   : table (coordinate conversion table, X/Y columns) | map (labels next to vertices)
                         | aux_table (headed X/Y columns with extra numeric columns)
                         | area_table (地块面积及界址点坐标成果表: 纵/横坐标 + 距离列)
  pdf_data_form      : native (vector text) | raster (page-sized image); n/a for image files
  stamp_style        : none | red_overlap | gray_overlap | red_translucent | gray_translucent

All document bytes, coordinates, names and areas are artificial. No real parcel data is read.
"""
from __future__ import annotations
import hashlib
import io
import json
import math
import random
import re
from datetime import datetime
from pathlib import Path

import pymupdf as fitz
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TESTS = ROOT / 'tests'
FILES = TESTS / 'files'
TESTS.mkdir(parents=True, exist_ok=True)
FILES.mkdir(parents=True, exist_ok=True)
W, H = 2339, 1653          # A4 landscape at 200 dpi
SCALE = 72.0 / 200.0
FONT_REG = r'C:\Windows\Fonts\msyh.ttc'
FONT_BOLD = r'C:\Windows\Fonts\msyhbd.ttc'
_FONT_CACHE = {}
_MEASURE_IMG = Image.new('RGB', (8, 8), 'white')
_MEASURE = ImageDraw.Draw(_MEASURE_IMG)


def font(size, bold=False):
    key = (int(size), bool(bold))
    if key not in _FONT_CACHE:
        _FONT_CACHE[key] = ImageFont.truetype(FONT_BOLD if bold else FONT_REG, int(size))
    return _FONT_CACHE[key]


def measure(text, size=30, bold=False):
    return float(_MEASURE.textlength(str(text), font=font(size, bold)))


STAMP_RGB = {'red_overlap': (197, 25, 32), 'gray_overlap': (86, 86, 86), 'red_translucent': (197, 25, 32), 'gray_translucent': (86, 86, 86)}
STAMP_ALPHA = {'red_overlap': 50, 'gray_overlap': 45, 'red_translucent': 20, 'gray_translucent': 18}
# translucent styles reuse the same target box and rotation as their overlap counterpart
STAMP_SEED_OFFSET = {'red_overlap': 0, 'gray_overlap': 104729, 'red_translucent': 0, 'gray_translucent': 104729}


def _star_points(cx, cy, outer, inner, n=5):
    pts = []
    for k in range(n * 2):
        ang = -math.pi / 2 + k * math.pi / n
        rad = outer if k % 2 == 0 else inner
        pts.append((cx + rad * math.cos(ang), cy + rad * math.sin(ang)))
    return pts


def make_stamp_rgba(style, diameter=360, angle=0.0):
    """Return a semi-transparent synthetic round seal (red or gray)."""
    if style not in STAMP_RGB: raise ValueError('unknown stamp style: %r' % style)
    rgb = STAMP_RGB[style]; base_a = STAMP_ALPHA[style]
    im = Image.new('RGBA', (diameter, diameter), (0, 0, 0, 0))
    d = ImageDraw.Draw(im); c = diameter / 2.0
    d.ellipse((9, 9, diameter - 10, diameter - 10), outline=rgb + (min(250, base_a + 36),), width=8)
    d.ellipse((25, 25, diameter - 26, diameter - 26), outline=rgb + (min(220, base_a + 10),), width=2)
    d.polygon(_star_points(c, c + 4, diameter * 0.088, diameter * 0.036), fill=rgb + (base_a,))
    d.text((c, diameter * .30), '合成测试专用章', font=font(int(diameter * .075), True), fill=rgb + (base_a,), anchor='mm')
    d.text((c, diameter * .695), '仅限测试', font=font(int(diameter * .058), True), fill=rgb + (base_a,), anchor='mm')
    if angle:
        im = im.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
    return im


class Canvas:
    """Small drawing abstraction: native vector PDF canvas or raster PIL canvas."""
    def __init__(self, native=False, doc=None):
        self.native = bool(native)
        self.doc = doc
        self.text_boxes = []
        if self.native:
            if doc is None:
                raise ValueError('native canvas needs a fitz document')
            self.page = doc.new_page(width=W * SCALE, height=H * SCALE)
        else:
            self.img = Image.new('RGB', (W, H), (255, 255, 255))
            self.d = ImageDraw.Draw(self.img)

    def text(self, x, y, s, size=30, bold=False, color=(0, 0, 0)):
        s = str(s)
        if self.native:
            # CJK built-in font renders ASCII digits full-width; use Helvetica for ASCII cells to match normal table typography.
            fname = 'helv' if s.isascii() else 'china-s'
            self.page.insert_text((x * SCALE, (y + size * 0.82) * SCALE), s,
                                  fontsize=size * SCALE, fontname=fname, color=tuple(c / 255.0 for c in color))
        else:
            self.d.text((x, y), s, font=font(size, bold), fill=color)
        self.text_boxes.append({'x0': float(x), 'y0': float(y), 'x1': float(x) + measure(s, size, bold), 'y1': float(y) + float(size), 'text': s})

    def text_center(self, cx, y, s, size=30, bold=False):
        self.text(cx - measure(s, size, bold) / 2.0, y, s, size, bold)

    def line(self, x1, y1, x2, y2, width=2, color=(80, 80, 80)):
        if self.native:
            self.page.draw_line(fitz.Point(x1 * SCALE, y1 * SCALE), fitz.Point(x2 * SCALE, y2 * SCALE),
                                color=tuple(c / 255.0 for c in color), width=width * SCALE)
        else:
            self.d.line((x1, y1, x2, y2), fill=color, width=int(width))

    def rect(self, x0, y0, x1, y1, outline=(150, 150, 150), fill=None, width=1):
        if self.native:
            self.page.draw_rect(fitz.Rect(x0 * SCALE, y0 * SCALE, x1 * SCALE, y1 * SCALE),
                                color=tuple(c / 255.0 for c in outline) if outline else None,
                                fill=tuple(c / 255.0 for c in fill) if fill else None,
                                width=width * SCALE)
        else:
            self.d.rectangle((x0, y0, x1, y1), fill=fill, outline=outline, width=int(width))

    def ellipse(self, cx, cy, r, fill=(0, 0, 0)):
        if self.native:
            self.page.draw_circle(fitz.Point(cx * SCALE, cy * SCALE), r * SCALE,
                                  color=tuple(c / 255.0 for c in fill), fill=tuple(c / 255.0 for c in fill))
        else:
            self.d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=fill)

    def apply_stamp(self, cx, cy, style, seed=0):
        """Overlay a semi-transparent synthetic seal on a text-overlapping location and report the hit."""
        diameter = 360
        rng = random.Random(seed)
        angle = round(rng.uniform(-16.0, 16.0), 1)
        im = make_stamp_rgba(style, diameter, angle)
        w, h = im.size
        x0 = int(round(cx - w / 2.0)); y0 = int(round(cy - h / 2.0))
        x0 = max(0, min(W - w, x0)); y0 = max(0, min(H - h, y0))
        acx = x0 + w / 2.0; acy = y0 + h / 2.0; rad = diameter / 2.0
        hits = []
        for tb in self.text_boxes:
            nx = max(tb['x0'], min(acx, tb['x1'])); ny = max(tb['y0'], min(acy, tb['y1']))
            if (nx - acx) ** 2 + (ny - acy) ** 2 <= rad * rad: hits.append(tb['text'])
        if not hits: raise RuntimeError('stamp did not overlap any coordinate text')
        if self.native:
            buf = io.BytesIO(); im.save(buf, format='PNG', optimize=True)
            rect = fitz.Rect(x0 * SCALE, y0 * SCALE, (x0 + w) * SCALE, (y0 + h) * SCALE)
            self.page.insert_image(rect, stream=buf.getvalue(), overlay=True)
        else:
            self.img.paste(im, (x0, y0), im)
            self.d = ImageDraw.Draw(self.img)
        return {'center_px': [round(acx, 1), round(acy, 1)], 'diameter': diameter, 'angle': angle,
                'overlaps_text_count': len(hits), 'overlap_examples': hits[:4]}

    def to_png(self):
        buf = io.BytesIO()
        self.img.save(buf, format='PNG', optimize=True)
        return buf.getvalue()


def polygon_points(case_id, parcel_index, count=6):
    seed = int(hashlib.sha256(case_id.encode('utf-8')).hexdigest()[:12], 16)
    rng = random.Random(seed * 31 + parcel_index * 997 + 13)
    cx = 100000.0 + rng.randrange(0, 900) * 11.0 + parcel_index * 317.0
    cy = 200000.0 + rng.randrange(0, 700) * 13.0 + parcel_index * 233.0
    rx = rng.uniform(18.0, 44.0)
    ry = rng.uniform(15.0, 33.0)
    rot = rng.uniform(0.0, math.tau)
    radii = [rng.uniform(0.82, 1.12) for _ in range(count)]
    pts = []
    for k in range(count):
        a = rot + math.tau * k / count
        rr = radii[k]
        x = round(cx + rx * rr * math.cos(a), 3)
        y = round(cy + ry * rr * math.sin(a), 3)
        pts.append({'point_id': chr(ord('A') + parcel_index) + str(k + 1), 'x': x, 'y': y})
    return pts


def shoelace(pts):
    return abs(sum(pts[i]['x'] * pts[(i + 1) % len(pts)]['y'] - pts[(i + 1) % len(pts)]['x'] * pts[i]['y'] for i in range(len(pts)))) / 2.0


def split_points(pts, span):
    if span == 1: return [list(pts)]
    q, r = divmod(len(pts), span)
    out = []
    at = 0
    for i in range(span):
        n = q + (1 if i < r else 0)
        out.append(pts[at:at + n]); at += n
    return out


def add_pdf_page_from_raster(doc, img):
    bio = io.BytesIO(); img.save(bio, format='PNG', optimize=True)
    page = doc.new_page(width=W * SCALE, height=H * SCALE)
    page.insert_image(page.rect, stream=bio.getvalue())
    return page


TABLE_HEADERS = [('序号', 70), ('原点号', 310), ('原坐标X(m)', 520), ('原坐标Y(m)', 760), ('转换后X(m)', 1000), ('转换后Y(m)', 1240), ('宗地名称', 1670)]

AUX_POINT_IDS = ('P-01', 'P-02', 'Q-03-A', 'Q-03-B', 'R-04-A', 'R-04-B')

AREA_POINT_IDS = ('W101', 'W102', 'W103', 'W104', 'T205', 'T204')
# Last id is deliberately drawn without its leading letter to simulate a lost prefix.
AREA_POINT_TEXT = ('W101', 'W102', 'W103', 'W104', 'T205', '7204')


def draw_aux_table_page(cv, page_no, total_pages, blocks):
    """Draw a 测站/大地坐标/施工坐标 table with extra numeric columns.

    X/Y are headed explicitly, but the id column is named 测站 and uses
    synthetic ids (P-01, Q-03-A, ...). 新测站高程, 施工A/B (some at coordinate
    magnitude) and 备注 are distractors that must not become X/Y candidates.
    """
    cv.text(40, 52, '测站成果表（合成测试）', 44, True)
    cv.text(40, 108, '脱敏合成数据 · 非真实宗地 · 2000国家大地坐标系', 28)
    cv.text(W - 370, 54, '第 %d 页 / 共 %d 页' % (page_no + 1, total_pages), 28)
    cv.text_center(460, 132, '大地坐标', 30, True)
    cv.text_center(1700, 132, '施工坐标', 30, True)
    header_y = 190
    cv.text(40, header_y, '测站', 30, True)
    cv.text_center(460, header_y, 'X (m)', 30, True)
    cv.text_center(920, header_y, 'Y (m)', 30, True)
    cv.text_center(1250, header_y, '新测站高程', 28, True)
    cv.text_center(1530, header_y, 'A (m)', 30, True)
    cv.text_center(1830, header_y, 'B (m)', 30, True)
    cv.text_center(2150, header_y, '备注', 28, True)
    cv.line(40, header_y + 48, W - 40, header_y + 48, 2)
    y = 280
    for _name, rows in blocks:
        for row in rows:
            cv.text(40, y, row['point_id'], 30)
            cv.text_center(460, y, '%.3f' % row['x'], 30)
            cv.text_center(920, y, '%.3f' % row['y'], 30)
            cv.text_center(1250, y, '%.3f' % row['aux_elev'], 30)
            cv.text_center(1530, y, '%.3f' % row['aux_a'], 30)
            cv.text_center(1830, y, '%.3f' % row['aux_b'], 30)
            cv.text_center(2150, y, '已核对', 24)
            y += 62
    cv.line(40, min(y + 16, H - 90), W - 40, min(y + 16, H - 90), 1, (160, 160, 160))
    cv.text(40, H - 72, '合成数据，仅用于 xyocr 解析/OCR 测试；坐标、面积与名称均非真实数据。', 25)




def draw_area_table_page(cv, page_no, total_pages, blocks):
    """Draw a 地块面积及界址点坐标成果表 with 纵坐标/横坐标 and a 距离 column.

    Distance cells are printed on interleaved rows (as in survey forms), and
    point ids use synthetic survey-style W101/T205 labels. The final point id is drawn
    as 7204 (T -> 7 OCR confusion) to exercise conservative id repair.
    """
    cv.text_center(1000, 44, '地块面积及界址点坐标成果表', 44, True)
    cv.text(W - 360, 48, '第 %d 页 / 共 %d 页' % (page_no + 1, total_pages), 28)
    cv.text(40, 112, '地块号：12', 30)
    cv.text(350, 112, '地类号：', 30)
    cv.text(720, 112, '地块名：', 30)
    header_y = 190
    cv.text_center(280, header_y, '点号', 30, True)
    cv.text_center(760, header_y, '距离', 30, True)
    cv.text_center(1320, header_y, '纵坐标', 30, True)
    cv.text_center(1720, header_y, '横坐标', 30, True)
    cv.text_center(2130, header_y, '备注', 30, True)
    cv.line(40, header_y + 48, W - 40, header_y + 48, 2)
    y = 260
    for _name, rows in blocks:
        for row in rows:
            cv.text_center(280, y, row.get('table_point_text', row['point_id']), 30)
            cv.text_center(1320, y, '%.3f' % row['x'], 30)
            cv.text_center(1720, y, '%.3f' % row['y'], 30)
            cv.text_center(2130, y, '已核对', 24)
            cv.text_center(760, y + 42, '%.2f' % row['distance_to_next'], 30)
            y += 92
    cv.line(40, min(y + 16, H - 90), W - 40, min(y + 16, H - 90), 1, (160, 160, 160))
    cv.text(40, H - 72, '合成数据，仅用于 xyocr 解析/OCR 测试；坐标、面积与名称均非真实数据。', 25)



def draw_table_page(cv, page_no, total_pages, blocks):
    """blocks: list of (parcel_name, point list for this page, seq list)."""
    cv.text(40, 52, '坐标转换成果表（合成测试）', 44, True)
    cv.text(40, 108, '脱敏合成数据 · 非真实宗地 · 2000国家大地坐标系', 28)
    cv.text(W - 370, 54, '第 %d 页 / 共 %d 页' % (page_no + 1, total_pages), 28)
    header_y = 208
    for text, x in TABLE_HEADERS:
        cv.text(x, header_y, text, 26)
    cv.line(40, header_y + 48, W - 40, header_y + 48, 2)
    y = 282
    for bi, (name, rows) in enumerate(blocks):
        block_top = y
        for row in rows:
            vals = [str(row['seq']), row['point_id'], '%.3f' % row['x'], '%.3f' % row['y'], '%.3f' % row.get('converted_x', row['x']), '%.3f' % row.get('converted_y', row['y'])]
            xs = [70, 310, 520, 760, 1000, 1240]
            for val, x in zip(vals, xs):
                cv.text(x, y, val, 30)
            y += 62
        block_bottom = y
        nm_y = (block_top + block_bottom) / 2.0 - 18
        cv.text(1670, nm_y, name, 30)
        if bi != len(blocks) - 1:
            y += 30
    cv.line(40, min(y + 16, H - 90), W - 40, min(y + 16, H - 90), 1, (160, 160, 160))
    cv.text(40, H - 72, '合成数据，仅用于 xyocr 解析/OCR 测试；坐标、面积与名称均非真实数据。', 25)


def map_screen_xy(points, bounds, pad_x=30, pad_y=20):
    # screen x = easting(Y), screen y = -northing(X), preserving real aspect ratio inside bounds
    xs = [p['x'] for p in points]; ys = [p['y'] for p in points]
    minx, maxx = min(xs), max(xs); miny, maxy = min(ys), max(ys)
    bw = bounds[2] - bounds[0] - 2 * pad_x
    bh = bounds[3] - bounds[1] - 2 * pad_y
    sx = bw / (maxy - miny or 1.0); sy = bh / (maxx - minx or 1.0)
    s = min(sx, sy)
    cx = (bounds[0] + bounds[2]) / 2.0; cy = (bounds[1] + bounds[3]) / 2.0
    out = []
    for p in points:
        px = cx + (p['y'] - (miny + maxy) / 2.0) * s
        py = cy - (p['x'] - (minx + maxx) / 2.0) * s
        out.append((px, py))
    return out


def overlap(a, b):
    return not (a[2] <= b[0] or a[0] >= b[2] or a[3] <= b[1] or a[1] >= b[3])


def draw_map_page(cv, page_no, total_pages, blocks, band_bounds):
    cv.text(40, 50, '宗地图（合成测试）', 44, True)
    cv.text(40, 107, '脱敏合成数据 · 非真实宗地 · 2000国家大地坐标系', 28)
    cv.text(W - 370, 50, '第 %d 页 / 共 %d 页' % (page_no + 1, total_pages), 28)
    cv.text(40, 150, '拐点旁标注格式：点号 X=数值 Y=数值（X 为北坐标、Y 为东坐标）', 25)
    placed = []
    for bi, (name, fullpts, thisrows, bounds) in enumerate(blocks):
        scr = map_screen_xy(fullpts, bounds)
        # draw boundary (whole parcel outline visible in every slice)
        for i in range(len(scr)):
            x1, y1 = scr[i]; x2, y2 = scr[(i + 1) % len(scr)]
            cv.line(x1, y1, x2, y2, 4, (40, 95, 150))
        for i, p in enumerate(fullpts):
            cv.ellipse(scr[i][0], scr[i][1], 6, (200, 30, 30))
        # label only the rows assigned to this page, each beside its vertex
        for i, p in enumerate(fullpts):
            if p['point_id'] not in {r['point_id'] for r in thisrows}: continue
            txt = '%s X=%.3f Y=%.3f' % (p['point_id'], p['x'], p['y'])
            tw = measure(txt, 29); th = 39
            sx, sy = scr[i]
            cands = [(sx + 24, sy - th/2), (sx - tw - 24, sy - th/2), (sx - tw/2, sy - th - 22),
                     (sx - tw/2, sy + 22), (sx + 14, sy - th - 12), (sx - tw - 14, sy - th - 12),
                     (sx + 14, sy + 12), (sx - tw - 14, sy + 12)]
            chosen = None
            for x, y in cands:
                box = (x - 4, y - 3, x + tw + 4, y + th + 3)
                if x < 15 or x + tw > W - 15 or y < 190 or y + th > H - 40: continue
                if any(overlap(box, b) for b in placed): continue
                chosen = box; break
            if chosen is None:
                x, y = sx + 24, sy - th / 2; chosen = (x - 4, y - 3, x + tw + 4, y + th + 3)
            # leader line, white label plate, text
            cv.line(sx, sy, (chosen[0] + chosen[2]) / 2.0, (chosen[1] + chosen[3]) / 2.0, 1, (170, 170, 170))
            cv.rect(chosen[0], chosen[1], chosen[2], chosen[3], outline=(170, 170, 170), fill=(255, 255, 255), width=1)
            cv.text(chosen[0] + 4, chosen[1] + 4, txt, 29)
            placed.append(chosen)
        # title and area at a corner of this parcel band
        cv.text(40, bounds[1] + 10, name + '（合成）  面积 %.2f 平方米' % shoelace(fullpts), 27, True)
    cv.text(40, H - 70, '合成宗地图：点号与坐标一一对应；仅用于 xyocr OCR/解析测试，非真实地籍资料。', 24)


def choose_stamp_target(cv, coordinate_style, seed):
    if coordinate_style in ('table', 'aux_table'):
        candidates = [b for b in cv.text_boxes if re.fullmatch(r'\d+\.\d{3}', b['text'].strip())]
    else:
        candidates = [b for b in cv.text_boxes if re.search(r'X=\d+\.\d{3}', b['text']) and re.search(r'Y=\d+\.\d{3}', b['text'])]
    if not candidates: raise RuntimeError('no coordinate text box available for stamp overlap')
    return random.Random(seed).choice(candidates)


def build_case(case_id, file_type, parcel_case, span, style, pdf_source, stamp_style='none', seed_id=None):
    seedtext = seed_id or case_id
    stamp_seed = int(hashlib.sha256((seedtext + '|stamp').encode('utf-8')).hexdigest()[:8], 16)
    stamp_logs = []

    def maybe_stamp(cv, pidx):
        if stamp_style == 'none': return
        ss = stamp_seed + pidx * 7919 + STAMP_SEED_OFFSET[stamp_style]
        tb = choose_stamp_target(cv, style, ss)
        rec = cv.apply_stamp((tb['x0'] + tb['x1']) / 2.0, (tb['y0'] + tb['y1']) / 2.0, stamp_style, ss)
        rec['page'] = pidx; rec['target_text'] = tb['text']
        rec['target_bbox'] = [round(tb['x0'], 1), round(tb['y0'], 1), round(tb['x1'], 1), round(tb['y1'], 1)]
        stamp_logs.append(rec)

    n = 2 if parcel_case == 'multi' else 1
    parcels = []
    for i in range(n):
        pts = polygon_points(seedtext, i)
        if style in ('aux_table', 'area_table'):
            if n != 1 or len(pts) != 6:
                raise ValueError('boundary-table styles are defined for one six-point parcel')
            ids = AUX_POINT_IDS if style == 'aux_table' else AREA_POINT_IDS
            for k, pt in enumerate(pts):
                pt['point_id'] = ids[k]
                if style == 'area_table':
                    pt['table_point_text'] = AREA_POINT_TEXT[k]
        for k, p in enumerate(pts):
            p['seq'] = k + 1
            p['converted_x'] = round(p['x'] + 1.5, 3)
            p['converted_y'] = round(p['y'] + 2.5, 3)
            if style == 'aux_table':
                # Extra columns include one value at X's magnitude and one at
                # Y's magnitude. Selecting by value size would therefore fail.
                p['aux_elev'] = round(-16.751 + 1.137 * k, 3)
                p['aux_a'] = round(p['x'] + 2.345 + 0.137 * k, 3)
                p['aux_b'] = round(p['y'] - 3.456 - 0.219 * k, 3)
            if style == 'area_table':
                nxt = pts[(k + 1) % len(pts)]
                p['distance_to_next'] = round(math.hypot(nxt['x'] - p['x'], nxt['y'] - p['y']), 2)
        parcels.append({'name': '宗地' + chr(ord('A') + i), 'points': pts})
    # page groups: for span==1 both parcels share page 0; for span>1 each parcel occupies its own consecutive pages.
    page_groups = []
    expected_pages = {}
    if span == 1:
        page_groups = [list(range(n))]
        for i in range(n): expected_pages[i] = [0]
    else:
        pg = 0
        for i in range(n):
            expected_pages[i] = list(range(pg, pg + span))
            for j in range(span):
                page_groups.append([i])
            pg += span
    page_count = len(page_groups)

    def blocks_for_page(page_idx):
        pi_list = page_groups[page_idx]
        out = []
        for pi in pi_list:
            parts = split_points(parcels[pi]['points'], span if span > 1 else 1)
            part_index = page_idx - expected_pages[pi][0] if span > 1 else 0
            part = parts[part_index]
            out.append((parcels[pi]['name'], part, pi))
        return out

    ext = 'pdf' if file_type == 'pdf' else 'png'
    path = FILES / (case_id + '.' + ext)
    if file_type == 'pdf':
        doc = fitz.open()
        for pidx in range(page_count):
            bl = blocks_for_page(pidx)
            cv = Canvas(True, doc) if pdf_source == 'native' else Canvas(False)
            if style == 'aux_table':
                draw_aux_table_page(cv, pidx, page_count, [(name, rows) for name, rows, _ in bl])
            elif style == 'area_table':
                draw_area_table_page(cv, pidx, page_count, [(name, rows) for name, rows, _ in bl])
            elif style == 'table':
                draw_table_page(cv, pidx, page_count, [(name, rows) for name, rows, _ in bl])
            else:
                # bands: one band for single; two stacked bands when multi span1 shares page
                bands = []
                for bi, (name, rows, pi) in enumerate(bl):
                    if len(bl) == 1:
                        top = 220
                    else:
                        top = 210 + bi * 700
                    bands.append((name, parcels[pi]['points'], rows, (120, top, W - 70, top + (1260 if len(bl) == 1 else 660))))
                draw_map_page(cv, pidx, page_count, bands, None)
            maybe_stamp(cv, pidx)
            if pdf_source == 'raster': add_pdf_page_from_raster(doc, cv.img)
        doc.save(str(path), deflate=True)
        doc.close()
    else:
        cv = Canvas(False)
        bl = blocks_for_page(0)
        if style == 'aux_table':
            draw_aux_table_page(cv, 0, 1, [(name, rows) for name, rows, _ in bl])
        elif style == 'area_table':
            draw_area_table_page(cv, 0, 1, [(name, rows) for name, rows, _ in bl])
        elif style == 'table':
            draw_table_page(cv, 0, 1, [(name, rows) for name, rows, _ in bl])
        else:
            bands = []
            for bi, (name, rows, pi) in enumerate(bl):
                top = 220 if len(bl) == 1 else 210 + bi * 700
                bands.append((name, parcels[pi]['points'], rows, (120, top, W - 70, top + (1260 if len(bl) == 1 else 660))))
            draw_map_page(cv, 0, 1, bands, None)
        maybe_stamp(cv, 0)
        cv.img.save(str(path), format='PNG', optimize=True)

    if stamp_style != 'none':
        if len(stamp_logs) != page_count: raise RuntimeError('stamp page log incomplete')
        if any(s['overlaps_text_count'] < 1 for s in stamp_logs): raise RuntimeError('stamp was not verified to overlap text')

    # expected records
    all_order = 0
    exp_parcels = []
    for pi, p in enumerate(parcels):
        pts = p['points']; pages = expected_pages[pi]
        # flatten the expected order using the same page slices
        rows = []
        if span == 1:
            rows = list(pts)
        else:
            for part in split_points(pts, span): rows += part
        # order follows original point list (seq order)
        # page of each point: seq index / part allocation, equivalent to ascending pages chunking
        point_pages = []
        at = 0; q, r = divmod(len(pts), span) if span > 1 else (len(pts), 0)
        for j in range(span if span > 1 else 1):
            cnt = q + (1 if j < r else 0); point_pages += [pages[j]] * cnt
        if span == 1: point_pages = [0] * len(pts)
        epts = []
        for k, pt in enumerate(pts):
            all_order += 1
            epts.append({'order': all_order, 'point_id': pt['point_id'], 'x': pt['x'], 'y': pt['y'], 'page': point_pages[k], 'seq': pt['seq'], 'converted_x': pt['converted_x'], 'converted_y': pt['converted_y']})
        boundary_styles = ('aux_table', 'area_table')
        exp_name = '宗地红线' if style in boundary_styles else p['name']
        exp_source = 'conversion_table' if style == 'table' else ('boundary_table' if style in boundary_styles else 'map_annotation')
        exp_parcels.append({'name': exp_name, 'point_ids': [pt['point_id'] for pt in pts], 'point_orders': [e['order'] for e in epts], 'pages': pages, 'page_roles': ['start'] + ['continue'] * (len(pages) - 1), 'point_count': len(pts), 'area_m2': round(shoelace(pts), 2), 'area_mu': round(round(shoelace(pts), 2) / 666.6666667, 3), 'points': epts, 'source': exp_source})
    if span == 1:
        exp_parcels = exp_parcels
    return path, {'id': case_id, 'file': 'files/' + path.name, 'file_type': file_type, 'parcel_case': parcel_case, 'parcel_count': n, 'page_span': span, 'coordinate_style': style, 'information_interference': {'aux_table': 'extra_columns', 'area_table': 'distance_column'}.get(style, 'none'), 'pdf_data_form': (pdf_source if file_type == 'pdf' else 'n/a'), 'page_count': page_count, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'stamp_style': stamp_style, 'stamp_logs': stamp_logs, 'parcels': exp_parcels}


def main():
    cases = []
    seen = set()

    def add_case(base_id, file_type, parcel_case, span, style, pdf_source, stamp_style):
        cid = base_id if stamp_style == 'none' else base_id + '_' + stamp_style
        if cid in seen: raise RuntimeError('duplicate case id ' + cid)
        seen.add(cid)
        _p, meta = build_case(cid, file_type, parcel_case, span, style, pdf_source,
                              stamp_style=stamp_style, seed_id=base_id)
        cases.append(meta)

    for stamp_style in ('none', 'red_overlap', 'gray_overlap', 'red_translucent', 'gray_translucent'):
        for pdf_source in ('native', 'raster'):
            for parcel_case in ('single', 'multi'):
                for span in (1, 2, 3):
                    for style in ('table', 'map'):
                        base_id = 'pdf_%s_%s_span%d_%s' % (pdf_source, parcel_case, span, style)
                        add_case(base_id, 'pdf', parcel_case, span, style, pdf_source, stamp_style)
        for parcel_case in ('single', 'multi'):
            for style in ('table', 'map'):
                base_id = 'image_%s_span1_%s' % (parcel_case, style)
                add_case(base_id, 'image', parcel_case, 1, style, 'n/a', stamp_style)

    aux_bases = []
    for pdf_source in ('native', 'raster'):
        for span in (1, 2, 3):
            base_id = 'pdf_%s_single_span%d_aux_table' % (pdf_source, span)
            add_case(base_id, 'pdf', 'single', span, 'aux_table', pdf_source, 'none')
            aux_bases.append(base_id)
    aux_bases.append('image_single_span1_aux_table')
    add_case(aux_bases[-1], 'image', 'single', 1, 'aux_table', 'n/a', 'none')

    area_bases = []
    for pdf_source in ('native', 'raster'):
        for span in (1, 2, 3):
            base_id = 'pdf_%s_single_span%d_area_table' % (pdf_source, span)
            add_case(base_id, 'pdf', 'single', span, 'area_table', pdf_source, 'none')
            area_bases.append(base_id)
    area_bases.append('image_single_span1_area_table')
    add_case(area_bases[-1], 'image', 'single', 1, 'area_table', 'n/a', 'none')

    assert len(cases) == 154 and len(seen) == 154, (len(cases), len(seen))
    manifest = {
        'schema': 4,
        'name': 'xyocr synthetic OCR matrix with overlap/translucent seals, extra-column and distance-column interference (de-identified)',
        'note': 'All documents, coordinates, names, areas and seals are synthetic; no real parcel/source data was used.',
        'generator': 'scripts/generate_tests.py',
        'generated_at': datetime.now().astimezone().isoformat(timespec='seconds'),
        'dimensions': {'file_type': ['pdf', 'image'], 'parcel_case': ['single', 'multi'], 'page_span': [1, 2, 3], 'coordinate_style': ['table', 'map', 'aux_table', 'area_table'], 'information_interference': ['none', 'extra_columns', 'distance_column'], 'pdf_data_form': ['native', 'raster'], 'stamp_style': ['none', 'red_overlap', 'gray_overlap', 'red_translucent', 'gray_translucent']},
        'image_span_note': 'image files are single-page, so span=1 only',
        'stamp_styles': {
            'none': {'description': 'no seal; base 28-case matrix'},
            'red_overlap': {'group': 'overlap', 'description': 'legacy obstruction-stress red seal, alpha 50, over a coordinate text box (retained for error handling)', 'rgb': STAMP_RGB['red_overlap'], 'alpha': STAMP_ALPHA['red_overlap']},
            'gray_overlap': {'group': 'overlap', 'description': 'legacy obstruction-stress gray seal, alpha 45, over a coordinate text box (retained for error handling)', 'rgb': STAMP_RGB['gray_overlap'], 'alpha': STAMP_ALPHA['gray_overlap']},
            'red_translucent': {'group': 'translucent', 'description': 'translucent red seal, alpha 20, same target box and rotation as red_overlap; lightness stays distinct from black text', 'rgb': STAMP_RGB['red_translucent'], 'alpha': STAMP_ALPHA['red_translucent']},
            'gray_translucent': {'group': 'translucent', 'description': 'translucent gray seal, alpha 18, same target box and rotation as gray_overlap; represents the monochrome scan view', 'rgb': STAMP_RGB['gray_translucent'], 'alpha': STAMP_ALPHA['gray_translucent']},
        },
        'translucency_note': 'red_translucent/gray_translucent reuse the target text box and rotation of red_overlap/gray_overlap with lower alpha. The old overlap groups stay unchanged for error-handling robustness tests.',
        'aux_table_note': '7 extra-column cases (pdf native/raster x span1/2/3 + image span1; single parcel, no seal): 测站 id column with synthetic P-01/Q-03-A compound ids, X/Y headers, plus 新测站高程 and 施工A/B numeric columns (A at X magnitude, B at Y magnitude) and 备注. Expected source=boundary_table.',
        'area_table_note': '7 地块面积及界址点坐标成果表 cases (pdf native/raster x span1/2/3 + image span1; single parcel, no seal): 点号 | 距离 | 纵坐标 | 横坐标 (X/Y by Chinese survey convention) | 备注. 距离 cells sit on interleaved rows between point rows; the final T204 id is drawn as 7204 to exercise conservative T->7-style prefix repair. Expected source=boundary_table and point_id T204 after repair.',
        'cases': cases,
    }
    (TESTS / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')
    print('generated', len(cases), 'cases ->', FILES)
    print('stamp counts', {s: sum(1 for c in cases if c['stamp_style'] == s) for s in ('none', 'red_overlap', 'gray_overlap', 'red_translucent', 'gray_translucent')})
    cov_header = ['id','file_type','pdf_data_form','stamp_style','parcel_case','parcel_count','page_span','coordinate_style','information_interference','page_count','point_count']
    cov_lines = [','.join(cov_header)]
    for c in cases:
        cov_lines.append(','.join([c['id'], c['file_type'], c['pdf_data_form'], c['stamp_style'], c['parcel_case'], str(c['parcel_count']), str(c['page_span']), c['coordinate_style'], c['information_interference'], str(c['page_count']), str(sum(p['point_count'] for p in c['parcels']))]))
    (TESTS / 'coverage_matrix.csv').write_text('\n'.join(cov_lines) + '\n', encoding='utf-8', newline='\n')
    print('coverage ->', TESTS / 'coverage_matrix.csv')

if __name__ == '__main__':
    main()
