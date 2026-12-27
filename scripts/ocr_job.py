#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OCR evidence job controller: prepare / run / status / wait / cancel / tokens / vision-request.

`prepare` only writes a queued job state.  The main agent starts the OCR worker
as a WorkBuddy-managed background Bash task (run_in_background=true) with
`ocr_job.py run <job_id>`, then waits with `wait-trusted` in another foreground
Bash call.  This module never spawns child processes.  The legacy `launch`
subcommand is a deprecated, side-effect-free compatibility reply only.  State
files are written atomically with os.replace.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
import os
import sys
import time
import threading
from datetime import datetime
from pathlib import Path

from path_util import atomic_write_json, read_json, now_iso
from result_store import effective_input_type, lookup, request_scope, scope_key, scope_slug

JOB_SCHEMA = "xyocr.job.v1"
TERMINAL = ("evidence_ready", "failed", "cancelled")
OCR_WAIT_SAFETY_MS = 120000
OCR_STALL_MS = 20000
OCR_START_GRACE_MS = 30000
OCR_HEARTBEAT_MS = 2000
VISION_MAX_SIDE = 2000
VISION_ZOOM_MAX_TILES = 16  # per rotation in enhance mode; cap zoom work for huge pages


def _jobs_root(cfg):
    return Path(cfg["outputDir"]) / "jobs"


def _job_dir(cfg, job_id):
    return _jobs_root(cfg) / str(job_id)


def _read_state(job_dir):
    p = Path(job_dir) / "state.json"
    if not p.is_file():
        return None
    try:
        return read_json(p)
    except Exception:
        return None


def _write_state(job_dir, state):
    state["schema"] = JOB_SCHEMA
    state["updated_at"] = now_iso()
    atomic_write_json(Path(job_dir) / "state.json", state)
    try:
        ocr_dir = Path(job_dir) / "ocr"
        ocr_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(ocr_dir / "status.json", {
            "job_id": state.get("job_id"), "state": state.get("state"), "stage": state.get("stage"),
            "updated_at": state.get("updated_at"), "error": state.get("error"),
            "tokens_count": state.get("tokens_count"),
        })
    except Exception:
        pass
    try:
        key_file = Path(job_dir) / "key.json"
        if key_file.is_file():
            rec = read_json(key_file)
            rec["state"] = state.get("state"); rec["updated_at"] = state.get("updated_at")
            atomic_write_json(Path(rec["by_key_path"]), rec) if rec.get("by_key_path") else None
    except Exception:
        pass
    return state


def _now_job_id(jobs_root, sha):
    base = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + str(sha)[:8]
    cand = base; n = 2
    while (jobs_root / cand).exists():
        cand = "%s-%d" % (base, n); n += 1
    return cand


def _pid_alive(pid, create_time=None):
    try:
        import psutil
        p = psutil.Process(int(pid))
        if create_time is not None and abs(float(p.create_time()) - float(create_time)) > 5.0:
            return False
        return p.is_running() and p.status() != psutil.STATUS_ZOMBIE
    except Exception:
        return False


def _heartbeat_epoch(job_dir, state):
    """Return the heartbeat epoch only when its pid matches the state pid."""
    try:
        hb = read_json(Path(job_dir) / "worker.heartbeat.json")
        if state.get("pid") is None or str(hb.get("pid")) != str(state.get("pid")):
            return None
        epoch = float(hb.get("epoch"))
        return epoch if math.isfinite(epoch) else None
    except Exception:
        return None


def _heartbeat_age_ms(job_dir, state):
    epoch = _heartbeat_epoch(job_dir, state)
    if epoch is None:
        return None
    return max(0, int(round((time.time() - epoch) * 1000.0)))


def _scope_request(selected_pages):
    sp = sorted({int(x) for x in (selected_pages or [])})
    return request_scope(sp) if sp else request_scope(None)


def _job_payload(state, job_dir):
    out = {"ok": True, "job_id": state.get("job_id"), "state": state.get("state"),
           "stage": state.get("stage"), "job_dir": str(job_dir),
           "input_sha256": state.get("input_sha256"), "selected_pages": state.get("selected_pages") or [],
           "scope_key": state.get("scope_key"), "evidence_dir": state.get("evidence_dir"),
           "evidence_json": state.get("evidence_json"), "artifact_base": state.get("artifact_base"),
           "tokens_count": state.get("tokens_count"), "page_count": len(state.get("pages") or []),
           "evidence_issue_count": state.get("evidence_issue_count"),
           "evidence_blocking_issue_count": state.get("evidence_blocking_issue_count"),
           "pages_prepared": bool(state.get("pages_prepared")), "prewarm_error": state.get("prewarm_error"),
           "error": state.get("error"), "hint": state.get("hint"),
           "source_copy": state.get("source_copy")}
    for k in ("auto_rotation", "auto_upscale", "auto_retry_plan", "ocr_progress"):
        if state.get(k) is not None:
            out[k] = state.get(k)
    vp = Path(job_dir) / "vision" / "reading.json"
    out["vision_reading"] = str(vp) if vp.is_file() else None
    out["autoread_ready"] = state.get("autoread_ready")
    out["autoread_reason"] = state.get("autoread_reason")
    pid = state.get("pid")
    out["worker_alive"] = bool(pid is not None and _pid_alive(pid, state.get("create_time")))
    out["heartbeat_age_ms"] = _heartbeat_age_ms(job_dir, state)
    if state.get("worker_started_at_epoch") is not None:
        out["worker_started_at_epoch"] = state.get("worker_started_at_epoch")
    return out


def autoread_ready_from_evidence(ev):
    """Would the deterministic auto reading for this evidence be review-ready?

    evidence_issue_count==0 is NOT enough for OCR to be declared the winner: a
    rotated table can contain perfectly confident tokens whose point ids are junk.
    This runs the same candidate builder + reading_submit validation that
    cmd_autoread uses, without writing anything.
    """
    try:
        from auto_reading import reading_from_evidence
        from reading_submit import build_result
        cand = reading_from_evidence(ev)
        if not cand.get('ok'):
            return False, str(cand.get('reason') or 'layout not recognized')[:300]
        doc = build_result(cand.get('reading') or {}, evidence=ev)
        st = (doc.get('review_state') or {}).get('status')
        if st == 'ready':
            return True, None
        return False, 'auto reading review_state=%s' % st
    except Exception as exc:
        return False, type(exc).__name__ + ': ' + str(exc)[:300]


def cached_review_text(doc, merge_cache=None):
    """Render a cache-hit result exactly like review_result.py's full view.

    Used by `prepare --show-review` only after lookup() found a validated current
    result.  It reads and formats the existing document; it never renders pages
    and never starts an OCR/vision job.  The table and REVIEW_TOKEN are the same
    ones the user would see from `review_result.py --input <saved_to>`.
    """
    from artifact_store import review_token
    from review_result import build_markdown
    from review_state import refresh_review_state
    refresh_review_state(doc)
    text = build_markdown(doc) + "\n\nREVIEW_TOKEN=" + review_token(doc)
    # Internal-only pointer.  A result-cache hit remains valid by input hash +
    # scope alone; this footer only tells the main agent to inspect a previously
    # user-confirmed image merge before it shows the single-image table again.
    if merge_cache:
        text += "\n\nXYOCR_MERGE_CACHE: " + json.dumps(merge_cache, ensure_ascii=False, separators=(",", ":"))
    return text


def cmd_lookup(cfg, args):
    """Stdlib-only result-cache lookup for the pre-initialization fast path.

    This command never renders pages, creates a job, or touches the venv.  It
    accepts a missing config (the default RuntimeDataDir is used) so WorkBuddy's
    bundled Python can check the cache before the venv Python exists.
    """
    from ocr_call_helpers import detect_mime, parse_page_spec
    f = Path(args.file).expanduser()
    if not f.is_file():
        return {"ok": False, "error": "input file not found: " + str(f)}
    data = f.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    mime, kind = detect_mime(f, data, None)
    if not kind:
        return {"ok": False, "error": "unsupported file type: " + str(f.suffix)}
    selected = parse_page_spec(args.page) if args.page else None
    if kind != "pdf" and selected is not None:
        return {"ok": False, "error": "--page only applies to PDF"}
    scope = _scope_request(selected)
    hit = None if getattr(args, "force", False) else lookup(Path(cfg["outputDir"]), sha, scope, cfg)
    out = {"ok": True, "cache_hit": bool(hit), "scope_key": scope_key(scope),
           "config_exists": bool(cfg.get("_configPath")),
           "pythonExeExists": bool(cfg.get("pythonExe") and Path(str(cfg["pythonExe"])).is_file()),
           "hostProbeDone": bool((cfg.get("firstRunState") or {}).get("hostProbeDone"))}
    if hit:
        doc = hit["doc"]
        out.update({"cache_tier": hit["tier"], "saved_to": hit["path"], "result_json": hit["path"],
                    "review_token": doc.get("review_token"), "review_state": doc.get("review_state"),
                    "point_count": len(doc.get("points") or []),
                    "parcel_count": len(doc.get("parcels") or []),
                    "revision": doc.get("revision", 0)})
        try:
            out["input_type"] = effective_input_type(Path(cfg["outputDir"]), sha, doc, hit.get("record"))
            if (hit.get("record") or {}).get("merge_id"):
                from merge_cache import hint_for_record
                hint = hint_for_record(Path(cfg["outputDir"]), hit.get("record") or {})
                if hint:
                    out["merge_cache"] = hint
        except Exception:
            pass
    return out


