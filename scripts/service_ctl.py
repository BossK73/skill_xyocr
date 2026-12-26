#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""xyocr local config, AutoCAD discovery state machine, FILEDIA restore helpers.

The AutoCAD state machine is driven by sync_accoreconsole(cfg): every entry calls it.
It re-probes until a single valid accoreconsole.exe is selected; when multiple are
found it never selects one automatically; once selected it only checks availability.
"""
from __future__ import annotations
import argparse
import json
import os
import re
import shutil
import string
import sys
import time
from datetime import datetime
from pathlib import Path

from path_util import ascii_tmpdir, pin_market_runtime_file


def default_config_path():
    return os.environ.get("XYOCR_CONFIG") or str(Path(__file__).resolve().parent.parent / "config.json")


def load_config(config_path=None):
    p = Path(config_path or default_config_path()).expanduser().resolve()
    if not p.is_file():
        raise FileNotFoundError("xyocr config not found: " + str(p) + "; run install_skill.ps1 or pass --config")
    data = json.loads(p.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("xyocr config must be a JSON object: " + str(p))
    data["_configPath"] = str(p)
    root = data.get("installRoot") or str(p.parent)
    rootp = Path(str(root)).expanduser()
    if not rootp.is_absolute(): rootp = (p.parent / rootp).resolve()
    data["installRoot"] = str(rootp)
    defaults = {"outputDir": "objects", "logDir": "logs", "modelDir": "models/ppocrv6", "pythonExe": "venv/Scripts/python.exe"}
    for key, rel in defaults.items():
        v = data.get(key)
        if v is None or str(v).strip() == "":
            q = rootp / rel
        else:
            q = Path(str(v)).expanduser()
            if not q.is_absolute(): q = rootp / q
        data[key] = str(q.resolve())
    data["ocrDpi"] = int(data.get("ocrDpi") or 200)
    return data


def restore_filedia(accore_path, template_path, timeout=120, work_dir=None):
    """Set AutoCAD FILEDIA back to 1 after a headless accoreconsole run. Never raises."""
    import subprocess
    import tempfile
    tmp = None
    try:
        # accoreconsole reads scripts as ANSI, so the work dir must be pure ASCII.
        if work_dir is not None and str(work_dir).isascii():
            tmp = Path(tempfile.mkdtemp(prefix="xyocr_filedia_", dir=str(work_dir)))
        else:
            tmp = ascii_tmpdir("xyocr_filedia_")
        dwg = tmp / "filedia.dwg"
        out = tmp / "filedia.txt"
        script = tmp / "filedia.scr"
        shutil.copyfile(str(template_path), str(dwg))
        out_lisp = str(out).replace("\\", "/").replace('"', '\\"')
        lines = [
            '(setvar "CMDECHO" 0)',
            '(vl-catch-all-apply \'setvar (list "FILEDIA" 1))',
            '(setq xyocr_ff (open "' + out_lisp + '" "w"))',
            '(write-line (vl-prin1-to-string (getvar "FILEDIA")) xyocr_ff)',
            '(close xyocr_ff)',
            '(princ)',
            '',
        ]
        script.write_text("\n".join(lines), encoding="utf-8", newline="\n")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run([str(accore_path), "/i", str(dwg), "/s", str(script)],
                              capture_output=True, timeout=float(timeout), creationflags=flags)
        value = out.read_text(encoding="utf-8", errors="replace").strip() if out.is_file() else ""
        ok = bool(proc.returncode == 0 and value == "1")
        return {"ok": ok, "value": value, "returncode": proc.returncode,
                "error": "" if ok else "FILEDIA restore failed (returncode=%s value=%r)" % (proc.returncode, value)}
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__ + ": " + str(exc)}
    finally:
        if tmp is not None:
            shutil.rmtree(str(tmp), ignore_errors=True)


def _state(cfg):
    st = cfg.get("firstRunState")
    if not isinstance(st, dict):
        st = {}
        cfg["firstRunState"] = st
    return st


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _log(cfg, message):
    try:
        d = Path(cfg.get("logDir") or Path(cfg.get("installRoot", ".")) / "logs")
        d.mkdir(parents=True, exist_ok=True)
        with open(d / "accoreconsole-detect.log", "a", encoding="utf-8") as fp:
            fp.write(_now() + " " + message + "\n")
    except Exception:
        pass


def _valid_accore_file(path):
    """Discovery-level file check only (do not launch unknown candidates)."""
    try:
        if not path:
            return False
        q = Path(str(path)).expanduser()
        if not q.is_file():
            return False
        if q.name.lower() != "accoreconsole.exe":
            return False
        if q.stat().st_size <= 0:
            return False
        with q.open("rb") as fp:
            fp.read(1)
        return True
    except Exception:
        return False


def _clear_preflight(cfg, st=None):
    st = st if st is not None else _state(cfg)
    st["drawingPreflightDone"] = False
    st["drawingPreflightAt"] = None
    st["drawingPreflight"] = None
    st["drawingPreflightExe"] = None


def _version_from_path(path):
    s = str(path)
    m = re.search(r"AutoCAD.*?(\d{4})", s, re.IGNORECASE)
    if not m:
        m = re.search(r"(?<!\d)(20\d{2})(?!\d)", s)
    return m.group(1) if m else "unknown"


def _add_candidate(out, seen, path, source):
    try:
        q = Path(str(path)).expanduser()
        if not _valid_accore_file(q):
            return
        q = q.resolve()
        key = os.path.normcase(str(q))
        if key in seen:
            return
        seen.add(key)
        out.append({"path": str(q), "version": _version_from_path(q), "source": source})
    except Exception:
        return


def _registry_autocad_locations():
    """Yield AcadLocation values from HKLM/HKCU AutoCAD keys (64 and 32-bit views)."""
    try:
        import winreg
    except Exception:
        return
    roots = [winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER]
    paths = [r"SOFTWARE\Autodesk\AutoCAD", r"SOFTWARE\WOW6432Node\Autodesk\AutoCAD"]
    seen = set()
    def walk(hive, path, depth):
        try:
            key = winreg.OpenKey(hive, path, 0, winreg.KEY_READ)
        except OSError:
            return
        try:
            for value_name in ("AcadLocation", "ACADLOCATION"):
                try:
                    val, _kind = winreg.QueryValueEx(key, value_name)
                except OSError:
                    continue
                if not isinstance(val, str): continue
                val = val.strip().strip('"')
                if val and val.lower() not in seen:
                    seen.add(val.lower()); yield val
            if depth > 0:
                try: nsub = winreg.QueryInfoKey(key)[0]
                except OSError: nsub = 0
                for i in range(nsub):
                    try: sub = winreg.EnumKey(key, i)
                    except OSError: continue
                    yield from walk(hive, path + "\\" + sub, depth - 1)
        finally:
            try: winreg.CloseKey(key)
            except Exception: pass
    for hive in roots:
        for path in paths:
            yield from walk(hive, path, 4)


def _registry_uninstall_hints():
    """Yield candidate accoreconsole.exe paths derived from AutoCAD Uninstall entries."""
    try:
        import winreg
    except Exception:
        return
    roots = [winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER]
    base = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    views = (winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0),
             winreg.KEY_READ | getattr(winreg, "KEY_WOW64_32KEY", 0))
    seen = set()
    for hive in roots:
        for view in views:
            try:
                key = winreg.OpenKey(hive, base, 0, view)
            except OSError:
                continue
            try:
                try: nsub = winreg.QueryInfoKey(key)[0]
                except OSError: nsub = 0
                for i in range(nsub):
                    try: sub = winreg.EnumKey(key, i)
                    except OSError: continue
                    try: sk = winreg.OpenKey(key, sub)
                    except OSError: continue
                    try:
                        name = ""; loc = ""; icon = ""
                        for vn, target in (("DisplayName", "name"), ("InstallLocation", "loc"), ("DisplayIcon", "icon")):
                            try:
                                val, _ = winreg.QueryValueEx(sk, vn)
                            except OSError:
                                continue
                            if not isinstance(val, str): continue
                            if target == "name": name = val
                            elif target == "loc": loc = val
                            else: icon = val
                        if "autocad" not in name.lower() and "autocad" not in icon.lower():
                            continue
                        dirs = []
                        if loc.strip(): dirs.append(Path(loc.strip().strip('"')))
                        if icon.strip():
                            ic = icon.strip().strip('"').split(",")[0].strip('"')
                            if ic: dirs.append(Path(ic).parent)
                        for d in dirs:
                            for cand in (d / "accoreconsole.exe", d / "accoreconsole.exe".lower()):
                                k = str(cand).lower()
                                if k not in seen:
                                    seen.add(k); yield str(cand)
                    finally:
                        try: winreg.CloseKey(sk)
                        except Exception: pass
            finally:
                try: winreg.CloseKey(key)
                except Exception: pass


def _app_paths_hints():
    try:
        import winreg
    except Exception:
        return
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for path in (r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\accoreconsole.exe",
                     r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\accoreconsole.exe"):
            try:
                key = winreg.OpenKey(hive, path)
            except OSError:
                continue
            try:
                try:
                    val, _ = winreg.QueryValueEx(key, "")
                    if isinstance(val, str) and val.strip():
                        yield val.strip().strip('"')
                except OSError:
                    pass
            finally:
                try: winreg.CloseKey(key)
                except Exception: pass


def _running_acad_hints():
    try:
        import psutil
        for p in psutil.process_iter(["name", "exe"]):
            if str(p.info.get("name") or "").lower() == "acad.exe":
                exe = p.info.get("exe")
                if exe:
                    yield str(Path(exe).with_name("accoreconsole.exe"))
    except Exception:
        return


def _fixed_drive_roots():
    roots = []
    try:
        import psutil
        for part in psutil.disk_partitions(all=False):
            opts = str(part.opts or "").lower()
            if "cdrom" in opts or "removable" in opts:
                continue
            if part.fstype and part.fstype.lower() in ("proc", "sysfs", "tmpfs", "devfs", "squashfs"):
                continue
            roots.append(Path(part.mountpoint))
    except Exception:
        pass
    if not roots:
        for ch in string.ascii_uppercase:
            p = Path(ch + ":\\")
            try:
                if p.exists(): roots.append(p)
            except OSError:
                pass
    return roots


# Windows system metadata and reparse-point containers are not AutoCAD
# install directories.  In particular, $Extend is the protected NTFS metadata
# namespace; entering it makes WorkBuddy's sandbox record unmapped denials and
# append a confusing security-interception notice even when the scan exits 0.
_ACCORE_SCAN_SKIP_DIRS = frozenset({
    '$recycle.bin', '$extend', '$winreagent', '$sysreset', '$windows.~bt', '$windows.~ws',
    'system volume information', 'windows', '.git', 'node_modules', 'winsxs',
    'config.msi', 'recovery', 'perflogs', 'documents and settings', 'msocache',
})


def _walk_find(base, max_depth, deadline, on_found):
    base = Path(base)
    try:
        if not base.is_dir(): return
    except OSError:
        return
    base_depth = len(base.parts)
    for root, dirs, files in os.walk(str(base), topdown=True, followlinks=False, onerror=lambda e: None):
        if time.time() > deadline:
            return
        try:
            depth = len(Path(root).parts) - base_depth
        except Exception:
            depth = 0
        dirs[:] = [d for d in dirs if (d.lower() not in _ACCORE_SCAN_SKIP_DIRS
                                      and not (depth == 0 and d.startswith('$')))]
        if depth >= max_depth:
            dirs[:] = []
        for f in files:
            if f.lower() == "accoreconsole.exe":
                on_found(str(Path(root) / f))


def _fast_dir_candidates(cfg, add):
    roots = []
    for var in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        v = os.environ.get(var)
        if v: roots.append(Path(v))
    for d in _fixed_drive_roots():
        roots.extend([d / "Program Files" / "Autodesk", d / "Program Files (x86)" / "Autodesk",
                      d / "Autodesk", d / "Program Files", d / "Program Files (x86)"])
    for v in (cfg or {}).get("accoreSearchRoots") or []:
        try: roots.append(Path(str(v)).expanduser())
        except Exception: pass
    deadline = time.time() + 12.0
    seen_dirs = set()
    for base in roots:
        try: key = os.path.normcase(str(base.resolve()))
        except Exception: key = str(base).lower()
        if key in seen_dirs: continue
        seen_dirs.add(key)
        if not base.is_dir(): continue
        _walk_find(base, 5, deadline, lambda p: add(p, "Autodesk install directory"))
        if time.time() > deadline: break


def accoreconsole_candidates(cfg=None, deep=False, deep_budget=10.0):
    """Enumerate distinct accoreconsole.exe candidates (fast sources, optional disk scan)."""
    out = []; seen = set()
    add = lambda p, s: _add_candidate(out, seen, p, s)
    envv = str(os.environ.get("XYOCR_ACCORECONSOLE") or "").strip()
    if envv: add(envv, "XYOCR_ACCORECONSOLE")
    (cfg or {}).get("accoreSearchRoots")
    cur_sel = str((cfg or {}).get("accoreConsoleExe") or "").strip()
    if cur_sel:
        add(cur_sel, "current selection")
    w = shutil.which("accoreconsole.exe") or shutil.which("accoreconsole")
    if w: add(w, "PATH")
    for loc in _registry_autocad_locations():
        add(Path(loc) / "accoreconsole.exe", "AutoCAD registry")
    for hint in _registry_uninstall_hints(): add(hint, "AutoCAD uninstall registry")
    for hint in _app_paths_hints(): add(hint, "App Paths")
    for hint in _running_acad_hints(): add(hint, "running acad.exe")
    _fast_dir_candidates(cfg, add)
    if deep and not out:
        deadline = time.time() + float(deep_budget or 10.0)
        def _deep_add(p):
            add(p, "full disk scan")
        for drive in _fixed_drive_roots():
            if time.time() > deadline: break
            _walk_find(drive, 64, deadline, _deep_add)
    out.sort(key=lambda c: (c["version"], c["path"].lower()), reverse=True)
    return out


def _set_state(st, state):
    st["accoreConsoleState"] = state


def accoreconsole_status(cfg):
    st = _state(cfg)
    state = st.get("accoreConsoleState")
    if state not in ("selected", "needs_choice", "not_found"):
        if _valid_accore_file(cfg.get("accoreConsoleExe")):
            state = "selected"
        elif st.get("accoreConsoleNeedsChoice"):
            state = "needs_choice"
        elif st.get("accoreConsoleProbeDone"):
            state = "not_found"
        else:
            state = "unknown"
    exe = str(cfg.get("accoreConsoleExe") or "")
    preflight_done = bool(st.get("drawingPreflightDone"))
    preflight_exe = st.get("drawingPreflightExe")
    preflight_bound = bool(preflight_done and preflight_exe and os.path.normcase(str(preflight_exe)) == os.path.normcase(exe))
    if state == "selected":
        next_action = "ready" if preflight_bound else "before the first draw: run first_run.py preflight"
    elif state == "needs_choice":
        next_action = "ask the user which accoreconsole.exe to use, then run first_run.py select-accore <path>"
    elif state == "not_found":
        next_action = "no AutoCAD found; OCR/CSV still works; after installing AutoCAD run: first_run.py probe"
    else:
        next_action = "run first_run.py probe"
    return {"state": state, "selected": state == "selected", "exe": exe,
            "needs_user_choice": state == "needs_choice",
            "candidates": (st.get("accoreConsoleCandidates") or []) if state == "needs_choice" else [],
            "next_action": next_action, "checked_at": st.get("accoreConsoleLastCheckedAt"),
            "preflight_done": preflight_bound, "drawing_preflight_done": preflight_done,
            "drawing_preflight_exe": preflight_exe}


def _deep_scan_allowed(st):
    if str(os.environ.get("XYOCR_NO_DEEP_ACCORE_SCAN") or "") in ("1", "true", "TRUE"):
        return False
    last = st.get("accoreConsoleDeepScanAt")
    if last:
        try:
            from datetime import datetime as _dt
            then = _dt.fromisoformat(str(last))
            now = datetime.now().astimezone()
            if (now - then).total_seconds() < 3600:
                return False
        except Exception:
            pass
    return True


def sync_accoreconsole(cfg, save=True, force=False):
    """Run the AutoCAD state machine for this entry; return accoreconsole_status(cfg)."""
    st = _state(cfg)
    now = _now()
    state = st.get("accoreConsoleState")
    exe = str(cfg.get("accoreConsoleExe") or "").strip()
    if state not in ("selected", "needs_choice", "not_found"):
        if _valid_accore_file(exe):
            state = "selected"
        elif st.get("accoreConsoleNeedsChoice"):
            state = "needs_choice"
        elif st.get("accoreConsoleProbeDone"):
            state = "not_found"
        else:
            state = "unknown"
    changed = False
    prev_selected_exe = exe if _valid_accore_file(exe) else ""
    if force:
        state = "unknown"; changed = True
    if state == "selected":
        if _valid_accore_file(exe):
            # Read-only availability check for the selected exe: NO scan, NO config write.
            dirty = False
            if st.get("accoreConsoleState") != "selected":
                st["accoreConsoleState"] = "selected"; dirty = True
            if not st.get("accoreConsoleProbeDone"):
                st["accoreConsoleProbeDone"] = True; dirty = True
            if st.get("accoreConsoleNeedsChoice"):
                st["accoreConsoleNeedsChoice"] = False; dirty = True
            if save and (changed or dirty): _save_config(cfg)
            return accoreconsole_status(cfg)
        _log(cfg, "SELECTED_MISSING path=%s -> clearing selection; run first_run.py probe to re-probe" % exe)
        cfg["accoreConsoleExe"] = ""
        st["accoreConsoleSelectedBy"] = ""
        st["accoreConsoleState"] = "not_found"
        st["accoreConsoleLastCheckedAt"] = now
        _clear_preflight(cfg, st)
        if save: _save_config(cfg)
        return accoreconsole_status(cfg)
    if state == "needs_choice" and not force:
        cands = st.get("accoreConsoleCandidates") or []
        if cands:
            return accoreconsole_status(cfg)
        state = "unknown"
    if state == "not_found" and not force:
        # Do NOT auto-rescan here. WorkBuddy's command-safety sandbox flags candidate
        # discovery (registry/process/full-disk reads) on some machines as an unmapped
        # security decision, which pollutes the tool result even though the command
        # succeeded.  The state remains valid until the user explicitly runs
        # first_run.py probe (or installs a new AutoCAD).
        return accoreconsole_status(cfg)
    # only here: force / unknown / needs_choice without candidates -> scan now
    deep = _deep_scan_allowed(st)
    budget = float(os.environ.get("XYOCR_ACCORE_DEEP_BUDGET") or 10.0)
    cands = accoreconsole_candidates(cfg, deep=deep, deep_budget=budget)
    if deep:
        st["accoreConsoleDeepScanAt"] = now
        st["accoreConsoleDeepScanDone"] = True
    # An explicit rescan must still list the valid current selection (it may not
    # come from any registry/folder source) and must not wipe the user's choice.
    if prev_selected_exe:
        def _same_path(a, b):
            try:
                return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
            except Exception:
                return str(a).lower() == str(b).lower()
        if not any(_same_path(c.get("path", ""), prev_selected_exe) for c in cands):
            cands.append({"path": prev_selected_exe, "version": _version_from_path(prev_selected_exe),
                          "source": "current selection"})
    st["accoreConsoleCandidates"] = cands
    st["accoreConsoleProbeDone"] = True
    st["accoreConsoleProbeAt"] = now
    st["accoreConsoleLastCheckedAt"] = now
    st["accoreConsoleNeedsChoice"] = False
    preserved = None
    if prev_selected_exe:
        for c in cands:
            try:
                if os.path.normcase(os.path.abspath(c.get("path", ""))) == os.path.normcase(os.path.abspath(prev_selected_exe)):
                    preserved = c.get("path")
                    break
            except Exception:
                continue
    if preserved:
        cfg["accoreConsoleExe"] = preserved
        st["accoreConsoleState"] = "selected"
        st["accoreConsoleNeedsChoice"] = False
        _log(cfg, "PROBE_PRESERVED_SELECTION path=%s candidates=%d" % (preserved, len(cands)))
        changed = True
    elif len(cands) == 1:
        chosen = cands[0]["path"]
        if str(cfg.get("accoreConsoleExe") or "").lower() != chosen.lower():
            _clear_preflight(cfg, st)
        cfg["accoreConsoleExe"] = chosen
        cfg["accoreConsoleAutoDetected"] = True
        cfg["accoreConsoleDetectedAt"] = now
        st["accoreConsoleState"] = "selected"
        st["accoreConsoleSelectedBy"] = "single candidate"
        _log(cfg, "SELECTED single candidate path=%s" % chosen)
        changed = True
    elif len(cands) > 1:
        cfg["accoreConsoleExe"] = ""
        st["accoreConsoleState"] = "needs_choice"
        st["accoreConsoleNeedsChoice"] = True
        st["accoreConsoleSelectedBy"] = ""
        _clear_preflight(cfg, st)
        _log(cfg, "NEEDS_CHOICE count=%d; user must run first_run.py select-accore" % len(cands))
        changed = True
    else:
        if cfg.get("accoreConsoleExe"):
            cfg["accoreConsoleExe"] = ""
            changed = True
        st["accoreConsoleState"] = "not_found"
        st["accoreConsoleSelectedBy"] = ""
        _clear_preflight(cfg, st)
        if not st.get("accoreConsoleNotFoundLogged"):
            _log(cfg, "NOT_FOUND; DWG drawing unavailable until AutoCAD is installed")
            st["accoreConsoleNotFoundLogged"] = True
        changed = True
    if save and changed:
        try: _save_config(cfg)
        except Exception as exc: _log(cfg, "SAVE_FAILED %s: %s" % (type(exc).__name__, exc))
    return accoreconsole_status(cfg)


def select_accoreconsole(cfg, path, save=True):
    p = Path(str(path)).expanduser()
    if p.is_dir():
        p = p / "accoreconsole.exe"
    p = p.resolve()
    if not _valid_accore_file(p):
        raise ValueError("not a valid accoreconsole.exe file: " + str(p))
    st = _state(cfg)
    cfg["accoreConsoleExe"] = str(p)
    cfg["accoreConsoleAutoDetected"] = False
    cfg["accoreConsoleDetectedAt"] = _now()
    st["accoreConsoleProbeDone"] = True
    st["accoreConsoleProbeAt"] = st.get("accoreConsoleProbeAt") or _now()
    st["accoreConsoleNeedsChoice"] = False
    st["accoreConsoleSelectedBy"] = "user"
    st["accoreConsoleState"] = "selected"
    st["accoreConsoleLastCheckedAt"] = _now()
    cands = list(st.get("accoreConsoleCandidates") or [])
    if all(str(c.get("path", "")).lower() != str(p).lower() for c in cands):
        cands.append({"path": str(p), "version": _version_from_path(p), "source": "user"})
    st["accoreConsoleCandidates"] = cands
    _clear_preflight(cfg, st)
    if save: _save_config(cfg)
    return accoreconsole_status(cfg)


def detect_accoreconsole(cfg, save=False):
    """Deprecated compatibility helper: returns the selected exe only, never scans."""
    exe = cfg.get("accoreConsoleExe")
    return str(exe) if _valid_accore_file(exe) else None


def _save_config(cfg):
    path = Path(cfg["_configPath"])
    payload = {k: v for k, v in cfg.items() if k != "_configPath" and not str(k).startswith("_")}
    tmp = path.with_name(path.name + ".tmp-" + str(os.getpid()))
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    os.replace(tmp, path)
    pin_market_runtime_file(path)


def main(argv=None):
    ap = argparse.ArgumentParser(description="xyocr AutoCAD state machine / config helper")
    ap.add_argument("action", choices=["detect", "sync"], nargs="?", default="sync")
    ap.add_argument("--config", default=None)
    ap.add_argument("--no-save", action="store_true")
    args = ap.parse_args(argv)
    try:
        cfg = load_config(args.config)
        status = sync_accoreconsole(cfg, save=not args.no_save)
        print(json.dumps({"ok": True, "autocad": status, "accoreConsoleExe": status.get("exe") or None}, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__ + ": " + str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
