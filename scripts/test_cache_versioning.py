#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cache contracts: OCR evidence needs the current OCR settings; a completed result reuses by source hash + scope."""
from __future__ import annotations
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import xyocr_test_temp  # build-stage Windows temp-dir fix (not shipped)
from ocr_contract import PARSER_VERSION, cache_meta_matches
from ocr_evidence import evidence_cached_ok
from reading_submit import build_result, submit_to_outputs
import result_store

SHA = "a" * 64
CFG = {"ocrVersion": "PP-OCRv6", "ocrDetModel": "PP-OCRv6_det_small",
       "ocrRecModel": "PP-OCRv6_rec_small", "ocrDpi": 200,
       "ocrDetLimitSideLen": 960, "ocrDetLimitType": "max", "ocrRecBatchSize": 16,
       "ocrEngineVersion": "5.0.0a18"}
META = {"ocr_engine": "RapidOCRLite", "ocr_engine_version": "5.0.0a18", "ocr_version": "PP-OCRv6",
        "ocr_det_model": "PP-OCRv6_det_small", "ocr_rec_model": "PP-OCRv6_rec_small",
        "ocr_dpi": 200, "ocr_det_limit_side_len": 960, "ocr_det_limit_type": "max",
        "ocr_rec_batch_size": 16, "parser_version": PARSER_VERSION}


def test_meta_contract():
    assert cache_meta_matches(META, CFG) is True
    for key, bad in (("ocr_engine", "PaddleOCR"), ("ocr_version", "PP-OCRv5"),
                     ("ocr_det_model", "PP-OCRv5_mobile_det"), ("ocr_dpi", 300),
                     ("parser_version", "old"), ("ocr_engine_version", "0.0.0"),
                     ("ocr_engine_version", "")):
        m = dict(META); m[key] = bad
        assert cache_meta_matches(m, CFG) is False, (key, bad)
    legacy = dict(META); legacy.pop("ocr_engine"); legacy["parser_version"] = "2026-12-22-imageocr-4"
    assert cache_meta_matches(legacy, CFG) is False
    assert cache_meta_matches({}, CFG) is False
    print("PASS OCR evidence meta contract: old engine/model/DPI/schema variants miss")


def test_evidence_cached_ok():
    with tempfile.TemporaryDirectory(dir=str(ROOT / "logs")) as td:
        p = Path(td) / "page-001.png"; p.write_bytes(b"x")
        ev = {"schema": "xyocr.evidence.v1", "input_sha256": SHA, "meta": dict(META, selected_pages=[]),
              "pages": [{"id": "page-001", "image": str(p)}]}
        assert evidence_cached_ok(ev, CFG, SHA, None) is True
        bad = json.loads(json.dumps(ev)); bad["meta"]["ocr_dpi"] = 300
        assert evidence_cached_ok(bad, CFG, SHA, None) is False
        assert evidence_cached_ok(ev, CFG, "f" * 64, None) is False
        assert evidence_cached_ok(ev, CFG, SHA, [0]) is False
        p.unlink()
        assert evidence_cached_ok(ev, CFG, SHA, None) is False
    print("PASS evidence cache contract: sha/meta/scope/page-file checks")


def test_result_lookup_contract():
    with tempfile.TemporaryDirectory(dir=str(ROOT / "logs")) as td:
        out = Path(td)
        ev = {"schema": "xyocr.evidence.v1", "input_sha256": SHA, "file": "contract.png",
              "pages": [], "tokens": [], "issues": [], "meta": dict(META, selected_pages=[])}
        reading = {"schema": "xyocr.reading.v2", "input_sha256": SHA, "source": "user",
                   "parcels": [{"id": "parcel_01", "points": [
                       {"order": 1, "point_id": "A1", "x": 0, "y": 0, "page": 0},
                       {"order": 2, "point_id": "A2", "x": 0, "y": 10, "page": 0},
                       {"order": 3, "point_id": "A3", "x": 10, "y": 10, "page": 0}]}]}
        dest, doc = submit_to_outputs(reading, ev, output_dir=out)
        # build_result source=user skips evidence_refs blocking; a completed result
        # reuses for the same source hash + scope even when OCR settings changed.
        assert result_store.lookup(out, SHA, {"kind": "full"}, CFG) is not None
        changed = dict(CFG); changed.update({"ocrDpi": 300, "ocrEngineVersion": "0.0.0",
                                             "ocrRecBatchSize": 8, "ocrRecModel": "old-rec"})
        assert result_store.lookup(out, SHA, {"kind": "full"}, changed) is not None
        assert result_store.lookup(out, SHA, {"kind": "pages", "pages": [0]}, CFG) is None
        bad = json.loads(json.dumps(doc)); bad["reading_schema_version"] = "old"; bad["artifact_base"] = "bad"
        bp = out / "bad.json"; bp.write_text(json.dumps(bad), encoding="utf-8")
        result_store.register_current(out, bad, bp)
        assert result_store.lookup(out, SHA, {"kind": "full"}, CFG) is None
    print("PASS result lookup rejects old reading schema cross-check")


def main():
    (ROOT / "logs").mkdir(exist_ok=True)
    test_meta_contract()
    test_evidence_cached_ok()
    test_result_lookup_contract()
    print("PASS all cache versioning tests")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
