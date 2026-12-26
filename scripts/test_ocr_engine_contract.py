#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Contract test for the 1.2.4 OCR token evidence layer (no OCR inference, no network)."""
from __future__ import annotations
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import xyocr_test_temp  # build-stage Windows temp-dir fix (not shipped)
import ocr_evidence
import ocr_models
from ocr_contract import EVIDENCE_SCHEMA, READING_SCHEMA_VERSION


def test_manifest():
    specs = ocr_models.model_specs("PP-OCRv6_det_small", "PP-OCRv6_rec_small")
    assert [s["kind"] for s in specs] == ["det", "rec", "dict"]
    assert all(s["license"] == "Apache-2.0" for s in specs)
    assert specs[0]["file"] == "PP-OCRv6_det_small.onnx"
    assert specs[1]["file"] == "PP-OCRv6_rec_small.onnx"
    assert specs[2]["file"] == "ppocrv6_dict.txt"
    assert all("lite" not in s["url"].lower() and "lite" not in s["file"].lower() for s in specs)
    try:
        ocr_models.model_specs("PP-OCRv5_mobile_det", "PP-OCRv6_rec_small")
        raise AssertionError("legacy PP-OCRv5 name should be rejected")
    except ValueError:
        pass
    m = ocr_models.manifest()
    assert m["license"] == "Apache-2.0" and len(m["models"]) == 3
    return specs


def test_model_files(specs):
    cfg = json.loads((HERE / "test-config.json").read_text(encoding="utf-8"))
    root = ROOT / cfg["modelDir"]
    for s in specs:
        p = root / s["file"]
        if not p.is_file():
            print("  (model files not present under the repo test modelDir; skipping file hash check)")
            return False
        assert ocr_models.verify_file(p, s), "model hash/size mismatch: " + str(p)
    return True


class _Box:
    def __init__(self, v):
        self.v = v
    def tolist(self):
        return self.v


class _FakeResult:
    def __init__(self):
        self.txts = (" 合成测试 ", "A1 100000.000 200000.000", "")
        self.scores = (0.987654321, 0.812345, 0.5)
        self.boxes = [_Box([[10, 20], [80, 20], [80, 40], [10, 40]]),
                      _Box([[100, 60], [300, 60], [300, 80], [100, 80]]), _Box([[0, 0], [1, 0], [1, 1]])]


class _FakeEngine:
    def __call__(self, path):
        return _FakeResult()


def test_adapter_mapping():
    old = ocr_evidence.get_ocr_engine
    try:
        ocr_evidence.get_ocr_engine = lambda cfg: _FakeEngine()
        toks = ocr_evidence.extract_page_tokens({"cfg": 1}, "unused.png", 0)
    finally:
        ocr_evidence.get_ocr_engine = old
    assert len(toks) == 2, toks
    assert toks[0]["text"] == "合成测试" and toks[0]["page"] == 0
    assert toks[0]["confidence"] == 0.987654
    assert toks[0]["bbox"] == [10.0, 20.0, 80.0, 40.0]
    assert "id" not in toks[0], "token ids are assigned by build_evidence"
    return toks


def test_build_evidence_with_fake_engine():
    from PIL import Image
    import io
    img = Image.new("RGB", (64, 40), "white")
    buf = io.BytesIO(); img.save(buf, format="PNG")
    data = buf.getvalue()
    cfg = {"outputDir": str(Path(tempfile.gettempdir())), "cpuThreads": 1,
           "ocrDpi": 200, "ocrVersion": "PP-OCRv6", "ocrDetModel": "PP-OCRv6_det_small",
           "ocrRecModel": "PP-OCRv6_rec_small", "ocrDetLimitSideLen": 960,
           "ocrDetLimitType": "max", "ocrRecBatchSize": 16, "modelDir": "unused"}
    old = ocr_evidence.get_ocr_engine
    try:
        ocr_evidence.get_ocr_engine = lambda cfg: _FakeEngine()
        (ROOT / "logs").mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=str(ROOT / "logs")) as t:
            ev = ocr_evidence.build_evidence(cfg, data, "contract.png", "image/png", evidence_dir=Path(t))
            assert ev["schema"] == EVIDENCE_SCHEMA and ev["input_sha256"] == __import__("hashlib").sha256(data).hexdigest()
            assert len(ev["pages"]) == 1 and Path(ev["pages"][0]["image"]).is_file()
            assert ev["pages"][0]["page"] == 0 and ev["pages"][0]["id"] == "page-001"
            assert len(ev["tokens"]) == 2 and ev["tokens"][0]["id"] == "ocr:t0001"
            m = ev["meta"]
            assert m["ocr_engine"] == "RapidOCRLite" and m["ocr_pipeline"] == "image_ocr"
            assert m["parser_version"] == READING_SCHEMA_VERSION
            assert m["reading_schema_version"] == READING_SCHEMA_VERSION
            saved = ocr_evidence.save_evidence(Path(t), ev)
            assert saved.is_file()
            assert ocr_evidence.evidence_cached_ok(ev, cfg, ev["input_sha256"], None) is True
            bad = json.loads(json.dumps(ev)); bad["meta"]["ocr_dpi"] = 300
            assert ocr_evidence.evidence_cached_ok(bad, cfg, ev["input_sha256"], None) is False
            assert ocr_evidence.evidence_cached_ok(ev, cfg, ev["input_sha256"], [0]) is False
    finally:
        ocr_evidence.get_ocr_engine = old
    print("PASS token evidence contract: schema, ids, meta, cached_ok contract")


def main():
    specs = test_manifest()
    test_model_files(specs)
    test_adapter_mapping()
    test_build_evidence_with_fake_engine()
    print("PASS ocr engine contract: Apache-2.0 manifest, RapidOCRLite token evidence adapter")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
