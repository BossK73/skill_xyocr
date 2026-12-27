#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Render recognition results plus structured review issues for user review.

This script only displays data; it never edits the saved result.  Unresolved blocking
issues are shown to the user for confirmation: the user may confirm the current result
as-is (no patch required) or give corrections (apply_corrections.py) and review again.
"""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path
from artifact_store import review_token
from review_state import refresh_review_state, issue_brief, open_issues


def _diff_markdown(diff):
    if not isinstance(diff, dict):
        return []
    out = ["", "## 更正 diff（修订 %s → %s）" % (diff.get("revision_from"), diff.get("revision_to")), ""]
    for p in diff.get("points_added") or []:
        out.append("- 新增点: order=%s %s x=%s y=%s page=%s" % (p.get("order"), p.get("point_id"), p.get("x"), p.get("y"), p.get("page")))
    for p in diff.get("points_removed") or []:
        out.append("- 删除点: order=%s %s x=%s y=%s page=%s" % (p.get("order"), p.get("point_id"), p.get("x"), p.get("y"), p.get("page")))
    for p in diff.get("points_changed") or []:
        parts = "%s %s" % (p.get("parcel_id"), p.get("point_id"))
        for f, v in (p.get("fields") or {}).items():
            parts += "; %s: %s -> %s" % (f, v.get("from"), v.get("to"))
        out.append("- 改动: " + parts)
    for c in diff.get("issue_changes") or []:
        out.append("- issue %s %s: %s -> %s" % (c.get("id"), c.get("change"), c.get("status_from", "-"), c.get("status_to", c.get("status", "-"))))
    if not (diff.get("points_added") or diff.get("points_removed") or diff.get("points_changed") or diff.get("issue_changes")):
        out.append("- （无字段变化）")
    return out


def build_markdown(doc, limit=0, show_diff=False):
    pts = doc.get("points") or []
    parcels = doc.get("parcels") or []
    lines = ["## 识别结果（请确认后才可绘制）", ""]
    lines.append("- 源文件: %s" % doc.get("file"))
    lines.append("- 识别点数: %d；宗地数: %d" % (len(pts), len(parcels)))
    lines.append("- 结果文件: %s" % doc.get("saved_to"))
    lines.append("- 来源: %s；revision %s" % (doc.get("source") or doc.get("meta", {}).get("source") or "", doc.get("revision", 0)))
    if doc.get("confirmation"):
        c = doc["confirmation"]
        lines.append("- 此结果来自用户确认的修订 r%s（confirmed_at=%s）" % (c.get("revision"), c.get("confirmed_at")))
    if doc.get("preauthorize_ready"):
        pa = doc.get("preauthorization") if isinstance(doc.get("preauthorization"), dict) else {}
        lines.append("- 预授权记录（preauthorize_ready=true，granted_at=%s，note=%s）：无未决 issue 的 ready 结果可免再确认。" % (pa.get("granted_at") or "", pa.get("note") or ""))
    if doc.get("meta", {}).get("ocr_pipeline"):
        lines.append("- OCR 路径: %s（%s DPI）" % (doc["meta"].get("ocr_pipeline"), doc["meta"].get("ocr_dpi")))
    for p in parcels:
        lines.append("- %s / %s: %s点，%s m²（%s亩），pages=%s，source=%s，坐标:%s" % (p.get("id"), p.get("name"), p.get("point_count"), p.get("area_m2"), p.get("area_mu"), p.get("pages"), p.get("source"), p.get("coordinate_system")))
        if p.get("duplicate_of"):
            lines.append("  - 与 %s 坐标完全一致（重复来源候选，请由用户层确认/去重）" % p.get("duplicate_of"))
    lines += ["", "| order | parcel_id | point_id | x | y | page | source | certainty |", "|---:|---|---|---:|---:|---:|---|---|"]
    shown = pts if not limit or limit <= 0 else pts[:limit]
    for p in shown:
        lines.append("| %s | %s | %s | %s | %s | %s | %s | %s |" % (p.get("order"), p.get("parcel_id") or "", p.get("point_id") or "", p.get("x"), p.get("y"), p.get("page"), p.get("source") or "", p.get("certainty") or ""))
    if len(shown) < len(pts): lines.append("| … | | | | | | | |")
    if limit and limit > 0 and len(shown) < len(pts):
        lines.append("")
        lines.append("**PARTIAL：仅显示前 %d / %d 个点。此截断视图不可用于确认或绘图；请去掉 --limit 重新查看完整表格。**" % (len(shown), len(pts)))
    if show_diff or doc.get("last_diff"):
        lines += _diff_markdown(doc.get("last_diff"))
    st = doc.get("review_state") or {}
    issues = doc.get("issues") or []
    opened = open_issues(doc)
    blocking = open_issues(doc, blocking_only=True)
    lines.append("- 状态: %s；问题 %s（未决 %s，阻断 %s）；revision %s" % (st.get("status"), st.get("issue_count", len(issues)), st.get("open_issue_count", len(opened)), st.get("blocking_open_count", len(blocking)), doc.get("revision", 0)))
    if issues:
        lines += ["", "## 待核对问题（请逐项让用户确认或更正）", "", "| issue_id | 级别 | 页 | 状态 | 问题 |", "|---|---|---:|---|---|"]
        for it in issues:
            msg = str(it.get("message") or "").replace("|", "\\|").replace("\n", " ")
            lines.append("| %s | %s | %s | %s | %s |" % (it.get("id") or "", "blocking" if it.get("blocking") else "warning", "" if it.get("page") is None else (it.get("page") + 1), it.get("status") or "open", msg))
        lines += ["", "请按 issue_id 向用户逐项说明（页码按 1 起算）。用户确认是误报并接受这些 issue 时，直接使用当前 review_token，无需写 patch 或 dismiss_issue；用户给出更正值时，才用 apply_corrections.py --patch 写入更正并重新展示；合并组仍须按 SKILL.md §1c 确认合并关系。"]
    if not opened and doc.get("preauthorize_ready"):
        lines += ["", "**门禁**：当前单图已有免确认授权且无未决 issue → 该单图结果可免再确认；若属于合并组，仍须按 SKILL.md §1c 确认合并关系后才能 `draw_dwg.py --merge-id`。"]
    elif not opened:
        lines += ["", "**门禁**：以上识别结果须按 SKILL.md 当前场景的最终回复规则向用户确认；用户确认后传 review_token 给 draw_dwg.py --confirm-token。"]
    elif blocking:
        lines += ["", "**门禁**：有未决 blocking issue（blocking_open_count=%d）。请把上面 issues 与表格给用户核对；用户确认是误报并接受这些 issue 后，传当前 review_token 给 draw_dwg.py --confirm-token（无需 patch）；需更正则用 apply_corrections.py 后重新展示；若属于合并组，按 SKILL.md §1c 处理合并关系与绘制。用户确认即已接受列出的未决 issue。" % len(blocking)]
    else:
        lines += ["", "**门禁**：有未决 warning。请把上面 issues 给用户核对；用户确认后传当前 review_token 给 draw_dwg.py --confirm-token；若属于合并组，按 SKILL.md §1c 处理合并关系与绘制。确认误报无需逐项 dismiss 或写 patch。"]
    return "\n".join(lines)


def main(argv=None):
    try: sys.stdout.reconfigure(encoding="utf-8")
    except Exception: pass
    ap = argparse.ArgumentParser(description="Show recognized points/parcels and review issues for mandatory pre-draw user confirmation.")
    ap.add_argument("--input", required=True, help="saved xyocr result JSON (saved_to)")
    ap.add_argument("--limit", type=int, default=0, help="show at most N point rows (0=all)")
    ap.add_argument("--json", action="store_true", help="emit structured JSON with markdown, review_state, issues and review_token")
    ap.add_argument("--config", default=None, help="xyocr config.json (accepted for a consistent command line; also syncs AutoCAD state)")
    args = ap.parse_args(argv)
    try:
        src = Path(args.input).expanduser(); doc = json.loads(src.read_text(encoding="utf-8-sig"))
        try:
            from service_ctl import load_config, default_config_path, sync_accoreconsole
            sync_accoreconsole(load_config(args.config or default_config_path()), save=True)
        except Exception:
            pass
        refresh_review_state(doc)
        token = review_token(doc)
        md = build_markdown(doc, args.limit)
        partial = bool(args.limit and args.limit > 0 and len(doc.get("points") or []) > args.limit)
        if partial:
            token = None
        blocking = [issue_brief(i) for i in open_issues(doc, blocking_only=True)]
        gate = ("PARTIAL view: rerun without --limit; no review token is issued for a truncated view" if partial else
                "show the table and issues to the user; after explicit confirmation pass the current review_token to draw_dwg.py --confirm-token; no patch is needed to accept an issue")
        if args.json:
            print(json.dumps({"ok": True, "partial": partial, "review_token": token, "point_count": len(doc.get("points") or []), "parcel_count": len(doc.get("parcels") or []), "revision": doc.get("revision", 0), "review_state": doc.get("review_state"), "blocking_issues": blocking, "issue_count": len(doc.get("issues") or []), "markdown": md, "gate": gate, "source": doc.get("source"), "confirmation": doc.get("confirmation")}, ensure_ascii=False))
        else:
            print(md)
            if partial:
                print(); print("PARTIAL: re-run without --limit to issue a review token for the full table.")
            else:
                print(); print("REVIEW_TOKEN=" + token)
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__ + ": " + str(exc), "hint": "传入 reading_submit.py 或 apply_corrections.py 返回的 saved_to 结果 JSON。"}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
