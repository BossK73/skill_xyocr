#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline OCR evidence benchmark over the de-identified synthetic test matrix.

Current xyocr has no coordinate parser: this runner verifies that raw OCR token evidence
contains the expected coordinate numbers (value recall), not semantic pairing.
No network is used; results are written to logs/tests (build-stage only).
"""
from __future__ import annotations
import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TEST_ROOT = ROOT / "tests"
CONFIG = HERE / "test-config.json"
BASE_MANIFEST = TEST_ROOT / "manifest.json"
DEGRADED_MANIFEST = TEST_ROOT / "degraded" / "manifest.json"
SUITE_MANIFESTS = {
    "base": (BASE_MANIFEST,),
    "degraded": (DEGRADED_MANIFEST,),
    "all": (BASE_MANIFEST, DEGRADED_MANIFEST),
}
RESULTS = ROOT / "logs" / "tests"
NUM_RE = re.compile(r"[+-]?\d+(?:\.\d+)?")


def load_test_config(model_dir=None):
    cfg = json.loads(CONFIG.read_text(encoding="utf-8-sig"))
    cfg["installRoot"] = str(ROOT)
    cfg["outputDir"] = str(RESULTS)
    cfg["logDir"] = str(RESULTS)
    md = Path(model_dir) if model_dir else (ROOT / cfg["modelDir"])
    cfg["modelDir"] = str(md)
    return cfg


def expected_numbers(case):
    vals = []
    for par in case.get("parcels") or []:
        for pt in par.get("points") or []:
            for k in ("x", "y"):
                try: vals.append(float(pt[k]))
                except Exception: pass
    return vals


def observed_numbers(ev):
    out = []
    for t in ev.get("tokens") or []:
        for m in NUM_RE.finditer(str(t.get("text") or "")):
            try: out.append(float(m.group(0)))
            except Exception: pass
    return out


def recall(expected, observed, tol=0.0005):
    misses = []
    for v in expected:
        if not any(abs(v - o) <= tol for o in observed):
            misses.append(v)
    found = len(expected) - len(misses)
    return found, misses


def validate_manifest(man):
    errs = []
    cases = man.get("cases") or []
    if len(cases) < 1: errs.append("manifest has no cases")
    seen = set()
    for c in cases:
        if c.get("id") in seen: errs.append("duplicate id " + str(c.get("id")))
        seen.add(c.get("id"))
        f = TEST_ROOT / c["file"]
        if not f.is_file(): errs.append("missing file " + c["file"]); continue
        import hashlib
        if hashlib.sha256(f.read_bytes()).hexdigest() != c["sha256"]: errs.append("sha mismatch " + c["id"])
        if not expected_numbers(c): errs.append("no expected points " + c["id"])
    return errs


def load_suite(suite):
    """Load the baseline matrix, the degraded cross-compound suite, or both."""
    paths = SUITE_MANIFESTS[suite]
    if suite == "base":
        return json.loads(paths[0].read_text(encoding="utf-8"))
    merged = {"cases": []}
    for path in paths:
        if not path.is_file():
            raise SystemExit("MISSING MANIFEST: %s (run scripts/generate_degraded_tests.py)" % path)
        data = json.loads(path.read_text(encoding="utf-8"))
        merged["cases"].extend(data.get("cases") or [])
    return merged


def main(argv=None):
    ap = argparse.ArgumentParser(description="Offline OCR evidence recall benchmark (no parser).")
    ap.add_argument("--metadata-only", action="store_true")
    ap.add_argument("--case", default=None, help="only case ids containing this substring")
    ap.add_argument("--limit", type=int, default=0, help="only the first N selected cases")
    ap.add_argument("--model-dir", default=None, help="override modelDir (default: repo-root/test-config modelDir)")
    ap.add_argument("--allow-failures", action="store_true", help="exit 0 even if some expected numbers were missed")
    ap.add_argument("--suite", choices=sorted(SUITE_MANIFESTS), default="base",
                    help="case set: base (154), degraded (blur/perspective cross-compound), or all")
    args = ap.parse_args(argv)
    start = time.time()
    man = load_suite(args.suite)
    errs = validate_manifest(man)
    if errs:
        print("MANIFEST FAIL", json.dumps(errs[:20], ensure_ascii=False)); return 1
    cases = [c for c in man["cases"] if not args.case or args.case in c["id"]]
    if args.limit:
        cases = cases[:args.limit]
    if args.metadata_only:
        print("METADATA OK: %d cases selected, hashes match" % len(cases)); return 0
    RESULTS.mkdir(parents=True, exist_ok=True)
    cfg = load_test_config(args.model_dir)
    import ocr_evidence
    if not Path(cfg["modelDir"]).is_dir():
        print("MODEL DIR MISSING: %s (use --model-dir <dir> or copy the verified PP-OCRv6 files there)" % cfg["modelDir"]); return 2
    report = {"started": datetime.now().astimezone().isoformat(timespec="seconds"), "mode": "ocr_evidence_value_recall",
              "suite": args.suite,
              "cases": [], "failures": []}
    passed = 0; total_expected = 0; total_found = 0
    for n, c in enumerate(cases, 1):
        f = TEST_ROOT / c["file"]; data = f.read_bytes(); t0 = time.perf_counter()
        try:
            evdir = RESULTS / "evidence" / c["id"]
            mime = "application/pdf" if c["file_type"] == "pdf" else "image/png"
            ev = ocr_evidence.build_evidence(cfg, data, f.name, mime, selected_pages=None, evidence_dir=evdir)
            ocr_evidence.save_evidence(evdir, ev)
            exp = expected_numbers(c); obs = observed_numbers(ev)
            found, misses = recall(exp, obs)
            total_expected += len(exp); total_found += found
            ok = len(misses) == 0 and len(ev.get("tokens") or []) > 0 and len(ev.get("pages") or []) == c.get("page_count")
            if not ok: report["failures"].append({"id": c["id"], "missing": misses[:10], "missing_count": len(misses),
                                                    "tokens": len(ev.get("tokens") or []), "pages": len(ev.get("pages") or [])})
            if ok: passed += 1
            report["cases"].append({"id": c["id"], "ok": ok, "expected": len(exp), "found": found,
                                    "recall": round(found / len(exp), 4) if exp else None,
                                    "tokens": len(ev.get("tokens") or []),
                                    "seconds": round(time.perf_counter() - t0, 2)})
            (RESULTS / ("case_" + c["id"] + ".json")).write_text(json.dumps({"id": c["id"], "ok": ok, "found": found,
                "expected": len(exp), "missing": misses, "tokens_count": len(ev.get("tokens") or []),
                "evidence_json": str(evdir / "evidence.json")}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except Exception as exc:
            ok = False
            report["failures"].append({"id": c["id"], "error": type(exc).__name__ + ": " + str(exc)})
            report["cases"].append({"id": c["id"], "ok": False, "error": type(exc).__name__ + ": " + str(exc)})
        print(("PASS " if ok else "FAIL ") + c["id"] + (" (%.1fs)" % (time.perf_counter() - t0)))
    report["passed"] = passed; report["total"] = len(cases)
    report["ok"] = passed == len(cases)
    report["coordinate_value_recall"] = round(total_found / total_expected, 4) if total_expected else None
    report["seconds"] = round(time.time() - start, 1)
    suffix = "" if args.suite == "base" else "_" + args.suite
    rp = RESULTS / (("report" + suffix + ".json") if not args.case and not args.limit else ("report_partial" + suffix + ".json"))
    rp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("SUMMARY %d/%d cases, value recall %s, %.1fs -> %s" % (passed, len(cases), report["coordinate_value_recall"], report["seconds"], rp))
    return 0 if (args.allow_failures or passed == len(cases)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
