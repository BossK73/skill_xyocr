#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Export xyocr points JSON to coordinate CSV/XLSX (parcel-aware)."""
from __future__ import annotations
import argparse
import csv
import json
import sys
from datetime import datetime
from pathlib import Path
from parcel_select import match_parcels, parcel_summary, select_subset
from service_ctl import load_config, default_config_path
from artifact_store import audit_log


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError('参数错误: ' + message)


def emit(obj, code=0):
    try: sys.stdout.reconfigure(encoding='utf-8')
    except Exception: pass
    print(json.dumps(obj, ensure_ascii=False))
    return code


def _unique_output(p):
    if not p.exists(): return p
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    q = p.with_name(p.stem + '_' + stamp + p.suffix)
    n = 2
    while q.exists():
        q = p.with_name(p.stem + '_' + stamp + '_' + str(n) + p.suffix)
        n += 1
    return q


HEADERS = ['order', 'parcel_id', 'parcel_name', 'parcel_order', 'point_id', 'x', 'y', 'converted_x', 'converted_y', 'page', 'source', 'confidence', 'raw_text']


def main(argv=None):
    try:
        ap = Parser(description='Export xyocr coordinate points to CSV/XLSX (with parcel grouping when present).')
        source_group = ap.add_mutually_exclusive_group(required=True)
        source_group.add_argument('--input', help='saved result JSON (or latest.json)')
        source_group.add_argument('--merge-id', help='confirmed multi-image merge id: export one combined CSV/XLSX from current single-image results')
        ap.add_argument('--output', required=True, help='target .csv or .xlsx path')
        ap.add_argument('--format', choices=['csv', 'xlsx'], default=None)
        ap.add_argument('--parcel', default=None, help='optional parcel criterion: 第一块, parcel_01, name substring, point id, or area')
        ap.add_argument('--config', default=None, help='xyocr config.json')
        args = ap.parse_args(argv)
        cfg = None
        try:
            cfg = load_config(args.config or default_config_path())
        except Exception:
            if args.config:
                raise
            cfg = None
        if args.merge_id:
            if not cfg or not cfg.get('outputDir'):
                raise ValueError('--merge-id requires a readable config.json with outputDir')
            from merge_output import build_merged_document
            d = build_merged_document(Path(cfg['outputDir']), args.merge_id)
            src = None
        else:
            src = Path(args.input).expanduser()
            d = json.loads(src.read_text(encoding='utf-8-sig'))
        if args.parcel:
            matches = match_parcels(d, args.parcel)
            if not matches:
                return emit({'ok': False, 'error': '未匹配宗地: ' + str(args.parcel), 'available': [parcel_summary(p) for p in (d.get('parcels') or [])]}, 1)
            if len(matches) > 1:
                return emit({'ok': False, 'error': '宗地条件不唯一: ' + str(args.parcel), 'candidates': [parcel_summary(p) for p in matches]}, 1)
            d = select_subset(d, matches, args.parcel, source_saved_to=(str(src) if src else d.get('merge_path')))
        pts = d.get('points') or []
        parcels = d.get('parcels') or []
        out = Path(args.output).expanduser()
        fmt = args.format or ('xlsx' if out.suffix.lower() == '.xlsx' else 'csv')
        if fmt == 'xlsx' and out.suffix.lower() != '.xlsx': out = out.with_suffix('.xlsx')
        if fmt == 'csv' and out.suffix.lower() != '.csv': out = out.with_suffix('.csv')
        out.parent.mkdir(parents=True, exist_ok=True)
        out = _unique_output(out)
        rows = [[p.get(k) for k in HEADERS] for p in pts]
        if fmt == 'csv':
            with open(out, 'w', newline='', encoding='utf-8-sig') as fp:
                w = csv.writer(fp); w.writerow(HEADERS); w.writerows(rows)
        else:
            from openpyxl import Workbook
            wb = Workbook(); ws = wb.active; ws.title = 'coordinates'
            ws.append(HEADERS)
            for r in rows: ws.append(r)
            widths = [7, 11, 20, 11, 10, 13, 13, 14, 14, 7, 17, 11, 40]
            for i, width in enumerate(widths, 1):
                ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = width
            if parcels:
                ps = wb.create_sheet('parcels')
                p_headers = ['id', 'order', 'name', 'page', 'pages', 'page_roles', 'source', 'point_count', 'closed', 'area_m2', 'area_mu', 'coordinate_system', 'converted_coordinate_system', 'point_orders', 'point_ids']
                ps.append(p_headers)
                for p in parcels:
                    ps.append([p.get(k) for k in p_headers[:-2]] + [','.join(map(str, p.get('point_orders') or [])), ','.join(map(str, p.get('point_ids') or []))])
                for i, width in enumerate([11, 6, 22, 7, 12, 18, 17, 11, 8, 11, 10, 18, 22, 36, 40], 1):
                    ps.column_dimensions[ps.cell(row=1, column=i).column_letter].width = width
            wb.save(str(out))
        try:
            audit_log((cfg or {}).get('logDir'), d.get('file') or src.name, d.get('input_sha256') or (d.get('meta') or {}).get('input_sha256') or '', [fmt])
        except Exception:
            pass
        result = {'ok': True, 'output': str(out), 'format': fmt, 'rows': len(rows), 'parcels': len(parcels),
                  'input': str(src) if src is not None else None, 'parcel_criterion': args.parcel,
                  'matched_parcel_ids': [p.get('id') for p in parcels]}
        if args.merge_id:
            result['merge_id'] = args.merge_id
            result['merged_member_count'] = len((d.get('derived_from_merge') or {}).get('members') or [])
        return emit(result)
    except Exception as exc:
        return emit({'ok': False, 'error': type(exc).__name__ + ': ' + str(exc), 'hint': '请检查 --input 的 xyocr 结果 JSON / --merge-id 的合并缓存，以及 --output 参数。'}, 1)


if __name__ == '__main__':
    sys.exit(main())
