#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Batch helpers: prepare inputs from a directory OR explicit file paths, and summarise job readiness.

The helper only orchestrates prepare/status calls; it never runs OCR itself and it
never merges confirmation gates.  Each file keeps its own job, result document and
review_token.  For every prepared job the main agent runs the same per-file gate:
`ocr_job.py launch <job_id>` -> `ocr_job.py wait-trusted <job_id>` (event-driven)
-> on launch_vision create that file's vision subagent immediately; for batches use
`batch_job.py gate <job_ids...>` and `batch_job.py race-wait <job_ids...>` so every
file waits in parallel.  Each file keeps its own job/result/review token.
"""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import ocr_job

SUPPORTED = ('.pdf', '.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff')


def _emit(obj, code=0):
    try: sys.stdout.reconfigure(encoding='utf-8')
    except Exception: pass
    print(json.dumps(obj, ensure_ascii=False))
    return code


def _list_dir(directory, recursive=False):
    root = Path(directory).expanduser()
    if not root.is_dir():
        return []
    it = root.rglob('*') if recursive else root.iterdir()
    files = [p for p in it if p.is_file() and p.suffix.lower() in SUPPORTED]
    files.sort(key=lambda p: (p.name.lower(), str(p).lower()))
    return files


def _collect_paths(raw_paths, recursive=False):
    """Resolve explicit file paths (attachments), directories, or wildcard patterns."""
    import glob
    paths = []
    misses = []
    seen = set()

    def _add(p):
        q = Path(p)
        k = str(q.resolve()).lower()
        if k not in seen:
            seen.add(k)
            paths.append(q)

    for raw in raw_paths:
        s = str(raw).strip().strip('\"')
        if not s:
            continue
        if any(ch in s for ch in '*?['):
            hits = sorted(glob.glob(s, recursive=recursive))
            if not hits:
                misses.append({'path': s, 'name': Path(s).name, 'error': 'no file matches wildcard'})
            for h in hits:
                q = Path(h)
                if q.is_file() and q.suffix.lower() in SUPPORTED:
                    _add(q)
            continue
        p = Path(s).expanduser()
        if p.is_dir():
            for q in _list_dir(p, recursive):
                _add(q)
        elif p.is_file():
            if p.suffix.lower() in SUPPORTED:
                _add(p)
            else:
                misses.append({'path': s, 'name': p.name, 'error': 'unsupported file type'})
        else:
            misses.append({'path': s, 'name': Path(s).name, 'error': 'file not found'})
    return paths, misses


def _prepare_paths(cfg, files, force=False):
    items = []
    for f in files:
        try:
            out = ocr_job.cmd_prepare(cfg, SimpleNamespace(file=str(f), type=None, page=None, force=bool(force)))
        except Exception as exc:
            out = {'ok': False, 'error': type(exc).__name__ + ': ' + str(exc)}
        items.append(_compact_prepare(cfg, f, out))
    return items


def _batch_result(items):
    prepared = sum(1 for x in items if x.get('ok') and not x.get('cache_hit'))
    cached = sum(1 for x in items if x.get('cache_hit'))
    failed = sum(1 for x in items if not x.get('ok'))
    return {'ok': failed < len(items), 'count': len(items), 'prepared': prepared,
            'cache_hits': cached, 'failed': failed, 'items': items}


def _attach_agent_fields(cfg, out):
    """A queued job returned from by_key may lack the vision fields; rehydrate them."""
    if out.get('request_path') or out.get('cache_hit') or not out.get('job_id'):
        return out
    try:
        jd = ocr_job._job_dir(cfg, out['job_id'])
        st = ocr_job._read_state(jd) or {}
        if st.get('pages_prepared'):
            vr = ocr_job._vision_request_payload(cfg, jd, st)
            for k in ('request_path', 'reading_path', 'unavailable_path', 'instructions_path', 'agent_name',
                      'images_count', 'retry_images_count'):
                if vr.get(k) is not None:
                    out[k] = vr[k]
    except Exception as exc:
        out['vision_request_error'] = type(exc).__name__ + ': ' + str(exc)[:200]
    return out


def _compact_prepare(cfg, f, out):
    if not out.get('ok'):
        return {'file': str(f), 'name': f.name, 'ok': False,
                'error': str(out.get('error') or 'prepare failed')}
    out = _attach_agent_fields(cfg, out)
    item = {'file': str(f.resolve()), 'name': f.name, 'ok': True}
    for k in ('job_id', 'input_sha256', 'page_count', 'state', 'cache_hit', 'saved_to',
              'review_token', 'review_state', 'point_count', 'parcel_count', 'revision',
              'scope_key', 'artifact_base', 'evidence_issue_count', 'source_copy'):
        if out.get(k) is not None:
            item[k] = out[k]
    for k in ('agent_name', 'request_path', 'reading_path', 'instructions_path', 'images_count', 'retry_images_count'):
        if out.get(k) is not None:
            item[k] = out[k]
    return item


def cmd_prepare_dir(cfg, args):
    root = Path(args.directory).expanduser()
    if not root.is_dir():
        return {'ok': False, 'error': 'directory not found: ' + str(root)}
    files = _list_dir(root, bool(getattr(args, 'recursive', False)))
    limit = int(getattr(args, 'limit', 0) or 0)
    if limit > 0:
        files = files[:limit]
    if not files:
        return {'ok': False, 'error': 'no supported inputs in ' + str(root),
                'supported': list(SUPPORTED)}
    items = _prepare_paths(cfg, files, bool(getattr(args, 'force', False)))
    res = _batch_result(items)
    res['dir'] = str(root.resolve())
    return res


def cmd_prepare_files(cfg, args):
    files, misses = _collect_paths(args.files, bool(getattr(args, 'recursive', False)))
    limit = int(getattr(args, 'limit', 0) or 0)
    if limit > 0:
        files = files[:limit]
    items = _prepare_paths(cfg, files, bool(getattr(args, 'force', False)))
    for m in misses:
        items.append({'file': m.get('path'), 'name': m.get('name') or '', 'ok': False,
                      'error': m.get('error') or 'invalid input'})
    if not items:
        return {'ok': False, 'error': 'no input files', 'supported': list(SUPPORTED)}
    return _batch_result(items)

def cmd_status(cfg, args):
    ids = []
    for raw in args.job_ids or []:
        ids.extend([x.strip() for x in str(raw).split(',') if x.strip()])
    items = []
    for jid in ids:
        try:
            jd = ocr_job._job_dir(cfg, jid)
            st = ocr_job._read_state(jd) or {}
            st = ocr_job._dead_state(jd, st)
            p = ocr_job._job_payload(st, jd)
            item = {'job_id': jid, 'ok': bool(st)}
            for k in ('state', 'stage', 'input_sha256', 'page_count', 'tokens_count',
                      'evidence_issue_count', 'evidence_blocking_issue_count',
                      'evidence_json', 'artifact_base', 'vision_reading', 'winner', 'error',
                      'autoread_ready', 'autoread_reason'):
                if p.get(k) is not None:
                    item[k] = p[k]
            vd = jd / 'vision'
            item['vision_unavailable'] = str(vd / 'unavailable.json') if (vd / 'unavailable.json').is_file() else None
            item['vision_stopped'] = (vd / 'stop.json').is_file()
            item['ocr_clean'] = (st.get('state') == 'evidence_ready' and
                                 (st.get('evidence_issue_count') or 0) == 0)
            item['ocr_winner_ready'] = bool(item['ocr_clean'] and st.get('autoread_ready') is not False)
            items.append(item)
        except Exception as exc:
            items.append({'job_id': jid, 'ok': False, 'error': type(exc).__name__ + ': ' + str(exc)})
    return {'ok': True, 'count': len(items), 'items': items}


def _job_ids_from_args(args):
    ids = []
    for raw in getattr(args, 'job_ids', None) or []:
        ids.extend([x.strip() for x in str(raw).split(',') if x.strip()])
    seen = set()
    return [x for x in ids if not (x in seen or seen.add(x))]


def _parallel_wait_trusted(cfg, ids, timeout_ms=None, stall_ms=None):
    from concurrent.futures import ThreadPoolExecutor, as_completed
    items = []
    if not ids:
        return items
    def one(jid):
        ns = SimpleNamespace(job_id=jid)
        if timeout_ms is not None:
            ns.timeout_ms = timeout_ms
        if stall_ms is not None:
            ns.stall_ms = stall_ms
        return ocr_job.cmd_wait_trusted(cfg, ns)
    with ThreadPoolExecutor(max_workers=min(8, len(ids))) as pool:
        futs = {pool.submit(one, jid): jid for jid in ids}
        for fut in as_completed(futs):
            jid = futs[fut]
            try:
                items.append(fut.result())
            except Exception as exc:
                items.append({'ok': False, 'job_id': jid,
                              'event': 'error',
                              'error': type(exc).__name__ + ': ' + str(exc)[:300]})
    by_id = {x.get('job_id'): x for x in items}
    return [by_id.get(jid, {'ok': False, 'job_id': jid, 'event': 'error'}) for jid in ids]


def cmd_gate(cfg, args):
    """Launch all jobs, then wait for all in PARALLEL (never one file at a time).

    Each file still gets its own job/state/result/review token.  This command
    only shares wall-clock waiting, not confirmation gates.
    """
    ids = _job_ids_from_args(args)
    if not ids:
        return {'ok': False, 'error': 'no job ids'}
    launched = {}
    for jid in ids:
        try:
            lo = ocr_job.cmd_launch(cfg, SimpleNamespace(job_id=jid))
            launched[jid] = {'ok': bool(lo.get('ok')), 'already_running': bool(lo.get('already_running')),
                             'already_done': bool(lo.get('already_done')), 'error': lo.get('error')}
        except Exception as exc:
            launched[jid] = {'ok': False, 'error': type(exc).__name__ + ': ' + str(exc)[:300]}
    items = _parallel_wait_trusted(cfg, ids, getattr(args, 'timeout_ms', None),
                                   getattr(args, 'stall_ms', None))
    for it in items:
        it['launch'] = launched.get(it.get('job_id'))
    trusted = [x.get('job_id') for x in items if x.get('event') == 'ocr_trusted']
    vision_items = [x for x in items if x.get('event') == 'launch_vision']
    vision = [x.get('job_id') for x in vision_items]
    failed_items = [x for x in items if x.get('event') not in ('ocr_trusted', 'launch_vision')]
    failed = [x.get('job_id') for x in failed_items]
    # Deliberately do NOT echo instruction-like agent_prompt text in PowerShell
    # output: WorkBuddy's content-injection reviewer can flag it as prompt
    # injection.  The main agent builds the subagent prompt from SKILL's fixed
    # template + the plain paths returned here.
    vision_cards = [{k: x.get(k) for k in ('job_id', 'agent_name', 'request_path', 'reading_path',
                                            'ocr_signal', 'ocr_retries_in_progress')
                     if x.get(k) is not None} for x in vision_items]
    failed_cards = [{'job_id': x.get('job_id'), 'event': x.get('event'),
                     'error': x.get('error') or x.get('vision_request_error')}
                    for x in failed_items]
    out = {'ok': True, 'count': len(items), 'trusted_job_ids': trusted,
           'vision_job_ids': vision, 'vision': vision_cards,
           'failed_job_ids': failed, 'failed': failed_cards}
    if getattr(args, 'full', False):
        out['items'] = items
    return out


def cmd_race_wait_many(cfg, args):
    """Select-style concurrent race wait: return as soon as ANY job has an event.

    Call with the only still-pending job ids.  Returns the events that became
    ready and leaves the rest in pending.  This replaces serial per-file
    race_wait calls and avoids blocking healthy jobs behind one slow file.
    """
    import time
    import race_wait
    ids = _job_ids_from_args(args)
    timeout_ms = int(getattr(args, 'timeout_ms', 0) or 30000)
    t0 = time.time()
    deadline = t0 + max(0.0, timeout_ms / 1000.0)
    pending = list(ids)
    events = []
    while True:
        for jid in list(pending):
            try:
                r = race_wait.watch(cfg, jid, timeout_ms=0)
            except Exception as exc:
                events.append({'ok': False, 'job_id': jid, 'event': 'error',
                               'error': type(exc).__name__ + ': ' + str(exc)[:300]})
                pending.remove(jid)
                continue
            if r.get('event') == 'timeout':
                continue
            events.append(r)
            pending.remove(jid)
        if events or not pending or time.time() >= deadline:
            break
        time.sleep(0.1)
    return {'ok': True, 'count': len(ids), 'events': events, 'pending': pending,
            'timed_out': bool(pending) and not events,
            'waited_ms': int(round((time.time() - t0) * 1000))}



def main(argv=None):
    try: sys.stdout.reconfigure(encoding='utf-8')
    except Exception: pass
    ap = argparse.ArgumentParser(description='Batch helpers for xyocr: prepare a directory and inspect multiple jobs.')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('prepare-dir')
    p.add_argument('directory')
    p.add_argument('--config', default=None)
    p.add_argument('--recursive', action='store_true')
    p.add_argument('--limit', type=int, default=0)
    p.add_argument('--force', action='store_true')
    f = sub.add_parser('prepare-files')
    f.add_argument('files', nargs='+')
    f.add_argument('--config', default=None)
    f.add_argument('--recursive', action='store_true')
    f.add_argument('--limit', type=int, default=0)
    f.add_argument('--force', action='store_true')
    q = sub.add_parser('status')
    q.add_argument('job_ids', nargs='+')
    q.add_argument('--config', default=None)
    g = sub.add_parser('gate')
    g.add_argument('job_ids', nargs='+')
    g.add_argument('--config', default=None)
    g.add_argument('--timeout-ms', type=int, default=None)
    g.add_argument('--stall-ms', type=int, default=ocr_job.OCR_STALL_MS)
    g.add_argument('--full', action='store_true')
    w = sub.add_parser('race-wait')
    w.add_argument('job_ids', nargs='+')
    w.add_argument('--config', default=None)
    w.add_argument('--timeout-ms', type=int, default=30000)
    args = ap.parse_args(argv)
    try:
        from service_ctl import load_config, default_config_path
        cfg = load_config(args.config or default_config_path())
        if args.cmd == 'prepare-dir':
            out = cmd_prepare_dir(cfg, args)
            return _emit(out, 0 if out.get('ok') else 1)
        if args.cmd == 'prepare-files':
            out = cmd_prepare_files(cfg, args)
            return _emit(out, 0 if out.get('ok') else 1)
        if args.cmd == 'status':
            return _emit(cmd_status(cfg, args))
        if args.cmd == 'gate':
            out = cmd_gate(cfg, args)
            return _emit(out, 0 if out.get('ok') else 1)
        if args.cmd == 'race-wait':
            out = cmd_race_wait_many(cfg, args)
            return _emit(out, 0 if out.get('ok') else 1)
    except Exception as exc:
        return _emit({'ok': False, 'error': type(exc).__name__ + ': ' + str(exc)}, 1)


if __name__ == '__main__':
    raise SystemExit(main())
