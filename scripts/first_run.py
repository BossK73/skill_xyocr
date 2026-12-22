#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""xyocr first-run onboarding: host probe, accoreconsole choice, AutoCAD preflight.

Run AFTER install_skill.ps1 and BEFORE using OCR/drawing on a new machine:

  python first_run.py probe            # host performance profile + accoreconsole candidates
  python first_run.py select-accore PATH  # after asking user when multiple versions exist
  python first_run.py preflight       # before the first draw_dwg.py call
  python first_run.py status

Flags are stored under config.json -> firstRunState and persist across sessions.
"""
from __future__ import annotations
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import psutil

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from service_ctl import load_config, _save_config, accoreconsole_candidates, restore_filedia

STATUS_KEYS = ('installMode', 'installedAt', 'hostProbeDone', 'hostProbeAt', 'accoreConsoleProbeDone',
               'accoreConsoleProbeAt', 'accoreConsoleNeedsChoice', 'accoreConsoleCandidates',
               'accoreConsoleSelectedBy', 'drawingPreflightDone', 'drawingPreflightAt',
               'drawingPreflight', 'firstRunComplete')


def now():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def _state(cfg):
    st = cfg.get('firstRunState')
    if not isinstance(st, dict):
        st = {}
    defaults = {'schemaVersion': 1, 'installMode': 'unknown', 'hostProbeDone': False,
                'accoreConsoleProbeDone': False, 'accoreConsoleNeedsChoice': False,
                'accoreConsoleCandidates': [], 'accoreConsoleSelectedBy': '',
                'drawingPreflightDone': False, 'firstRunComplete': False}
    for k, v in defaults.items():
        st.setdefault(k, v)
    cfg['firstRunState'] = st
    return st


def _recompute(st):
    st['firstRunComplete'] = bool(st.get('hostProbeDone') and st.get('accoreConsoleProbeDone')
                                  and not st.get('accoreConsoleNeedsChoice'))
    return st['firstRunComplete']


def _next_action(cfg, st):
    if not st.get('hostProbeDone') or not st.get('accoreConsoleProbeDone'):
        return 'run first_run.py probe'
    if st.get('accoreConsoleNeedsChoice'):
        return 'ask the user which accoreconsole version to use, then run first_run.py select-accore <path>'
    if st.get('accoreConsoleExe') or cfg.get('accoreConsoleExe'):
        if not st.get('drawingPreflightDone'):
            return 'before the first draw: run first_run.py preflight'
        return 'ready'
    return 'no AutoCAD found; OCR/CSV works, drawing unavailable (install AutoCAD and rerun probe if needed)'


def _emit(cfg, st, extra=None):
    out = {'ok': True, 'config': cfg.get('_configPath'), 'firstRunState': st,
           'hostProfile': cfg.get('hostProfile'), 'accoreConsoleExe': cfg.get('accoreConsoleExe'),
           'needs_user_choice': bool(st.get('accoreConsoleNeedsChoice')),
           'accoreConsoleCandidates': st.get('accoreConsoleCandidates') or [],
           'next_action': _next_action(cfg, st)}
    if extra:
        out.update(extra)
    print(json.dumps(out, ensure_ascii=False))


def _probe_host(cfg, st):
    logical = int(psutil.cpu_count(logical=True) or os.cpu_count() or 1)
    physical = int(psutil.cpu_count(logical=False) or logical)
    mem_gb = round(float(psutil.virtual_memory().total) / (1024 ** 3), 1)
    # Conservative profiles anchored to the tested 8-core / 16GB default.
    if logical >= 8 and mem_gb >= 16:
        profile, threads, batch, limit = 'standard', min(8, logical), 16, 960
    elif logical >= 4 and mem_gb >= 8:
        profile, threads, batch, limit = 'limited', min(4, logical), 8, 960
    else:
        profile, threads, batch, limit = 'low', max(1, min(2, logical)), 4, 768
    cfg['cpuThreads'] = int(threads)
    cfg['ocrRecBatchSize'] = int(batch)
    cfg['ocrDetLimitSideLen'] = int(limit)
    cfg['hostProfile'] = {'probedAt': now(), 'profile': profile, 'logicalCpus': logical,
                          'physicalCpus': physical, 'memoryGb': mem_gb,
                          'recommended': {'cpuThreads': int(threads),
                                          'ocrRecBatchSize': int(batch),
                                          'ocrDetLimitSideLen': int(limit)}}
    st['hostProbeDone'] = True
    st['hostProbeAt'] = now()
    return cfg['hostProfile']


def _version_from_path(path):
    m = re.search(r'AutoCAD.*?(\d{4})', str(path), re.IGNORECASE)
    if m:
        return m.group(1)
    m = re.search(r'(?<!\d)(20\d{2})(?!\d)', str(path))
    return m.group(1) if m else 'unknown'


def _probe_accore(cfg, st):
    cands = list(accoreconsole_candidates())
    by_lower = {c['path'].lower() for c in cands}
    chosen = str(cfg.get('accoreConsoleExe') or '').strip()
    if chosen:
        try:
            cp = Path(chosen).expanduser().resolve()
            if cp.is_file() and str(cp).lower() not in by_lower:
                cands.insert(0, {'path': str(cp), 'version': _version_from_path(cp), 'source': 'config'})
                by_lower.add(str(cp).lower())
        except OSError:
            pass
    st['accoreConsoleCandidates'] = cands
    st['accoreConsoleProbeDone'] = True
    st['accoreConsoleProbeAt'] = now()
    valid_chosen = False
    if chosen:
        try:
            valid_chosen = Path(chosen).expanduser().is_file()
        except OSError:
            valid_chosen = False
    if valid_chosen:
        st['accoreConsoleNeedsChoice'] = False
        st['accoreConsoleSelectedBy'] = st.get('accoreConsoleSelectedBy') or 'config'
    elif len(cands) == 1:
        cfg['accoreConsoleExe'] = cands[0]['path']
        cfg['accoreConsoleAutoDetected'] = True
        cfg['accoreConsoleDetectedAt'] = now()
        st['accoreConsoleNeedsChoice'] = False
        st['accoreConsoleSelectedBy'] = 'single candidate'
    elif len(cands) > 1:
        st['accoreConsoleNeedsChoice'] = True
        st['accoreConsoleSelectedBy'] = ''
        cfg['accoreConsoleExe'] = ''
    else:
        st['accoreConsoleNeedsChoice'] = False
        st['accoreConsoleSelectedBy'] = ''
        cfg['accoreConsoleExe'] = ''
    return cands


def cmd_probe(cfg, args):
    st = _state(cfg)
    if args.force_host or not st.get('hostProbeDone'):
        _probe_host(cfg, st)
    if args.force_accore or not st.get('accoreConsoleProbeDone'):
        _probe_accore(cfg, st)
    _recompute(st)
    _save_config(cfg)
    _emit(cfg, st)


def cmd_status(cfg, args):
    st = _state(cfg)
    _emit(cfg, st)


def cmd_models(cfg, args):
    """Verify/download the three PP-OCRv6 files selected by config (Apache-2.0)."""
    try:
        from ocr_models import ensure_models, MODEL_SOURCE
    except Exception as exc:
        print(json.dumps({'ok': False, 'error': type(exc).__name__ + ': ' + str(exc)}, ensure_ascii=False))
        return 1
    def _log(message):
        print('[xyocr] ' + str(message), file=sys.stderr)
    try:
        det = cfg.get('ocrDetModel') or 'PP-OCRv6_det_small'
        rec = cfg.get('ocrRecModel') or 'PP-OCRv6_rec_small'
        files = ensure_models(cfg.get('modelDir'), det, rec, log=_log, force=bool(args.force))
    except Exception as exc:
        print(json.dumps({'ok': False, 'error': type(exc).__name__ + ': ' + str(exc),
                          'hint': 'check network access to the PP-OCRv6 model URLs and the modelDir write permission, then rerun first_run.py models'}, ensure_ascii=False))
        return 1
    print(json.dumps({'ok': True, 'modelDir': str(cfg.get('modelDir')), 'source': MODEL_SOURCE,
                      'license': 'Apache-2.0', 'ocrDetModel': det, 'ocrRecModel': rec,
                      'files': files}, ensure_ascii=False))
    return 0


def cmd_select_accore(cfg, args):
    st = _state(cfg)
    p = Path(args.path).expanduser()
    if p.is_dir():
        p = p / 'accoreconsole.exe'
    p = p.resolve()
    if not p.is_file() or p.name.lower() != 'accoreconsole.exe':
        print(json.dumps({'ok': False, 'error': 'not an accoreconsole.exe file: ' + str(p)}, ensure_ascii=False))
        return 1
    cfg['accoreConsoleExe'] = str(p)
    cfg['accoreConsoleAutoDetected'] = False
    cfg['accoreConsoleDetectedAt'] = now()
    st['accoreConsoleProbeDone'] = True
    st['accoreConsoleNeedsChoice'] = False
    st['accoreConsoleSelectedBy'] = 'user'
    st['drawingPreflightDone'] = False
    st['drawingPreflightAt'] = None
    cands = st.get('accoreConsoleCandidates') or []
    if all(str(c.get('path', '')).lower() != str(p).lower() for c in cands):
        cands.append({'path': str(p), 'version': _version_from_path(p), 'source': 'user'})
        st['accoreConsoleCandidates'] = cands
    _recompute(st)
    _save_config(cfg)
    _emit(cfg, st)
    return 0


def _lisp_path(p):
    return str(Path(p)).replace('\\', '/').replace('"', '\\"')


def _int_value(text):
    try:
        return int(str(text).strip().strip('"'))
    except Exception:
        return None


def _read_kv(path):
    out = {}
    try:
        for line in Path(path).read_text(encoding='utf-8', errors='replace').splitlines():
            if '=' in line:
                k, v = line.split('=', 1)
                out[k.strip()] = v.strip()
    except OSError:
        pass
    return out


def _run_preflight(cfg, st):
    accore = str(cfg.get('accoreConsoleExe') or '').strip()
    if not accore or not Path(accore).is_file():
        return {'ok': False, 'error': 'accoreConsoleExe not set or missing',
                'hint': 'run first_run.py probe/select-accore first'}
    root = HERE.parent
    lsp = HERE / 'BatchPolyLine.lsp'
    if not lsp.is_file():
        lsp = root / 'assets' / 'BatchPolyLine.lsp'
    template = HERE / 'empty_r2010.dwg'
    if not template.is_file():
        template = root / 'assets' / 'empty_r2010.dwg'
    if not lsp.is_file() or not template.is_file():
        return {'ok': False, 'error': 'xyocr drawing assets missing', 'hint': 'reinstall the complete xyocr skill'}
    log_dir = Path(cfg.get('logDir') or (Path(cfg['installRoot']) / 'logs'))
    log_dir.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='xyocr_preflight_', dir=str(log_dir)))
    try:
        dwg = work / 'preflight.dwg'
        shutil.copyfile(template, dwg)
        r1 = work / 'vars.txt'; r2 = work / 'load.txt'
        script = work / 'preflight.scr'
        lines = [
            '(setvar "CMDECHO" 0)',
            '(setq xyocr_pf (open "' + _lisp_path(r1) + '" "w"))',
            '(foreach v \'("FILEDIA" "CMDDIA" "SECURELOAD" "TRUSTEDPATHS" "LISPSYS" "ACADLSPASDOC")',
            '  (write-line (strcat v "=" (vl-prin1-to-string (vl-catch-all-apply \'getvar (list v)))) xyocr_pf))',
            '(close xyocr_pf)',
            '(vl-catch-all-apply \'setvar (list "FILEDIA" 0))',
            '(vl-catch-all-apply \'setvar (list "CMDDIA" 0))',
            '(vl-catch-all-apply \'setvar (list "SECURELOAD" 0))',
            '(setq xyocr_load (vl-catch-all-apply \'load (list "' + _lisp_path(lsp) + '")))',
            '(setq xyocr_pf2 (open "' + _lisp_path(r2) + '" "w"))',
            '(if (vl-catch-all-error-p xyocr_load)',
            '  (write-line (strcat "LOAD_ERROR=" (vl-catch-all-error-message xyocr_load)) xyocr_pf2)',
            '  (write-line "LOAD_OK=1" xyocr_pf2))',
            '(setq xyocr_call (vl-catch-all-apply \'xyocr-ensure-layer nil))',
            '(write-line (strcat "DRAW_FUNC=" (if (vl-catch-all-error-p xyocr_call) "0" "1")) xyocr_pf2)',
            '(write-line (strcat "ACADVER=" (vl-prin1-to-string (getvar "ACADVER"))) xyocr_pf2)',
            '(close xyocr_pf2)',
            '(vl-catch-all-apply \'setvar (list "FILEDIA" 1))',
            '(princ)',
            '',
        ]
        script.write_text('\n'.join(lines), encoding='utf-8', newline='\n')
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        try:
            proc = subprocess.run([accore, '/i', str(dwg), '/s', str(script)], capture_output=True,
                                  timeout=float(cfg.get('drawTimeoutSec') or 180), creationflags=flags)
        except subprocess.TimeoutExpired:
            restore_filedia(accore, template, timeout=90, work_dir=log_dir)
            raise
        filedia_restore = restore_filedia(accore, template, timeout=90, work_dir=log_dir)
        def _dec_console(b):
            if not b: return ''
            if b.count(b'\x00') > len(b) // 8:
                try: return b.decode('utf-16-le', 'replace')
                except Exception: pass
            return b.decode('utf-8', 'replace')
        stdout = _dec_console(proc.stdout or b'')
        stderr = _dec_console(proc.stderr or b'')
        before = _read_kv(r1); after = _read_kv(r2)
        corrections = []
        for key in ('FILEDIA', 'CMDDIA', 'SECURELOAD'):
            iv = _int_value(before.get(key))
            if iv is not None and iv != 0:
                corrections.append('%s %s -> 0 (AutoCAD user profile)' % (key, iv))
        load_ok = after.get('LOAD_OK') == '1' and after.get('DRAW_FUNC') == '1'
        filedia_ok = bool(filedia_restore.get('ok'))
        ok = bool(load_ok and proc.returncode == 0 and filedia_ok)
        result = {'ok': ok, 'accoreConsoleExe': accore, 'returncode': proc.returncode,
                  'variablesBefore': before, 'corrections': corrections,
                  'loadError': after.get('LOAD_ERROR', ''), 'drawFunc': after.get('DRAW_FUNC'),
                  'acadver': after.get('ACADVER', ''), 'filediaRestored': filedia_ok,
                  'filediaRestore': filedia_restore,
                  'stdoutTail': stdout[-4000:], 'stderrTail': stderr[-1000:]}
        if not ok:
            if not filedia_ok:
                result['error'] = 'AutoCAD preflight: FILEDIA could not be restored to 1: ' + str(filedia_restore.get('error', ''))
            else:
                result['error'] = 'AutoCAD preflight: BatchPolyLine.lsp did not load successfully'
            result['hint'] = 'check SECURELOAD/TRUSTEDPATHS and the accoreconsole output; run first_run.py preflight again after fixing'
        if not ok:
            try:
                with (log_dir / 'autocad-preflight.log').open('a', encoding='utf-8') as fp:
                    fp.write(json.dumps({'at': now(), **result}, ensure_ascii=False) + '\n')
            except OSError:
                pass
        st['drawingPreflightDone'] = ok
        st['drawingPreflightAt'] = now() if ok else None
        st['drawingPreflight'] = result
        return result
    except subprocess.TimeoutExpired:
        return {'ok': False, 'error': 'AutoCAD preflight timed out', 'accoreConsoleExe': accore}
    except Exception as exc:
        return {'ok': False, 'error': type(exc).__name__ + ': ' + str(exc), 'accoreConsoleExe': accore}
    finally:
        shutil.rmtree(str(work), ignore_errors=True)


def cmd_preflight(cfg, args):
    st = _state(cfg)
    if st.get('drawingPreflightDone') and not args.force:
        _emit(cfg, st, {'cached': True})
        return 0
    result = _run_preflight(cfg, st)
    _recompute(st)
    _save_config(cfg)
    _emit(cfg, st, {'preflight': result})
    return 0 if result.get('ok') else 1


def main(argv=None):
    try: sys.stdout.reconfigure(encoding='utf-8')
    except Exception: pass
    ap = argparse.ArgumentParser(description='xyocr first-run host probe / accoreconsole choice / AutoCAD preflight')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('probe'); p.add_argument('--config', default=None); p.add_argument('--force-host', action='store_true'); p.add_argument('--force-accore', action='store_true')
    p = sub.add_parser('status'); p.add_argument('--config', default=None)
    p = sub.add_parser('models'); p.add_argument('--config', default=None); p.add_argument('--force', action='store_true')
    p = sub.add_parser('select-accore'); p.add_argument('path'); p.add_argument('--config', default=None)
    p = sub.add_parser('preflight'); p.add_argument('--config', default=None); p.add_argument('--force', action='store_true')
    args = ap.parse_args(argv)
    try:
        cfg = load_config(args.config)
        if args.cmd == 'probe': cmd_probe(cfg, args); return 0
        if args.cmd == 'status': cmd_status(cfg, args); return 0
        if args.cmd == 'models': return cmd_models(cfg, args)
        if args.cmd == 'select-accore': return cmd_select_accore(cfg, args)
        if args.cmd == 'preflight': return cmd_preflight(cfg, args)
    except Exception as exc:
        print(json.dumps({'ok': False, 'error': type(exc).__name__ + ': ' + str(exc)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