def cmd_prepare(cfg, args):
    from ocr_call_helpers import detect_mime, parse_page_spec
    if not getattr(args, "skip_accore_sync", False):
        try:
            from service_ctl import sync_accoreconsole
            sync_accoreconsole(cfg, save=True)
        except Exception:
            pass
    f = Path(args.file).expanduser()
    if not f.is_file():
        return {"ok": False, "error": "input file not found: " + str(f)}
    data = f.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    source_copy = ''
    try:
        from artifact_store import store_source_copy
        source_copy = store_source_copy(cfg.get('outputDir'), data, f.name)
    except Exception:
        source_copy = ''
    mime, kind = detect_mime(f, data, args.type)
    if not kind:
        return {"ok": False, "error": "unsupported file type: " + str(f.suffix)}
    selected = parse_page_spec(args.page) if args.page else None
    if kind != "pdf" and selected is not None:
        return {"ok": False, "error": "--page only applies to PDF"}
    scope = _scope_request(selected)
    out_dir = Path(cfg["outputDir"]); out_dir.mkdir(parents=True, exist_ok=True)
    if not args.force and not getattr(args, "skip_cache_lookup", False):
        hit = lookup(out_dir, sha, scope, cfg)
        if hit:
            doc = hit["doc"]
            out = {"ok": True, "cache_hit": True, "cache_tier": hit["tier"],
                   "source_copy": source_copy, "input_sha256": sha,
                   "saved_to": hit["path"], "result_json": hit["path"],
                   "review_token": doc.get("review_token"), "review_state": doc.get("review_state"),
                   "point_count": len(doc.get("points") or []), "parcel_count": len(doc.get("parcels") or []),
                   "revision": doc.get("revision", 0), "scope_key": scope_key(scope)}
            try:
                out["input_type"] = effective_input_type(out_dir, sha, doc, hit.get("record"))
                if (hit.get("record") or {}).get("merge_id"):
                    from merge_cache import hint_for_record
                    hint = hint_for_record(out_dir, hit.get("record") or {})
                    if hint:
                        out["merge_cache"] = hint
            except Exception:
                pass
            return out
        # Existing current draft for the same scope can be shown again without re-OCR.
        # lookup() covers current; nothing else to do here.
    jobs_root = _jobs_root(cfg); jobs_root.mkdir(parents=True, exist_ok=True)
    key_file = jobs_root / "by_key" / (str(sha)[:24] + "-" + scope_slug(scope) + ".json")
    key_file.parent.mkdir(parents=True, exist_ok=True)
    if key_file.is_file():
        try:
            rec = read_json(key_file)
            jd_old = _job_dir(cfg, rec.get("job_id"))
            st = _read_state(jd_old)
            same_key = bool(st and str(st.get("input_sha256") or "").lower() == sha
                            and str(st.get("scope_key") or "") == scope_key(scope)
                            and str(rec.get("input_sha256") or "").lower() == sha
                            and str(rec.get("scope_key") or "") == scope_key(scope))
            if same_key:
                live_pid = bool(st.get("pid")) and _pid_alive(st.get("pid"), st.get("create_time"))
                if st.get("state") == "queued" and not st.get("pid") and not args.force:
                    return _job_payload(st, jd_old)
                if st.get("state") in ("queued", "rendering", "ocr") and live_pid:
                    # A live worker must never be duplicated, even with --force.
                    return _job_payload(st, jd_old)
                if st.get("state") == "evidence_ready" and not args.force and Path(st.get("evidence_json") or "").is_file():
                    # The by_key shortcut must honour the same version gate as the
                    # evidence path: changed ocrDpi/model/engine/schema or page scope
                    # must produce a new OCR job instead of reusing old evidence.
                    from ocr_evidence import evidence_cached_ok
                    ev_old = read_json(Path(st.get("evidence_json") or ""))
                    if evidence_cached_ok(ev_old, cfg, sha, selected):
                        return _job_payload(st, jd_old)
        except Exception:
            pass
    evidence_dir = Path(cfg["outputDir"]) / "evidence" / (str(sha)[:12] + "-" + scope_slug(scope).replace(":", "-"))
    ev_path = evidence_dir / "evidence.json"
    job_id = _now_job_id(jobs_root, sha)
    job_dir = jobs_root / job_id
    (job_dir / "ocr").mkdir(parents=True, exist_ok=True)
    (job_dir / "vision").mkdir(parents=True, exist_ok=True)
    from artifact_store import make_artifact_base
    artifact_base = make_artifact_base(sha, f.name)
    state = {"job_id": job_id, "state": "queued", "stage": "queued",
             "input_file": str(f.resolve()), "filename": f.name, "mime": mime, "kind": kind,
             "input_sha256": sha, "selected_pages": sorted(selected or []),
             "scope_key": scope_key(scope), "artifact_base": artifact_base,
             "evidence_dir": str(evidence_dir), "evidence_json": str(ev_path),
             "source_copy": source_copy,
             "created_at": now_iso(), "pid": None, "create_time": None,
             "pages": [], "tokens_count": None, "error": None, "cancel_requested": False}
    # Fast path: matching evidence from an earlier job is immediately reusable.
    if ev_path.is_file() and not args.force:
        try:
            ev = read_json(ev_path)
            from ocr_evidence import evidence_cached_ok
            if evidence_cached_ok(ev, cfg, sha, selected):
                state["state"] = "evidence_ready"; state["stage"] = "evidence_ready"
                state["pages"] = ev.get("pages") or []; state["tokens_count"] = len(ev.get("tokens") or [])
                state["evidence_issue_count"] = len(ev.get("issues") or [])
                state["evidence_blocking_issue_count"] = sum(1 for i in (ev.get("issues") or []) if isinstance(i, dict) and i.get("blocking"))
                _ar_ok, _ar_reason = autoread_ready_from_evidence(ev)
                state["autoread_ready"] = bool(_ar_ok)
                state["autoread_reason"] = _ar_reason
                _write_state(job_dir, state)
                atomic_write_json(key_file, {"job_id": job_id, "state": state["state"],
                                             "input_sha256": sha, "scope_key": state["scope_key"],
                                             "by_key_path": str(key_file), "updated_at": now_iso()})
                out = _job_payload(state, job_dir); out["evidence_reused"] = True
                return out
        except Exception:
            pass
    # Pre-render pages in prepare so the vision subagent can start as soon as the
    # caller has job_id/agent_prompt; OCR still runs in its own background process.
    try:
        from ocr_evidence import render_pages
        rpages, rissues, rtotal, _rselected, rrender_ms = render_pages(
            cfg, data, f.name, mime, selected_pages=selected, evidence_dir=evidence_dir)
        state.update({"pages": rpages, "render_issues": rissues, "pages_total": rtotal,
                      "render_ms": rrender_ms, "pages_prepared": True, "stage": "pages_ready"})
    except Exception as exc:
        state["pages_prepared"] = False
        state["prewarm_error"] = type(exc).__name__ + ": " + str(exc)[:300]
    _write_state(job_dir, state)
    atomic_write_json(key_file, {"job_id": job_id, "state": "queued", "input_sha256": sha,
                                 "scope_key": state["scope_key"], "by_key_path": str(key_file),
                                 "updated_at": now_iso()})
    out = _job_payload(state, job_dir)
    out["prepared"] = True
    if state.get("pages_prepared"):
        try:
            vr = _vision_request_payload(cfg, job_dir, state)
            out.update({k: vr.get(k) for k in ("request_path", "reading_path", "unavailable_path",
                                                 "instructions_path", "agent_name", "images_count", "retry_images_count")})
        except Exception as exc:
            out["vision_request_error"] = type(exc).__name__ + ": " + str(exc)[:300]
    return out


