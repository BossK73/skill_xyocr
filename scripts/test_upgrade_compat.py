#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline tests for 1.0.x/1.1.0 -> 1.2.4 upgrade cleanup, config migration, model cleanup."""
from __future__ import annotations
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import xyocr_test_temp  # build-stage Windows temp-dir fix (not shipped)
import upgrade_migrate as um


def _write(p, text="x"):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def test_cleanup_files():
    with tempfile.TemporaryDirectory(dir=str(ROOT / "logs")) as t:
        skill = Path(t) / "skill"
        _write(skill / "SKILL.md", "new"); _write(skill / "scripts" / "ocr_job.py", "new")
        _write(skill / "scripts" / "proxy.py", "old"); _write(skill / "scripts" / "ocr_call.py", "old")
        _write(skill / "scripts" / "ocr_orientation.py", "old")
        _write(skill / "scripts" / "runtime" / "app" / "x.py", "old runtime")
        _write(skill / "objects" / "history.json", "{}"); _write(skill / "logs" / "a.log", "log")
        _write(skill / "config.json", "{\"x\":1}"); _write(skill / "my-custom.txt", "keep")
        _write(skill / "scripts" / "__pycache__" / "x.pyc", "cache")
        newman = Path(t) / "new-manifest.json"
        newman.write_text(json.dumps({"files": [{"path": "SKILL.md"}, {"path": "scripts/ocr_job.py"}]}), encoding="utf-8")
        r = um.cleanup_files(skill, newman)
        assert "scripts/proxy.py" in r["removed"] and "scripts/ocr_call.py" in r["removed"]
        assert "scripts/ocr_orientation.py" in r["removed"]
        assert not (skill / "scripts" / "proxy.py").exists()
        assert (skill / "objects" / "history.json").exists() and (skill / "logs" / "a.log").exists()
        assert (skill / "config.json").exists() and (skill / "my-custom.txt").exists()
        # Protected areas and unrelated caches are never swept by the file cleanup.
        assert (skill / "scripts" / "__pycache__").exists(), "do not sweep __pycache__ outside removed files"
        (skill / "objects" / "emptydir").mkdir(parents=True)
        (skill / "venv" / "emptydir").mkdir(parents=True)
        r2 = um.cleanup_files(skill, newman)
        assert r2["removed"] == [], "cleanup must be idempotent"
        assert (skill / "objects" / "emptydir").is_dir() and (skill / "venv" / "emptydir").is_dir()
    # Removing a legacy script prunes only its empty parents inside scripts/.
    with tempfile.TemporaryDirectory(dir=str(ROOT / "logs")) as t:
        skill = Path(t) / "skill"
        _write(skill / "scripts" / "runtime" / "sub" / "legacy.py", "old")
        _write(skill / "scripts" / "ocr_job.py", "new")
        (skill / "objects" / "empty").mkdir(parents=True)
        newman = Path(t) / "new.json"; newman.write_text(json.dumps({"files": [{"path": "scripts/ocr_job.py"}]}), encoding="utf-8")
        oldman = Path(t) / "old.json"; oldman.write_text(json.dumps({"files": [{"path": "scripts/runtime/sub/legacy.py"}]}), encoding="utf-8")
        r3 = um.cleanup_files(skill, newman, oldman)
        assert "scripts/runtime/sub/legacy.py" in r3["removed"]
        assert not (skill / "scripts" / "runtime").exists()
        assert (skill / "scripts").is_dir() and (skill / "objects" / "empty").is_dir()
    print("PASS upgrade file cleanup: legacy-owned removal, user data preserved, scoped dir pruning, idempotent")


