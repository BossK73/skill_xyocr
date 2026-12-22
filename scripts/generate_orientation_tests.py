#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate de-identified synthetic orientation/skew fixtures for xyocr."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
from PIL import Image, ImageOps
import pypdfium2 as pdfium

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TEST_ROOT = ROOT / 'tests'
OUT = TEST_ROOT / 'orientation'
FILES = OUT / 'files'
BASE_MANIFEST = TEST_ROOT / 'manifest.json'
BASE_IMAGE = TEST_ROOT / 'files' / 'image_single_span1_table.png'
MULTI_PDF = TEST_ROOT / 'files' / 'pdf_native_multi_span2_table.pdf'


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def save_pdf(images, path):
    images[0].save(path, 'PDF', save_all=True, append_images=images[1:], resolution=200.0)


def main():
    FILES.mkdir(parents=True, exist_ok=True)
    src = Image.open(BASE_IMAGE).convert('RGB')
    cases = []
    def add_case(cid, path, file_type, transform, expected_case, **extra):
        rec = {'id': cid, 'file': 'files/' + path.name, 'file_type': file_type,
               'expected_case': expected_case, 'transform': transform, 'sha256': sha256(path)}
        rec.update(extra); cases.append(rec)

    for deg, cid in ((90, 'image_rot90_ccw'), (180, 'image_rot180'), (270, 'image_rot270_ccw')):
        im = src.rotate(deg, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=(255, 255, 255))
        p = FILES / (cid + '.png'); im.save(p)
        add_case(cid, p, 'image', 'rotate %d degrees CCW' % deg, 'image_single_span1_table',
                 expect_rotation_ccw_deg=(360 - deg) % 360)

    for deg in (5, -5, 10, -10, 15, 20, -20, 30):
        tag = ('ccw%g' % deg) if deg > 0 else ('cw%g' % -deg)
        cid = 'image_skew_' + tag
        im = src.rotate(deg, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=(255, 255, 255))
        p = FILES / (cid + '.png'); im.save(p)
        add_case(cid, p, 'image', 'rotate %g degrees CCW (skew)' % deg, 'image_single_span1_table',
                 expect_skew_ccw_deg=-deg)

    # Combined right-angle orientation and residual skew (95 = 90 + 5).
    im = src.rotate(95, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=(255, 255, 255))
    cid = 'image_rot95_ccw'; p = FILES / (cid + '.png'); im.save(p)
    add_case(cid, p, 'image', 'rotate 95 degrees CCW (right-angle plus 5 degree skew)', 'image_single_span1_table',
             expect_rotation_ccw_deg=270, expect_skew_ccw_deg=-5)

    exif_transforms = {3: Image.Transpose.ROTATE_180, 6: Image.Transpose.ROTATE_90, 8: Image.Transpose.ROTATE_270}
    for orient, trans in exif_transforms.items():
        raw = src.transpose(trans)
        exif = Image.Exif(); exif[274] = orient
        cid = 'image_exif%d' % orient; p = FILES / (cid + '.jpg')
        raw.save(p, 'JPEG', quality=95, exif=exif)
        got = ImageOps.exif_transpose(Image.open(p)).convert('RGB')
        assert got.size == src.size
        add_case(cid, p, 'image', 'JPEG EXIF Orientation=%d; stored pixels need display rotation' % orient,
                 'image_single_span1_table', expect_exif_orientation=orient)

    shown = src.rotate(5, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=(255, 255, 255))
    raw = shown.transpose(Image.Transpose.ROTATE_90)
    exif = Image.Exif(); exif[274] = 6
    cid = 'image_exif6_skew5'; p = FILES / (cid + '.jpg')
    raw.save(p, 'JPEG', quality=95, exif=exif)
    add_case(cid, p, 'image', 'EXIF Orientation=6 plus 5 degree skew', 'image_single_span1_table',
             expect_exif_orientation=6, expect_skew_ccw_deg=-5)

    for deg, cid in ((90, 'pdf_content_rot90_ccw'), (180, 'pdf_content_rot180'), (270, 'pdf_content_rot270_ccw')):
        im = src.rotate(deg, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=(255, 255, 255))
        p = FILES / (cid + '.pdf'); save_pdf([im], p)
        add_case(cid, p, 'pdf', 'single-page raster PDF whose content is rotated %d degrees CCW' % deg,
                 'image_single_span1_table', expect_rotation_ccw_deg=(360 - deg) % 360)

    for deg in (5, -10):
        tag = ('ccw%g' % deg) if deg > 0 else ('cw%g' % -deg)
        cid = 'pdf_content_skew_' + tag
        im = src.rotate(deg, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=(255, 255, 255))
        p = FILES / (cid + '.pdf'); save_pdf([im], p)
        add_case(cid, p, 'pdf', 'single-page raster PDF tilted %g degrees CCW' % deg,
                 'image_single_span1_table', expect_skew_ccw_deg=-deg)

    im = src.rotate(95, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=(255, 255, 255))
    cid = 'pdf_content_rot95_ccw'; p = FILES / (cid + '.pdf'); save_pdf([im], p)
    add_case(cid, p, 'pdf', 'single-page raster PDF whose content is rotated 95 degrees CCW (right-angle plus skew)', 'image_single_span1_table',
             expect_rotation_ccw_deg=270, expect_skew_ccw_deg=-5)

    # A PDF with native /Rotate metadata: stored page pixels are pre-rotated so
    # that the viewer's metadata rotation makes the page upright.
    for deg in (90, 180, 270):
        cid = 'pdf_meta_rotate_%d' % deg
        stored = src.rotate(deg, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=(255, 255, 255))
        base_pdf = FILES / (cid + '_base.pdf'); save_pdf([stored], base_pdf)
        doc = pdfium.PdfDocument(base_pdf); page = doc[0]; page.set_rotation(deg); page.close()
        out = FILES / (cid + '.pdf'); doc.save(out); doc.close(); base_pdf.unlink()
        add_case(cid, out, 'pdf', 'PDF page /Rotate=%d metadata; stored pixels pre-rotated accordingly' % deg,
                 'image_single_span1_table', expect_metadata_rotation_deg=deg)

    # Four-page mixed orientation: page 0 upright, pages 1..3 each a different turn.
    src_pdf = pdfium.PdfDocument(MULTI_PDF)
    page_imgs = []
    for i in range(len(src_pdf)):
        page = src_pdf[i]; bmp = page.render(scale=200.0 / 72.0); page_imgs.append(bmp.to_pil().convert('RGB')); bmp.close(); page.close()
    src_pdf.close()
    mixed = []
    for i, im in enumerate(page_imgs):
        mixed.append(im if i == 0 else im.rotate((i * 90) % 360, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=(255, 255, 255)))
    p = FILES / 'pdf_mixed_rotations.pdf'; save_pdf(mixed, p)
    add_case('pdf_mixed_rotations', p, 'pdf', 'four-page PDF: page orientations 0,90,180,270 degrees CCW',
             'pdf_native_multi_span2_table')

    manifest = {'schema': 'xyocr-orientation-1',
                'name': 'xyocr synthetic orientation and skew recovery suite',
                'note': 'All fixtures are de-identified synthetic images derived only from the generated synthetic table image. No real land parcel data.',
                'generator': 'scripts/generate_orientation_tests.py',
                'generated': '2026-12-23',
                'cases': cases}
    (OUT / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('wrote', len(cases), 'orientation cases into', OUT)


if __name__ == '__main__':
    main()