def _start_worker_heartbeat(job_dir):
    """Write a worker-only heartbeat file; never touches state.json from a thread."""
    stop = threading.Event()
    hb = Path(job_dir) / "worker.heartbeat.json"

    def write_once():
        try:
            atomic_write_json(hb, {"pid": os.getpid(), "epoch": time.time()})
        except Exception:
            pass

    def beat():
        while not stop.wait(OCR_HEARTBEAT_MS / 1000.0):
            write_once()

    write_once()  # immediate first beat in the main thread
    threading.Thread(target=beat, name="xyocr-heartbeat", daemon=True).start()
    return stop


def cmd_run(cfg, args):
    job_dir = _job_dir_from_arg(cfg, args.job_id)
    stop = _start_worker_heartbeat(job_dir)
    try:
        return _cmd_run_lifecycle(cfg, args, job_dir)
    finally:
        stop.set()


def _cmd_run_lifecycle(cfg, args, job_dir):
    """Run the first OCR pass and then all automatic retries; heartbeat is active."""
    st = _read_state(job_dir) or {}
    if st.get("state") == "evidence_ready":
        out = _job_payload(st, job_dir); out["already_done"] = True; return out
    _worker(cfg, argparse.Namespace(job_dir=str(job_dir)))
    st = _read_state(job_dir) or {}
    extra = {}
    # OCR-side retry: when the first OCR pass is not auto-ready, try 90/180/270
    # degree candidates and then a 2x LANCZOS upscale candidate (rotation +
    # interpolation), keeping the best/ready evidence.  This can run while the
    # Viewimage subagent works; both sides report through job state.
    if (st.get("state") == "evidence_ready" and st.get("autoread_ready") is False
            and not bool(getattr(args, "no_auto_rotate", False))):
        st["auto_retry_plan"] = "rotate 90/180/270 at scale 1, then 0deg at scale 2 (LANCZOS)"
        st["auto_retry_started_at"] = now_iso()
        st["auto_retry_done"] = False
        try: _write_state(job_dir, st)
        except Exception: pass
        try:
            rot = cmd_rotate_retry(cfg, argparse.Namespace(job_id=args.job_id,
                                                            degrees="90,180,270", upscale=1.0))
            st = _read_state(job_dir) or st
            extra["auto_rotation"] = {"applied": bool(rot.get("applied")),
                                      "degrees": rot.get("degrees"),
                                      "autoread_ready": rot.get("autoread_ready"),
                                      "tried": len(rot.get("tried") or []),
                                      "attempts": [{k: t.get(k) for k in (
                                          "degrees", "autoread_ready", "reason")} for t in (rot.get("tried") or [])]}
            if st.get("state") == "evidence_ready" and st.get("autoread_ready") is False:
                up = cmd_rotate_retry(cfg, argparse.Namespace(job_id=args.job_id,
                                                               degrees="0", upscale=2.0))
                st = _read_state(job_dir) or st
                extra["auto_upscale"] = {"applied": bool(up.get("applied")),
                                         "scale": up.get("scale", 2.0),
                                         "autoread_ready": up.get("autoread_ready"),
                                         "tried": len(up.get("tried") or []),
                                         "attempts": [{k: t.get(k) for k in (
                                             "degrees", "autoread_ready", "reason")} for t in (up.get("tried") or [])]}
        except Exception as exc:
            st = _read_state(job_dir) or st
            extra["auto_rotation_error"] = type(exc).__name__ + ": " + str(exc)[:200]
    for k in ("auto_rotation", "auto_upscale", "auto_rotation_error"):
        if k in extra:
            st[k] = extra[k]
    if st.get("state") == "evidence_ready":
        st["auto_retry_done"] = True
        try: _write_state(job_dir, st)
        except Exception: pass
    out = _job_payload(st, job_dir)
    out.update(extra)
    out["ok"] = st.get("state") == "evidence_ready"
    return out





def cmd_launch(cfg, args):
    """Deprecated compatibility stub: never starts a process or writes state."""
    return {"ok": False, "deprecated": True, "job_id": args.job_id,
            "error": "1.2.2: launch removed; use WorkBuddy Bash run_in_background=true with ocr_job.py run",
            "hint": "ocr_job.py run <job_id> --config <cfg>"}


def _trusted_ocr_state(st):
    return (st.get("state") == "evidence_ready"
            and st.get("autoread_ready") is True
            and (st.get("evidence_issue_count") or 0) == 0)


def _launch_vision_payload(cfg, job_dir, st):
    out = _job_payload(st, job_dir)
    out["event"] = "launch_vision"
    out["trusted"] = False
    try:
        vr = _vision_request_payload(cfg, job_dir, st, enhance=True)
        out.update({k: vr.get(k) for k in ("request_path", "reading_path", "unavailable_path",
                                             "instructions_path", "agent_name", "images_count", "retry_images_count")})
    except Exception as exc:
        out["vision_request_error"] = type(exc).__name__ + ": " + str(exc)[:200]
    return out


def cmd_wait_trusted(cfg, args):
    """Wait for an OCR event instead of a fixed timer.

    ocr_trusted: first-pass auto reading is trustworthy -> no vision subagent.
    ocr_not_started: no worker pid appeared during the startup grace -> do not
    start vision; the main agent runs the same job in the foreground.
    launch_vision: a live OCR worker's first pass is NOT auto-trustworthy ->
    start the vision subagent right now; OCR keeps its rotate/upscale retries.
    There is no normal fixed deadline: --timeout-ms is only a safety cap and
    --stall-ms is an inactivity watchdog once a worker pid has been seen.  A
    healthy worker refreshes worker.heartbeat.json even while it is loading.
    """
    job_dir = _job_dir_from_arg(cfg, args.job_id)
    raw_timeout = getattr(args, "timeout_ms", None)
    timeout_ms = OCR_WAIT_SAFETY_MS if raw_timeout is None else int(raw_timeout)
    raw_stall = getattr(args, "stall_ms", None)
    stall_ms = OCR_STALL_MS if raw_stall is None else int(raw_stall)
    raw_startup = getattr(args, "startup_ms", None)
    startup_ms = OCR_START_GRACE_MS if raw_startup is None else int(raw_startup)
    waited_from = time.monotonic()
    deadline = waited_from + max(0.0, float(timeout_ms)) / 1000.0
    worker_seen = False
    last_sig = None
    last_change = waited_from
    while True:
        st = _dead_state(job_dir, _read_state(job_dir) or {})
        if _trusted_ocr_state(st):
            out = _job_payload(st, job_dir)
            out.update({"event": "ocr_trusted", "trusted": True, "timed_out": False})
            return out
        worker_seen = bool(worker_seen or st.get("pid"))
        if st.get("state") in ("failed", "cancelled"):
            out = _launch_vision_payload(cfg, job_dir, st)
            out.update({"timed_out": False, "ocr_state": st.get("state"),
                        "ocr_signal": "ocr_failed", "worker_seen": worker_seen})
            return out
        if st.get("state") == "evidence_ready" and st.get("autoread_ready") is False:
            # The FIRST OCR PASS has completed and its deterministic auto-reading
            # is not trustworthy.  Launch vision immediately; the OCR worker keeps
            # running its 90/180/270 and 2x LANCZOS retries in parallel.  If one of
            # those later becomes trusted, race_wait will stop the vision path.
            out = _launch_vision_payload(cfg, job_dir, st)
            out.update({"timed_out": False, "ocr_retry_done": bool(st.get("auto_retry_done")),
                        "ocr_retries_in_progress": not bool(st.get("auto_retry_done")),
                        "ocr_signal": "first_pass_untrusted", "worker_seen": worker_seen})
            return out
        if st.get("state") == "evidence_ready" and st.get("auto_retry_done"):
            # Legacy states without an autoread_ready boolean: all retries done.
            out = _launch_vision_payload(cfg, job_dir, st)
            out.update({"timed_out": False, "ocr_retry_done": True,
                        "ocr_signal": "retries_untrusted", "worker_seen": worker_seen})
            return out
        now = time.monotonic()
        if not worker_seen and now - waited_from >= max(0, startup_ms) / 1000.0:
            out = _job_payload(st, job_dir)
            out.update({"ok": False, "event": "ocr_not_started",
                        "ocr_signal": "worker_not_started", "timed_out": False,
                        "ocr_state": st.get("state"), "worker_seen": False,
                        "elapsed_ms": int(round((now - waited_from) * 1000)),
                        "hint": "OCR worker did not start; run the same job in the foreground: "
                                "ocr_job.py run <job_id> --config <cfg>"})
            return out
        # Any state field change or a heartbeat whose pid matches state.pid resets
        # the inactivity clock.  The budget is monotonic and local to this wait.
        sig = (json.dumps(st, sort_keys=True, ensure_ascii=False),
               _heartbeat_epoch(job_dir, st))
        if sig != last_sig:
            last_sig = sig
            last_change = now
        worker_alive = bool(st.get("pid") is not None and _pid_alive(st.get("pid"), st.get("create_time")))
        if worker_seen and worker_alive and stall_ms > 0 and now - last_change >= stall_ms / 1000.0:
            out = _launch_vision_payload(cfg, job_dir, st)
            out.update({"timed_out": False, "ocr_signal": "stalled",
                        "stalled_ms": int((now - last_change) * 1000),
                        "ocr_alive": True, "worker_seen": True})
            return out
        if now >= deadline:
            if not worker_seen:
                # Safety timeout before the startup grace: never grant vision
                # permission and never claim the worker failed.  Retry waiting
                # or use the foreground run fallback.
                out = _job_payload(st, job_dir)
                out.update({"event": "timeout", "timed_out": True,
                            "needs_main_vision": False, "ocr_signal": "safety_timeout",
                            "worker_seen": False,
                            "elapsed_ms": int(round((now - waited_from) * 1000))})
                return out
            out = _launch_vision_payload(cfg, job_dir, st)
            out.update({"timed_out": True,
                        "ocr_signal": "safety_timeout",
                        "worker_seen": True, "ocr_alive": worker_alive,
                        "elapsed_ms": int(round((now - waited_from) * 1000))})
            return out
        time.sleep(0.1)



