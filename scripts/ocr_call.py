#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""One-shot xyocr SKILL client: on-demand OCR, SHA-256 cache, optional page/parcel selection."""
from __future__ import annotations
import argparse
import base64
import hashlib
import importlib.util
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from service_ctl import load_config, default_config_path, detect_accoreconsole
from parcel_select import match_parcels, parcel_summary, select_subset
from artifact_store import make_artifact_base, write_coords_csv, review_token, copy_paths_to_dir, next_available, audit_log, default_delivery_dir


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError('参数错误: ' + message)


def emit(obj, code=0):
    try: sys.stdout.reconfigure(encoding='utf-8')
    except Exception: pass
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + '\n')
    sys.stdout.flush()
    return code


def fail(error, hint='请查看配置中的 logDir。', extra=None):
    obj = {'ok': False, 'error': str(error), 'hint': str(hint)}
    if extra: obj.update(extra)
    return emit(obj, 1)

_POINT_STDOUT_FIELDS = ('order', 'point_id', 'x', 'y', 'page', 'source', 'parcel_id', 'converted_x', 'converted_y')


def stdout_view(doc):
    """Compact stdout for the model; the full document remains in saved_to."""
    out = dict(doc)
    raw = out.pop('raw_items', None)
    out['raw_items_count'] = len(raw or [])
    pts = out.get('points') or []
    out['points'] = [{k: p.get(k) for k in _POINT_STDOUT_FIELDS if p.get(k) is not None} for p in pts]
    out['point_count'] = len(pts)
    out['parcel_count'] = len(out.get('parcels') or [])
    return out


def detect_mime(path, data, requested):
    ext = path.suffix.lower()
    if requested == 'pdf' or ext == '.pdf': return 'application/pdf', 'pdf'
    if requested not in (None, 'image') and ext not in ('.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff'): return None, None
    if data[:8] == b'\x89PNG\r\n\x1a\n': mime = 'image/png'
    elif data[:3] == b'\xff\xd8\xff': mime = 'image/jpeg'
    elif data[:6] in (b'GIF87a', b'GIF89a'): mime = 'image/gif'
    elif data[:4] == b'RIFF' and data[8:12] == b'WEBP': mime = 'image/webp'
    elif data[:2] == b'BM': mime = 'image/bmp'
    elif data[:4] in (b'II*\x00', b'MM\x00*'): mime = 'image/tiff'
    else:
        by_ext = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp', '.bmp': 'image/bmp', '.gif': 'image/gif', '.tif': 'image/tiff', '.tiff': 'image/tiff'}.get(ext)
        if by_ext is None: return None, None
        mime = by_ext
    return mime, 'image'


def parse_page_spec(spec):
    """Parse 1-based user page spec ('6' / '5,6' / '5-7') -> sorted 0-based indices."""
    if spec is None: return None
    s = str(spec).replace('，', ',').strip()
    if not s: raise ValueError('--page 不能为空')
    out = set()
    for token in s.split(','):
        token = token.strip()
        if not token: continue
        if '-' in token:
            a, b = token.split('-', 1); a = int(a.strip()); b = int(b.strip())
            if a > b: raise ValueError('--page 区间无效: ' + token)
            if b - a > 100: raise ValueError('--page 区间过大: ' + token)
            out.update(range(a, b + 1))
        else: out.add(int(token))
    if not out: raise ValueError('--page 未解析到页码')
    if any(x < 1 for x in out): raise ValueError('--page 页码从 1 开始')
    return sorted(x - 1 for x in out)


def load_cached_full(output_dir, sha256):
    """Newest complete (not partial-page, not selected-subset) result for the same file bytes."""
    out = Path(output_dir)
    try: files = [p for p in out.glob('*.json') if p.name != 'latest.json']
    except Exception: return None
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for f in files:
        try: doc = json.loads(f.read_text(encoding='utf-8-sig'))
        except Exception: continue
        if not isinstance(doc, dict) or doc.get('selection'): continue
        if (doc.get('input_sha256') or (doc.get('meta') or {}).get('input_sha256')) != sha256: continue
        meta = doc.get('meta') or {}
        if meta.get('selected_pages'): continue
        # Never reuse a zero-point result: an old parser/schema mistake must be able to fall back to re-OCR.
        if not doc.get('points'): continue
        # Invalidate caches from parsers before measured-table support (2026-12-17).
        if not meta.get('parser_sources'): continue
        return doc, f
    return None


