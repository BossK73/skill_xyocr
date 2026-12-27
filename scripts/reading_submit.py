#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Submit a model/user coordinate reading (xyocr.reading.v2) into a reviewable result.

This is the ONLY entry point that turns evidence (page images / OCR tokens) into a
coordinate result document.  It performs deterministic schema/number/geometry checks
and never re-interprets the page layout itself.
"""
from __future__ import annotations
import argparse
import copy
import json
import math
import re
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

from artifact_store import make_artifact_base, next_available, review_token
from geometry_rules import (COORD_LIMIT, coord_ok, dedupe_points, geometry_conditions,
                            polygon_area, sync_geometry_issues)
from ocr_contract import READING_SCHEMA, READING_SCHEMA_VERSION, RESULT_SCHEMA
from path_util import atomic_write_json, atomic_write_text
from review_state import is_open, issue_brief, refresh_review_state
from result_store import normalize_input_type, filename_input_type

VALID_SOURCES = ("vision", "ocr_text", "both", "user")
_SHA256_RE = re.compile(r"[0-9a-f]{64}")


def valid_input_sha(value):
    return isinstance(value, str) and bool(_SHA256_RE.fullmatch(value))


def require_input_sha(value):
    sha = str(value or "").lower()
    if not valid_input_sha(sha):
        raise ValueError("input_sha256 must be 64 lowercase hex characters ([0-9a-f]{64})")
    return sha


def reading_rules_text():
    """Short self-service rule reference; avoids reading this file's source."""
    return "\n".join([
        "xyocr reading.v2 提交规则（与 SKILL.md §3 同一口径）",
        "1. 引用：evidence_refs 写 evidence 的完整 token id（如 ocr:t0001）或 page id（如 page-001）；不要缩写 t0001（解析不到）。",
        "2. source=ocr_text 或 both：--evidence 必传；每点至少一个 evidence_refs；point_id（NFKC/去空白/大写后）须在 OCR token 文本的独立片段中出现。",
        "   缺 evidence -> blocking missing_evidence；缺 refs -> blocking missing_evidence_ref；点号查无 -> blocking point_id_unverified；无法解析的 ref -> 仅 warning unknown_evidence_ref。",
        "3. source=vision：evidence_refs 用 page-NNN。--evidence 可省或仍传（vision 不触发 point_id_unverified；但带 --evidence 时所有 source 的每点都须有 evidence_refs，缺为 blocking missing_evidence_ref）。",
        "   省略 --evidence 时，reading 顶层要写 64 位小写十六进制 input_sha256，并建议写 file、artifact_base。无 evidence 时非 page-NNN 的 ref -> 仅 warning vision_ref_unverified。",
        "4. certainty 只接受 high|medium|low；low -> blocking low_certainty_point；其他非空值 -> certainty=unknown 且仅 warning certainty_unrecognized。",
        "5. trusted=false 且没有任何 blocking issue -> 自动补 blocking reading_marked_untrusted。",
        "6. evidence 自带 issues 按原 blocking 布尔值导入（不强制改成 blocking）。",
        "遇到 OCR 漏读/误读点号而看图改正时用 source=vision，不要用 both；不确定按本说明（reading_submit.py --show-rules）和 SKILL §3，不要 Read/Grep reading_submit.py 源码。",
    ])


def _num(v):
    try:
        f = float(v)
    except Exception:
        return None
    return f if math.isfinite(f) else None


class _IssueBook:
    def __init__(self, issues, prefix="issue"):
        self.issues = issues
        self.prefix = prefix
        self.used = {str(i.get("id")) for i in issues if isinstance(i, dict) and i.get("id")}
        self.n = len(self.used)

    def new_id(self):
        while True:
            self.n += 1
            cand = "%s_%04d" % (self.prefix, self.n)
            if cand not in self.used:
                self.used.add(cand)
                return cand

    def add(self, kind, message, blocking=False, **kw):
        it = {"id": self.new_id(), "kind": str(kind), "blocking": bool(blocking),
              "status": "open", "message": str(message)}
        for k in ("page", "point_id", "parcel_id", "seq", "observed", "certainty", "source"):
            if kw.get(k) is not None:
                it[k] = kw[k]
        self.issues.append(it)
        return it


