#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline tests for tiered readiness: imageReady vs pdfReady (vision is caller judged)."""
from __future__ import annotations
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import xyocr_test_temp  # build-stage Windows temp-dir fix (not shipped)
import readiness

NAMES = readiness.MODULE_NAMES


def _mods(*present):
    return {name: name in present for name in NAMES}


def main():
    (ROOT / "logs").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(ROOT / "logs")) as t:
        td = Path(t)
        cfg = {"installRoot": str(td), "pythonExe": sys.executable, "modelDir": str(td / "models"),
               "ocrDetModel": "PP-OCRv6_det_small", "ocrRecModel": "PP-OCRv6_rec_small"}
        omm, opm = readiness._models_ok, readiness._probe_python_modules
        calls = []
        try:
            readiness._models_ok = lambda c: (True, [])
            readiness._probe_python_modules = lambda py: (calls.append(py) or _mods("PIL", "numpy", "psutil", "rapidocr"), None)
            r = readiness.probe_readiness(cfg)
            assert calls and calls[0] == cfg["pythonExe"], calls
            assert r["imageReady"] is True and r["pdfReady"] is False, r
            assert r["visionCapable"] is None
            readiness._probe_python_modules = lambda py: (_mods("PIL", "numpy", "psutil", "rapidocr", "pypdfium2"), None)
            r = readiness.probe_readiness(cfg)
            assert r["pdfReady"] is True, r
            readiness._probe_python_modules = lambda py: (_mods("PIL", "numpy", "psutil"), None)
            r = readiness.probe_readiness(cfg)
            assert r["imageReady"] is False and r["pdfReady"] is False, r
            readiness._probe_python_modules = lambda py: (_mods("PIL", "numpy", "psutil", "rapidocr"), None)
            readiness._models_ok = lambda c: (False, ["PP-OCRv6_det_small.onnx"])
            r = readiness.probe_readiness(cfg)
            assert r["imageReady"] is False and r["missingModels"], r
        finally:
            readiness._models_ok, readiness._probe_python_modules = omm, opm

        # The check must run in cfg.pythonExe, not in the interpreter that started readiness.
        # A present-but-broken executable can never make the current process's modules count.
        fake = td / "fake-python.exe"
        fake.write_text("not an executable", encoding="utf-8")
        cfg_fake = dict(cfg, pythonExe=str(fake))
        try:
            readiness._models_ok = lambda c: (True, [])
            rf = readiness.probe_readiness(cfg_fake)
            assert rf["pythonExeExists"] is True and rf["imageReady"] is False, rf
            assert rf["pythonProbeError"], rf
        finally:
            readiness._models_ok = omm
        mods, err = readiness._probe_python_modules(sys.executable)
        assert err is None and set(mods) == set(NAMES), (err, mods)

        readiness._models_ok = lambda c: (True, [])
        readiness._probe_python_modules = lambda py: (_mods("PIL", "numpy", "psutil", "rapidocr", "pypdfium2"), None)
        try:
            r = readiness.write_status(cfg)
            assert (td / "prepareStatus.json").is_file()
            assert json.loads((td / "prepareStatus.json").read_text(encoding="utf-8"))["pdfReady"] is True
        finally:
            readiness._models_ok, readiness._probe_python_modules = omm, opm

        # quick_readiness is the cheap cache-hit path (find_spec + model hashes).
        ospec = readiness._probe_python_module_specs
        try:
            readiness._models_ok = lambda c: (True, [])
            readiness._probe_python_module_specs = lambda py: (_mods("PIL", "numpy", "psutil", "rapidocr"), None)
            q = readiness.quick_readiness(cfg)
            assert q["imageReady"] is True and q["pdfReady"] is False and q["envReady"] is False, q
            assert q["missingModules"] == ["pypdfium2"], q
            readiness._probe_python_module_specs = lambda py: (_mods(*NAMES), None)
            q = readiness.quick_readiness(cfg)
            assert q["envReady"] is True and not q["missingModules"], q
            readiness._models_ok = lambda c: (False, ["PP-OCRv6_det_small.onnx"])
            q = readiness.quick_readiness(cfg)
            assert q["envReady"] is False and q["missingModels"], q
        finally:
            readiness._models_ok, readiness._probe_python_module_specs = omm, ospec
        mods, err = readiness._probe_python_module_specs(sys.executable)
        assert err is None and set(mods) == set(NAMES), (err, mods)

    print("PASS readiness tiers: configured-interpreter module probe; imageReady/pdfReady; prepareStatus.json; quick cache-hit env check")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
