#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""xyocr local config + AutoCAD locator (no HTTP service).

OCR runs in-process in the caller (ocr_call.py -> runtime app.proxy). This module only
loads/validates config and auto-detects accoreconsole.exe. There is no HTTP listener,
no daemon, no health check and no request timeout.
"""
from __future__ import annotations
import argparse
import json
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path


def default_config_path():
    return os.environ.get('XYOCR_CONFIG') or str(Path(__file__).resolve().parent.parent / 'config.json')


def load_config(config_path=None):
    p = Path(config_path or default_config_path()).expanduser().resolve()
    if not p.is_file():
        raise FileNotFoundError('xyocr config not found: ' + str(p) + '; run install_skill.ps1 or pass --config')
    data = json.loads(p.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict):
        raise ValueError('xyocr config must be a JSON object: ' + str(p))
    data['_configPath'] = str(p)
    root = data.get('installRoot') or str(p.parent)
    rootp = Path(str(root)).expanduser()
    if not rootp.is_absolute(): rootp = (p.parent / rootp).resolve()
    data['installRoot'] = str(rootp)
    defaults = {'outputDir': 'objects', 'logDir': 'logs', 'modelDir': 'models/paddlex', 'pythonExe': 'venv/Scripts/python.exe'}
    for key, rel in defaults.items():
        v = data.get(key)
        if v is None or str(v).strip() == '':
            q = rootp / rel
        else:
            q = Path(str(v)).expanduser()
            if not q.is_absolute(): q = rootp / q
        data[key] = str(q.resolve())
    data['ocrDpi'] = int(data.get('ocrDpi') or 200)
    return data


def restore_filedia(accore_path, template_path, timeout=120, work_dir=None):
    """Set AutoCAD FILEDIA back to 1 after a headless accoreconsole run.

    accoreconsole persists SETVAR changes in the current AutoCAD user profile.
    first_run preflight and draw_dwg must therefore launch a short accoreconsole
    session afterwards that restores FILEDIA=1 for normal interactive use.
    Returns a small JSON-safe dict; never raises.
    """
    import subprocess
    import tempfile
    tmp = None
    try:
        base = str(work_dir) if work_dir else None
        tmp = Path(tempfile.mkdtemp(prefix='xyocr_filedia_', dir=base))
        dwg = tmp / 'filedia.dwg'
        out = tmp / 'filedia.txt'
        script = tmp / 'filedia.scr'
        shutil.copyfile(str(template_path), str(dwg))
        out_lisp = str(out).replace('\\', '/').replace('"', '\\"')
        lines = [
            '(setvar "CMDECHO" 0)',
            '(vl-catch-all-apply \'setvar (list "FILEDIA" 1))',
            '(setq xyocr_ff (open "' + out_lisp + '" "w"))',
            '(write-line (vl-prin1-to-string (getvar "FILEDIA")) xyocr_ff)',
            '(close xyocr_ff)',
            '(princ)',
            '',
        ]
        script.write_text('\n'.join(lines), encoding='utf-8', newline='\n')
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        proc = subprocess.run([str(accore_path), '/i', str(dwg), '/s', str(script)],
                              capture_output=True, timeout=float(timeout), creationflags=flags)
        value = out.read_text(encoding='utf-8', errors='replace').strip() if out.is_file() else ''
        ok = bool(proc.returncode == 0 and value == '1')
        return {'ok': ok, 'value': value, 'returncode': proc.returncode,
                'error': '' if ok else 'FILEDIA restore failed (returncode=%s value=%r)' % (proc.returncode, value)}
    except Exception as exc:
        return {'ok': False, 'error': type(exc).__name__ + ': ' + str(exc)}
    finally:
        if tmp is not None:
            shutil.rmtree(str(tmp), ignore_errors=True)


def _registry_autocad_locations():
    """Yield AcadLocation values from HKLM/HKCU AutoCAD keys (64 and 32-bit views)."""
    try:
        import winreg
    except Exception:
        return
    roots = [winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER]
    paths = [r'SOFTWARE\Autodesk\AutoCAD', r'SOFTWARE\WOW6432Node\Autodesk\AutoCAD']
    seen = set()
    def walk(hive, path, depth):
        try:
            key = winreg.OpenKey(hive, path, 0, winreg.KEY_READ)
        except OSError:
            return
        try:
            for value_name in ('AcadLocation', 'ACADLOCATION'):
                try:
                    val, _kind = winreg.QueryValueEx(key, value_name)
                except OSError:
                    continue
                if not isinstance(val, str): continue
                val = val.strip().strip('"')
                if val and val not in seen:
                    seen.add(val); yield val
            if depth > 0:
                try: nsub = winreg.QueryInfoKey(key)[0]
                except OSError: nsub = 0
                for i in range(nsub):
                    try: sub = winreg.EnumKey(key, i)
                    except OSError: continue
                    yield from walk(hive, path + '\\' + sub, depth - 1)
        finally:
            try: winreg.CloseKey(key)
            except Exception: pass
    for hive in roots:
        for path in paths:
            yield from walk(hive, path, 4)


def _standard_autocad_candidates():
    """Search common Autodesk install folders on every local drive (shallow glob only)."""
    import string
    roots = []
    for var in ('ProgramFiles', 'ProgramFiles(x86)'):
        v = os.environ.get(var)
        if v: roots.append(Path(v))
    roots += [Path(d + ':\\') for d in string.ascii_uppercase if Path(d + ':\\').exists()]
    seen_dirs = set()
    for root in roots:
        possible = [root, root / 'Autodesk', root / 'Program Files' / 'Autodesk', root / 'Program Files (x86)' / 'Autodesk']
        for base in possible:
            try: key = str(base).lower()
            except Exception: continue
            if key in seen_dirs: continue
            seen_dirs.add(key)
            if not base.is_dir(): continue
            try:
                for pat in ('AutoCAD */accoreconsole.exe', 'AutoCAD*/*/accoreconsole.exe'):
                    for hit in base.glob(pat):
                        if hit.is_file(): yield str(hit)
            except OSError:
                continue



def accoreconsole_candidates():
    """Return distinct accoreconsole.exe candidates with version label and source.

    Used by first_run.py so that when multiple AutoCAD versions (e.g. 2020 and
    2018) are installed, the agent can ask the user which one to use instead of
    silently picking the first.
    """
    out = []
    seen = set()

    def add(path, source):
        try:
            q = Path(str(path)).expanduser()
            if not q.is_file():
                return
            q = q.resolve()
            key = str(q).lower()
            if key in seen:
                return
            seen.add(key)
            s = str(q)
            m = re.search(r'AutoCAD.*?(\d{4})', s, re.IGNORECASE)
            if not m:
                m = re.search(r'(?<!\d)(20\d{2})(?!\d)', s)
            ver = m.group(1) if m else 'unknown'
            out.append({'path': s, 'version': ver, 'source': source})
        except OSError:
            return

    envv = str(os.environ.get('XYOCR_ACCORECONSOLE') or '').strip()
    if envv:
        add(envv, 'XYOCR_ACCORECONSOLE')
    w = shutil.which('accoreconsole.exe') or shutil.which('accoreconsole')
    if w:
        add(w, 'PATH')
    for loc in _registry_autocad_locations():
        add(Path(loc) / 'accoreconsole.exe', 'AutoCAD registry')
    for cand in _standard_autocad_candidates():
        add(cand, 'Autodesk install directory')
    out.sort(key=lambda c: (int(c['version']) if str(c.get('version', '')).isdigit() else -1, c['path']), reverse=True)
    return out

def _detect_log(cfg, message):
    try:
        d = Path(cfg.get('logDir') or Path(cfg.get('installRoot', '.')) / 'logs')
        d.mkdir(parents=True, exist_ok=True)
        with open(d / 'accoreconsole-detect.log', 'a', encoding='utf-8') as fp:
            fp.write(datetime.now().astimezone().isoformat(timespec='seconds') + ' ' + message + '\n')
    except Exception:
        pass


def detect_accoreconsole(cfg, save=False):
    """Find accoreconsole.exe without assuming an AutoCAD install drive/path.

    Order: config override -> XYOCR_ACCORECONSOLE -> PATH -> AutoCAD registry
    AcadLocation -> common Autodesk install directories. Called before an OCR run
    and by draw_dwg.py. A discovered path is persisted back
    to config.json when save=True.
    """
    def valid(p):
        try: return bool(p) and Path(str(p)).expanduser().is_file()
        except Exception: return False

    found = None; source = None
    configured = str(cfg.get('accoreConsoleExe') or '').strip()
    envv = str(os.environ.get('XYOCR_ACCORECONSOLE') or '').strip()
    if valid(configured): found = str(Path(configured).expanduser().resolve()); source = 'config'
    if not found and cfg.get('accoreConsoleNeedsChoice') is True:
        _detect_log(cfg, 'CHOICE_REQUIRED multiple accoreconsole candidates; ask the user and run first_run.py select-accore')
        return None
    if not found and valid(envv): found = str(Path(envv).expanduser().resolve()); source = 'XYOCR_ACCORECONSOLE'
    if not found:
        w = shutil.which('accoreconsole.exe') or shutil.which('accoreconsole')
        if valid(w): found = str(Path(w).resolve()); source = 'PATH'
    if not found:
        for loc in _registry_autocad_locations():
            cand = Path(loc) / 'accoreconsole.exe'
            if valid(cand): found = str(cand.resolve()); source = 'AutoCAD registry'; break
    if not found:
        for cand in _standard_autocad_candidates():
            if valid(cand): found = str(Path(cand).resolve()); source = 'Autodesk install directory'; break

    if found:
        changed = False
        if found != configured:
            cfg['accoreConsoleExe'] = found; changed = True
        if source != 'config' and cfg.get('accoreConsoleAutoDetected') is not True:
            cfg['accoreConsoleAutoDetected'] = True
            cfg['accoreConsoleDetectedAt'] = datetime.now().astimezone().isoformat(timespec='seconds')
            changed = True
        if changed and save:
            try: _save_config(cfg)
            except Exception as exc: _detect_log(cfg, 'SAVE_FAILED %s: %s' % (type(exc).__name__, exc))
        if changed: _detect_log(cfg, 'FOUND source=%s path=%s' % (source, found))
        return found
    if save:
        cfg['accoreConsoleExe'] = ''
        cfg['accoreConsoleAutoDetected'] = False
        cfg['accoreConsoleDetectedAt'] = datetime.now().astimezone().isoformat(timespec='seconds')
        try: _save_config(cfg)
        except Exception: pass
        _detect_log(cfg, 'NOT_FOUND; DWG drawing unavailable until AutoCAD is installed or accoreConsoleExe is set')
    return None


def _save_config(cfg):
    path = Path(cfg['_configPath'])
    payload = {k: v for k, v in cfg.items() if k != '_configPath' and not str(k).startswith('_')}
    tmp = path.with_name(path.name + '.tmp-' + str(os.getpid()))
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')
    os.replace(tmp, path)

def main(argv=None):
    ap = argparse.ArgumentParser(description='Locate accoreconsole.exe used by xyocr drawing (image OCR is in-process).')
    ap.add_argument('action', choices=['detect'], nargs='?', default='detect')
    ap.add_argument('--config', default=None)
    ap.add_argument('--no-save', action='store_true')
    args = ap.parse_args(argv)
    try:
        cfg = load_config(args.config)
        path = detect_accoreconsole(cfg, save=not args.no_save)
        print(json.dumps({'ok': bool(path), 'accoreConsoleExe': path}, ensure_ascii=False))
        return 0 if path else 1
    except Exception as exc:
        print(json.dumps({'ok': False, 'error': type(exc).__name__ + ': ' + str(exc)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    sys.exit(main())