def normalize_reading_issues(reading):
    out = []
    used = set()
    seq = 0
    for it in (reading.get("issues") or []):
        if not isinstance(it, dict):
            continue
        seq += 1
        iid = str(it.get("id") or "")
        if not iid or iid in used:
            iid = "issue_%04d" % seq
            while iid in used:
                seq += 1
                iid = "issue_%04d" % seq
        used.add(iid)
        row = {"id": iid, "kind": str(it.get("kind") or "reading_issue"),
               "blocking": bool(it.get("blocking")), "status": str(it.get("status") or "open"),
               "message": str(it.get("message") or "")}
        for k in ("page", "point_id", "parcel_id", "seq", "observed", "certainty"):
            if it.get(k) is not None:
                row[k] = it[k]
        if it.get("resolution_note"):
            row["resolution_note"] = str(it["resolution_note"])
        out.append(row)
    return out


def _evidence_index(evidence):
    tokens = {}; page_ids = set()
    if evidence:
        for t in evidence.get("tokens") or []:
            tokens[str(t.get("id") or "")] = t
        for pg in evidence.get("pages") or []:
            page_ids.add(str(pg.get("id") or ""))
    return tokens, page_ids


def _norm_point_id(s):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(s or ''))).upper()


def _evidence_id_sets(evidence):
    """All standalone token pieces per page, used to verify a point id exists in OCR text."""
    out = {}
    for t in (evidence or {}).get('tokens') or []:
        pg = int(t.get('page') or 0)
        s = unicodedata.normalize('NFKC', str(t.get('text') or '')).upper()
        pieces = re.split(r'[\s,，;；:：()（）/\\|]+', s)
        bucket = out.setdefault(pg, set())
        for piece in pieces:
            piece = piece.strip()
            if piece:
                bucket.add(piece)
    return out


def _ref_resolves(ref, tokens, page_ids):
    if ref in tokens or ref in page_ids:
        return True
    if ":" in ref and ref.split(":", 1)[-1] in tokens:
        return True
    if ref.startswith("ocr:") and ref[4:] in tokens:
        return True
    return False