def _unique_path(p):
    if not p.exists(): return p
    n = 2
    while True:
        q = p.with_name(p.stem + '_' + str(n) + p.suffix)
        if not q.exists(): return q
        n += 1


def save_selected(cfg, doc, ids):
    outdir = Path(cfg['outputDir']); outdir.mkdir(parents=True, exist_ok=True)
    base = str(doc.get('artifact_base') or ('redline-selection' + '-'.join(ids)))
    path = next_available(outdir / (base + '.json'))
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')
    return path


def _write_doc(path, doc):
    Path(path).write_text(json.dumps(doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')


def main(argv=None):
    cfg = None; inner = None; t_entry = time.perf_counter()
    try:
        ap = JsonArgumentParser(description='Run xyocr OCR on a PDF/image. Uses SHA-256 result cache; can filter by page or parcel.')
        ap.add_argument('file', help='PDF or image file path')
        ap.add_argument('--type', choices=['pdf', 'image'], default=None, help='force input type when extension is ambiguous')
        ap.add_argument('--out', default=None, help='optional second copy of the complete result JSON')
        ap.add_argument('--deliver-dir', default=None, help='directory for the deliverable CSV (default: current WorkBuddy session workspace = cwd)')
        ap.add_argument('--config', default=None, help='path to xyocr config.json (default: skill/config.json or XYOCR_CONFIG)')
        ap.add_argument('--page', default=None, help='only OCR these 1-based PDF pages (e.g. 6 or 5-7,6)')
        ap.add_argument('--parcel', default=None, help='criterion: ordinal (第一块), parcel id, name substring, point id, or area (23.87亩)')
        ap.add_argument('--force', action='store_true', help='ignore same-file SHA-256 cache and call OCR again')
        ap.add_argument('--full', action='store_true', help='print the full result JSON to stdout (includes raw_items/bboxes); default prints a compact view, full JSON stays in saved_to')
        ap.add_argument('--preauthorize-ready', action='store_true', help='only when the user explicitly preauthorized at the start: allow draw_dwg on ready (no-issue) results without a second confirmation')
        ap.add_argument('--copy-to', default=None, help='also copy this result JSON + source copy + coords CSV to this directory (user-requested extra location)')
        args = ap.parse_args(argv)
        cfg_path = args.config or default_config_path(); cfg = load_config(cfg_path)
        p = Path(args.file).expanduser()
        if p.is_dir(): return fail('输入是文件夹，不是文件: ' + str(p), '先用 scripts/list_inputs.py 递归列出所有支持的图像/PDF，再逐个调用 ocr_call.py；不要只处理第一个。')
        if not p.is_file(): return fail('找不到输入文件: ' + str(p), '请传入可读的 PDF 或截图路径。')
        data = p.read_bytes()
        if not data: return fail('输入文件为空: ' + str(p))
        sha256 = hashlib.sha256(data).hexdigest()
        mime, kind = detect_mime(p, data, args.type)
        if not kind or not mime: return fail('不支持的文件类型: ' + str(p.suffix), '请上传 PDF 或常见图片，或用 --type 指定。')
        page_indices = parse_page_spec(args.page) if args.page else None
        if kind != 'pdf' and page_indices is not None:
            return fail('--page 只适用于 PDF', '图片不需要 --page。')
        cache_hit = False; doc = None; saved_to = None; cache_path = None
        if not args.force:
            hit = load_cached_full(cfg['outputDir'], sha256)
            if hit:
                doc, cache_path = hit; saved_to = str(cache_path); cache_hit = True
        if doc is None:
            # Direct in-process image OCR: no HTTP listener and no background daemon.
            body = {'filename': p.name, 'mime': mime, 'data_base64': base64.b64encode(data).decode('ascii')}
            if page_indices is not None: body['pages'] = page_indices
            os.environ['XYOCR_CONFIG'] = cfg['_configPath']
            try:
                detect_accoreconsole(cfg, save=True)
            except Exception:
                pass
            runtime_path = Path(__file__).resolve().parent / 'runtime' / 'app' / 'proxy.py'
            if not runtime_path.is_file():
                runtime_path = Path(cfg['installRoot']) / 'app' / 'proxy.py'
            if not runtime_path.is_file(): return fail('xyocr runtime proxy not found: ' + str(runtime_path), '请运行 install_skill.ps1 确认安装完整。')
            spec = importlib.util.spec_from_file_location('xyocr_runtime_proxy', str(runtime_path))
            runtime = importlib.util.module_from_spec(spec); spec.loader.exec_module(runtime)
            inner = runtime._process_ocr_payload(body)
            if not isinstance(inner, dict) or not inner.get('ok'):
                err = (inner or {}).get('error') if isinstance(inner, dict) else 'local OCR returned no result'
                hint = (inner or {}).get('hint') if isinstance(inner, dict) else None
                return fail(err or 'OCR 请求失败', hint or ('请查看 ' + str(Path(cfg['logDir']))))
            saved_to = inner.get('saved_to')
            if not saved_to: return fail('local OCR returned ok=true but no saved_to')
            sp = Path(saved_to)
            if not sp.is_file(): return fail('saved_to does not exist: ' + str(sp))
            doc = json.loads(sp.read_text(encoding='utf-8-sig'))
            if not isinstance(doc, dict): return fail('saved JSON is not an object: ' + str(sp))
        doc['preauthorize_ready'] = bool(args.preauthorize_ready)
        full_saved_to = Path(saved_to)
        base = str(doc.get('artifact_base') or '')
        if not base:
            # Migrate an older cached result to the canonical name; keep octets unchanged.
            when = datetime.now()
            try:
                m = re.match(r'^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})', str(doc.get('created_at') or ''))
                if m: when = datetime(*map(int, m.groups()))
            except Exception: pass
            base = make_artifact_base(sha256, p.name, when)
            candidate = next_available(Path(cfg['outputDir']) / (base + '.json'))
            if candidate.resolve() != full_saved_to.resolve(): full_saved_to = candidate
        outdir = Path(cfg['outputDir'])
        src_dir = outdir / 'sources'
        src_dir.mkdir(parents=True, exist_ok=True)
        deliver_dir = (Path(args.deliver_dir).expanduser() if args.deliver_dir else default_delivery_dir()).resolve()
        deliver_dir.mkdir(parents=True, exist_ok=True)
        doc['deliver_dir'] = str(deliver_dir)
        suffix = Path(p.name).suffix.lower() or ('.pdf' if kind == 'pdf' else '.img')
        source_copy = src_dir / (base + suffix)
        try:
            if not (source_copy.exists() and source_copy.stat().st_size == len(data)): source_copy.write_bytes(data)
        except Exception: source_copy.write_bytes(data)
        coords_csv = deliver_dir / (base + '.csv')
        write_coords_csv(doc, coords_csv)
        doc['input_sha256'] = sha256
        doc['artifact_base'] = base
        doc['artifacts'] = {'result_json': str(full_saved_to), 'source': str(source_copy), 'coords_csv': str(coords_csv)}
        doc['review_token'] = review_token(doc)
        doc['saved_to'] = str(full_saved_to)
        saved_to = str(full_saved_to)
        _write_doc(full_saved_to, doc)
        try: (outdir / 'latest.json').write_text(json.dumps(doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')
        except Exception: pass
        if args.parcel:
            matches = match_parcels(doc, args.parcel)
            if not matches:
                avail = [parcel_summary(x) for x in (doc.get('parcels') or [])]
                hint = '未匹配宗地。可用: ' + '; '.join('%s:%s(%s点, %s亩)' % (p.get('id'), p.get('name'), p.get('point_count'), p.get('area_mu')) for p in avail) if avail else '该结果没有 parcels 宗地分组。'
                return fail('未匹配宗地: ' + str(args.parcel), hint, {'available': avail})
            if len(matches) > 1:
                cand = [parcel_summary(x) for x in matches]
                return fail('该条件匹配到 %d 块宗地，请指明具体哪一块/哪一个编号或面积。' % len(matches), '候选: ' + ', '.join('%s(%s)' % (x.get('id'), x.get('name')) for x in matches), {'candidates': cand})
            source = str(full_saved_to)
            full_artifacts = dict(doc.get('artifacts') or {})
            full_base = base
            doc = select_subset(doc, matches, args.parcel, source_saved_to=source)
            chosen_ids = [str(q.get('id')) for q in matches]
            suffix_ids = re.sub(r'[^A-Za-z0-9_.-]+', '_', '_'.join(chosen_ids)).strip('._-') or 'selection'
            sel_base = full_base + '-' + suffix_ids
            doc['artifact_base'] = sel_base
            sel_csv = deliver_dir / (sel_base + '.csv')
            write_coords_csv(doc, sel_csv)
            sel_path = next_available(outdir / (sel_base + '.json'))
            doc['artifacts'] = {'result_json': str(sel_path), 'source': full_artifacts.get('source'), 'coords_csv': str(sel_csv)}
            doc['source_artifacts'] = full_artifacts
            doc['input_sha256'] = sha256
            doc['review_token'] = review_token(doc)
            saved_to = str(sel_path)
            doc['summary'] = '已选择 %d 块宗地 / %d 个坐标点（%s），来自完整识别；source_saved_to=%s' % (len(matches), len(doc.get('points', [])), matches[0].get('name'), source)
        # review_state/issues are part of the OCR/parse contract. Do not hide partial success: ok stays true, but unresolved blocking issues remain visible.
        if 'review_state' not in doc:
            from review_state import refresh_review_state
            refresh_review_state(doc)
        doc['ok'] = True; doc['saved_to'] = str(saved_to); doc['input_sha256'] = sha256; doc['cache_hit'] = bool(cache_hit)
        if 'summary' not in doc:
            if cache_hit: doc['summary'] = '缓存命中：识别到 %d 个坐标点，%d 宗地' % (len(doc.get('points', [])), len(doc.get('parcels') or []))
            elif inner and inner.get('summary') is not None: doc['summary'] = inner.get('summary')
        if args.page and not cache_hit: doc['requested_pages_1based'] = args.page
        if args.page and cache_hit: doc['cache_note'] = 'requested --page ignored because complete cached result was used; add --force to re-OCR selected pages'
        if args.out:
            try:
                out = Path(args.out).expanduser(); out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            except Exception as exc: return fail('写入 --out 失败: ' + type(exc).__name__ + ': ' + str(exc))
        doc.setdefault('meta', {})['client_elapsed_ms'] = int(round((time.perf_counter() - t_entry) * 1000))
        # Persist enriched doc (artifact paths/review token) and keep latest.json in sync for full results.
        _write_doc(Path(saved_to), doc)
        if not args.parcel:
            (Path(cfg['outputDir']) / 'latest.json').write_text(json.dumps(doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')
        if args.out:
            try:
                out = Path(args.out).expanduser(); out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            except Exception as exc: return fail('写入 --out 失败: ' + type(exc).__name__ + ': ' + str(exc))
        if args.copy_to:
            wanted = []
            for key in ('result_json', 'source', 'coords_csv'):
                val = (doc.get('artifacts') or {}).get(key)
                if val: wanted.append(val)
            try:
                copied = copy_paths_to_dir(wanted, args.copy_to)
                doc['copy_to'] = {'directory': str(Path(args.copy_to).expanduser().resolve()), 'files': copied}
                _write_doc(Path(saved_to), doc)
            except Exception as exc: return fail('--copy-to 另存失败: ' + type(exc).__name__ + ': ' + str(exc))
        audit_log(cfg.get('logDir'), doc.get('file') or p.name, sha256, ['json', 'csv', 'source'])
        return emit(doc if args.full else stdout_view(doc))
    except Exception as exc:
        return fail(type(exc).__name__ + ': ' + str(exc), ('请查看 ' + str(Path(cfg['logDir'])) + '，并确认配置和模型缓存路径。') if cfg else '请检查 --config 指向的 xyocr config.json。')


if __name__ == '__main__':
    sys.exit(main())
