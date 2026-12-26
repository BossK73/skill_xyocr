#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression tests for WorkBuddy marketplace visibility after runtime writes (1.2.2)."""
from __future__ import annotations
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import xyocr_test_temp  # build-stage Windows temp-dir fix (not shipped)
import path_util
import service_ctl

BASE_MS = 1900000000000
LIVE_MS = BASE_MS + 5000


def _set_ms(path, ms):
    os.utime(path, ns=(ms * 1000000, ms * 1000000))


def _workbuddy_edited(skill):
    """Approximate WorkBuddy 5.13.2 isMarketContentEdited from local files."""
    meta = json.loads((skill / "_skillhub_meta.json").read_text(encoding="utf-8-sig"))
    baseline = int(meta["installedAt"])
    latest = 0
    for dirpath, _dirs, files in os.walk(skill):
        for name in files:
            p = Path(dirpath) / name
            rel = p.relative_to(skill).as_posix()
            if rel in ('_skillhub_meta.json', '_marketplace_meta.json', '_knot_meta.json',
                       '_builtin_market_meta.json', '_user_meta.json'):
                continue
            if p.parent == skill and name.lower().startswith('_icon.'):
                continue
            latest = max(latest, p.stat().st_mtime_ns // 1000000)
    return latest > baseline, latest


def _make_skill(td):
    skill = td / "skill"
    (skill / "scripts").mkdir(parents=True)
    (skill / "logs").mkdir()
    (skill / "objects").mkdir()
    (skill / "venv" / "Scripts").mkdir(parents=True)
    (skill / "models").mkdir()
    (skill / "SKILL.md").write_text("# xyocr test\n", encoding="utf-8")
    (skill / "scripts" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (skill / "scripts" / "install_manifest.json").write_text(json.dumps({
        "files": [{"path": "SKILL.md"}, {"path": "scripts/a.py"}]}), encoding="utf-8")
    (skill / "_skillhub_meta.json").write_text(json.dumps({
        "source": "marketplace", "installedAt": BASE_MS}), encoding="utf-8")
    for rel in ("config.json", "prepareStatus.json", "venv/Scripts/python.exe", "models/m.onnx"):
        p = skill / rel
        p.write_text("runtime\n", encoding="utf-8")
    for p in skill.rglob("*"):
        if p.is_file():
            _set_ms(p, BASE_MS - 5000)
    return skill


def test_market_mtime_pin():
    with tempfile.TemporaryDirectory(dir=str(ROOT / "logs")) as t:
        skill = _make_skill(Path(t))
        edited, _ = _workbuddy_edited(skill)
        assert edited is False
        for rel in ('config.json', 'prepareStatus.json', 'venv/Scripts/python.exe', 'models/m.onnx'):
            _set_ms(skill / rel, LIVE_MS)
        edited, _ = _workbuddy_edited(skill)
        assert edited is True, 'sanity: fresh runtime writes must look edited before pinning'
        skill_md = skill / 'SKILL.md'
        before = skill_md.stat().st_mtime_ns
        changed = path_util.pin_market_runtime_tree(skill)
        assert changed >= 4, changed
        edited, latest = _workbuddy_edited(skill)
        assert edited is False and latest <= BASE_MS - 1000, latest
        assert skill_md.stat().st_mtime_ns == before, 'package files must stay untouched'
        # A real manual edit of a package file must still be detected as edited.
        _set_ms(skill_md, LIVE_MS)
        path_util.pin_market_runtime_tree(skill)
        edited, _ = _workbuddy_edited(skill)
        assert edited is True and skill_md.stat().st_mtime_ns == LIVE_MS * 1000000


def test_auto_pin_on_config_and_readiness_writes():
    with tempfile.TemporaryDirectory(dir=str(ROOT / "logs")) as t:
        td = Path(t)
        skill = _make_skill(td)
        exe = td / 'AutoCAD 2024' / 'accoreconsole.exe'
        exe.parent.mkdir()
        exe.write_bytes(b'MZ fake')
        cfg = {"schemaVersion": 3, "installRoot": str(skill), "outputDir": str(skill / "objects"),
               "logDir": str(skill / "logs"), "_configPath": str(skill / "config.json"),
               "firstRunState": {}, "accoreConsoleExe": ""}
        service_ctl.select_accoreconsole(cfg, str(exe))
        saved = json.loads((skill / "config.json").read_text(encoding="utf-8"))
        assert saved["accoreConsoleExe"] == str(exe.resolve())
        edited, latest = _workbuddy_edited(skill)
        assert edited is False, 'recording an AutoCAD path must not flip the marketplace label'
        assert (skill / 'config.json').stat().st_mtime_ns <= (BASE_MS - 1000) * 1000000
        path_util.atomic_write_json(skill / 'prepareStatus.json', {'ok': True})
        edited, latest = _workbuddy_edited(skill)
        assert edited is False and latest <= BASE_MS - 1000, latest
        # Simulate a previously selected AutoCAD being uninstalled: the runtime
        # sync clears the selection and saves config. Its log goes to runtime data.
        cfg['logDir'] = str(td / 'runtime' / 'logs')
        Path(exe).unlink()
        st = service_ctl.sync_accoreconsole(cfg, save=True)
        assert st['state'] == 'not_found' and cfg['accoreConsoleExe'] == ''
        edited, latest = _workbuddy_edited(skill)
        assert edited is False and latest <= BASE_MS - 1000, latest
        assert (skill / 'config.json').stat().st_mtime_ns <= (BASE_MS - 1000) * 1000000




def test_exit_hook_pins_new_runtime_write():
    with tempfile.TemporaryDirectory(dir=str(ROOT / "logs")) as t:
        skill = _make_skill(Path(t))
        shutil.copyfile(HERE / 'path_util.py', skill / 'scripts' / 'path_util.py')
        code = ("import sys; sys.path.insert(0, " + repr(str(skill / 'scripts')) + "); "
                "import path_util; from pathlib import Path; "
                "Path(" + repr(str(skill / 'config.json')) + ").write_text('changed', encoding='utf-8')")
        subprocess.run([sys.executable, '-c', code], check=True)
        cache = skill / 'scripts' / '__pycache__'
        assert cache.is_dir() and any(cache.glob('path_util*.pyc')), 'import should create a fresh bytecode cache'
        edited, latest = _workbuddy_edited(skill)
        assert edited is False and latest <= BASE_MS - 1000, latest

def test_probe_autoselect_and_reinstall_writes_pin():
    with tempfile.TemporaryDirectory(dir=str(ROOT / "logs")) as t:
        td = Path(t)
        skill = _make_skill(td)
        exe = td / 'AutoCAD 2024' / 'accoreconsole.exe'
        exe.parent.mkdir()
        exe.write_bytes(b'MZ fake')
        cfgp = skill / 'config.json'
        cfg = {"schemaVersion": 3, "installRoot": str(skill), "outputDir": str(skill / "objects"),
               "logDir": str(skill / "logs"), "modelDir": str(skill / "models"),
               "pythonExe": str(skill / "venv" / "Scripts" / "python.exe"),
               "firstRunState": {"hostProbeDone": True, "accoreConsoleProbeDone": True, "accoreConsoleState": "not_found"}}
        cfgp.write_text(json.dumps(cfg), encoding='utf-8')
        import first_run
        real = service_ctl.accoreconsole_candidates
        service_ctl.accoreconsole_candidates = lambda cfg=None, deep=False, deep_budget=10.0: [
            {'path': str(exe), 'version': '2024', 'source': 'test'}]
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                rc = first_run.main(['probe', '--config', str(cfgp)])
        finally:
            service_ctl.accoreconsole_candidates = real
        assert rc == 0
        saved = json.loads(cfgp.read_text(encoding='utf-8'))
        assert saved['accoreConsoleExe'] == str(exe.resolve()) and saved['firstRunState']['accoreConsoleState'] == 'selected'
        edited, latest = _workbuddy_edited(skill)
        assert edited is False, 'probe auto-detection must pin its config write'
        # Simulate a completed venv/model reinstall: new files appear after the baseline.
        (skill / 'models' / 'reinstalled.onnx').write_bytes(b'x')
        for rel in ('venv/Scripts/python.exe', 'models/reinstalled.onnx'):
            _set_ms(skill / rel, LIVE_MS)
        with contextlib.redirect_stdout(io.StringIO()):
            rc = first_run.main(['status', '--config', str(cfgp)])
        assert rc == 0
        edited, latest = _workbuddy_edited(skill)
        assert edited is False and latest <= BASE_MS - 1000, latest

def test_installer_default_runtime_location():
    t = (HERE / 'install_skill.ps1').read_text(encoding='utf-8-sig')
    assert '[string]$RuntimeDataDir' in t
    assert "'.xyocr-data'" in t
    assert 'outputDir = $ObjectDir' in t and 'logDir = $LogDir' in t
    assert "(Join-Path $InstallRoot 'logs')" not in t


def main():
    (ROOT / "logs").mkdir(exist_ok=True)
    test_market_mtime_pin()
    test_auto_pin_on_config_and_readiness_writes()
    test_exit_hook_pins_new_runtime_write()
    test_probe_autoselect_and_reinstall_writes_pin()
    test_installer_default_runtime_location()
    print('PASS marketplace mtime policy: runtime writes, missing-AutoCAD config clears, package edits and readiness writes behave correctly')
    print('PASS marketplace atexit pin: new runtime write and fresh __pycache__ are pinned after process exit')
    print('PASS probe auto-select and venv/model reinstall writes stay pinned below installedAt')
    print('PASS installer runtime default: logs/objects use sibling .xyocr-data under the skills root')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