def test_config_migration():
    with tempfile.TemporaryDirectory(dir=str(ROOT / "logs")) as t:
        cfgp = Path(t) / "config.json"
        old = {"schemaVersion": 2, "installRoot": t, "cpuThreads": 4, "swapXY": True,
               "ocrVersion": "PP-OCRv6", "ocrEngine": "RapidOCRLite", "ocrEngineVersion": "5.0.0a18",
               "accoreConsoleExe": "", "customFutureField": {"a": 1},
               "hostProfile": {"profile": "limited"},
               "firstRunState": {"installMode": "upgrade", "installVersion": "1.1.0", "hostProbeDone": True,
                                 "accoreConsoleProbeDone": True, "accoreConsoleNeedsChoice": False,
                                 "accoreConsoleCandidates": [], "drawingPreflightDone": True,
                                 "firstRunComplete": True}}
        _write(cfgp, json.dumps(old))
        oldp = Path(t) / "old-config.json"
        _write(oldp, json.dumps(old))
        r = um.migrate_config(cfgp, oldp, "1.2.4")
        assert r["migrated"]
        new = json.loads(cfgp.read_text(encoding="utf-8"))
        assert new["schemaVersion"] == 3 and new["readingSchemaVersion"] == "xyocr.reading.v2"
        assert new["cpuThreads"] == 4 and new["hostProfile"]["profile"] == "limited"
        assert new["customFutureField"] == {"a": 1}
        assert new["firstRunState"]["accoreConsoleState"] == "not_found"
        assert new["firstRunState"]["drawingPreflightDone"] is False, "preflight re-required after migration"
        assert new["firstRunState"]["hostProbeDone"] is True
        assert "accoreConsoleNeedsChoice" not in new
        r2 = um.migrate_config(cfgp, oldp, "1.2.4")
        new2 = json.loads(cfgp.read_text(encoding="utf-8"))
        for k in ("customFutureField", "cpuThreads", "firstRunState"):
            if k == "firstRunState":
                assert new2[k]["accoreConsoleState"] == "not_found" and new2[k]["drawingPreflightDone"] is False
            else:
                assert new2[k] == new[k]
    print("PASS config migration: new fields, presets/unknown fields kept, legacy state normalized")


def test_legacy_models():
    with tempfile.TemporaryDirectory(dir=str(ROOT / "logs")) as t:
        md = Path(t) / "paddlex"
        _write(md / "PP-OCRv5_mobile_det" / "inference.onnx", "old")
        _write(md / "PP-OCRv5_mobile_rec" / "inference.onnx", "old")
        _write(md / "PP-OCRv6_det_small.onnx", "new")
        _write(md / "notes.txt", "keep")
        old = {"ocrVersion": "PP-OCRv5", "ocrEngine": "PaddleOCR", "modelDir": str(md),
               "ocrDetModel": "PP-OCRv5_mobile_det", "ocrRecModel": "PP-OCRv5_mobile_rec"}
        oldp = Path(t) / "old-config.json"; _write(oldp, json.dumps(old))
        newmd = Path(t) / "ppocrv6"; newmd.mkdir()
        new = {"ocrVersion": "PP-OCRv6", "ocrEngine": "RapidOCRLite", "modelDir": str(newmd),
               "ocrDetModel": "PP-OCRv6_det_small", "ocrRecModel": "PP-OCRv6_rec_small"}
        newp = Path(t) / "new-config.json"; _write(newp, json.dumps(new))
        # Without verified new models, nothing is deleted.
        r0 = um.cleanup_legacy_models(str(oldp), str(newp))
        assert r0["cleaned"] == [] and r0.get("new_models_verified") is False, r0
        assert (md / "PP-OCRv5_mobile_det").exists()
        import ocr_models
        specs = ocr_models.model_specs(new["ocrDetModel"], new["ocrRecModel"])
        for s in specs:
            _write(newmd / s["file"], "new model")
        old_verify = ocr_models.verify_file
        ocr_models.verify_file = lambda p, s: Path(p).is_file()
        try:
            r = um.cleanup_legacy_models(str(oldp), str(newp))
        finally:
            ocr_models.verify_file = old_verify
        assert len(r["cleaned"]) == 2 and r.get("new_models_verified") is True, r
        assert not (md / "PP-OCRv5_mobile_det").exists() and not (md / "PP-OCRv5_mobile_rec").exists()
        assert (md / "PP-OCRv6_det_small.onnx").exists() and (md / "notes.txt").exists()
    print("PASS legacy PP-OCRv5 model cleanup: only attributable old entries, only after new models verified")


