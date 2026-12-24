#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Create a scope-isolated parcel subset (scope: parcel:<ids>) from a current result."""
from __future__ import annotations
import argparse
import json
import re
import sys
from pathlib import Path

from artifact_store import next_available, review_token, write_coords_csv
from parcel_select import match_parcels, parcel_summary, select_subset
from path_util import atomic_write_json


def main(argv=None):
    try: sys.stdout.reconfigure(encoding="utf-8")
    except Exception: pass
    ap = argparse.ArgumentParser(description="Select one parcel into a separate scope-isolated reviewable result")
    ap.add_argument("--input", required=True)
    ap.add_argument("--parcel", required=True)
    ap.add_argument("--deliver-dir", default=None)
    ap.add_argument("--config", default=None, help="xyocr config.json")
    args = ap.parse_args(argv)
    try:
        from result_store import register_current, scope_of_doc, scope_key, is_current_revision
        src = Path(args.input).expanduser()
        doc = json.loads(src.read_text(encoding="utf-8-sig"))
        from service_ctl import load_config, default_config_path
        cfg = None
        if args.config:
            cfg = load_config(args.config)
        else:
            try:
                cfg = load_config(default_config_path())
            except Exception:
                cfg = None
        check_dir = Path(cfg.get("outputDir")) if cfg and cfg.get("outputDir") else src.parent
        if not is_current_revision(check_dir, doc, src):
            print(json.dumps({"ok": False, "error": "STALE_REVIEW_RESULT: input is not the current revision"}, ensure_ascii=False))
            return 1
        matches = match_parcels(doc, args.parcel)
        avail = [parcel_summary(p) for p in (doc.get("parcels") or [])]
        if not matches:
            print(json.dumps({"ok": False, "error": "未匹配宗地: " + str(args.parcel), "available": avail}, ensure_ascii=False))
            return 1
        if len(matches) > 1:
            print(json.dumps({"ok": False, "error": "该条件匹配到多块宗地，请进一步指定", "candidates": [parcel_summary(p) for p in matches]}, ensure_ascii=False))
            return 1
        out = select_subset(doc, matches, args.parcel, source_saved_to=str(src))
        out["derived_from"] = {
            "result_json": str(src.resolve()),
            "revision": int(doc.get("revision") or 0),
            "review_token": doc.get("review_token"),
            "scope_key": scope_key(scope_of_doc(doc)),
        }
        slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", "_".join(str(q.get("id")) for q in matches)).strip("._-") or "selection"
        outdir = src.parent
        base = str(doc.get("artifact_base") or src.stem) + "-" + slug
        ddir = Path(args.deliver_dir).expanduser().resolve() if args.deliver_dir else (Path(doc.get("deliver_dir") or ".").resolve())
        ddir.mkdir(parents=True, exist_ok=True)
        dest = outdir / (base + ".json")
        csvpath = ddir / (dest.stem + ".csv")
        n = 2
        while dest.exists() or csvpath.exists() or dest.is_symlink():
            dest = outdir / (base + "-" + str(n) + ".json")
            csvpath = ddir / (dest.stem + ".csv")
            n += 1
            if n > 10000:
                raise ValueError("could not allocate a non-existing result/CSV name")
        out["artifact_base"] = dest.stem
        out["saved_to"] = str(dest)
        out["review_token"] = review_token(out)
        out["ok"] = True
        arts = dict(out.get("artifacts") or {})
        write_coords_csv(out, csvpath)
        arts["coords_csv"] = str(csvpath); arts["result_json"] = str(dest)
        out["artifacts"] = arts
        atomic_write_json(dest, out)
        register_current(check_dir, out, dest)
        print(json.dumps({"ok": True, "saved_to": str(dest), "artifact_base": dest.stem,
                          "scope_key": "parcel:" + ",".join(scope_of_doc(out).get("parcel_ids") or []),
                          "review_token": out["review_token"], "review_state": out.get("review_state"),
                          "point_count": len(out.get("points") or []), "parcel_count": 1,
                          "derived_from": out["derived_from"],
                          "selection": out.get("selection")}, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__ + ": " + str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