def cmd_stop_vision(cfg, args):
    job_dir = _job_dir_from_arg(cfg, args.job_id)
    vdir = job_dir / "vision"; vdir.mkdir(parents=True, exist_ok=True)
    stop_path = vdir / "stop.json"
    atomic_write_json(stop_path, {"status": "stopped", "reason": args.reason or "ocr_won", "at": now_iso()})
    st = _read_state(job_dir) or {}
    st["winner"] = "ocr_text"; st["vision_stopped_at"] = now_iso()
    _write_state(job_dir, st)
    return {"ok": True, "job_id": args.job_id, "stop_path": str(stop_path),
            "winner": "ocr_text"}


def cmd_tokens(cfg, args):
    job_dir = _job_dir_from_arg(cfg, args.job_id)
    st = _read_state(job_dir) or {}
    evp = Path(str(st.get("evidence_json") or ""))
    if st.get("state") != "evidence_ready" or not evp.is_file():
        return {"ok": False, "job_id": args.job_id, "state": st.get("state"),
                "error": "evidence not ready", "hint": "ocr_job.py wait <job_id> --timeout-ms ... first"}
    ev = read_json(evp)
    rows = ev.get("tokens") or []
    if args.page is not None:
        rows = [x for x in rows if int(x.get("page") or 0) == int(args.page)]
    lines = []
    for x in rows:
        s = "%s|p%s|%s" % (x.get("id"), x.get("page"), str(x.get("text") or "").replace("\n", " "))
        cf = x.get("confidence")
        if cf is not None:
            try: s += "|%.2f" % float(cf)
            except Exception: pass
        if args.bbox and x.get("bbox"):
            try: s += "|bbox=" + ",".join(str(round(float(v), 1)) for v in x["bbox"])
            except Exception: pass
        lines.append(s)
    pages = [{"page": pg.get("page"), "image": pg.get("image")} for pg in (ev.get("pages") or [])]
    return {"ok": True, "job_id": args.job_id, "input_sha256": ev.get("input_sha256"),
            "file": ev.get("file"), "artifact_base": st.get("artifact_base"),
            "pages": pages, "tokens": lines, "tokens_count": len(lines),
            "line_format": "id|page|text|confidence",
            "evidence_json": str(evp)}

def _worker(cfg, args):
    job_dir = Path(args.job_dir).expanduser()
    state = _read_state(job_dir)
    if not state:
        raise SystemExit(2)
    if state.get("cancel_requested"):
        state["state"] = "cancelled"; state["stage"] = "cancelled"; state["cancelled_at"] = now_iso()
        _write_state(job_dir, state)
        return 0
    try:
        state["pid"] = os.getpid()
        state["worker_started_at_epoch"] = time.time()
        try:
            with (job_dir / "job.log").open("a", encoding="utf-8") as fp:
                fp.write("worker started pid=%s at %s\n" % (os.getpid(), now_iso()))
        except Exception:
            pass
        created = None
        try:
            import psutil
            created = psutil.Process(os.getpid()).create_time()
            state["create_time"] = created
        except Exception:
            pass
        state["owner"] = {"pid": os.getpid(), "create_time": created,
                          "script": str(Path(__file__).resolve()), "job_id": state.get("job_id")}
        state["state"] = "rendering"; state["stage"] = "rendering"
        _write_state(job_dir, state)

        def cancelled():
            return bool((_read_state(job_dir) or {}).get("cancel_requested"))

        if cancelled():
            state["state"] = "cancelled"; state["stage"] = "cancelled"; state["cancelled_at"] = now_iso()
            _write_state(job_dir, state)
            return 0
        data = Path(state["input_file"]).read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if sha != state["input_sha256"]:
            raise RuntimeError("input file changed while the OCR job was starting")
        from ocr_evidence import build_evidence, save_evidence
        ev_dir = Path(state["evidence_dir"])
        def on_stage(stage, extra):
            st = _read_state(job_dir) or dict(state)
            if st.get("cancel_requested"):
                return
            if stage == "pages":
                st["pages"] = extra.get("pages") or []
                st["stage"] = "ocr"; st["state"] = "ocr"
                _write_state(job_dir, st)
            elif stage == "page_done":
                st["state"] = "ocr"; st["stage"] = "ocr"
                st["ocr_progress"] = {"page": extra.get("page"),
                                     "pages_done": extra.get("pages_done"),
                                     "pages_total": extra.get("pages_total"),
                                     "heartbeat_epoch": time.time()}
                _write_state(job_dir, st)
        ev = build_evidence(cfg, data, state["filename"], state["mime"],
                            selected_pages=state.get("selected_pages") or None,
                            evidence_dir=ev_dir, artifact_base=state.get("artifact_base"),
                             on_stage=on_stage,
                             prepared=(state if state.get("pages_prepared") else None),
                             should_cancel=cancelled)
        latest = _read_state(job_dir) or state
        if latest.get("cancel_requested"):
            latest["state"] = "cancelled"; latest["stage"] = "cancelled"
            _write_state(job_dir, latest); return 0
        ev_path = save_evidence(ev_dir, ev)
        latest["state"] = "evidence_ready"; latest["stage"] = "evidence_ready"
        latest["pages"] = ev.get("pages") or []
        latest["tokens_count"] = len(ev.get("tokens") or [])
        latest["evidence_issue_count"] = len(ev.get("issues") or [])
        latest["evidence_blocking_issue_count"] = sum(1 for i in (ev.get("issues") or []) if isinstance(i, dict) and i.get("blocking"))
        latest["evidence_json"] = str(ev_path)
        latest["evidence_dir"] = str(ev_dir)
        _ar_ok, _ar_reason = autoread_ready_from_evidence(ev)
        latest["autoread_ready"] = bool(_ar_ok)
        latest["autoread_reason"] = _ar_reason
        latest["timings"] = {"render_ms": ev.get("meta", {}).get("render_ms"),
                             "ocr_ms": ev.get("meta", {}).get("ocr_ms"),
                             "elapsed_ms": ev.get("meta", {}).get("elapsed_ms")}
        latest["completed_at"] = now_iso()
        _write_state(job_dir, latest)
        return 0
    except Exception as exc:
        st = _read_state(job_dir) or state
        if st.get("cancel_requested"):
            st["state"] = "cancelled"; st["stage"] = "cancelled"; st["cancelled_at"] = now_iso()
            try: _write_state(job_dir, st)
            except Exception: pass
            return 0
        st["state"] = "failed"; st["stage"] = "failed"
        st["error"] = type(exc).__name__ + ": " + str(exc)
        st["completed_at"] = now_iso()
        try: _write_state(job_dir, st)
        except Exception: pass
        try:
            with (job_dir / "job.log").open("a", encoding="utf-8") as fp:
                import traceback
                fp.write(traceback.format_exc())
        except Exception: pass
        return 1


def _job_dir_from_arg(cfg, job_id):
    d = _job_dir(cfg, job_id)
    if not (d / "state.json").is_file():
        raise FileNotFoundError("job not found: " + str(job_id))
    return d


def _dead_state(job_dir, state):
    if state.get("state") in TERMINAL:
        return state
    if state.get("pid") and not _pid_alive(state.get("pid"), state.get("create_time")):
        # queued state can briefly have no pid; only flag a dead pid as failed.
        state["state"] = "failed"; state["stage"] = "failed"
        state["error"] = state.get("error") or "OCR worker exited without writing a terminal state"
        _write_state(job_dir, state)
    return state