def build_result(reading, evidence=None, evidence_path=None, cfg=None,
                 artifact_base=None, filename=None, created_at=None):
    """Pure builder: reading + evidence -> result document (revision 0)."""
    if not isinstance(reading, dict):
        raise ValueError("reading must be a JSON object")
    if reading.get("schema") and reading.get("schema") != READING_SCHEMA:
        raise ValueError("unsupported reading schema: %r (expected %s)" % (reading.get("schema"), READING_SCHEMA))
    src = str(reading.get("source") or "ocr_text")
    if src not in VALID_SOURCES:
        raise ValueError("reading.source must be one of %s" % ", ".join(VALID_SOURCES))
    sha = str(reading.get("input_sha256") or (evidence or {}).get("input_sha256") or "").lower()
    if evidence is not None:
        esha = str(evidence.get("input_sha256") or "").lower()
        if esha and sha and esha != sha:
            raise ValueError("input_sha256 mismatch: reading %s != evidence %s" % (sha[:12], esha[:12]))
        sha = sha or esha
    if not sha:
        raise ValueError("input_sha256 is required (reading or evidence)")
    sha = require_input_sha(sha)
    fname = str(filename or (evidence or {}).get("file") or reading.get("file") or "user-input")
    input_type = normalize_input_type(reading.get("input_type"))
    if not input_type:
        meta = (evidence or {}).get("meta") if isinstance((evidence or {}).get("meta"), dict) else {}
        input_type = normalize_input_type(meta.get("input_type"))
    if not input_type:
        page_sources = {str(p.get("source") or "") for p in ((evidence or {}).get("pages") or [])
                        if isinstance(p, dict)}
        if "pdf_render" in page_sources:
            input_type = "pdf"
        elif "input_image" in page_sources:
            input_type = "image"
    if not input_type:
        input_type = filename_input_type(fname)
    input_type = input_type or "unknown"
    issues = normalize_reading_issues(reading)
    book = _IssueBook(issues)
    tokens, page_ids = _evidence_index(evidence)
    id_sets = _evidence_id_sets(evidence) if evidence is not None else {}
    all_id_set = set().union(*id_sets.values()) if id_sets else set()
    if evidence is None:
        # Vision and user readings are valid without OCR evidence.  A vision reading is
        # its own evidence (the subagent observed the prepared page images).
        if src in ("ocr_text", "both"):
            book.add("missing_evidence", "读数来源为 ocr_text/both，但没有提供 OCR evidence。", blocking=True)
    else:
        for it in (evidence.get("issues") or []):
            if not isinstance(it, dict):
                continue
            book.add(str(it.get("kind") or "ocr_issue"), str(it.get("message") or ""),
                     blocking=bool(it.get("blocking")), page=it.get("page"), source="evidence")
    parcels_in = reading.get("parcels")
    if not parcels_in:
        flat = reading.get("points") or []
        parcels_in = [{"id": "parcel_01", "name": "宗地红线", "points": flat}] if flat else []
    built = []
    global_order = 0
    seen_parcel_ids = set()
    for pi, pin in enumerate(parcels_in, 1):
        if not isinstance(pin, dict):
            continue
        pid = str(pin.get("id") or "parcel_%02d" % pi)
        if pid in seen_parcel_ids:
            book.add("duplicate_parcel_id", "parcel id=%s 重复；每个宗地 id 必须唯一，请更正。" % pid,
                     blocking=True, parcel_id=pid)
        seen_parcel_ids.add(pid)
        pname = str(pin.get("name") or pid)
        kids = []
        raw_pts = pin.get("points") or []
        for j, pt in enumerate(raw_pts, 1):
            if not isinstance(pt, dict):
                book.add("point_not_object", "%s 的第 %d 个点不是对象。" % (pid, j), blocking=True, parcel_id=pid)
                continue
            x = _num(pt.get("x")); y = _num(pt.get("y"))
            if not coord_ok(x, y):
                book.add("coordinate_invalid",
                         "%s 第 %d 点的 x/y 缺失、非有限或超出 ±%g。" % (pid, j, COORD_LIMIT),
                         blocking=True, parcel_id=pid, point_id=str(pt.get("point_id") or ""),
                         observed=[pt.get("x"), pt.get("y")])
                continue
            given_pid = str(pt.get("point_id") or "").strip()
            generated_pid = (not given_pid) or str(pt.get("point_id_source") or "").lower() == "generated"
            point_id = given_pid or ("P%d" % j)
            page_raw = pt.get("page", pin.get("page"))
            try:
                page = int(page_raw if page_raw is not None else 0)
            except Exception:
                page = 0
            refs = pt.get("evidence_refs")
            if isinstance(refs, str):
                refs = [refs]
            refs = [str(r) for r in (refs or [])]
            if evidence is not None:
                if not refs:
                    book.add("missing_evidence_ref", "%s 点 %s 没有提供 evidence_refs（必须引用 OCR token 或页面）。" % (pid, point_id),
                             blocking=True, parcel_id=pid, point_id=point_id, page=page)
                else:
                    unknown = [r for r in refs if not _ref_resolves(r, tokens, page_ids)]
                    if unknown:
                        book.add("unknown_evidence_ref", "%s 点 %s 的 evidence_refs 无法在 evidence 中解析: %s" % (pid, point_id, ",".join(unknown[:5])),
                                 blocking=False, parcel_id=pid, point_id=point_id, page=page)
            elif src == "vision":
                # No OCR evidence yet: page-NNN references are self-validating for vision.
                badrefs = [r for r in refs if not re.fullmatch(r"page-\d{1,4}", str(r))]
                if badrefs and not any(i.get("kind") == "vision_ref_unverified" and i.get("point_id") == point_id for i in issues):
                    book.add("vision_ref_unverified", "%s 点 %s 的 vision evidence_refs 建议使用 page-NNN: %s" % (pid, point_id, ",".join(badrefs[:5])),
                             blocking=False, parcel_id=pid, point_id=point_id, page=page)
            if evidence is not None and src in ("ocr_text", "both") and not generated_pid:
                nid = _norm_point_id(point_id)
                if nid and nid not in id_sets.get(page, set()) and nid not in all_id_set:
                    book.add("point_id_unverified",
                             "%s 点 %s 的点号未在 OCR 文本中找到（可能是按序号或边长推断的）；请核对原图后确认。" % (pid, point_id),
                             blocking=True, parcel_id=pid, point_id=point_id, page=page)
            raw_certainty = pt.get("certainty")
            certainty = "unknown"
            if raw_certainty is not None:
                ctext = raw_certainty.strip().lower() if isinstance(raw_certainty, str) else str(raw_certainty).strip()
                if ctext in ("high", "medium", "low"):
                    certainty = ctext
                elif ctext:
                    # Unknown non-empty values stay unknown and only add a
                    # non-blocking warning; never silently coerce them to medium.
                    book.add("certainty_unrecognized",
                             "%s 点 %s 的 certainty=%s 无法识别，已保留 unknown（非阻塞警告）。" % (pid, point_id, ctext[:40]),
                             blocking=False, parcel_id=pid, point_id=point_id, page=page,
                             observed=raw_certainty)
            kid = {"point_id": point_id, "point_id_source": ("generated" if generated_pid else "reading"),
                   "x": round(float(x), 6), "y": round(float(y), 6),
                   "page": page, "source": str(pt.get("source") or src), "certainty": certainty,
                   "evidence_refs": refs, "notes": str(pt.get("notes") or ""),
                   "parcel_id": pid, "parcel_name": pname}
            for k in ("converted_x", "converted_y"):
                if pt.get(k) is not None:
                    cv = _num(pt.get(k))
                    if cv is None:
                        book.add("coordinate_invalid", "%s 点 %s 的 %s 不是有限数值。" % (pid, point_id, k),
                                 blocking=True, parcel_id=pid, point_id=point_id)
                    else:
                        kid[k] = round(cv, 6)
            if certainty == "low":
                refs_block = any(isinstance(i, dict) and i.get("blocking") and i.get("point_id") == point_id
                                 for i in issues)
                if not refs_block:
                    book.add("low_certainty_point", "%s 点 %s certainty=low，请核对原始图像后再确认。" % (pid, point_id),
                             blocking=True, parcel_id=pid, point_id=point_id, page=page, certainty="low")
            kids.append(kid)
        if not kids:
            book.add("parcel_empty", "地块 %s 没有可校验的坐标点。" % pid, blocking=True, parcel_id=pid)
        kept, dedupe = dedupe_points(kids)
        for k in kept:
            global_order += 1
            k["order"] = global_order
            k["id"] = "pt_%04d" % global_order
            k["parcel_order"] = pi
        pages = sorted({int(p.get("page") or 0) for p in kept})
        area = polygon_area(kept) if len(kept) >= 3 else 0
        built.append({"id": pid, "name": pname, "order": pi, "page": pages[0] if pages else 0,
                      "pages": pages, "page_roles": (["start"] + ["continue"] * (len(pages) - 1)) if pages else [],
                      "point_count": len(kept), "point_orders": [p["order"] for p in kept],
                      "point_ids": [p["point_id"] for p in kept], "closed": True,
                      "area_m2": area, "area_mu": round(area / 666.6666667, 3),
                      "source": src, "duplicates_removed": dedupe["total"],
                      "dedupe_counts": {"adjacent": dedupe["adjacent"], "closing": dedupe["closing"],
                                        "cross_page_overlap": 0},
                      "_kids": kept})
        if pin.get("declared_area_m2") is not None:
            declared = _num(pin.get("declared_area_m2"))
            if declared is not None:
                built[-1]["declared_area_m2"] = declared
                built[-1]["area_delta_m2"] = round(area - declared, 2)
    trusted = reading.get("trusted")
    if trusted is False and not any(isinstance(i, dict) and i.get("blocking") for i in issues):
        book.add("reading_marked_untrusted", "reading 标记 trusted=false，但未列出 blocking issue；请核对后确认。", blocking=True)
    all_points = []
    for par in built:
        all_points.extend(par.pop("_kids"))
    doc = {"schema": RESULT_SCHEMA, "reading_schema_version": READING_SCHEMA_VERSION,
           "input_sha256": sha, "input_type": input_type, "file": fname,
           "created_at": created_at or datetime.now().astimezone().isoformat(timespec="seconds"),
           "revision": 0, "source": src, "trusted": trusted if isinstance(trusted, bool) else None,
           "points": all_points, "parcels": built, "issues": issues,
           "pages": [], "page_index": [], "reading_evidence_ref": evidence_path}
    meta = {}
    if evidence is not None:
        meta = copy.deepcopy(evidence.get("meta") or {})
    meta.setdefault("parser_version", READING_SCHEMA_VERSION)
    meta["reading_schema_version"] = READING_SCHEMA_VERSION
    meta["source"] = src
    meta["input_sha256"] = sha
    doc["meta"] = meta
    if evidence is not None:
        for pg in evidence.get("pages") or []:
            doc["pages"].append({"page": pg.get("page"), "label": "IMAGE_OCR", "route": "image_ocr",
                                 "pipeline": "image_ocr", "width": pg.get("width"), "height": pg.get("height"),
                                 "dpi": pg.get("dpi"), "image": pg.get("image"), "source": pg.get("source")})
    if not doc["pages"]:
        doc["pages"] = [{"page": i, "label": "IMAGE_OCR", "route": "image_ocr", "pipeline": "image_ocr"}
                        for i in sorted({int(p.get("page") or 0) for p in all_points})]
    for pm in doc["pages"]:
        pm["points_count"] = sum(1 for p in all_points if int(p.get("page") or 0) == pm.get("page"))
    page_index = []
    for pm in doc["pages"]:
        hits = [p for p in built if pm.get("page") in (p.get("pages") or [])]
        if hits:
            page_index.append({"page": pm.get("page"), "parcel_ids": [p["id"] for p in hits],
                               "roles": {p["id"]: ("start" if pm.get("page") == (p.get("pages") or [p.get("page")])[0] else "continue") for p in hits}})
    doc["page_index"] = page_index
    sync_geometry_issues(doc, 0)
    refresh_review_state(doc)
    doc["artifact_base"] = artifact_base or ""
    return doc


