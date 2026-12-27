#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Draw OCR points as CLOSED REDLINE LWPOLYLINEs via accoreconsole + BatchPolyLine.lsp.

Every parcel is always a closed polyline. If the OCR JSON has a `parcels` array,
each parcel is drawn as a separate closed polyline; otherwise the selected points
form one closed polyline.
"""
from __future__ import annotations
import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

from service_ctl import load_config, default_config_path, restore_filedia, sync_accoreconsole, accoreconsole_status
from path_util import ascii_tmpdir
import result_store
from parcel_select import match_parcels, parcel_summary
from artifact_store import review_token, copy_paths_to_dir, audit_log, default_delivery_dir
from review_state import open_issues, issue_brief

CONFIG = None
OUTPUT_DIR = None
LOG_DIR = None


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError('参数错误: ' + message)


def _configure(cfg):
    global CONFIG, OUTPUT_DIR, LOG_DIR
    CONFIG = cfg
    OUTPUT_DIR = Path(cfg['outputDir'])
    LOG_DIR = Path(cfg['logDir'])
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)


def log_line(message):
    if LOG_DIR is None: return
    try:
        with open(LOG_DIR / 'draw_dwg.log', 'a', encoding='utf-8') as fp:
            fp.write(datetime.now().astimezone().isoformat(timespec='seconds') + ' ' + str(message) + '\n')
    except Exception:
        pass


def _decimal(v):
    s = ('%.15f' % float(v)).rstrip('0').rstrip('.')
    if s in ('', '-0'): s = '0'
    return s


def _parse_order_filter(order_arg):
    if not order_arg: return None
    wanted = set()
    for token in str(order_arg).replace('，', ',').split(','):
        token = token.strip()
        if not token: continue
        try: wanted.add(int(token))
        except Exception: raise ValueError('--order 必须是逗号分隔的整数列表: ' + str(order_arg))
    return wanted


def load_points_by_order(input_path):
    if isinstance(input_path, dict):
        data = input_path
    else:
        data = json.loads(Path(input_path).read_text(encoding='utf-8-sig'))
    if isinstance(data, list): data = {'points': data}
    if not isinstance(data, dict): raise ValueError('输入 JSON 必须是对象或 points 数组')
    raw_points = data.get('points')
    if not isinstance(raw_points, list): raise ValueError('输入 JSON 缺少 points 数组')
    by_order = {}
    for idx, item in enumerate(raw_points):
        if not isinstance(item, dict): raise ValueError('points[%d] 不是对象' % idx)
        try: order = int(item.get('order', idx + 1))
        except Exception: raise ValueError('points[%d] order 无效' % idx)
        try: x = float(item['x']); y = float(item['y'])
        except Exception: raise ValueError('points[%d] 的 x/y 无效' % idx)
        if not (math.isfinite(x) and math.isfinite(y)): raise ValueError('points[%d] 的 x/y 不是有限数值' % idx)
        if order in by_order: raise ValueError('points 中出现重复 order: ' + str(order))
        p = {'order': order, 'x': x, 'y': y, 'point_id': item.get('point_id'), 'page': item.get('page')}
        by_order[order] = p
    if not by_order: raise ValueError('输入 JSON 的 points 为空')
    return data, by_order


def _coord_key(p):
    try: return (round(float(p.get('x')), 6), round(float(p.get('y')), 6))
    except Exception: return None


def _dedupe_group_points(group):
    """DWG needs unique sequence: drop adjacent equal coords, cross-page suffix overlap, and closing duplicate."""
    pts = list(group.get('points') or []); orders = list(group.get('orders') or [])
    res = []; res_orders = []; adj = 0; overlap = 0; closing = 0; i = 0
    while i < len(pts):
        p = pts[i]
        if res and _coord_key(res[-1]) == _coord_key(p):
            adj += 1; i += 1; continue
        prev_page = res[-1].get('page') if res else None
        if res and p.get('page') is not None and prev_page is not None and p.get('page') != prev_page:
            maxk = min(len(res), len(pts) - i); found = 0
            for k in range(maxk, 0, -1):
                if [_coord_key(q) for q in res[-k:]] == [_coord_key(q) for q in pts[i:i+k]]:
                    found = k; break
            if found:
                overlap += found; i += found; continue
        res.append(p); res_orders.append(orders[i]); i += 1
    while len(res) > 1 and _coord_key(res[0]) == _coord_key(res[-1]):
        res.pop(); res_orders.pop(); closing += 1
    if len(res) < 3:
        raise ValueError('去重后只剩 %d 个唯一点；闭合用地红线至少需要 3 个点。' % len(res))
    group['points'] = res; group['orders'] = res_orders
    group['duplicates_removed'] = adj + overlap + closing
    group['dedupe_counts'] = {'adjacent': adj, 'cross_page_overlap': overlap, 'closing': closing}
    return group

def build_groups(data, by_order, wanted):
    '''Return [{id,name,orders,points}] for each parcel. All groups are closed.'''
    parcels = data.get('parcels') or []
    groups = []
    used = set()
    if parcels:
        for i, parcel in enumerate(parcels, 1):
            if not isinstance(parcel, dict): continue
            pid = str(parcel.get('id') or ('parcel_%02d' % i))
            p_orders = parcel.get('point_orders')
            if not isinstance(p_orders, list):
                p_orders = [int(pt['order']) for pt in data.get('points', []) if isinstance(pt, dict) and str(pt.get('parcel_id')) == pid]
            sel = []
            for o in p_orders:
                try: o = int(o)
                except Exception: continue
                if o in by_order and (wanted is None or o in wanted): sel.append(o)
            used.update(int(o) for o in p_orders if str(o).lstrip('-').isdigit())
            if not sel: continue
            name = parcel.get('name') or pid
            if len(sel) < 3:
                raise ValueError('地块 %s 只选中 %d 点；闭合用地红线至少需要 3 个点，请调整 --order。' % (name, len(sel)))
            groups.append({'id': pid, 'name': name, 'orders': sel, 'points': [by_order[o] for o in sel]})
        if wanted is None and not groups: raise ValueError('parcels 数组没有可用的点顺序')
        if wanted is not None:
            missing = sorted(wanted - set(by_order))
            if missing: raise ValueError('--order 含不存在的 order: ' + ','.join(map(str, missing)))
        if not groups: raise ValueError('--order 没有选中任何地块点')
        for g in groups: _dedupe_group_points(g)
        return groups
    orders = list(by_order) if wanted is None else [o for o in by_order if o in wanted]
    orders.sort()
    if wanted is not None:
        missing = sorted(wanted - set(by_order))
        if missing: raise ValueError('--order 含不存在的 order: ' + ','.join(map(str, missing)))
    if not orders: raise ValueError('筛选后没有可绘制的坐标点')
    if len(orders) < 3:
        raise ValueError('闭合用地红线至少需要 3 个点；当前选中 %d 个。' % len(orders))
    groups.append({'id': 'single', 'name': None, 'orders': orders, 'points': [by_order[o] for o in orders]})
    for g in groups: _dedupe_group_points(g)
    return groups


def choose_output(output_arg, base, drawings_dir):
    if output_arg:
        out = Path(output_arg).expanduser()
        if not out.is_absolute(): out = Path.cwd() / out
        if out.suffix.lower() != '.dwg': out = out.with_suffix('.dwg')
    else:
        out = Path(drawings_dir) / (str(base) + '.dwg')
    out.parent.mkdir(parents=True, exist_ok=True)
    stem = out.stem; suffix = out.suffix; n = 2
    while out.exists() or out.with_suffix('.dxf').exists():
        out = out.with_name(stem + '-' + str(n) + suffix); n += 1
    return out


def _ascii_tmpdir(prefix='xyocr_draw_'):
    """Create a temp directory whose full path is pure ASCII for accoreconsole."""
    return ascii_tmpdir(prefix)


def _lisp_str(value):
    return '"' + str(value).replace('\\', '/').replace('"', '\"') + '"'


def _result(ok, **kw):
    out = {'ok': ok}; out.update(kw); return out


def main(argv=None):
    success = False
    dwg_path = None
    dxf_path = None
    temp_root = None
    filedia_restore = None
    t0 = time.perf_counter()
    try:
        ap = JsonArgumentParser(description='Draw CLOSED REDLINE LWPOLYLINEs via AutoCAD Core Console + BatchPolyLine.lsp. Parcel-aware.')
        source_group = ap.add_mutually_exclusive_group(required=True)
        source_group.add_argument('--input', help='JSON containing points[] and optional parcels[] (saved xyocr result)')
        source_group.add_argument('--merge-id', help='confirmed multi-image merge id: draw the combined result view from current single-image results')
        ap.add_argument('--config', default=None, help='path to xyocr config.json')
        ap.add_argument('--output', default=None, help='target DWG (default: <deliver-dir>/<artifact_base>.dwg plus matching .dxf)')
        ap.add_argument('--deliver-dir', default=None, help='directory for final DWG/DXF (default: result deliver_dir, else WorkBuddy session workspace = cwd)')
        ap.add_argument('--order', default=None, help='comma-separated order values to keep; parcel membership is preserved')
        ap.add_argument('--parcel', default=None, help='parcel criterion: ordinal (第一块), parcel_01, name substring, point-id, or area (23.87亩)')
        ap.add_argument('--confirm-token', default=None, help='REQUIRED except for a user-preauthorized ready result: review_token from reading_submit.py/review_result.py/confirm_result.py; pass after the user explicitly confirms')
        ap.add_argument('--copy-to', default=None, help='also copy resulting DWG+DXF to this directory (user-requested extra location)')
        args = ap.parse_args(argv)
        cfg = load_config(args.config or default_config_path())
        _configure(cfg)
        # Every entry syncs the AutoCAD state machine; this never blocks OCR.
        ac = sync_accoreconsole(cfg, save=True)
        fr = cfg.get('firstRunState')
        if not ac.get('selected'):
            msg = ('NEEDS_USER_CHOICE: 检测到多个 accoreconsole.exe，请让用户选择并运行 first_run.py select-accore <path>'
                   if ac.get('needs_user_choice') else 'accoreconsole.exe not found')
            return json.dumps(_result(False, error=msg, autocad=ac, needs_user_choice=bool(ac.get('needs_user_choice')),
                                      candidates=ac.get('candidates') if ac.get('needs_user_choice') else None,
                                      hint=ac.get('next_action') or 'install AutoCAD or set accoreConsoleExe in config.json'), ensure_ascii=False)
        preflight_ok = isinstance(fr, dict) and bool(fr.get('drawingPreflightDone'))
        pf_exe = str(fr.get('drawingPreflightExe') or '') if isinstance(fr, dict) else ''
        if preflight_ok and pf_exe and os.path.normcase(pf_exe) != os.path.normcase(str(cfg.get('accoreConsoleExe') or '')):
            preflight_ok = False
        if not preflight_ok:
            return json.dumps(_result(False, error='DRAWING_PREFLIGHT_REQUIRED: 首次绘图前尚未完成 AutoCAD 选项预检', needs_drawing_preflight=True, autocad=ac, hint='请先运行 python scripts/first_run.py preflight；通过后 drawingPreflightDone 才会置为 true。'), ensure_ascii=False)
        merged_mode = bool(args.merge_id)
        if merged_mode and args.confirm_token:
            raise ValueError('--merge-id 与 --confirm-token 不能同时使用：合并绘制要所有成员单图已确认，不使用单图 token')
        if merged_mode:
            from merge_output import build_merged_document
            try:
                data = build_merged_document(Path(cfg['outputDir']), args.merge_id, require_confirmed=True)
            except ValueError as exc:
                message = str(exc)
                needs_confirm = ('MERGED_MEMBER_UNCONFIRMED' in message or 'MERGED_VIEW_BLOCKED' in message)
                if 'MERGED_VIEW_BLOCKED' in message:
                    hint = '合并后的宗地出现新的未决阻断项：先逐条核对并更正单图，重新确认后再画。'
                elif needs_confirm:
                    hint = '先按 §4 逐张确认单图结果，再按合并结果绘制。'
                else:
                    hint = '请先确认当前合并关系与各单图结果，或重新运行 merge_cache.py check。'
                return json.dumps(_result(False, error=message, needs_confirmation=needs_confirm,
                                          hint=hint, merge_id=args.merge_id), ensure_ascii=False)
            data, by_order = load_points_by_order(data)
        else:
            data, by_order = load_points_by_order(args.input)
        # A final drawing needs the current review_token.  The documented exception
        # (restored from 1.0.x/1.1.0): the user explicitly preauthorized at the start
        # and the current revision has no open issue.  The authorization is recorded
        # in doc['preauthorization'] with a receipt file.
        if not merged_mode:
            preauthorized_ready = result_store.preauthorization_allows(data)
            expected_token = review_token(data)
            supplied_token = str(args.confirm_token or '').strip()
            if not result_store.is_current_revision(Path(cfg['outputDir']), data, args.input):
                return json.dumps(_result(False, error='STALE_REVIEW_RESULT: 该文件不是其 scope 的当前修订；请重新展示当前修订并取得新确认。',
                                          needs_confirmation=True, review_token=expected_token,
                                          hint='重新运行 review_result.py --input <当前当前修订 JSON> 并再次向用户确认。'), ensure_ascii=False)
            if not preauthorized_ready:
                if not supplied_token:
                    return json.dumps(_result(False, error='USER_CONFIRMATION_REQUIRED: 先向用户展示识别结果并取得明确确认', needs_confirmation=True, hint='先向用户展示 review_result 的表格与 issues；用户明确确认后传当前 review_token。若用户本轮开头已明确预授权无存疑即画，reading_submit/ocr_job autoread 加 --preauthorize-ready。', review_token=expected_token, point_count=len(data.get('points') or []), parcel_count=len(data.get('parcels') or [])), ensure_ascii=False)
                if supplied_token != expected_token:
                    return json.dumps(_result(False, error='确认令牌无效：结果已变化，请重新展示最新结果并取得用户确认', needs_confirmation=True, hint='重新展示最新识别结果，用户确认后使用新 review_token。', review_token=expected_token), ensure_ascii=False)
        swap_xy = bool(cfg.get('swapXY', True))
        accore = str(cfg.get('accoreConsoleExe') or '')
        wanted = _parse_order_filter(args.order)
        if args.parcel:
            matches = match_parcels(data, args.parcel)
            if not matches:
                avail = [parcel_summary(p) for p in (data.get('parcels') or [])]
                hint = '该结果没有 parcels 宗地分组；请改用 --order，或提供有 parcels 的 JSON。'
                if avail: hint = '可用宗地: ' + ', '.join('%s:%s(%s点,%s亩)' % (p.get('id'), p.get('name'), p.get('point_count'), p.get('area_mu')) for p in avail)
                return json.dumps(_result(False, error='未匹配宗地: ' + str(args.parcel), hint=hint, available=avail), ensure_ascii=False)
            if len(matches) > 1:
                cand = [parcel_summary(p) for p in matches]
                hint = '该条件匹配到多块宗地，请进一步指定: ' + ', '.join('%s(%s)' % (p.get('id'), p.get('name')) for p in matches)
                return json.dumps(_result(False, error='宗地条件不唯一: ' + str(args.parcel), hint=hint, candidates=cand), ensure_ascii=False)
            pset = set()
            for o in (matches[0].get('point_orders') or []):
                try: pset.add(int(o))
                except Exception: pass
            wanted = pset if wanted is None else (wanted & pset)
            if not wanted:
                return json.dumps(_result(False, error='--parcel 与 --order 没有交集', hint='去掉 --order 或改选该宗地内的点。'), ensure_ascii=False)
        groups = build_groups(data, by_order, wanted)
        script_dir = Path(__file__).resolve().parent
        lsp = script_dir / 'BatchPolyLine.lsp'
        if not lsp.is_file():
            lsp = script_dir.parent / 'assets' / 'BatchPolyLine.lsp'
        template = script_dir / 'empty_r2010.dwg'
        if not template.is_file():
            template = script_dir.parent / 'assets' / 'empty_r2010.dwg'
        if not lsp.is_file() or not template.is_file():
            return json.dumps(_result(False, error='xyocr drawing assets missing', hint='Reinstall the complete xyocr SKILL kit (scripts/BatchPolyLine.lsp and scripts/empty_r2010.dwg).'), ensure_ascii=False)
        # Record the confirmation only after all request/result validation succeeds
        # (--parcel match, --order, group sizes, assets).  Invalid options must not
        # leave a confirmation receipt or a confirmed index behind.  confirm_result
        # is idempotent for the same token, so a prior confirm_result.py call is not
        # duplicated by this internal call.
        if not merged_mode:
            try:
                result_store.confirm_result(Path(cfg['outputDir']), args.input,
                                             token=None if preauthorized_ready else supplied_token,
                                             note='preauthorized ready result' if preauthorized_ready else 'draw_dwg confirmation')
            except Exception as exc:
                return json.dumps(_result(False, error='STALE_REVIEW_RESULT: ' + str(exc), needs_confirmation=True, review_token=expected_token), ensure_ascii=False)
        artifact_base = str(data.get('artifact_base') or (Path(args.input).stem if args.input else args.merge_id))
        if args.parcel and not data.get('selection'):
            artifact_base += '-' + re.sub(r'[^A-Za-z0-9_.-]+', '_', str(matches[0].get('id') or 'parcel'))
        if args.order:
            artifact_base += '-order-' + re.sub(r'[^A-Za-z0-9_.-]+', '_', str(args.order))
        if args.deliver_dir:
            deliver_dir = Path(args.deliver_dir).expanduser()
        elif data.get('deliver_dir'):
            deliver_dir = Path(data['deliver_dir']).expanduser()
        else:
            deliver_dir = default_delivery_dir()
        deliver_dir = deliver_dir.resolve(); deliver_dir.mkdir(parents=True, exist_ok=True)
        dwg_path = choose_output(args.output, artifact_base, deliver_dir)
        dxf_path = dwg_path.with_suffix('.dxf')
        # accoreconsole reads its script as ANSI: draw from a pure-ASCII temp path,
        # then move the finished DWG/DXF to the (possibly non-ASCII) objects path.
        temp_root = _ascii_tmpdir('xyocr_draw_')
        work_dwg = temp_root / 'draw.dwg'
        work_dxf = temp_root / 'draw.dxf'
        work_lsp = temp_root / 'BatchPolyLine.lsp'
        shutil.copyfile(str(template), str(work_dwg))
        shutil.copyfile(str(lsp), str(work_lsp))
        point_files, status_files, script_lines = [], [], []
        draw_calls = []
        for gi, g in enumerate(groups, 1):
            ptf = temp_root / ('points_%02d.txt' % gi)
            stf = temp_root / ('status_%02d.txt' % gi)
            with open(ptf, 'w', encoding='ascii', newline='\n') as fp:
                for p in g['points']:
                    # Surveying/table X is northing and Y is easting. CAD X=easting(table Y), CAD Y=northing(table X).
                    # BatchPolyLine expects its input as northing then easting (CAD Y then CAD X).
                    cad_x = p['y'] if swap_xy else p['x']
                    cad_y = p['x'] if swap_xy else p['y']
                    fp.write(_decimal(cad_y) + ' ' + _decimal(cad_x) + '\n')
            point_files.append(ptf); status_files.append(stf)
            draw_calls.append('(xyocr-draw-file ' + _lisp_str(ptf) + ' 1 ' + _lisp_str(stf) + ')')
        script_lines = ['(setvar "CMDECHO" 0)', '(setvar "ISAVEBAK" 0)', '(setvar "FILEDIA" 0)', '(setvar "CMDDIA" 0)', '(setvar "SECURELOAD" 0)', '(load ' + _lisp_str(work_lsp) + ')', '(setq *xyocr_ok* T)']
        for call in draw_calls: script_lines.append('(if *xyocr_ok* (setq *xyocr_ok* ' + call + '))')
        script_lines += ['(if *xyocr_ok* (progn (command "_.QSAVE") (princ "\nXYOCR_QSAVE_OK\n")) (princ "\nXYOCR_DRAW_FAILED\n"))']
        script_lines += ['(if *xyocr_ok* (progn (command "_.DXFOUT" ' + _lisp_str(work_dxf) + ' "16") (princ "\nXYOCR_DXFOUT_OK\n")))']
        script_lines += ['(vl-catch-all-apply \'setvar (list "FILEDIA" 1))']
        script_lines += ['(princ)', '']
        script_path = temp_root / 'draw.scr'
        script_path.write_text('\n'.join(script_lines), encoding='utf-8', newline='\n')
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        timeout = float(cfg.get('drawTimeoutSec') or 180)
        try:
            proc = subprocess.run([accore, '/i', str(work_dwg), '/s', str(script_path)], capture_output=True, timeout=timeout, creationflags=flags)
        except subprocess.TimeoutExpired:
            filedia_restore = restore_filedia(accore, template, timeout=90, work_dir=temp_root)
            log_line('FILEDIA_RESTORE source=timeout ok=%s error=%s' % ((filedia_restore or {}).get('ok'), (filedia_restore or {}).get('error', '')))
            raise RuntimeError('accoreconsole timed out after %ss' % timeout)
        filedia_restore = restore_filedia(accore, template, timeout=90, work_dir=temp_root)
        if not (filedia_restore or {}).get('ok'):
            log_line('FILEDIA_RESTORE_FAILED source=draw value=%s error=%s' % ((filedia_restore or {}).get('value', ''), (filedia_restore or {}).get('error', '')))
            filedia_retry = restore_filedia(accore, template, timeout=90, work_dir=temp_root)
            if (filedia_retry or {}).get('ok'):
                filedia_restore = filedia_retry
            else:
                filedia_restore = filedia_retry or filedia_restore
        stdout = (proc.stdout or b'').decode('utf-8', 'replace')
        details = []; total_drawn = 0; bad = []
        for gi, (g, stf) in enumerate(zip(groups, status_files), 1):
            st = stf.read_text(encoding='utf-8-sig', errors='replace').strip().splitlines() if stf.is_file() else []
            line = st[-1] if st else ''
            if not line.startswith('OK'):
                bad.append('%d:%s' % (gi, line or 'no status')); continue
            m = re.search(r'vertices=(\d+)', line)
            n = int(m.group(1)) if m else len(g['points'])
            total_drawn += n
            details.append({'id': g['id'], 'name': g['name'], 'points_drawn': n, 'closed': True, 'orders': g['orders'], 'duplicates_removed': g.get('duplicates_removed', 0), 'dedupe_counts': g.get('dedupe_counts')})
        if proc.returncode != 0 or bad or len(details) != len(groups):
            raise RuntimeError('accoreconsole/BatchPolyLine failed: exit=%s bad=%s' % (proc.returncode, '; '.join(bad) or 'not all parcels produced OK'))
        magic = work_dwg.read_bytes()[:6].decode('ascii', 'replace') if work_dwg.is_file() else ''
        versions = {'AC1015':'R2000','AC1018':'R2004','AC1021':'R2007','AC1024':'R2010','AC1027':'R2013','AC1032':'R2018'}
        if magic not in versions or work_dwg.stat().st_size < 1000:
            raise RuntimeError('output is not a recognized AutoCAD DWG (magic=%r, size=%s)' % (magic, work_dwg.stat().st_size if work_dwg.exists() else 0))
        dxf_bytes = work_dxf.stat().st_size if work_dxf.is_file() else 0
        dxf_head = work_dxf.read_bytes()[:200].decode('ascii', 'ignore') if dxf_bytes else ''
        if dxf_bytes < 1000 or 'SECTION' not in dxf_head:
            raise RuntimeError('DXF output missing or invalid: %s' % work_dxf)
        # Move the finished drawings from the ASCII temp dir to the delivery dir.
        shutil.move(str(work_dwg), str(dwg_path))
        shutil.move(str(work_dxf), str(dxf_path))
        success = True
        result = _result(True, dwg_path=str(dwg_path), dxf_path=str(dxf_path), dxf_bytes=dxf_bytes, points_drawn=total_drawn, closed=True, engine='accoreconsole_lisp', dwg_version=versions[magic], xy_swapped=swap_xy, parcels_drawn=len(details), parcel_details=details, orders=[o for g in groups for o in g['orders']], artifacts_written=True, elapsed_ms=int(round((time.perf_counter() - t0) * 1000)))
        if merged_mode:
            result['merge_id'] = args.merge_id
            result['merged_members'] = len((data.get('derived_from_merge') or {}).get('members') or [])
            result['merged_dedupe'] = data.get('merge_dedupe') or {}
        result['filedia_restored'] = bool((filedia_restore or {}).get('ok'))
        if filedia_restore and not filedia_restore.get('ok'):
            result['filedia_restore_error'] = filedia_restore.get('error', '')
        if not result['filedia_restored']:
            # FILEDIA must be restored to 1 for the user's normal AutoCAD use.
            # Do not report a usable success if both attempts failed (exit code 1).
            result['ok'] = False
            result['error'] = ('FILEDIA_NOT_RESTORED: AutoCAD FILEDIA could not be restored to 1: '
                               + str((filedia_restore or {}).get('error', '')))
            result['hint'] = 'DWG/DXF were written, but check FILEDIA=1 in AutoCAD before continuing.'
            return json.dumps(result, ensure_ascii=False)
        if args.copy_to:
            try:
                result['copy_to'] = {'directory': str(Path(args.copy_to).expanduser().resolve()), 'files': copy_paths_to_dir([dwg_path, dxf_path], args.copy_to)}
            except Exception as exc:
                result['copy_error'] = type(exc).__name__ + ': ' + str(exc)
        audit_log(LOG_DIR, data.get('file') or Path(args.input).name, data.get('input_sha256') or (data.get('meta') or {}).get('input_sha256') or '', ['dwg', 'dxf'])
        return json.dumps(result, ensure_ascii=False)
    except Exception as exc:
        log_line('DRAW_ERROR ' + type(exc).__name__ + ': ' + str(exc))
        try:
            if LOG_DIR is not None and 'stdout' in locals():
                (LOG_DIR / 'draw_dwg_accore.log').write_text(stdout[-12000:], encoding='utf-8')
        except Exception:
            pass
        hint = '请检查 config.json 的 accoreConsoleExe 与 outputDir，以及 logs/draw_dwg.log。'
        if LOG_DIR is not None: hint = '请检查 config.json 的 accoreConsoleExe 与 outputDir，以及 ' + str(LOG_DIR / 'draw_dwg.log') + '。'
        return json.dumps(_result(False, error=type(exc).__name__ + ': ' + str(exc), hint=hint), ensure_ascii=False)
    finally:
        if not success:
            for q in (dwg_path, dxf_path):
                if q is not None:
                    try: q.unlink()
                    except Exception: pass
        if temp_root is not None:
            shutil.rmtree(str(temp_root), ignore_errors=True)


if __name__ == '__main__':
    try: sys.stdout.reconfigure(encoding='utf-8')
    except Exception: pass
    _out = main()
    print(_out)
    try:
        sys.exit(0 if json.loads(_out).get('ok') else 1)
    except Exception:
        sys.exit(1)
