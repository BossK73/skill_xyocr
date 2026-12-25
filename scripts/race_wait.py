#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Wait (bounded) until OCR evidence, a validated vision reading, or a clear signal is ready."""
from __future__ import annotations
import argparse
import json
import sys
import time
from pathlib import Path

from path_util import atomic_write_json, now_iso


def _autoread_ready(state):
    """True if the deterministic auto reading of this evidence is review-ready.

    Missing auto_reading state with no evidence file returns None (unknown).
    Unknown is never a winner under the strict OCR gate.
    """
    if not isinstance(state, dict):
        return None
    v = state.get('autoread_ready')
    if isinstance(v, bool):
        return v
    evp = state.get('evidence_json')
    if evp and Path(str(evp)).is_file():
        try:
            import ocr_job
            ev = json.loads(Path(str(evp)).read_text(encoding='utf-8-sig'))
            ok, _reason = ocr_job.autoread_ready_from_evidence(ev)
            return bool(ok)
        except Exception:
            return False
    # No evidence file and no recorded flag (legacy state): unknown, never a winner.
    return None


def _reported_viewed_image_paths(reading):
    """Strictly parse the reading's own viewed_images list (no request fallback)."""
    if not isinstance(reading, dict):
        return []
    raw = reading.get('viewed_images')
    if not isinstance(raw, list) or not raw:
        return []
    out = []
    seen = set()
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            return []
        try:
            ok = Path(item).is_file()
        except Exception:
            ok = False
        if not ok:
            return []
        text = str(item)
        if text not in seen:
            seen.add(text)
            out.append(text)
    return out


def _viewed_image_paths(reading, job_dir):
    """Existing image paths reported by the viewimage subagent (event payload only).

    This helper may fall back to request images so the main agent has candidates
    to inspect after an uncertainty report.  It must NEVER be used by the trust
    validator: trusted vision readings require their own valid viewed_images.
    """
    raw = reading.get('viewed_images') if isinstance(reading, dict) else None
    if isinstance(raw, (str, dict)):
        raw = [raw]
    if not isinstance(raw, list):
        raw = []
    out = []
    for item in raw:
        try:
            if isinstance(item, dict):
                p = item.get('path')
                if not isinstance(p, str):
                    continue
            elif isinstance(item, str):
                p = item
            else:
                continue
            if p and Path(p).is_file() and p not in out:
                out.append(p)
        except Exception:
            continue
    if not out:
        try:
            req = json.loads((Path(job_dir) / 'vision' / 'request.json').read_text(encoding='utf-8-sig'))
            for x in (req.get('images') or []):
                p = str(x.get('path') or '')
                if p and Path(p).is_file() and p not in out:
                    out.append(p)
        except Exception:
            pass
    return out[:20]


def _validate_vision_reading(reading, state, cfg):
    """Pure local validator for a trusted vision reading.

    It deliberately passes evidence=None: this proves structure, numbers and
    geometry are internally review-ready without reading OCR evidence or
    comparing the two routes.  No file is written here.
    """
    if not isinstance(reading, dict):
        return False, 'reading is not a JSON object'
    if reading.get('trusted') is not True:
        return False, 'vision reading trusted is not true'
    st_sha = str((state or {}).get('input_sha256') or '').lower()
    rd_sha = str(reading.get('input_sha256') or '').lower()
    if st_sha and rd_sha != st_sha:
        return False, 'reading input_sha256 does not match job metadata'
    if not _reported_viewed_image_paths(reading):
        return False, 'viewed_images missing, empty, or not existing files'
    try:
        from reading_submit import build_result
        doc = build_result(reading, evidence=None, cfg=cfg)
    except Exception as exc:
        return False, type(exc).__name__ + ': ' + str(exc)[:240]
    status = (doc.get('review_state') or {}).get('status')
    if status != 'ready':
        return False, 'review_state.status=' + str(status)
    return True, None