def cmd_status(cfg, args):
    job_dir = _job_dir_from_arg(cfg, args.job_id)
    st = _read_state(job_dir) or {}
    st = _dead_state(job_dir, st)
    return _job_payload(st, job_dir)


def cmd_wait(cfg, args):
    job_dir = _job_dir_from_arg(cfg, args.job_id)
    deadline = time.time() + max(0.1, float(args.timeout_ms) / 1000.0)
    while True:
        st = _read_state(job_dir) or {}
        st = _dead_state(job_dir, st)
        if st.get("state") in TERMINAL:
            out = _job_payload(st, job_dir); out["timed_out"] = False
            return out
        if time.time() >= deadline:
            out = _job_payload(st, job_dir); out["timed_out"] = True; out["state"] = st.get("state") or "pending"
            return out
        time.sleep(0.12)


def _cmdline_owns_job(cmdline, job_id, job_dir):
    """Identify the real `ocr_job.py run <job_id>` worker by script + job id.

    The old check looked for the full job directory in the command line, which
    the normal CLI invocation never contains.  Only the actual OCR job worker
    command forms are accepted (plus the legacy helper --job-dir form).
    """
    args = [str(x) for x in (cmdline or [])]
    low = [a.lower() for a in args]
    names = [os.path.basename(a).lower() for a in args]
    if not any(n in ('ocr_job.py', 'ocr_job') for n in names):
        return False
    jid = str(job_id).lower()
    for i, a in enumerate(low):
        if a == 'run' and i + 1 < len(low) and low[i + 1] == jid:
            return True
    for i, a in enumerate(low):
        if a == '--job-dir' and i + 1 < len(low) and low[i + 1] == str(job_dir).lower():
            return True
    return False


def cmd_cancel(cfg, args):
    job_dir = _job_dir_from_arg(cfg, args.job_id)
    st = _read_state(job_dir) or {}
    retrying = (st.get("state") == "evidence_ready" and st.get("auto_retry_done") is False)
    if st.get("state") in TERMINAL and not retrying:
        out = _job_payload(st, job_dir); out["cancelled"] = False; out["already_terminal"] = True
        return out
    st["cancel_requested"] = True
    _write_state(job_dir, st)
    pid = st.get("pid"); killed = False; reason = ""
    if not pid:
        # Nothing is executing (queued job) or the state is a synthetic protocol
        # state.  Mark it cancelled: a real worker checks cancel_requested before
        # starting OCR and at every page boundary.
        reason = "no worker pid recorded; queued job marked cancelled without killing a process"
        st["state"] = "cancelled"; st["stage"] = "cancelled"
        st["cancelled_at"] = now_iso(); st["cancel_reason"] = reason
        _write_state(job_dir, st)
        out = _job_payload(st, job_dir); out["cancelled"] = True; out["killed"] = False
        out["worker_present"] = False; out["reason"] = reason
        return out
    try:
        import psutil
        proc = psutil.Process(int(pid))
        try:
            cmdline = proc.cmdline()
        except Exception:
            cmdline = []
        ct_ok = st.get("create_time") is None or abs(proc.create_time() - float(st["create_time"])) <= 5.0
        if not (ct_ok and _cmdline_owns_job(cmdline, args.job_id, job_dir)):
            reason = "pid does not belong to this job; not killed"
            out = _job_payload(st, job_dir)
            out.update({"ok": False, "cancelled": False, "killed": False, "reason": reason})
            return out
        proc.terminate()
        try:
            proc.wait(timeout=4)
        except psutil.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=4)
        if proc.is_running():
            reason = "worker still running after terminate/kill; cancellation not confirmed"
            out = _job_payload(st, job_dir)
            out.update({"ok": False, "cancelled": False, "killed": False, "reason": reason})
            return out
        killed = True
    except Exception as exc:
        reason = type(exc).__name__ + ": " + str(exc)
        if reason.startswith("NoSuchProcess"):
            cur = _read_state(job_dir) or st
            cur = _dead_state(job_dir, cur)
            out = _job_payload(cur, job_dir)
            out.update({"cancelled": False, "already_terminal": True, "killed": False, "reason": reason})
            return out
        out = _job_payload(st, job_dir)
        out.update({"ok": False, "cancelled": False, "killed": False, "reason": reason})
        return out
    st = _read_state(job_dir) or st
    retrying = (st.get("state") == "evidence_ready" and st.get("auto_retry_done") is False)
    if st.get("state") in TERMINAL and not retrying:
        out = _job_payload(st, job_dir); out["cancelled"] = False; out["already_terminal"] = True
        return out
    st["state"] = "cancelled"; st["stage"] = "cancelled"; st["cancel_requested"] = True
    st["cancelled_at"] = now_iso(); st["cancel_reason"] = reason or "worker terminated"
    _write_state(job_dir, st)
    out = _job_payload(st, job_dir); out["cancelled"] = True; out["killed"] = killed
    out["worker_present"] = True; out["reason"] = reason
    return out


def cmd_pages(cfg, args):
    job_dir = _job_dir_from_arg(cfg, args.job_id)
    deadline = time.time() + max(0.1, float(args.timeout_ms) / 1000.0)
    while True:
        st = _read_state(job_dir) or {}
        st = _dead_state(job_dir, st)
        if st.get("pages") or st.get("state") in TERMINAL:
            return {"ok": bool(st.get("pages")), "job_id": args.job_id, "state": st.get("state"),
                    "pages": st.get("pages") or [], "evidence_json": st.get("evidence_json"),
                    "error": st.get("error"), "timed_out": False}
        if time.time() >= deadline:
            return {"ok": False, "job_id": args.job_id, "state": st.get("state"), "pages": [],
                    "timed_out": True, "hint": "call ocr_job.py pages again or wait longer"}
        time.sleep(0.12)


def cmd_autoread(cfg, args):
    """Fast path: a clean measured-table evidence -> reading -> valid result -> review table.

    This is only a candidate extractor.  The same reading_submit validation and
    user confirmation gate apply.  Unrecognized layouts return ok:false and the
    caller falls back to the normal model-authored reading path.
    """
    job_dir = _job_dir_from_arg(cfg, args.job_id)
    st = _read_state(job_dir) or {}
    if st.get("state") != "evidence_ready":
        return {"ok": False, "job_id": args.job_id, "state": st.get("state"),
                "error": "evidence not ready", "fallback": "model"}
    if (st.get("evidence_issue_count") or 0) != 0:
        return {"ok": False, "job_id": args.job_id, "fallback": "model",
                "error": "OCR evidence has issues; use the normal reading path"}
    evp = Path(str(st.get("evidence_json") or ""))
    if not evp.is_file():
        return {"ok": False, "job_id": args.job_id, "error": "evidence file missing", "fallback": "model"}
    ev = read_json(evp)
    from auto_reading import reading_from_evidence
    cand = reading_from_evidence(ev)
    if not cand.get("ok"):
        return {"ok": False, "job_id": args.job_id, "fallback": "model",
                "error": str(cand.get("reason") or "layout not recognized")}
    reading = cand["reading"]
    reading["file"] = reading.get("file") or st.get("filename") or ""
    reading["artifact_base"] = reading.get("artifact_base") or st.get("artifact_base") or ""
    reading["input_sha256"] = reading.get("input_sha256") or st.get("input_sha256") or ""
    from reading_submit import build_result, submit_to_outputs
    pre = build_result(reading, evidence=ev, evidence_path=str(evp), cfg=cfg)
    if (pre.get("review_state") or {}).get("status") != "ready":
        return {"ok": False, "job_id": args.job_id, "fallback": "model",
                "error": "auto reading needs review", "review_state": pre.get("review_state")}
    dest, doc = submit_to_outputs(reading, evidence=ev, cfg=cfg, evidence_path=str(evp))
    if getattr(args, 'preauthorize_ready', False):
        from result_store import record_preauthorization
        doc, _preauth = record_preauthorization(cfg.get('outputDir') or str(dest.parent), dest,
                                                   getattr(args, 'preauthorize_note', '') or '')
    from review_result import build_markdown
    print(build_markdown(doc))
    print()
    print("REVIEW_TOKEN=" + str(doc.get("review_token") or ""))
    return {"ok": True, "auto": "measured_table", "job_id": args.job_id,
            "saved_to": str(dest), "artifact_base": doc.get("artifact_base"),
            "source": doc.get("source"), "input_sha256": doc.get("input_sha256"),
            "point_count": len(doc.get("points") or []),
            "parcel_count": len(doc.get("parcels") or []),
            "revision": 0, "review_state": doc.get("review_state"),
            "review_token": doc.get("review_token"),
            "issue_count": len(doc.get("issues") or [])}