def submit_to_outputs(reading, evidence=None, cfg=None, evidence_path=None, output_dir=None,
                      out_path=None, note="", reading_path=None):
    """Build, save revision 0, register the current index and return the doc path."""
    from result_store import register_current
    base = str(reading.get("artifact_base") or (evidence or {}).get("artifact_base") or "")
    sha = require_input_sha(reading.get("input_sha256") or (evidence or {}).get("input_sha256") or "")
    fname = str(reading.get("file") or (evidence or {}).get("file") or "user-input")
    if not base:
        base = make_artifact_base(sha, fname)
    if output_dir is None:
        if cfg is None:
            raise ValueError("output_dir or cfg is required")
        output_dir = cfg.get("outputDir")
    out_dir = Path(output_dir); out_dir.mkdir(parents=True, exist_ok=True)
    if out_path:
        dest = Path(out_path).expanduser()
        if dest.exists() or dest.is_symlink():
            raise ValueError("--out already exists, refusing to overwrite an existing revision/input: %s" % dest)
        try:
            if dest.resolve() in {Path(p).expanduser().resolve() for p in (reading_path, evidence_path) if p}:
                raise ValueError("--out must not overwrite the reading/evidence input file")
        except OSError:
            pass
        dest.parent.mkdir(parents=True, exist_ok=True)
    else:
        dest = next_available(out_dir / (base + ".json"))
    doc = build_result(reading, evidence, evidence_path=evidence_path, cfg=cfg,
                       artifact_base=dest.stem, filename=fname)
    doc["saved_to"] = str(dest); doc["artifact_base"] = dest.stem
    if note:
        doc["note"] = str(note)
    doc["reading_json"] = str(reading_path) if reading_path else None
    if reading_path:
        try:
            rdir = out_dir / "readings"; rdir.mkdir(parents=True, exist_ok=True)
            rcopy = next_available(rdir / (dest.stem + "-reading.json"))
            atomic_write_json(rcopy, reading)
            doc["reading_json"] = str(rcopy)
        except Exception:
            pass
    doc["review_token"] = review_token(doc)
    atomic_write_json(dest, doc)
    register_current(out_dir, doc, dest)
    return dest, doc