def _vision_validation_for(vr, reading, state, cfg, cache):
    try:
        stat = vr.stat()
        key = (str(vr), stat.st_mtime_ns, stat.st_size,
               str((state or {}).get('input_sha256') or ''))
    except Exception as exc:
        return False, type(exc).__name__ + ': ' + str(exc)[:200]
    if key not in cache:
        cache[key] = _validate_vision_reading(reading, state, cfg)
    return cache[key]


def _both_untrusted_payload(job_id, state, st, reading, job_dir, vision_reading,
                            timed_out=False, vision_reason=None):
    out = {
        'ok': True, 'event': 'both_untrusted', 'job_id': job_id,
        'state': st, 'ocr_state': st,
        'ocr_ready': st == 'evidence_ready',
        'needs_main_vision': True,
        'vision_uncertain': True, 'vision_trusted': False,
        'vision_reading': str(vision_reading) if vision_reading else None,
        'viewed_images': _viewed_image_paths(reading, job_dir),
        'evidence_json': (state or {}).get('evidence_json'),
        'autoread_ready': (state or {}).get('autoread_ready'),
        'auto_retry_done': (state or {}).get('auto_retry_done'),
        'evidence_issue_count': (state or {}).get('evidence_issue_count'),
        'evidence_blocking_issue_count': (state or {}).get('evidence_blocking_issue_count'),
        'timed_out': bool(timed_out),
    }
    if vision_reason:
        out['vision_reason'] = str(vision_reason)[:300]
    if (state or {}).get('error'):
        out['error'] = (state or {}).get('error')
    return out