VISION_PROMPT = """你是 xyocr 视觉读数子代理（name={agent_name}）。
先读请求文件：{request_path}
再读说明文件：{instructions_path}

你只允许做两件事：用 ViewImage 查看下面已准备好的图片；把结果写入 reading 或 unavailable 文件。
禁止：安装/更新依赖；运行 Python/PowerShell/OCR/图像处理程序；联网搜索；遍历或读取清单外文件；修改其它文件。

图片（page 为 0-based 页码）：
{image_lines}

步骤：
1) 先用 ViewImage 试看第一张图。若 ViewImage 不可用、调用报错，或你只能得到文字描述而无法真正看清图像内容（无法可信读数字）→ 写 {unavailable_path}：
   {{"status":"vision_unavailable","scope":"subagent","agent_name":"{agent_name}","reason":"..."}}
   然后只回复 VISION_UNAVAILABLE；不要写 reading。
1b) 下面候选**都是可选的，不是每个都要跑一遍**。先看原图；只有原图看不清（旋转、字太小、透视等）时，再挑有帮助的 rotation / upscale / zoom 候选来看（主对话已用 PIL 生成，不用你运行任何程序）：
{retry_lines}
   按需挑 1–2 张即可，**不要逐张试完所有方向和候选**，也没有必须看某一类的硬性要求。能从某张读清楚就按它读数写 trusted=true（evidence_refs 仍用 page-NNN）；仍不可信就写 trusted=false + blocking issues 报告主代理。若原图被 ViewImage 报 Image too large，**不要重复同一路径**：先看 overview（整页缩小图），再按需挑 zoom 放大块（r1c1 起为网格行列号）看清数字；小图可用 upscale。若只是原图裁切/缺行，在 issue 写 missing_rows，不必反复放大。
2) 能看清才读数：写 {reading_path}（合法 JSON，UTF-8）。结构：
   {{"schema":"xyocr.reading.v2","input_sha256":"{sha}","source":"vision",
     "file":"{file}","artifact_base":"{artifact_base}","trusted":true,
     "viewed_images":["<成功 ViewImage 过的图片绝对路径>"],
     "parcels":[{{"id":"parcel_01","name":"宗地红线","page":0,"pages":[0],
       "points":[{{"order":1,"point_id":"A1","x":123.456,"y":456.789,"page":0,
         "source":"vision","certainty":"high","evidence_refs":["page-001"],"notes":""}}]}}],
     "issues":[{{"kind":"ambiguous_coordinate","blocking":true,"page":0,"point_id":"A2","message":"..."}}]}}
   每点须有 order/point_id/x/y/page/source/certainty（high|medium|low）/evidence_refs/notes；按宗地分组。
3) viewed_images 必须列出你实际 ViewImage 成功的绝对路径（主代理裁决将直接复用这些图，不得留空）。由你判断是否可信：完整清楚且你确信每个数字 → trusted=true；任何模糊、遮挡、透视严重、缺行缺页、不确定 → trusted=false 且对应 issue 的 blocking=true，不得猜数。只是原图裁切/缺行时用 missing_rows/missing_page，不要拿来当作没有重试的理由。
4) 开始前以及每页看完后检查 {stop_path} 是否存在；存在就停止，不写 reading，回复 STOPPED。

不要等 OCR 结果（本请求不依赖 OCR）；看清图片就可以立即完成。完成后只回复一行：WROTE {reading_path}。
"""


def _wait_pages(job_dir, timeout_ms):
    deadline = time.time() + max(0.1, float(timeout_ms) / 1000.0)
    while True:
        st = _read_state(job_dir) or {}
        st = _dead_state(job_dir, st)
        if st.get("pages") or st.get("state") in TERMINAL:
            return st
        if time.time() >= deadline:
            return st
        time.sleep(0.12)


def _vision_retry_images(vdir, pages, enhance=False):
    """Pre-generate rotation and size-safe LANCZOS zoom candidates for ViewImage.

    Viewable candidates are limited to max side <= VISION_MAX_SIDE: ViewImage
    rejects larger pages after compression.  For oversized pages,
    enhance=True adds a downscaled overview plus a 2-D grid of upscaled zoom
    tiles (both sides are split, not just the long edge).  Skipped in the
    light prepare pass.
    """
    from PIL import Image
    import math
    rdir = Path(vdir) / 'retry'
    rdir.mkdir(parents=True, exist_ok=True)
    out = []
    seen = set()

    def jpeg_ready(img):
        # JPEG cannot store alpha; flatten transparent pixels onto white.
        if img.mode in ('RGB', 'L'):
            return img
        rgba = img.convert('RGBA')
        bg = Image.new('RGB', rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.getchannel('A'))
        rgba.close()
        return bg

    def add(page, degrees, scale, path, width, height, kind, row=None, col=None):
        key = str(path)
        if key in seen:
            return
        seen.add(key)
        try:
            s = round(float(scale), 2)
            if abs(s - round(s)) < 1e-9:
                s = int(round(s))
        except Exception:
            s = 1
        item = {'page': int(page), 'degrees': int(degrees), 'scale': s,
                'path': key, 'width': int(width), 'height': int(height), 'kind': kind}
        if row is not None and col is not None:
            item['row'] = int(row); item['col'] = int(col)
        out.append(item)

    for pg in pages:
        src = Path(str(pg.get('image') or ''))
        if not src.is_file():
            continue
        try:
            im = Image.open(src); im.load()
        except Exception:
            continue
        pnum = int(pg.get('page') or 0) + 1
        # Plain rotations are always viewable candidates.
        for deg in (90, 180, 270):
            dest = rdir / ('page-%03d-r%03d.png' % (pnum, deg))
            try:
                if not dest.is_file():
                    rim = im.rotate(deg, expand=True)
                    rim.save(dest, format='PNG')
                    w, h = rim.size
                    rim.close()
                else:
                    w, h = Image.open(dest).size
                if max(w, h) <= VISION_MAX_SIDE:
                    add(pg.get('page') or 0, deg, 1, dest, w, h, 'rotation')
            except Exception:
                continue
        # Upscales only if viewable; otherwise (when vision is actually needed)
        # add a size-safe overview and LANCZOS-zoomed tiles of the rotated page.
        for deg in (0, 90, 180, 270):
            rim = im if deg == 0 else im.rotate(deg, expand=True)
            try:
                rw, rh = rim.size
                suffix = ('-r%03d' % deg) if deg else ''
                if enhance and max(rw, rh) > VISION_MAX_SIDE:
                    # ViewImage rejects the full page; keep a viewable overview.
                    os_scale = float(VISION_MAX_SIDE) / float(max(rw, rh))
                    ow = max(1, int(round(rw * os_scale)))
                    oh = max(1, int(round(rh * os_scale)))
                    dest = rdir / ('page-%03d%s-overview.jpg' % (pnum, suffix))
                    if not dest.is_file():
                        o = rim.resize((ow, oh), Image.LANCZOS)
                        jpg = jpeg_ready(o)
                        jpg.save(dest, format='JPEG', quality=92, subsampling=0)
                        if jpg is not o: jpg.close()
                        o.close()
                    add(pg.get('page') or 0, deg, round(os_scale, 3), dest, ow, oh, 'overview')
                if max(rw, rh) * 2 <= VISION_MAX_SIDE:
                    dest = rdir / ('page-%03d%s-up2.png' % (pnum, suffix))
                    if not dest.is_file():
                        rim2 = rim.resize((rw * 2, rh * 2), Image.LANCZOS)
                        rim2.save(dest, format='PNG')
                        rim2.close()
                    w, h = Image.open(dest).size
                    add(pg.get('page') or 0, deg, 2, dest, w, h, 'upscale')
                elif enhance:
                    # Split both axes so every tile stays viewable after zoom.
                    tscale = 2.0
                    while True:
                        cols = max(1, int(math.ceil(rw * tscale / float(VISION_MAX_SIDE))))
                        rows = max(1, int(math.ceil(rh * tscale / float(VISION_MAX_SIDE))))
                        if cols * rows <= VISION_ZOOM_MAX_TILES:
                            break
                        if tscale <= 1.05:
                            cols = rows = 0
                            break
                        tscale = max(1.05, tscale * 0.85)
                    if cols and rows:
                        for ri in range(rows):
                            y0 = int(round(ri * rh / float(rows)))
                            y1 = int(round((ri + 1) * rh / float(rows)))
                            for ci in range(cols):
                                x0 = int(round(ci * rw / float(cols)))
                                x1 = int(round((ci + 1) * rw / float(cols)))
                                tile = rim.crop((x0, y0, x1, y1))
                                try:
                                    tw, th = tile.size
                                    scale = min(tscale, VISION_MAX_SIDE / float(max(tw, th)))
                                    if scale < 1.0:
                                        continue
                                    nw = max(1, int(round(tw * scale)))
                                    nh = max(1, int(round(th * scale)))
                                    idx = ri * cols + ci + 1
                                    dest = rdir / ('page-%03d%s-z%02d.jpg' % (pnum, suffix, idx))
                                    if not dest.is_file():
                                        z = tile.resize((nw, nh), Image.LANCZOS)
                                        jpg = jpeg_ready(z)
                                        jpg.save(dest, format='JPEG', quality=92, subsampling=0)
                                        if jpg is not z: jpg.close()
                                        z.close()
                                    add(pg.get('page') or 0, deg, round(scale, 2), dest, nw, nh, 'zoom',
                                        row=ri + 1, col=ci + 1)
                                finally:
                                    tile.close()
            except Exception:
                pass
            finally:
                if rim is not im:
                    rim.close()
        im.close()
    return out