def test_prune_rapidocr_skills():
    with tempfile.TemporaryDirectory(dir=str(ROOT / "logs")) as t:
        root = Path(t) / "Lib" / "site-packages" / "rapidocr"
        _write(root / "_skills" / "rapidocrlite" / "SKILL.md", "demo")
        _write(root / "_skills" / "rapidocrlite" / "scripts" / "ocr.py", "print(1)")
        _write(root / "__init__.py", "# package")
        r = um.prune_rapidocr_skills(t)
        assert r["ok"] and r["removed"]
        assert not (root / "_skills").exists()
        assert (root / "__init__.py").exists()
        r2 = um.prune_rapidocr_skills(t)
        assert r2["ok"] and r2["removed"] is False
    print("PASS rapidocr/_skills cleanup (whole tree, package remains, idempotent)")


def test_installer_guards_static():
    raw = (HERE / 'install_skill.ps1').read_bytes()
    assert raw.startswith(b'\xef\xbb\xbf'), 'PowerShell script with Chinese text must keep UTF-8 BOM'
    t = raw.decode('utf-8-sig')
    assert 'probe --preserve-accore' in t, 'installer must not force-rescan accoreconsole'
    assert "Assert-NativeSuccess 'upgrade migration'" in t
    assert "Assert-NativeSuccess 'first-run probe'" in t
    assert "Assert-NativeSuccess 'model verification'" in t
    assert "Assert-NativeSuccess 'legacy model cleanup'" in t
    assert "Assert-NativeSuccess 'prepare-ocr'" in t
    assert t.index("Assert-NativeSuccess 'model verification'") < t.index('cleanup-models --old-config'), \
        'legacy model cleanup must happen only after models succeeded'
    assert 'returned nonzero' not in t, 'installer must throw instead of warning and printing INSTALL_OK'
    assert '$BootstrapOnly' in t and 'BOOTSTRAP_OK' in t
    assert 'uv pip install --python $venvPython --no-deps @renderReqs' in t
    assert 'requirements.lock.txt' in t
    wb = (HERE / 'wb_cache_lookup.ps1').read_text(encoding='utf-8')
    assert 'XYOCR_WORKBUDDY_PYTHON' in wb and 'Find-FromRoot' in wb
    assert 'App Paths' in wb and 'Uninstall' in wb, 'bundled-python discovery must cover install-location variants'
    assert 'ocr_job.py' in wb and 'lookup' in wb
    assert '--review-out' in wb and 'review_path' in wb, 'wb cache hit must use the UTF-8 review-file bridge'
    assert '--env-check' in wb, 'wb cache hit must request the quick dependency check'
    sh = (HERE / 'wb_cache_lookup.sh').read_text(encoding='utf-8')
    assert '--env-check' in sh, 'Bash cache lookup must request the quick dependency check'
    assert 'XYOCR_WORKBUDDY_PYTHON' in sh and 'Programs/WorkBuddy' in sh
    assert 'ocr_job.py' in sh and '--show-review' in sh and '--path' in sh
    import build_skill
    assert 'wb_cache_lookup.sh' in build_skill.SKILL_SCRIPT_FILES
    assert 'wb_cache_lookup.ps1' in build_skill.SKILL_SCRIPT_FILES
    print('PASS installer guards: BOM, preserve-accore probe, fail-fast native checks, cleanup after model success; BootstrapOnly + portable wb Python lookup present')



def main():
    (ROOT / "logs").mkdir(exist_ok=True)
    test_cleanup_files()
    test_config_migration()
    test_legacy_models()
    test_prune_rapidocr_skills()
    test_installer_guards_static()
    snap = json.loads((HERE / "legacy_owned_files.json").read_text(encoding="utf-8"))
    assert "1.0.3" in snap["versions"] and "1.1.0" in snap["versions"]
    assert "scripts/proxy.py" in snap["versions"]["1.1.0"]
    assert "scripts/ocr_orientation.py" in snap["versions"]["1.1.0"]
    print("PASS all upgrade compatibility tests")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