def watch(cfg, job_id, timeout_ms=3000, vision_reading=None, poll=0.1):
    job_dir = Path(cfg['outputDir']) / 'jobs' / str(job_id)
    state_path = job_dir / 'state.json'
    vr = Path(vision_reading) if vision_reading else (job_dir / 'vision' / 'reading.json')
    unavailable = job_dir / 'vision' / 'unavailable.json'
    stopfile = job_dir / 'vision' / 'stop.json'
    deadline = time.monotonic() + max(0.0, float(timeout_ms) / 1000.0)
    poll_only = float(timeout_ms) <= 0.0
    auto_cache = {}
    validation_cache = {}
    while True:
        state = None
        try:
            state = json.loads(state_path.read_text(encoding='utf-8-sig'))
        except Exception:
            state = None
        if not isinstance(state, dict):
            state = None
        st = (state or {}).get('state')
        ocr_ready = st == 'evidence_ready'
        issue_count = (state or {}).get('evidence_issue_count')
        blocking_count = (state or {}).get('evidence_blocking_issue_count') or 0
        clean = bool(ocr_ready and issue_count == 0)
        auto_ready = None
        if clean:
            akey = ((state or {}).get('evidence_json'), (state or {}).get('tokens_count'), issue_count)
            if akey not in auto_cache:
                auto_cache[akey] = _autoread_ready(state)
            auto_ready = auto_cache[akey]
        # Only autoread_ready is exactly True may OCR win.  None (legacy state
        # without flag/evidence) is NOT enough: clean evidence alone never stops
        # the vision subagent.
        ocr_wins = bool(clean and auto_ready is True)

        vision_file_active = vr.is_file() and not stopfile.is_file()
        reading = None
        vision_trusted = False
        vision_uncertain = False
        vision_reason = None
        if vision_file_active:
            try:
                reading = json.loads(vr.read_text(encoding='utf-8-sig'))
            except Exception as exc:
                reading = None
                vision_uncertain = True
                vision_reason = 'invalid vision reading JSON: ' + type(exc).__name__
            else:
                if not isinstance(reading, dict):
                    vision_uncertain = True
                    vision_reason = 'reading is not a JSON object'
                elif reading.get('trusted') is True:
                    ok, why = _vision_validation_for(vr, reading, state or {}, cfg, validation_cache)
                    if ok:
                        vision_trusted = True
                    else:
                        vision_uncertain = True
                        vision_reason = why
                else:
                    vision_uncertain = True
                    vision_reason = 'vision reading trusted is not true'

        if ocr_wins:
            stopped_now = False
            if not stopfile.is_file():
                # Clean, explicitly auto-ready OCR evidence wins: signal the slow
                # vision subagent to stop.  The main agent also calls TaskStop
                # immediately with the job's agent_name.
                try:
                    atomic_write_json(stopfile, {'status': 'stopped', 'reason': 'ocr_ready_clean', 'at': now_iso()})
                    state['winner'] = 'ocr_text'
                    state['vision_stopped_at'] = now_iso()
                    atomic_write_json(state_path, state)
                    stopped_now = True
                    vision_file_active = False
                    vision_uncertain = False
                    vision_trusted = False
                    vision_reason = None
                except Exception:
                    pass
            common = {'ok': True, 'job_id': job_id, 'state': st, 'ocr_ready': True,
                      'vision_reading': str(vr) if vision_file_active else None,
                      'vision_uncertain': bool(vision_uncertain), 'vision_trusted': vision_trusted,
                      'evidence_json': (state or {}).get('evidence_json'),
                      'tokens_count': (state or {}).get('tokens_count'),
                      'evidence_issue_count': issue_count,
                      'evidence_blocking_issue_count': blocking_count,
                      'autoread_ready': auto_ready,
                      'winner': (state or {}).get('winner') or 'ocr_text',
                      'loser_stopped': bool(stopped_now or stopfile.is_file() or (state or {}).get('winner') == 'ocr_text'),
                      'vision_stopped': bool(stopfile.is_file()),
                      'stop_signal_now': bool(stopped_now)}
            if vision_file_active:
                common['viewed_images'] = _viewed_image_paths(reading, job_dir)
            common.update({'event': 'ocr_ready', 'timed_out': False})
            return common

        if vision_trusted:
            ocr_cancelled_now = False
            ocr_retrying = bool(ocr_ready and (state or {}).get('auto_retry_done') is False)
            if not ocr_ready or ocr_retrying:
                # A validated trusted vision reading wins immediately and cancels
                # still-running / auto-retrying OCR.
                try:
                    from types import SimpleNamespace
                    import ocr_job
                    cancel_out = ocr_job.cmd_cancel(cfg, SimpleNamespace(job_id=job_id))
                    ocr_cancelled_now = bool(cancel_out.get('cancelled'))
                except Exception:
                    ocr_cancelled_now = False
                try:
                    fresh = json.loads(state_path.read_text(encoding='utf-8-sig'))
                    if isinstance(fresh, dict):
                        state = fresh
                    st = (state or {}).get('state')
                    ocr_ready = st == 'evidence_ready'
                    if not ocr_ready and isinstance(state, dict):
                        state['winner'] = 'vision'
                        state['vision_won_at'] = now_iso()
                        atomic_write_json(state_path, state)
                except Exception:
                    pass
            return {'ok': True, 'event': 'vision_ready', 'job_id': job_id,
                    'state': st, 'vision_reading': str(vr),
                    'vision_trusted': True, 'ocr_ready': ocr_ready,
                    'ocr_cancelled': ocr_cancelled_now,
                    'evidence_issue_count': (state or {}).get('evidence_issue_count'),
                    'evidence_json': (state or {}).get('evidence_json'),
                    'timed_out': False, 'winner': 'vision',
                    'viewed_images': _viewed_image_paths(reading, job_dir)}

        if unavailable.is_file() and not vr.is_file():
            try:
                info = json.loads(unavailable.read_text(encoding='utf-8-sig'))
            except Exception:
                info = {}
            return {'ok': True, 'event': 'vision_unavailable', 'job_id': job_id,
                    'state': st, 'reason': (info or {}).get('reason') or 'vision agent reported unavailable',
                    'scope': (info or {}).get('scope') or 'subagent',
                    'ocr_ready': ocr_ready, 'evidence_issue_count': (state or {}).get('evidence_issue_count'),
                    'evidence_json': (state or {}).get('evidence_json'),
                    'timed_out': False}

        if ocr_ready:
            common = {'ok': True, 'job_id': job_id, 'state': st, 'ocr_ready': True,
                      'vision_reading': str(vr) if vision_file_active else None,
                      'vision_uncertain': bool(vision_uncertain), 'vision_trusted': vision_trusted,
                      'evidence_json': (state or {}).get('evidence_json'),
                      'tokens_count': (state or {}).get('tokens_count'),
                      'evidence_issue_count': issue_count,
                      'evidence_blocking_issue_count': blocking_count,
                      'autoread_ready': auto_ready,
                      'winner': (state or {}).get('winner') or None,
                      'loser_stopped': bool(stopfile.is_file() or (state or {}).get('winner') == 'ocr_text'),
                      'vision_stopped': bool(stopfile.is_file()),
                      'stop_signal_now': False}
            if vision_file_active:
                common['viewed_images'] = _viewed_image_paths(reading, job_dir)
            # Both routes explicitly uncertain: only after OCR's auto retries
            # have ended (or at the bounded safety timeout) may the main agent
            # view the already-used images.  Do not stop the vision subagent.
            if vision_uncertain and (state or {}).get('auto_retry_done') is not False:
                return _both_untrusted_payload(job_id, state, st, reading, job_dir, vr,
                                               timed_out=False, vision_reason=vision_reason)
            if time.monotonic() >= deadline:
                if vision_uncertain and not poll_only:
                    return _both_untrusted_payload(job_id, state, st, reading, job_dir, vr,
                                                   timed_out=True, vision_reason=vision_reason)
                # A timeout without a clear vision uncertainty report is NOT
                # permission for the main agent to ViewImage.
                common.update({'event': 'timeout', 'timed_out': True, 'needs_main_vision': False})
                return common
            time.sleep(poll)
            continue

        if st in ('failed', 'cancelled'):
            if vision_uncertain:
                return _both_untrusted_payload(job_id, state, st, reading, job_dir, vr,
                                               timed_out=False, vision_reason=vision_reason)
            return {'ok': False, 'event': st, 'job_id': job_id, 'state': st,
                    'error': (state or {}).get('error'), 'timed_out': False}

        if time.monotonic() >= deadline:
            if vision_uncertain and not poll_only:
                return _both_untrusted_payload(job_id, state, st, reading, job_dir, vr,
                                               timed_out=True, vision_reason=vision_reason)
            return {'ok': True, 'event': 'timeout', 'job_id': job_id, 'state': st or 'pending',
                    'ocr_ready': ocr_ready, 'vision_reading': str(vr) if vision_file_active else None,
                    'vision_uncertain': bool(vision_uncertain), 'vision_trusted': vision_trusted,
                    'evidence_json': (state or {}).get('evidence_json'), 'timed_out': True,
                    'needs_main_vision': False,
                    'evidence_issue_count': (state or {}).get('evidence_issue_count')}
        time.sleep(poll)


def main(argv=None):
    try: sys.stdout.reconfigure(encoding='utf-8')
    except Exception: pass
    ap = argparse.ArgumentParser(description='Bounded race wait: OCR evidence vs vision reading')
    ap.add_argument('--job', required=True)
    ap.add_argument('--config', default=None)
    ap.add_argument('--vision-reading', default=None)
    ap.add_argument('--timeout-ms', type=int, default=3000)
    args = ap.parse_args(argv)
    try:
        from service_ctl import load_config, default_config_path
        cfg = load_config(args.config or default_config_path())
        out = watch(cfg, args.job, args.timeout_ms, args.vision_reading)
    except Exception as exc:
        out = {'ok': False, 'event': 'error', 'error': type(exc).__name__ + ': ' + str(exc)}
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out.get('ok') else 1


if __name__ == '__main__':
    sys.exit(main())