def _vision_request_payload(cfg, job_dir, st, enhance=False):
    """Write vision/request.json from a state that already has page images."""
    pages = st.get("pages") or []
    if not pages:
        raise ValueError("page images are not ready yet")
    job_id = st.get("job_id")
    vdir = job_dir / "vision"; vdir.mkdir(parents=True, exist_ok=True)
    reading_path = str((vdir / "reading.json").resolve())
    unavailable_path = str((vdir / "unavailable.json").resolve())
    stop_path = str((vdir / "stop.json").resolve())
    instructions_path = str((vdir / "instructions.md").resolve())
    agent_name = "xyocr-vision-" + str(job_id)
    rp = vdir / "request.json"
    image_lines = "\n".join("- page %s: %s" % (p.get("page"), p.get("image")) for p in pages)
    retry_pages = pages
    try:
        base_ev_path = Path(str(st.get("evidence_dir") or "")) / "evidence.json"
        if base_ev_path.is_file():
            base_ev = read_json(base_ev_path)
            if base_ev.get("pages"):
                retry_pages = base_ev["pages"]
    except Exception:
        pass
    retry_images = _vision_retry_images(vdir, retry_pages, enhance=bool(enhance))
    def _retry_line(r):
        loc = (" r%dc%d" % (r.get("row"), r.get("col"))) if r.get("kind") == "zoom" else ""
        return "- page %s: %s%s %s°, scale x%s -> %s (%sx%s)" % (
            r.get("page"), r.get("kind"), loc, r.get("degrees"), r.get("scale"),
            r.get("path"), r.get("width"), r.get("height"))
    retry_lines = "\n".join(_retry_line(r) for r in retry_images)
    fmt = {"agent_name": agent_name, "request_path": str(rp), "reading_path": reading_path,
           "unavailable_path": unavailable_path, "stop_path": stop_path,
           "instructions_path": instructions_path,
           "sha": st.get("input_sha256") or "", "file": st.get("filename") or "",
           "artifact_base": st.get("artifact_base") or "", "image_lines": image_lines,
           "retry_lines": retry_lines}
    instructions = VISION_PROMPT.format(**fmt)
    req = {"schema": "xyocr.vision.request.v1", "job_id": job_id,
           "input_sha256": st.get("input_sha256"), "scope_key": st.get("scope_key"),
           "file": st.get("filename"), "artifact_base": st.get("artifact_base"),
           "agent_name": agent_name,
           "images": [{"page": p.get("page"), "path": p.get("image"), "width": p.get("width"), "height": p.get("height")} for p in pages],
           "reading_path": reading_path, "unavailable_path": unavailable_path, "stop_path": stop_path,
           "evidence_json": st.get("evidence_json"),
           "scope_note": "all pages" if (st.get("selected_pages") or []) == [] else "selected pages only",
           "retry_images": retry_images, "retry_enhanced": bool(enhance),
           "instructions": "See instructions_path (instructions.md).",
           "instructions_path": instructions_path}
    atomic_write_json(rp, req)
    try:
        (vdir / "instructions.md").write_text(instructions, encoding="utf-8")
    except Exception as exc:
        req["instructions_write_error"] = type(exc).__name__ + ": " + str(exc)[:200]
    return {"ok": True, "job_id": job_id, "request_path": str(rp), "reading_path": reading_path,
            "unavailable_path": unavailable_path, "instructions_path": instructions_path,
            "agent_name": agent_name,
            "images_count": len(pages),
            "retry_images_count": len(retry_images)}


def cmd_vision_request(cfg, args):
    job_dir = _job_dir_from_arg(cfg, args.job_id)
    st = _wait_pages(job_dir, getattr(args, "timeout_ms", 30000))
    if not (st.get("pages") or []):
        return {"ok": False, "job_id": args.job_id, "state": st.get("state"),
                "error": st.get("error") or "page images are not ready yet",
                "hint": "start `ocr_job.py run <job_id> --config <cfg>` with Bash run_in_background=true, then retry vision-request"}
    return _vision_request_payload(cfg, job_dir, st, enhance=True)

def cmd_rotate_retry(cfg, args):
    """Try 90/180/270-degree (and optional upscale) OCR retries for a ready evidence job."""
    job_dir = _job_dir_from_arg(cfg, args.job_id)
    st = _read_state(job_dir) or {}
    if st.get('state') != 'evidence_ready':
        return {'ok': False, 'job_id': args.job_id, 'state': st.get('state'),
                'error': 'evidence not ready'}
    evp = Path(str(st.get('evidence_json') or ''))
    if not evp.is_file():
        return {'ok': False, 'job_id': args.job_id, 'error': 'evidence file missing'}
    ev = read_json(evp)
    from orientation_retry import build_candidate, candidate_score
    degs = []
    for part in str(getattr(args, 'degrees', '90,180,270') or '90,180,270').split(','):
        try:
            d = int(part.strip()) % 360
        except Exception:
            continue
        if d not in degs:
            degs.append(d)
    try:
        scale = float(getattr(args, 'upscale', 1.0) or 1.0)
    except Exception:
        scale = 1.0
    base_score = candidate_score(ev)
    retry_dir = evp.parent / 'retry'
    tried = []
    best = None; best_deg = None; best_ready = False; best_reason = None
    for d in degs:
        try:
            cand = build_candidate(cfg, ev, d, scale,
                                   retry_dir / ('rot%03d_s%s' % (d, str(scale).replace('.', '_'))))
            ready, reason = autoread_ready_from_evidence(cand)
            score = candidate_score(cand)
            tried.append({'degrees': d, 'score': list(score),
                          'autoread_ready': bool(ready), 'reason': reason})
            if ready:
                best = cand; best_deg = d; best_ready = True; best_reason = reason
                break
            if best is None or score > candidate_score(best):
                best = cand; best_deg = d; best_ready = False; best_reason = reason
            if score[0] >= 3 and score > base_score:
                break  # a clearly better orientation found; no need to OCR the rest
        except Exception as exc:
            tried.append({'degrees': d, 'error': type(exc).__name__ + ': ' + str(exc)[:200]})
    if best is None:
        return {'ok': False, 'job_id': args.job_id, 'applied': False, 'tried': tried,
                'error': 'all rotation retries failed'}
    best_score = candidate_score(best)
    if (not best_ready) and best_score <= base_score:
        return {'ok': False, 'job_id': args.job_id, 'applied': False, 'tried': tried,
                'base_score': list(base_score), 'best_score': list(best_score),
                'error': 'no rotation produced a ready or better reading'}
    out_evp = retry_dir / ('evidence_rot%03d_s%s.json' % (best_deg, str(scale).replace('.', '_')))
    atomic_write_json(out_evp, best)
    old_evp = str(st.get('evidence_json') or '')
    st['evidence_json'] = str(out_evp)
    st['pages'] = best.get('pages') or []
    st['tokens_count'] = len(best.get('tokens') or [])
    st['evidence_issue_count'] = len(best.get('issues') or [])
    st['evidence_blocking_issue_count'] = sum(1 for i in (best.get('issues') or []) if isinstance(i, dict) and i.get('blocking'))
    st['autoread_ready'] = bool(best_ready)
    st['autoread_reason'] = None if best_ready else best_reason
    st['rotation_retry'] = {'degrees': best_deg, 'scale': scale,
                            'evidence_json': str(out_evp),
                            'previous_evidence_json': old_evp}
    if best_ready:
        vdir = job_dir / 'vision'; vdir.mkdir(parents=True, exist_ok=True)
        stopf = vdir / 'stop.json'
        if not stopf.is_file():
            atomic_write_json(stopf, {'status': 'stopped', 'reason': 'ocr_ready_after_rotation', 'at': now_iso()})
            st['winner'] = 'ocr_text'; st['vision_stopped_at'] = now_iso()
    _write_state(job_dir, st)
    out = {'ok': True, 'job_id': args.job_id, 'applied': True, 'degrees': best_deg,
           'scale': scale, 'autoread_ready': bool(best_ready),
           'evidence_json': str(out_evp), 'tokens_count': st['tokens_count'],
           'evidence_issue_count': st['evidence_issue_count'], 'tried': tried}
    if best_ready:
        try:
            from auto_reading import reading_from_evidence
            from reading_submit import build_result
            cand = reading_from_evidence(best)
            doc = build_result(cand.get('reading') or {}, evidence=best)
            out['point_count'] = len(doc.get('points') or [])
            out['parcel_count'] = len(doc.get('parcels') or [])
            out['review_state'] = doc.get('review_state')
        except Exception:
            pass
    return out


