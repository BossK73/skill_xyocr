#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Apply explicit user corrections to a saved xyocr review draft (new revision).

The original revision file is never modified.  Each call writes a new revision JSON,
recomputes derived values, re-runs deterministic geometry checks, returns a diff and
a fresh review_token.  Old tokens are invalidated by the current-revision index.
"""
from __future__ import annotations
import argparse
import copy
import json
import math
import sys
from datetime import datetime
from pathlib import Path

from artifact_store import next_available, review_token, write_coords_csv
from geometry_rules import coord_ok, polygon_area, sync_geometry_issues
from review_state import is_open, refresh_review_state


def emit(obj, code=0):
    try: sys.stdout.reconfigure(encoding="utf-8")
    except Exception: pass
    print(json.dumps(obj, ensure_ascii=False))
    return code


def _num(v, name):
    try:
        f = float(v)
    except Exception:
        raise ValueError("%s 必须是数字: %r" % (name, v))
    if not math.isfinite(f): raise ValueError("%s 不是有限数字: %r" % (name, v))
    return f


def _coord(v, name):
    f = _num(v, name)
    if not coord_ok(f, 0): raise ValueError("%s 数值范围异常: %r" % (name, v))
    return f


def _issue(doc, issue_id):
    for it in doc.get("issues") or []:
        if it.get("id") == issue_id: return it
    raise ValueError("issue_id 不存在: %s" % issue_id)


def _find_point(doc, op):
    pts = doc.get("points") or []
    if op.get("order") is not None:
        try: order = int(op["order"])
        except Exception: raise ValueError("order 必须是整数: %r" % op.get("order"))
        hit = [p for p in pts if p.get("order") == order]
        if not hit: raise ValueError("找不到 order=%s 的点" % order)
        return hit[0]
    pid = op.get("point_id"); parid = op.get("parcel_id")
    hit = [p for p in pts if (not pid or p.get("point_id") == pid) and (not parid or p.get("parcel_id") == parid)]
    if len(hit) != 1: raise ValueError("set_point/delete_point 需要唯一的 order，或 parcel_id+point_id；匹配到 %d 个点" % len(hit))
    return hit[0]


def _parcel(doc, op):
    parid = op.get("parcel_id"); hint = op.get("parcel_hint") or op.get("parcel")
    arr = doc.get("parcels") or []
    hit = [p for p in arr if (not parid or p.get("id") == parid) and (not hint or (hint in str(p.get("name") or "") or hint == p.get("id")))]
    if len(hit) != 1: raise ValueError("add_point 需要唯一的 parcel_id 或 parcel_hint；匹配到 %d 个宗地" % len(hit))
    return hit[0]


def _recalc(doc):
    """Recompute all order/area/page values derived from the corrected point list."""
    pts = doc.get("points") or []
    parcels = doc.get("parcels") or []
    # Capture membership before renumbering: parcel_order is the stable internal
    # key; point_orders is the previous explicit membership (legacy fallback).
    old_by_order = {p.get("order"): p for p in pts}
    member_ids = []
    for pi, par in enumerate(parcels, 1):
        po = par.get("order") or pi
        mem = [p for p in pts if p.get("parcel_order") == po]
        if not mem:
            mem = [old_by_order.get(o) for o in (par.get("point_orders") or [])]
            mem = [p for p in mem if p is not None]
        if not mem:
            mem = [p for p in pts if p.get("parcel_id") == par.get("id")]
        member_ids.append({id(p) for p in mem})
    for i, p in enumerate(pts, 1):
        p["order"] = i
        p["id"] = "pt_%04d" % i
    for pi, par in enumerate(parcels, 1):
        par["order"] = par.get("order") or pi
        kids = [p for p in pts if id(p) in member_ids[pi - 1]]
        for k in kids:
            k["parcel_order"] = par["order"]
        par["point_orders"] = [p["order"] for p in kids]
        par["point_ids"] = [p.get("point_id") for p in kids]
        par["point_count"] = len(kids)
        if kids:
            area = polygon_area(kids)
            par["area_m2"] = area; par["area_mu"] = round(area / 666.6666667, 3)
            if par.get("declared_area_m2") is not None:
                try: par["area_delta_m2"] = round(area - float(par["declared_area_m2"]), 2)
                except Exception: pass
            pages = sorted(set(int(p.get("page") or 0) for p in kids))
            par["pages"] = pages
            par["page_roles"] = ["start"] + ["continue"] * (len(pages) - 1)
            par["page"] = pages[0]
        else:
            par["area_m2"] = 0; par["area_mu"] = 0
            if par.get("declared_area_m2") is not None: par["area_delta_m2"] = round(-float(par["declared_area_m2"]), 2)
            par["pages"] = []; par["page_roles"] = []; par["page"] = 0
    for pm in doc.get("pages") or []:
        pm["points_count"] = sum(1 for p in pts if p.get("page") == pm.get("page"))
    page_index = []
    for pm in doc.get("pages") or []:
        hits = [p for p in (doc.get("parcels") or []) if pm.get("page") in (p.get("pages") or [p.get("page", 0)])]
        if hits:
            page_index.append({"page": pm.get("page"), "parcel_ids": [p.get("id") for p in hits],
                               "roles": {str(p.get("id")): ("start" if pm.get("page") == (p.get("pages") or [p.get("page")])[0] else "continue") for p in hits}})
    doc["page_index"] = page_index
    (doc.setdefault("meta", {}))["parcel_count"] = len(doc.get("parcels") or [])
    return doc


def _point_key(p):
    return (str(p.get("parcel_id") or ""), str(p.get("point_id") or ""), int(p.get("order") or 0))


def diff_documents(old, new):
    """Compact old -> new diff for the mandatory second review display."""
    def keymap(doc):
        out = {}
        for p in doc.get("points") or []:
            k = (str(p.get("parcel_id") or ""), str(p.get("point_id") or ""))
            if sum(1 for q in doc.get("points") or [] if (str(q.get("parcel_id") or ""), str(q.get("point_id") or "")) == k) > 1:
                k = k + (int(p.get("order") or 0),)
            out[k] = p
        return out
    a = keymap(old); b = keymap(new)
    added = []; removed = []; changed = []
    for k, p in b.items():
        if k not in a:
            added.append({"order": p.get("order"), "parcel_id": p.get("parcel_id"), "point_id": p.get("point_id"),
                          "x": p.get("x"), "y": p.get("y"), "page": p.get("page")})
        else:
            q = a[k]; fields = {}
            for f in ("x", "y", "page", "point_id", "converted_x", "converted_y"):
                if q.get(f) != p.get(f): fields[f] = {"from": q.get(f), "to": p.get(f)}
            if fields: changed.append({"order": p.get("order"), "parcel_id": p.get("parcel_id"),
                                       "point_id": p.get("point_id"), "fields": fields})
    for k, q in a.items():
        if k not in b:
            removed.append({"order": q.get("order"), "parcel_id": q.get("parcel_id"), "point_id": q.get("point_id"),
                            "x": q.get("x"), "y": q.get("y"), "page": q.get("page")})
    ia = {str(i.get("id")): i for i in (old.get("issues") or []) if isinstance(i, dict)}
    ib = {str(i.get("id")): i for i in (new.get("issues") or []) if isinstance(i, dict)}
    issue_changes = []
    for iid in sorted(set(ia) | set(ib)):
        x = ia.get(iid); y = ib.get(iid)
        if x is None:
            issue_changes.append({"id": iid, "change": "added", "status": y.get("status") or "open", "kind": y.get("kind"), "message": y.get("message")})
        elif y is None:
            issue_changes.append({"id": iid, "change": "removed", "status": x.get("status") or "open", "kind": x.get("kind")})
        elif (x.get("status") or "open") != (y.get("status") or "open") or bool(x.get("blocking")) != bool(y.get("blocking")):
            issue_changes.append({"id": iid, "change": "status", "status_from": x.get("status") or "open",
                                  "status_to": y.get("status") or "open", "kind": y.get("kind"), "message": y.get("message")})
    return {"revision_from": int(old.get("revision") or 0), "revision_to": int(new.get("revision") or 0),
            "points_added": added, "points_removed": removed, "points_changed": changed,
            "issue_changes": issue_changes,
            "summary": "%d added, %d removed, %d changed, %d issue changes" % (len(added), len(removed), len(changed), len(issue_changes))}


def apply_patch(doc, ops, note=""):
    """Return a corrected deep copy. Operations are validated before writing."""
    if not isinstance(ops, list) or not ops: raise ValueError("补丁 corrections 必须是非空数组")
    out = copy.deepcopy(doc)
    out.pop("confirmation", None)
    # A preauthorization is bound to the exact scope/revision/token the user
    # saw.  Corrections change the data, so the old receipt must not carry over:
    # the corrected revision requires a fresh explicit confirmation/preauth.
    out.pop("preauthorize_ready", None)
    out.pop("preauthorization", None)
    old_revision = int(doc.get("revision") or 0)
    new_revision = old_revision + 1
    for idx, op in enumerate(ops, 1):
        if not isinstance(op, dict): raise ValueError("corrections[%d] 不是对象" % idx)
        action = str(op.get("action") or "set_point")
        issue_id = op.get("issue_id")
        if issue_id: _issue(out, issue_id)
        if action == "set_point":
            p = _find_point(out, op)
            fields = [k for k in ("x", "y", "page", "point_id", "converted_x", "converted_y") if k in op]
            if not fields: raise ValueError("set_point 至少提供 x 或 y")
            for k in fields:
                if k in ("x", "y", "converted_x", "converted_y"):
                    p[k] = round(_coord(op[k], k), 6)
                elif k == "page":
                    p["page"] = max(0, int(op[k]))
                elif k == "point_id":
                    p["point_id"] = str(op[k])
            if issue_id: _issue(out, issue_id)["status"] = "resolved"
        elif action == "add_point":
            par = _parcel(out, op)
            if not op.get("point_id"): raise ValueError("add_point 缺少 point_id")
            if any(p.get("parcel_id") == par.get("id") and p.get("point_id") == op["point_id"] for p in out["points"]):
                raise ValueError("该宗地已存在 point_id=%s；如要改值请用 set_point" % op["point_id"])
            x = _coord(op.get("x"), "x"); y = _coord(op.get("y"), "y")
            page = int(op.get("page") if op.get("page") is not None else (par.get("pages") or [par.get("page", 0)])[0])
            cxn = round(_coord(op["converted_x"], "converted_x"), 6) if op.get("converted_x") is not None else None
            cyn = round(_coord(op["converted_y"], "converted_y"), 6) if op.get("converted_y") is not None else None
            newp = {"id": "", "order": None, "parcel_id": par.get("id"), "parcel_name": par.get("name"),
                    "parcel_order": par.get("order"), "point_id": str(op["point_id"]), "x": round(x, 6),
                    "y": round(y, 6), "converted_x": cxn, "converted_y": cyn, "page": page,
                    "source": "manual_correction", "certainty": "high", "confidence": None, "bbox": None,
                    "raw_text": "manual correction", "manual": True, "issue_id": issue_id}
            pts = out["points"]; after = op.get("after_point_id")
            if after:
                hit = [p for p in pts if p.get("parcel_id") == par.get("id") and p.get("point_id") == after]
                if not hit: raise ValueError("after_point_id 不存在: %s" % after)
                pos = pts.index(hit[0]) + 1
            else:
                same = [i for i, p in enumerate(pts) if p.get("parcel_id") == par.get("id")]
                pos = (same[-1] + 1) if same else len(pts)
            pts.insert(pos, newp)
            if issue_id: _issue(out, issue_id)["status"] = "resolved"
        elif action == "delete_point":
            p = _find_point(out, op); out["points"].remove(p)
            if issue_id: _issue(out, issue_id)["status"] = "resolved"
        elif action == "dismiss_issue":
            it = _issue(out, issue_id); it["status"] = "waived"
            it["resolution_note"] = str(op.get("note") or note or "user dismissed")
        else:
            raise ValueError("不支持的 correction action: %s" % action)
        if issue_id:
            it = _issue(out, issue_id)
            it["resolution_note"] = str(op.get("note") or note or "")
            it["resolved_revision"] = new_revision
    _recalc(out)
    out["revision"] = new_revision
    sync_geometry_issues(out, new_revision)
    refresh_review_state(out)
    out["review_state"]["revision"] = new_revision
    hist = list(out.get("correction_history") or [])
    hist.append({"revision": new_revision, "applied_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                 "note": str(note or ""), "operations": copy.deepcopy(ops)})
    out["correction_history"] = hist
    out["last_diff"] = diff_documents(doc, out)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Apply an explicit user correction patch and create a new revision (original untouched).")
    ap.add_argument("--input", required=True, help="saved xyocr result JSON (saved_to)")
    ap.add_argument("--patch", required=True, help="JSON operation list or {note, corrections} object")
    ap.add_argument("--note", default="", help="optional audit note for this correction revision")
    ap.add_argument("--out", default=None, help="optional path for new result JSON; default sibling *-rNN.json")
    ap.add_argument("--config", default=None, help="xyocr config.json (accepted for a consistent command line)")
    args = ap.parse_args(argv)
    try:
        from review_result import build_markdown
        from result_store import register_current, is_current_revision
        from path_util import atomic_write_json
        from service_ctl import load_config
        src = Path(args.input).expanduser(); doc = json.loads(src.read_text(encoding="utf-8-sig"))
        cfg = load_config(args.config) if args.config else None
        check_dir = Path(cfg.get("outputDir")) if cfg and cfg.get("outputDir") else src.parent
        if not is_current_revision(check_dir, doc, src):
            raise ValueError("STALE_REVIEW_RESULT: input is not the current revision")
        patch = json.loads(Path(args.patch).expanduser().read_text(encoding="utf-8-sig"))
        if isinstance(patch, dict):
            ops = patch.get("corrections") or patch.get("changes") or patch.get("operations") or []
            note = args.note or patch.get("note") or ""
        else:
            ops = patch; note = args.note
        out = apply_patch(doc, ops, note=note)
        rev = out["revision"]
        if args.out:
            dest = Path(args.out).expanduser()
            if dest.resolve() == src.resolve(): raise ValueError("--out 不能覆盖原始识别结果")
            if dest.exists() or dest.with_suffix(".csv").exists():
                raise ValueError("--out 已存在，拒绝覆盖旧修订: %s" % dest)
            dest.parent.mkdir(parents=True, exist_ok=True)
        else:
            base = src.with_name(src.stem + "-r%02d" % rev)
            dest = base.with_suffix(".json")
            if dest.exists() or dest.with_suffix(".csv").exists():
                dest = next_available(dest)
            while dest.with_suffix(".csv").exists():
                dest = next_available(dest)
        csvpath = dest.with_suffix(".csv")
        arts = dict(out.get("artifacts") or {})
        try:
            write_coords_csv(out, csvpath)
            arts["coords_csv"] = str(csvpath)
        except Exception:
            pass
        arts["result_json"] = str(dest)
        out["artifacts"] = arts
        out["revision_parent"] = str(src)
        out["saved_to"] = str(dest)
        out["artifact_base"] = dest.stem
        out["review_token"] = review_token(out)
        out["ok"] = True
        atomic_write_json(dest, out)
        register_current(check_dir, out, dest)
        try:
            md = build_markdown(out, 0, show_diff=True)
        except Exception:
            md = ""
        return emit({"ok": True, "saved_to": str(dest), "revision": out["revision"],
                     "review_state": out["review_state"], "review_token": out["review_token"],
                     "issue_count": len(out.get("issues") or []),
                     "issue_summary": [{"id": i.get("id"), "status": i.get("status"), "blocking": bool(i.get("blocking"))} for i in (out.get("issues") or [])],
                     "diff": out.get("last_diff"), "markdown": md})
    except Exception as exc:
        return emit({"ok": False, "error": type(exc).__name__ + ": " + str(exc),
                     "hint": "请检查 --input 与 --patch JSON；原识别结果不会被修改。"}, 1)


if __name__ == "__main__":
    raise SystemExit(main())
