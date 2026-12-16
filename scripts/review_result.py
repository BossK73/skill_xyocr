#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Render recognition results plus structured review issues for user review.

The reviewer (orchestration) layer asks the user to correct open issues before
drawing. This script only displays data; it never edits the saved result.
"""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path
from artifact_store import review_token
from review_state import refresh_review_state, issue_brief, open_issues


def build_markdown(doc, limit=0):
    pts = doc.get('points') or []
    parcels = doc.get('parcels') or []
    lines = ['## 识别结果（请确认后才可绘制）', '']
    lines.append('- 源文件: %s' % doc.get('file'))
    lines.append('- 识别点数: %d；宗地数: %d' % (len(pts), len(parcels)))
    lines.append('- 结果文件: %s' % doc.get('saved_to'))
    if doc.get('meta', {}).get('ocr_pipeline'):
        lines.append('- OCR 路径: %s（%s）' % (doc['meta'].get('ocr_pipeline'), doc['meta'].get('ocr_dpi')))
    for p in parcels:
        lines.append('- %s / %s: %s点，%s m²（%s亩），pages=%s，source=%s，坐标:%s' % (p.get('id'), p.get('name'), p.get('point_count'), p.get('area_m2'), p.get('area_mu'), p.get('pages'), p.get('source'), p.get('coordinate_system')))
        if p.get('duplicate_of'):
            lines.append('  - 与 %s 坐标完全一致（重复来源候选，请由用户层确认/去重）' % p.get('duplicate_of'))
        if p.get('declared_area_m2') is not None:
            lines.append('  - 图注面积 %s m²，顶点计算差 %s m²' % (p.get('declared_area_m2'), p.get('area_delta_m2')))
    lines += ['', '| order | parcel_id | point_id | x | y | page | source |', '|---:|---|---|---:|---:|---:|---|']
    shown = pts if not limit or limit <= 0 else pts[:limit]
    for p in shown:
        lines.append('| %s | %s | %s | %s | %s | %s | %s |' % (p.get('order'), p.get('parcel_id') or '', p.get('point_id') or '', p.get('x'), p.get('y'), p.get('page'), p.get('source') or ''))
    if len(shown) < len(pts): lines.append('| … | | | | | | |')
    st = doc.get('review_state') or {}
    issues = doc.get('issues') or []
    opened = open_issues(doc)
    blocking = open_issues(doc, blocking_only=True)
    lines.append('- 复核状态: %s；问题 %s（未决 %s，阻断 %s）；revision %s' % (st.get('status'), st.get('issue_count', len(issues)), st.get('open_issue_count', len(opened)), st.get('blocking_open_count', len(blocking)), doc.get('revision', 0)))
    if issues:
        lines += ['', '## 待核对问题（请逐项让用户确认或更正）', '', '| issue_id | 级别 | 页 | 状态 | 问题 |', '|---|---|---:|---|---|']
        for it in issues:
            msg = str(it.get('message') or '').replace('|', '\\|').replace('\n', ' ')
            lines.append('| %s | %s | %s | %s | %s |' % (it.get('id') or '', 'blocking' if it.get('blocking') else 'warning', '' if it.get('page') is None else (it.get('page') + 1), it.get('status') or 'open', msg))
        lines += ['', '请按 issue_id 向用户逐项说明（页码按 1 起算）。用户确认是误报并按当前结果绘制时，直接使用当前 review_token，无需写 patch 或 dismiss_issue；用户给出更正值时，才用 apply_corrections.py --patch 写入更正并重新展示。']
    if not opened:
        lines += ['', '**门禁**：以上识别结果仍须先展示给用户并明确询问是否按此结果绘制；用户确认后传 review_token 给 draw_dwg.py --confirm-token。']
    elif blocking:
        lines += ['', '**门禁**：有未决 blocking issue（blocking_open_count=%d）。请只把上面 issues 给用户核对；用户确认是误报并同意按当前结果绘制后，直接传当前 review_token 给 draw_dwg.py --confirm-token（无需 patch）；需更正则用 apply_corrections.py 后重新展示。' % len(blocking)]
    else:
        lines += ['', '**门禁**：有未决 warning。请只把上面 issues 给用户核对；用户确认后传当前 review_token 给 draw_dwg.py --confirm-token。确认误报无需逐项 dismiss 或写 patch。']
    return '\n'.join(lines)


def main(argv=None):
    try: sys.stdout.reconfigure(encoding='utf-8')
    except Exception: pass
    ap = argparse.ArgumentParser(description='Show recognized points/parcels and review issues for mandatory pre-draw user confirmation.')
    ap.add_argument('--input', required=True, help='saved xyocr result JSON (the saved_to returned by ocr_call.py/apply_corrections.py)')
    ap.add_argument('--limit', type=int, default=0, help='show at most N point rows (0=all)')
    ap.add_argument('--json', action='store_true', help='emit structured JSON with markdown, review_state, issues and review_token')
    args = ap.parse_args(argv)
    try:
        src = Path(args.input).expanduser(); doc = json.loads(src.read_text(encoding='utf-8-sig'))
        refresh_review_state(doc)
        token = review_token(doc)
        md = build_markdown(doc, args.limit)
        blocking = [issue_brief(i) for i in open_issues(doc, blocking_only=True)]
        if args.json:
            print(json.dumps({'ok': True, 'review_token': token, 'point_count': len(doc.get('points') or []), 'parcel_count': len(doc.get('parcels') or []), 'revision': doc.get('revision', 0), 'review_state': doc.get('review_state'), 'blocking_issues': blocking, 'issue_count': len(doc.get('issues') or []), 'markdown': md, 'gate': ('BLOCKED: fix unresolved blocking issues first' if blocking else 'show markdown; ask explicit user confirmation before draw_dwg.py --confirm-token')}, ensure_ascii=False))
        else:
            print(md); print(); print('REVIEW_TOKEN=' + token)
        return 0
    except Exception as exc:
        print(json.dumps({'ok': False, 'error': type(exc).__name__ + ': ' + str(exc), 'hint': '传入 ocr_call.py 或 apply_corrections.py 返回的 saved_to 完整结果 JSON。'}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    sys.exit(main())