def emit(obj, code=0):
    try: sys.stdout.reconfigure(encoding="utf-8")
    except Exception: pass
    print(json.dumps(obj, ensure_ascii=False))
    return code


def main(argv=None):
    ap = argparse.ArgumentParser(description="Submit a xyocr.reading.v2 model/user reading and validate it against OCR evidence.")
    ap.add_argument("--reading", default=None, help="reading JSON path (schema xyocr.reading.v2); use - to read JSON from stdin")
    ap.add_argument("--show-rules", action="store_true", help="print the reading_submit validation reference and exit (no config/reading needed)")
    ap.add_argument("--evidence", default=None, help="evidence.json from ocr_job (required unless source=user)")
    ap.add_argument("--config", default=None, help="xyocr config.json")
    ap.add_argument("--out", default=None, help="optional explicit result JSON path")
    ap.add_argument("--note", default="", help="optional audit note")
    ap.add_argument("--show-review", action="store_true", help="after submit print the review markdown + REVIEW_TOKEN (instead of compact JSON)")
    ap.add_argument("--preauthorize-ready", action="store_true", help="only when the user explicitly preauthorized at the start: allow draw_dwg on ready (no open issue) results without another confirmation")
    ap.add_argument("--preauthorize-note", default="", help="short quote/summary of the user's explicit preauthorization (recorded for audit)")
    args = ap.parse_args(argv)
    if args.show_rules:
        try: sys.stdout.reconfigure(encoding="utf-8")
        except Exception: pass
        print(reading_rules_text())
        return 0
    if not args.reading:
        ap.error("--reading is required unless --show-rules is used")
    try:
        from service_ctl import load_config, default_config_path
        if args.reading == "-":
            reading_path = None
            reading = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        else:
            reading_path = Path(args.reading).expanduser()
            reading = json.loads(reading_path.read_text(encoding="utf-8-sig"))
        evidence = None
        if args.evidence:
            evidence = json.loads(Path(args.evidence).expanduser().read_text(encoding="utf-8-sig"))
        cfg = load_config(args.config or default_config_path())
        try:
            from service_ctl import sync_accoreconsole
            sync_accoreconsole(cfg, save=True)
        except Exception:
            pass
        dest, doc = submit_to_outputs(reading, evidence=evidence, cfg=cfg,
                                      evidence_path=str(Path(args.evidence).expanduser()) if args.evidence else None,
                                      out_path=args.out, note=args.note, reading_path=reading_path)
        if args.preauthorize_ready:
            from result_store import record_preauthorization
            doc, _preauth = record_preauthorization(cfg.get('outputDir') or str(dest.parent), dest, args.preauthorize_note)
        if args.show_review:
            from review_result import build_markdown
            try: sys.stdout.reconfigure(encoding="utf-8")
            except Exception: pass
            print(build_markdown(doc))
            print()
            print("REVIEW_TOKEN=" + str(doc.get("review_token") or ""))
            return 0
        briefs = [issue_brief(i) for i in (doc.get("issues") or []) if is_open(i)]
        return emit({"ok": True, "saved_to": str(dest), "artifact_base": doc.get("artifact_base"),
                     "revision": 0, "source": doc.get("source"), "input_sha256": doc.get("input_sha256"),
                     "point_count": len(doc.get("points") or []), "parcel_count": len(doc.get("parcels") or []),
                     "review_state": doc.get("review_state"), "review_token": doc.get("review_token"),
                     "open_issues": briefs, "issue_count": len(doc.get("issues") or [])})
    except Exception as exc:
        return emit({"ok": False, "error": type(exc).__name__ + ": " + str(exc),
                     "hint": "Check the reading JSON schema and the evidence/input sha256; the evidence files are not modified."}, 1)


if __name__ == "__main__":
    sys.exit(main())
