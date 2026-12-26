#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tiered readiness probe: vision (caller judged), image OCR, PDF rendering."""
from __future__ import annotations
import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from path_util import atomic_write_json

MODULE_NAMES = ('PIL', 'numpy', 'psutil', 'rapidocr', 'pypdfium2')
_PROBE_CODE = (
    'import importlib, json\n'
    'out = {}\n'
    'for name in %r:\n'
    '    try:\n'
    '        importlib.import_module(name); out[name] = True\n'
    '    except Exception:\n'
    '        out[name] = False\n'
    'print(json.dumps(out))\n'
) % (MODULE_NAMES,)

# Cheap existence check for the cache-hit path: locating a package avoids the
# ~1s import cost of numpy/rapidocr but still catches deleted venv dependencies.
_SPEC_CODE = (
    'import importlib.util, json\n'
    'out = {}\n'
    'for name in %r:\n'
    '    try:\n'
    '        out[name] = importlib.util.find_spec(name) is not None\n'
    '    except Exception:\n'
    '        out[name] = False\n'
    'print(json.dumps(out))\n'
) % (MODULE_NAMES,)


def _probe_python_modules(python_exe):
    """Import the modules in the CONFIGURED interpreter (never this process)."""
    mods = {name: False for name in MODULE_NAMES}
    try:
        proc = subprocess.run([str(python_exe), '-c', _PROBE_CODE], capture_output=True,
                              text=True, timeout=30)
        if proc.returncode != 0:
            return mods, 'pythonExe module probe failed (exit %s): %s' % (
                proc.returncode, (proc.stderr or '').strip()[-500:])
        lines = [ln for ln in (proc.stdout or '').splitlines() if ln.strip()]
        data = json.loads(lines[-1]) if lines else {}
        mods = {name: bool(data.get(name)) for name in MODULE_NAMES}
        return mods, None
    except Exception as exc:
        return mods, type(exc).__name__ + ': ' + str(exc)[:300]


def _models_ok(cfg):
    try:
        from ocr_models import model_specs, verify_file
        det = cfg.get("ocrDetModel") or "PP-OCRv6_det_small"
        rec = cfg.get("ocrRecModel") or "PP-OCRv6_rec_small"
        root = Path(str(cfg.get("modelDir") or ""))
        missing = []
        for s in model_specs(det, rec):
            p = root / s["file"]
            if not verify_file(p, s):
                missing.append(s["file"])
        return (len(missing) == 0, missing)
    except Exception as exc:
        return (False, ["check_error: " + type(exc).__name__ + ": " + str(exc)])


def _probe_python_module_specs(python_exe):
    mods = {name: False for name in MODULE_NAMES}
    try:
        proc = subprocess.run([str(python_exe), '-B', '-c', _SPEC_CODE], capture_output=True,
                              text=True, timeout=30)
        if proc.returncode != 0:
            return mods, 'pythonExe module-spec probe failed (exit %s): %s' % (
                proc.returncode, (proc.stderr or '').strip()[-500:])
        lines = [ln for ln in (proc.stdout or '').splitlines() if ln.strip()]
        data = json.loads(lines[-1]) if lines else {}
        return {name: bool(data.get(name)) for name in MODULE_NAMES}, None
    except Exception as exc:
        return mods, type(exc).__name__ + ': ' + str(exc)[:300]


def quick_readiness(cfg):
    """Fast dependency completeness check for a cache hit.

    It uses find_spec (not import) plus model metadata/hash checks, so it costs
    a fraction of probe_readiness's heavy module imports.  A true result is a
    presence check; full import remains the authoritative readiness probe.
    """
    py = Path(str(cfg.get("pythonExe") or ""))
    py_ok = py.is_file()
    mods = {name: False for name in MODULE_NAMES}
    probe_error = None
    if py_ok:
        mods, probe_error = _probe_python_module_specs(str(py))
    models_ok, missing = _models_ok(cfg)
    image_ready = bool(py_ok and mods["PIL"] and mods["numpy"] and mods["psutil"] and mods["rapidocr"] and models_ok)
    pdf_ready = bool(image_ready and mods["pypdfium2"])
    return {"schema": "xyocr.readiness-quick.v1", "pythonExeExists": py_ok,
            "modules": mods, "modulesCheckedWith": str(py), "pythonProbeError": probe_error,
            "missingModules": [name for name, ok in mods.items() if not ok],
            "modelsReady": models_ok, "missingModels": missing,
            "imageReady": image_ready, "pdfReady": pdf_ready,
            "envReady": bool(image_ready and pdf_ready)}


def probe_readiness(cfg):
    py = Path(str(cfg.get("pythonExe") or ""))
    py_ok = py.is_file()
    mods = {name: False for name in MODULE_NAMES}
    probe_error = None
    if py_ok:
        mods, probe_error = _probe_python_modules(str(py))
    models_ok, missing = _models_ok(cfg)
    image_ready = bool(py_ok and mods["PIL"] and mods["numpy"] and mods["psutil"] and mods["rapidocr"] and models_ok)
    pdf_ready = bool(image_ready and mods["pypdfium2"])
    return {"schema": "xyocr.readiness.v1", "probedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
            "pythonExe": str(py), "pythonExeExists": py_ok, "modules": mods,
            "pythonProbeError": probe_error, "modulesCheckedWith": str(py),
            "modelsReady": models_ok, "missingModels": missing,
            "visionCapable": None, "visionNote": "decided by the calling model: can it view the prepared page images?",
            "imageReady": image_ready, "pdfReady": pdf_ready,
            "stages": {"image": image_ready, "pdf": pdf_ready},
            "hint": ("all OCR capabilities ready" if pdf_ready else
                     ("image OCR ready; PDF rendering not ready yet (send a screenshot or wait for pypdfium2)" if image_ready else
                      "OCR environment is not ready yet; run install_skill.ps1 / first_run.py models for the user")) }


def write_status(cfg, readiness=None):
    r = readiness or probe_readiness(cfg)
    root = Path(str(cfg.get("installRoot") or cfg.get("_configPath", "."))).parent if not cfg.get("installRoot") else Path(cfg["installRoot"])
    try:
        root.mkdir(parents=True, exist_ok=True)
        atomic_write_json(root / "prepareStatus.json", r)
    except Exception:
        pass
    return r


def main(argv=None):
    try: sys.stdout.reconfigure(encoding="utf-8")
    except Exception: pass
    ap = argparse.ArgumentParser(description="xyocr tiered readiness probe (vision/image/pdf)")
    ap.add_argument("--config", default=None)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)
    try:
        from service_ctl import load_config, default_config_path
        cfg = load_config(args.config or default_config_path())
        r = probe_readiness(cfg)
        if args.write:
            write_status(cfg, r)
        print(json.dumps(r, ensure_ascii=False))
        return 0 if r.get("imageReady") else 1
    except Exception as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__ + ": " + str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
