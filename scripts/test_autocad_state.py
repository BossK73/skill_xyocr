#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline tests for the AutoCAD active state machine (no real AutoCAD needed)."""
from __future__ import annotations
import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import xyocr_test_temp  # build-stage Windows temp-dir fix (not shipped)
import service_ctl

os.environ["XYOCR_NO_DEEP_ACCORE_SCAN"] = "1"


def _cfg(td):
    cfg = {"schemaVersion": 3, "installRoot": str(td), "outputDir": str(td / "objects"),
           "logDir": str(td / "logs"), "modelDir": str(td / "models"), "_configPath": str(td / "config.json"),
           "accoreConsoleExe": "", "firstRunState": {"hostProbeDone": True, "accoreConsoleState": ""}}
    (td / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    return cfg


def _save(cfg):
    payload = {k: v for k, v in cfg.items() if k != "_configPath"}
    Path(cfg["_configPath"]).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _cand(td, year, tag):
    d = td / ("AutoCAD " + year) / tag
    d.mkdir(parents=True, exist_ok=True)
    p = d / "accoreconsole.exe"
    p.write_bytes(b"MZ fake")
    return {"path": str(p), "version": year, "source": "test"}


def main():
    (ROOT / "logs").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(ROOT / "logs")) as t:
        td = Path(t)
        cfg = _cfg(td)
        state = {"cands": [], "calls": 0}
        real = service_ctl.accoreconsole_candidates
        def fake(cfg=None, deep=False, deep_budget=10.0):
            state["calls"] += 1
            return [dict(c) for c in state["cands"]]
        service_ctl.accoreconsole_candidates = fake
        try:
            st = service_ctl.sync_accoreconsole(cfg, save=True)
            assert st["state"] == "not_found" and st["selected"] is False
            assert state["calls"] == 1
            before_bytes = Path(cfg["_configPath"]).read_bytes()
            st = service_ctl.sync_accoreconsole(cfg, save=True)
            assert st["state"] == "not_found" and state["calls"] == 1, "not_found auto-sync is read-only (no registry/process/disk scan)"
            assert Path(cfg["_configPath"]).read_bytes() == before_bytes, "read-only auto sync must not rewrite config"
            c2020 = _cand(td, "2020", "x"); c2024 = _cand(td, "2024", "y")
            state["cands"] = [c2020, c2024]
            st = service_ctl.sync_accoreconsole(cfg, save=True, force=True)
            assert st["state"] == "needs_choice" and st["needs_user_choice"] is True
            assert cfg["accoreConsoleExe"] == "", "must never auto-select the first of multiple candidates"
            calls_before = state["calls"]
            st = service_ctl.sync_accoreconsole(cfg, save=True)
            assert st["state"] == "needs_choice" and state["calls"] == calls_before, "waiting for choice does not rescan"
            try:
                service_ctl.select_accoreconsole(cfg, str(td / "not-there.exe"))
                raise AssertionError("invalid selection must fail")
            except ValueError:
                pass
            st = service_ctl.select_accoreconsole(cfg, c2020["path"])
            assert st["state"] == "selected" and st["exe"] == c2020["path"]
            assert cfg["firstRunState"]["accoreConsoleSelectedBy"] == "user"
            calls_before = state["calls"]
            st = service_ctl.sync_accoreconsole(cfg, save=True)
            assert st["state"] == "selected" and state["calls"] == calls_before, "selected does not scan"
            # Preflight binding: clear when the exe changes; status exposes it.
            stt = cfg["firstRunState"]; stt["drawingPreflightDone"] = True; stt["drawingPreflightExe"] = c2020["path"]
            assert service_ctl.accoreconsole_status(cfg)["preflight_done"] is True
            service_ctl.select_accoreconsole(cfg, c2024["path"])
            assert cfg["firstRunState"]["drawingPreflightDone"] is False
            assert cfg["firstRunState"]["drawingPreflightExe"] is None
            # Selected file disappears -> clear the selection (no scan); explicit probe re-discovers.
            Path(c2024["path"]).unlink()
            state["cands"] = []
            calls_before = state["calls"]
            st = service_ctl.sync_accoreconsole(cfg, save=True)
            assert st["state"] == "not_found" and cfg["accoreConsoleExe"] == ""
            assert state["calls"] == calls_before, "invalid selected exe clears state without auto disk scan"
            # Single candidate via explicit probe: auto-select, preflight reset, selected stays put.
            state["cands"] = [c2020]
            st = service_ctl.sync_accoreconsole(cfg, save=True, force=True)
            assert st["state"] == "selected" and cfg["accoreConsoleExe"] == c2020["path"]
            assert cfg["firstRunState"]["accoreConsoleSelectedBy"] == "single candidate"
            assert cfg["firstRunState"]["drawingPreflightDone"] is False
            # A forced rescan keeps a valid current selection (and includes it in the
            # candidate list) instead of wiping the user choice just because there are
            # multiple AutoCAD versions.
            state["cands"] = [c2020, c2024]
            st = service_ctl.sync_accoreconsole(cfg, save=True, force=True)
            assert st["state"] == "selected" and cfg["accoreConsoleExe"] == c2020["path"], st
            paths = {c["path"] for c in cfg["firstRunState"]["accoreConsoleCandidates"]}
            assert c2020["path"] in paths and c2024["path"] in paths, paths
            # Even when the scan sources omit the configured exe, sync adds it.
            state["cands"] = [c2024]
            st = service_ctl.sync_accoreconsole(cfg, save=True, force=True)
            assert st["state"] == "selected" and cfg["accoreConsoleExe"] == c2020["path"], st
            assert any(c["path"] == c2020["path"] for c in cfg["firstRunState"]["accoreConsoleCandidates"])
            # Without a valid selection, multiple candidates still require a user choice.
            cfg["accoreConsoleExe"] = ""
            cfg["firstRunState"]["accoreConsoleState"] = "unknown"
            state["cands"] = [c2020, c2024]
            st = service_ctl.sync_accoreconsole(cfg, save=True, force=True)
            assert st["state"] == "needs_choice" and cfg["accoreConsoleExe"] == ""
            # Legacy detect helper never scans or writes config
            before = Path(cfg["_configPath"]).read_text(encoding="utf-8")
            calls_before = state["calls"]
            assert service_ctl.detect_accoreconsole(cfg, save=True) is None
            assert state["calls"] == calls_before
            assert Path(cfg["_configPath"]).read_text(encoding="utf-8") == before

            # Installer/reinstall probe --preserve-accore must still re-discover when
            # the old state has no valid selection (not_found), while keeping a valid one.
            import io, contextlib, first_run
            stt = cfg['firstRunState']
            stt['accoreConsoleState'] = 'not_found'; stt['accoreConsoleCandidates'] = []
            cfg['accoreConsoleExe'] = ''; _save(cfg)
            state['cands'] = [c2020]; calls_before = state['calls']
            with contextlib.redirect_stdout(io.StringIO()):
                rc = first_run.main(['probe', '--config', cfg['_configPath'], '--preserve-accore'])
            reloaded = json.loads(Path(cfg['_configPath']).read_text(encoding='utf-8'))
            assert rc == 0 and state['calls'] == calls_before + 1, (rc, state, reloaded['firstRunState'].get('accoreConsoleState'))
            assert reloaded['accoreConsoleExe'] == c2020['path'] and reloaded['firstRunState']['accoreConsoleState'] == 'selected', reloaded['firstRunState']
            calls_after = state['calls']
            with contextlib.redirect_stdout(io.StringIO()):
                rc = first_run.main(['probe', '--config', cfg['_configPath'], '--preserve-accore'])
            assert rc == 0 and state['calls'] == calls_after, 'a valid preserved selection must not be rescanned'
        finally:
            service_ctl.accoreconsole_candidates = real

        # The deep scan must stay out of protected Windows metadata directories.
        # Entering $Extend makes WorkBuddy's sandbox log unmapped denials and
        # append a scary-but-harmless interception notice despite exit code 0.
        sr = td / 'scanroot'
        (sr / 'AutoCAD 2024').mkdir(parents=True)
        good = sr / 'AutoCAD 2024' / 'accoreconsole.exe'
        good.write_bytes(b'MZ fake')
        (sr / '$Extend' / '$Reparse' / '$R').mkdir(parents=True)
        (sr / '$Extend' / '$Reparse' / '$R' / 'accoreconsole.exe').write_bytes(b'MZ fake')
        (sr / 'System Volume Information').mkdir()
        (sr / 'System Volume Information' / 'accoreconsole.exe').write_bytes(b'MZ fake')
        found = []
        service_ctl._walk_find(sr, 64, time.time() + 5, found.append)
        assert str(good) in found, found
        assert not any('$extend' in f.lower() or 'system volume information' in f.lower() for f in found), found

        # A forced preflight starts with a cleared gate; timeout/exception leaves it false.
        import first_run
        cad = td / "cad"; cad.mkdir(exist_ok=True)
        exe = cad / "accoreconsole.exe"; exe.write_bytes(b"MZ fake")
        cfg["accoreConsoleExe"] = str(exe)
        stt = cfg["firstRunState"]
        stt["drawingPreflightDone"] = True; stt["drawingPreflightExe"] = str(exe); stt["drawingPreflightAt"] = "old"
        old_run = first_run.subprocess.run
        old_restore = first_run.restore_filedia
        try:
            first_run.subprocess.run = lambda *a, **k: (_ for _ in ()).throw(
                first_run.subprocess.TimeoutExpired("accoreconsole", 1))
            first_run.restore_filedia = lambda *a, **k: {"ok": True}
            res = first_run._run_preflight(cfg, stt)
        finally:
            first_run.subprocess.run = old_run
            first_run.restore_filedia = old_restore
        assert res.get("ok") is False and "timed out" in res.get("error", ""), res
        assert stt["drawingPreflightDone"] is False and stt.get("drawingPreflightExe") is None
    print("PASS AutoCAD state machine: read-only auto sync (no scan/config write), explicit probe re-discovers, needs_choice never auto-picks, selected does not rescan, invalid exe cleared, preflight binding, failed forced preflight clears gate")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