def main(argv=None):
    try: sys.stdout.reconfigure(encoding="utf-8")
    except Exception: pass
    ap = argparse.ArgumentParser(description="xyocr background OCR evidence job controller")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare", aliases=["start"]); p.add_argument("file"); p.add_argument("--type", choices=["pdf", "image"], default=None);
    p.add_argument("--config", default=None); p.add_argument("--page", default=None);
    p.add_argument("--force", action="store_true")
    p.add_argument("--show-review", action="store_true",
                   help="on a result-cache hit print the full review markdown + REVIEW_TOKEN instead of JSON")
    p.add_argument("--skip-accore-sync", action="store_true",
                   help="skip accoreconsole state sync (cold-start lookup before host probe)")
    p.add_argument("--vision-first", action="store_true",
                   help="mark a miss as vision-first while OCR dependencies are still installing")
    p.add_argument("--skip-cache-lookup", action="store_true",
                   help="a standalone lookup for this input/scope already missed; skip repeating result lookup")
    l = sub.add_parser("lookup")
    l.add_argument("file"); l.add_argument("--config", default=None); l.add_argument("--page", default=None)
    l.add_argument("--force", action="store_true"); l.add_argument("--show-review", action="store_true")
    l.add_argument("--review-out", default=None,
                   help="with --show-review, write UTF-8 review text here and return review_path JSON")
    l.add_argument("--env-check", action="store_true",
                   help="on a cache hit, run the quick dependency-completeness check")
    l.add_argument("--output-dir", default=None, help="objects dir override for config-free lookup")
    for name in ("status", "cancel", "run"):
        q = sub.add_parser(name); q.add_argument("job_id"); q.add_argument("--config", default=None)
    q = sub.add_parser("launch"); q.add_argument("job_id"); q.add_argument("--config", default=None)
    q = sub.add_parser("wait-trusted"); q.add_argument("job_id"); q.add_argument("--config", default=None); q.add_argument("--timeout-ms", type=int, default=None); q.add_argument("--stall-ms", type=int, default=OCR_STALL_MS); q.add_argument("--startup-ms", type=int, default=None)
    q = sub.add_parser("stop-vision"); q.add_argument("job_id"); q.add_argument("--config", default=None); q.add_argument("--reason", default="ocr_won")
    q = sub.add_parser("wait"); q.add_argument("job_id"); q.add_argument("--config", default=None); q.add_argument("--timeout-ms", type=int, default=60000)
    q = sub.add_parser("pages"); q.add_argument("job_id"); q.add_argument("--config", default=None); q.add_argument("--timeout-ms", type=int, default=30000)
    q = sub.add_parser("vision-request"); q.add_argument("job_id"); q.add_argument("--config", default=None); q.add_argument("--timeout-ms", type=int, default=30000)
    q = sub.add_parser("tokens"); q.add_argument("job_id"); q.add_argument("--config", default=None); q.add_argument("--page", type=int, default=None); q.add_argument("--bbox", action="store_true")
    q = sub.add_parser("autoread"); q.add_argument("job_id"); q.add_argument("--config", default=None); q.add_argument("--preauthorize-ready", action="store_true"); q.add_argument("--preauthorize-note", default="")
    q = sub.add_parser("rotate-retry"); q.add_argument("job_id"); q.add_argument("--config", default=None); q.add_argument("--degrees", default="90,180,270"); q.add_argument("--upscale", type=float, default=1.0)
    w = sub.add_parser("_worker"); w.add_argument("--job-dir", required=True); w.add_argument("--config", required=True)
    args = ap.parse_args(argv)
    try:
        from service_ctl import load_config, default_config_path
        cfg_path = args.config or default_config_path()
        if args.cmd == "lookup" and not Path(str(cfg_path)).expanduser().is_file():
            # SkillDir-custom aware: RuntimeDataDir defaults to the sibling of SkillDir.
            cfg = {"outputDir": str(Path(__file__).resolve().parent.parent.parent / ".xyocr-data" / "objects")}
        else:
            cfg = load_config(cfg_path)
        if args.cmd == "lookup" and getattr(args, "output_dir", None):
            cfg["outputDir"] = str(Path(args.output_dir).expanduser())
        if args.cmd == "lookup":
            out = cmd_lookup(cfg, args)
            if getattr(args, "show_review", False) and out.get("cache_hit"):
                review_text = cached_review_text(read_json(out["saved_to"]), out.get("merge_cache"))
                if getattr(args, "env_check", False):
                    try:
                        from readiness import quick_readiness
                        q = quick_readiness(cfg)
                        out["env_ready"] = bool(q.get("envReady"))
                        out["ocr_ready"] = bool(q.get("imageReady"))
                        out["pdf_ready"] = bool(q.get("pdfReady"))
                        out["missing_modules"] = q.get("missingModules") or []
                        out["missing_models"] = q.get("missingModels") or []
                    except Exception as exc:
                        out["env_ready"] = None
                        out["env_check_error"] = type(exc).__name__ + ": " + str(exc)
                review_out = getattr(args, "review_out", None)
                if not review_out:
                    print(review_text)
                    if out.get("env_ready") is False:
                        # Machine-readable footer for the Skill: do not send this line to
                        # the user; start the background install and then show the table.
                        print()
                        print("XYOCR_ENV_NOT_READY: " + json.dumps(
                            {"missing_modules": out.get("missing_modules") or [],
                             "missing_models": out.get("missing_models") or []}, ensure_ascii=False))
                    return 0
                # WorkBuddy's PowerShell tool collapses blank lines in stdout, which
                # destroys Markdown tables.  Write exact text to UTF-8 and let the
                # caller cat it with Bash; the JSON response only carries the path.
                rp = Path(review_out).expanduser()
                rp.parent.mkdir(parents=True, exist_ok=True)
                rp.write_text(review_text + "\n", encoding="utf-8", newline="\n")
                out["review_path"] = str(rp.resolve())
        elif args.cmd in ("prepare", "start"):
            out = cmd_prepare(cfg, args)
            if getattr(args, "show_review", False) and out.get("cache_hit"):
                print(cached_review_text(read_json(out["saved_to"]), out.get("merge_cache")))
                return 0
            if getattr(args, "vision_first", False) and not out.get("cache_hit"):
                out["vision_first"] = True
            if out.get("ok") and not out.get("cache_hit"):
                try:
                    from readiness import probe_readiness
                    r = probe_readiness(cfg)
                    out["ocr_ready"] = bool(r.get("imageReady"))
                    if not out["ocr_ready"]:
                        out["missing_models"] = r.get("missingModels") or []
                        out["missing_modules"] = [k for k, v in (r.get("modules") or {}).items() if not v]
                except Exception:
                    out["ocr_ready"] = None
        elif args.cmd == "status": out = cmd_status(cfg, args)
        elif args.cmd == "wait": out = cmd_wait(cfg, args)
        elif args.cmd == "cancel": out = cmd_cancel(cfg, args)
        elif args.cmd == "pages": out = cmd_pages(cfg, args)
        elif args.cmd == "vision-request": out = cmd_vision_request(cfg, args)
        elif args.cmd == "run": out = cmd_run(cfg, args)
        elif args.cmd == "launch": out = cmd_launch(cfg, args)
        elif args.cmd == "wait-trusted": out = cmd_wait_trusted(cfg, args)
        elif args.cmd == "stop-vision": out = cmd_stop_vision(cfg, args)
        elif args.cmd == "tokens": out = cmd_tokens(cfg, args)
        elif args.cmd == "autoread": out = cmd_autoread(cfg, args)
        elif args.cmd == "rotate-retry": out = cmd_rotate_retry(cfg, args)
        elif args.cmd == "_worker": return _worker(cfg, args)
        else: raise ValueError("unknown command")
    except Exception as exc:
        out = {"ok": False, "error": type(exc).__name__ + ": " + str(exc)}
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
