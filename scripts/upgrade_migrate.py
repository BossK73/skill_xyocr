#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Safe 1.0.x/1.1.0 -> 1.2.1 upgrade migration (called by install_skill.ps1).

Deletes only files owned by legacy release snapshots (or a previous install manifest)
that are absent from the new install manifest.  Never touches config user data, logs,
objects, venv or models (except legacy PP-OCRv5 entries inside the old modelDir).
"""
from __future__ import annotations
import argparse
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

from path_util import atomic_write_json

PROTECTED_PREFIXES = ("logs/", "objects/", "venv/", "models/", ".git/")
PROTECTED_FILES = ("config.json",)


def _norm_rel(p):
    s = str(p).replace("\\", "/").strip()
    while s.startswith("./"):
        s = s[2:]
    if not s or s.startswith("/") or ":" in s or ".." in s.split("/"):
        return None
    if any(s.startswith(x) for x in PROTECTED_PREFIXES) or s in PROTECTED_FILES:
        return None
    return s


def _manifest_paths(obj):
    files = (obj or {}).get("files") if isinstance(obj, dict) else obj
    out = []
    for f in files or []:
        if isinstance(f, dict):
            p = f.get("path") or f.get("name")
        else:
            p = f
        if p:
            out.append(str(p))
    return out


def _legacy_union(snapshot_path):
    try:
        data = json.loads(Path(snapshot_path).read_text(encoding="utf-8-sig"))
        out = set()
        for paths in (data.get("versions") or {}).values():
            out.update(paths)
        return out
    except Exception:
        return set()


def _inside(skill_dir, rel):
    try:
        root = Path(skill_dir).resolve()
        target = (root / rel).resolve()
        return str(target).lower().startswith(str(root).lower().rstrip("\\") + os.sep) or target == root
    except Exception:
        return False


def cleanup_files(skill_dir, new_manifest_path, old_manifest_path=None, legacy_snapshot=None):
    skill = Path(skill_dir)
    new_manifest = json.loads(Path(new_manifest_path).read_text(encoding="utf-8-sig")) if Path(new_manifest_path).is_file() else {}
    new_files = set(_norm_rel(p) for p in _manifest_paths(new_manifest))
    new_files.discard(None)
    old_owned = set()
    if old_manifest_path and Path(old_manifest_path).is_file():
        try:
            old_owned = set(_norm_rel(p) for p in _manifest_paths(json.loads(Path(old_manifest_path).read_text(encoding="utf-8-sig"))))
        except Exception:
            old_owned = set()
    else:
        snap = legacy_snapshot or (Path(__file__).resolve().parent / "legacy_owned_files.json")
        old_owned = set(_norm_rel(p) for p in _legacy_union(snap))
    old_owned.discard(None)
    removed = []; kept = []
    for rel in sorted(old_owned - new_files):
        if not _inside(skill, rel):
            kept.append({"path": rel, "reason": "outside skill dir"}); continue
        target = skill / rel
        try:
            if target.is_file() or target.is_symlink():
                target.unlink(); removed.append(rel)
            else:
                kept.append({"path": rel, "reason": "not a file"})
        except Exception as exc:
            kept.append({"path": rel, "reason": type(exc).__name__ + ": " + str(exc)})
    # Reclaim only now-empty parent directories of removed scripts, confined to
    # scripts/.  Never sweep unrelated empty dirs or __pycache__ under objects/,
    # venv/, models/ or the skill root (those prefixes are PROTECTED).
    pruned_dirs = []
    try:
        scripts_root = (skill / "scripts").resolve()
        for rel in removed:
            if not str(rel).replace("\\", "/").startswith("scripts/"):
                continue
            d = (skill / rel).parent
            while True:
                try:
                    dr = d.resolve()
                    if dr == scripts_root or not str(dr).lower().startswith(str(scripts_root).lower() + os.sep):
                        break
                    d.rmdir()
                    pruned_dirs.append(str(dr))
                    d = d.parent
                except (OSError, ValueError):
                    break
    except Exception:
        pass
    return {"removed": removed, "kept": kept, "pruned_dirs": pruned_dirs,
            "new_file_count": len(new_files), "old_owned_count": len(old_owned)}


def migrate_config(config_path, old_config_path=None, new_version="1.2.1"):
    cfgp = Path(config_path)
    if not cfgp.is_file():
        return {"migrated": False, "reason": "config missing"}
    cfg = json.loads(cfgp.read_text(encoding="utf-8-sig"))
    old = None
    if old_config_path and Path(old_config_path).is_file():
        try: old = json.loads(Path(old_config_path).read_text(encoding="utf-8-sig"))
        except Exception: old = None
    if old is None: old = dict(cfg)
    changed = []
    if cfg.get("schemaVersion") != 3:
        cfg["schemaVersion"] = 3; changed.append("schemaVersion")
    for k, v in (("readingSchemaVersion", "xyocr.reading.v2"), ("visionEnabled", True),
                 ("raceWaitSec", 3), ("visionHardTimeoutSec", 15)):
        if k not in cfg:
            cfg[k] = v; changed.append(k)
    # 1.0.x OCR model selection migration (idempotent: only when not PP-OCRv6).
    if str(cfg.get("ocrVersion") or "") != "PP-OCRv6":
        cfg["ocrVersion"] = "PP-OCRv6"
        cfg["ocrDetModel"] = "PP-OCRv6_det_small"
        cfg["ocrRecModel"] = "PP-OCRv6_rec_small"
        changed.append("ocrVersion/ocrDetModel/ocrRecModel")
    cfg["ocrEngine"] = "RapidOCRLite"
    cfg["ocrEngineVersion"] = "5.0.0a18"
    if not cfg.get("ocrPipeline"): cfg["ocrPipeline"] = "image_ocr"
    st = cfg.get("firstRunState")
    if not isinstance(st, dict): st = {}; cfg["firstRunState"] = st
    st["schemaVersion"] = 2
    if not st.get("accoreConsoleState"):
        exe = str(cfg.get("accoreConsoleExe") or "")
        valid = bool(exe) and Path(exe).is_file() and Path(exe).name.lower() == "accoreconsole.exe"
        if valid:
            st["accoreConsoleState"] = "selected"; st["accoreConsoleSelectedBy"] = st.get("accoreConsoleSelectedBy") or "config"
        elif st.get("accoreConsoleNeedsChoice") and st.get("accoreConsoleCandidates"):
            st["accoreConsoleState"] = "needs_choice"
        elif st.get("accoreConsoleProbeDone"):
            st["accoreConsoleState"] = "not_found"
        else:
            st["accoreConsoleState"] = "unknown"
        changed.append("accoreConsoleState")
    st["accoreConsoleNeedsChoice"] = bool(st.get("accoreConsoleState") == "needs_choice")
    if "accoreConsoleNeedsChoice" in cfg:
        cfg.pop("accoreConsoleNeedsChoice", None); changed.append("drop top-level legacy accoreConsoleNeedsChoice")
    st.setdefault("accoreConsoleLastCheckedAt", None)
    # Shortcut fields in 1.1.0 did not bind the preflight to an exe; require re-preflight.
    pf_exe = str(st.get("drawingPreflightExe") or "")
    exe = str(cfg.get("accoreConsoleExe") or "")
    if st.get("drawingPreflightDone") and (not pf_exe or os.path.normcase(pf_exe) != os.path.normcase(exe)):
        st["drawingPreflightDone"] = False; st["drawingPreflightAt"] = None; st["drawingPreflightExe"] = None
        changed.append("drawingPreflightDone(rebind)")
    old_ver = str((old.get("firstRunState") or {}).get("installVersion") or "")
    st["installVersion"] = str(new_version)
    st["upgradedFrom"] = old_ver or None
    st["upgradedAt"] = datetime.now().astimezone().isoformat(timespec="seconds")
    atomic_write_json(cfgp, cfg)
    return {"migrated": True, "changed": changed, "oldVersion": old_ver or None, "newVersion": str(new_version)}


def _new_models_verified(new_config_path):
    if not new_config_path or not Path(new_config_path).is_file():
        return False, "new config path is required before cleaning legacy models"
    try:
        new = json.loads(Path(new_config_path).read_text(encoding="utf-8-sig"))
        from ocr_models import model_specs, verify_file
        specs = model_specs(new.get("ocrDetModel"), new.get("ocrRecModel"))
        root = Path(str(new.get("modelDir") or ""))
        if not root.is_dir():
            return False, "new modelDir missing: " + str(root)
        bad = [s["file"] for s in specs if not verify_file(root / s["file"], s)]
        if bad:
            return False, "new model files failed size/SHA-256 verification: " + ", ".join(bad)
        return True, ""
    except Exception as exc:
        return False, type(exc).__name__ + ": " + str(exc)[:300]


def cleanup_legacy_models(old_config_path, new_config_path=None):
    """Delete only PP-OCRv5-attributable entries inside the old modelDir (max depth 3).

    Old models are deleted only after the new config's PP-OCRv6 files have all
    passed the same size + SHA-256 verification used by the installer.
    """
    if not old_config_path or not Path(old_config_path).is_file():
        return {"cleaned": [], "note": "no old config evidence; no model files deleted"}
    try: old = json.loads(Path(old_config_path).read_text(encoding="utf-8-sig"))
    except Exception as exc: return {"cleaned": [], "error": str(exc)}
    old_ver = str(old.get("ocrVersion") or "")
    old_engine = str(old.get("ocrEngine") or "")
    if old_ver in ("PP-OCRv6", "") and old_engine in ("RapidOCRLite", ""):
        return {"cleaned": [], "note": "legacy PP-OCRv5 not indicated by old config", "new_models_verified": True}
    new_ok, new_reason = _new_models_verified(new_config_path)
    if not new_ok:
        return {"cleaned": [], "errors": [], "new_models_verified": False,
                "note": "legacy PP-OCRv5 models kept because new PP-OCRv6 models are not verified: " + new_reason}
    model_dir = Path(str(old.get("modelDir") or "")).expanduser()
    names = {str(old.get("ocrDetModel") or "").lower(), str(old.get("ocrRecModel") or "").lower(), "pp-ocrv5"}
    names.discard("")
    if not model_dir.is_dir():
        return {"cleaned": [], "note": "old modelDir missing: " + str(model_dir)}
    cleaned = []; errors = []; kept = []
    root_depth = len(model_dir.parts)
    for root, dirs, files in os.walk(str(model_dir), topdown=True, onerror=lambda e: None):
        depth = len(Path(root).parts) - root_depth
        if depth >= 3:
            dirs[:] = []
        hits = []
        for name in list(dirs):
            low = name.lower()
            if any(n in low for n in names): hits.append(name)
        for name in files:
            low = name.lower()
            if any(n in low for n in names): hits.append(name)
        for name in hits:
            target = Path(root) / name
            try:
                if target.is_dir(): shutil.rmtree(str(target)); cleaned.append(str(target))
                elif target.is_file(): target.unlink(); cleaned.append(str(target))
                if name in dirs: dirs.remove(name)
            except Exception as exc: errors.append(type(exc).__name__ + ": " + str(exc))
    return {"cleaned": cleaned, "errors": errors, "new_models_verified": True,
            "note": "deleted only entries matching legacy PP-OCRv5 config/model names (depth <=3)"}


def check_venv(lock_path):
    """Compare installed distributions (current interpreter) with the locked package set."""
    import importlib.metadata as md
    expected = set()
    try:
        import tomllib
        data = tomllib.loads(Path(lock_path).read_text(encoding="utf-8"))
        for pkg in data.get("package") or []:
            n = pkg.get("name") or ""
            expected.add(str(n).lower().replace("_", "-"))
    except Exception as exc:
        return {"ok": False, "error": "lock parse: " + type(exc).__name__ + ": " + str(exc)}
    installed = {}
    for d in md.distributions():
        try:
            n = (d.metadata.get("Name") or "").lower().replace("_", "-")
            if n: installed[n] = d.version
        except Exception:
            pass
    extras = sorted(n for n in installed if n not in expected)
    missing = sorted(n for n in expected if n not in installed)
    return {"ok": not extras, "extras": extras, "missing": missing, "installedCount": len(installed),
            "expectedCount": len(expected), "legacyPaddlePresent": [n for n in installed if n in (
                "paddlepaddle", "paddleocr", "paddlex", "onnxruntime", "opencv-contrib-python", "opencv-python", "pymupdf")]}

def prune_rapidocr_skills(venv_dir):
    """Remove rapidocr/_skills (wheel-bundled demo skill) from a venv; assert no SKILL.md remains."""
    site = Path(venv_dir) / "Lib" / "site-packages"
    root = site / "rapidocr"
    removed = False
    skills = root / "_skills"
    try:
        if skills.exists():
            shutil.rmtree(str(skills)); removed = True
        left = [str(p) for p in root.rglob("SKILL.md")] if root.is_dir() else []
        return {"ok": not left, "removed": removed, "remaining": left,
                "rapidocrPresent": root.is_dir()}
    except Exception as exc:
        return {"ok": False, "removed": removed, "error": type(exc).__name__ + ": " + str(exc)}

def _append_log(log_dir, record):
    try:
        d = Path(log_dir); d.mkdir(parents=True, exist_ok=True)
        with (d / "upgrade.log").open("a", encoding="utf-8") as fp:
            fp.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass


def main(argv=None):
    try: sys.stdout.reconfigure(encoding="utf-8")
    except Exception: pass
    ap = argparse.ArgumentParser(description="xyocr upgrade migration / legacy model cleanup")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("migrate")
    p.add_argument("--skill-dir", required=True)
    p.add_argument("--new-manifest", required=True)
    p.add_argument("--old-manifest", default="")
    p.add_argument("--legacy-snapshot", default="")
    p.add_argument("--config", required=True)
    p.add_argument("--old-config", default="")
    p.add_argument("--install-version", default="1.2.1")
    p.add_argument("--log-dir", default="")
    q = sub.add_parser("cleanup-models")
    q.add_argument("--old-config", required=True)
    q.add_argument("--new-config", default="")
    q.add_argument("--log-dir", default="")
    v = sub.add_parser("check-venv"); v.add_argument("--lock", required=True)
    r = sub.add_parser("prune-rapidocr"); r.add_argument("--venv-dir", required=True)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "migrate":
            res = cleanup_files(args.skill_dir, args.new_manifest, args.old_manifest or None, args.legacy_snapshot or None)
            cres = migrate_config(args.config, args.old_config or None, args.install_version)
            out = {"ok": True, "files": res, "config": cres}
            logdir = args.log_dir or str(Path(args.skill_dir) / "logs")
        elif args.cmd == "cleanup-models":
            m = cleanup_legacy_models(args.old_config, args.new_config or None)
            out = {"ok": bool(m.get("new_models_verified", True)), "models": m}
            logdir = args.log_dir or str(Path(args.old_config).resolve().parent / "logs")
        elif args.cmd == "check-venv":
            out = check_venv(args.lock); logdir = ""
        else:
            out = prune_rapidocr_skills(args.venv_dir); logdir = ""
        if logdir:
            _append_log(logdir, {"at": datetime.now().astimezone().isoformat(timespec="seconds"), "cmd": args.cmd, **out})
        print(json.dumps(out, ensure_ascii=False))
        return 0 if out.get("ok", True) else 1
    except Exception as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__ + ": " + str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
