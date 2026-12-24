#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Wait (bounded) until OCR evidence, a vision reading, or a vision-unavailable signal is ready."""
from __future__ import annotations
import argparse
import json
import sys
import time
from pathlib import Path

from path_util import atomic_write_json, now_iso


def _autoread_ready(state):
    """True if the deterministic auto reading of this evidence is review-ready."""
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
    # No evidence file and no recorded flag (legacy state): keep the old semantics.
    return None


def _viewed_image_paths(reading, job_dir):
    """Existing image paths the viewimage subagent reported using."""
    if not isinstance(reading, dict):
        return []
    raw = reading.get('viewed_images') or []
    if isinstance(raw, (str, dict)):
        raw = [raw]
    out = []
    for item in raw:
        p = item.get('path') if isinstance(item, dict) else str(item)
        if p and Path(p).is_file() and p not in out:
            out.append(p)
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


def watch(cfg, job_id, timeout_ms=3000, vision_reading=None, poll=0.1):
    job_dir = Path(cfg["outputDir"]) / "jobs" / str(job_id)
    state_path = job_dir / "state.json"
    vr = Path(vision_reading) if vision_reading else (job_dir / "vision" / "reading.json")
    unavailable = job_dir / "vision" / "unavailable.json"
    stopfile = job_dir / "vision" / "stop.json"
    deadline = time.time() + max(0.0, float(timeout_ms) / 1000.0)
    auto_cache = {}
    while True:
        state = None
        try:
            state = json.loads(state_path.read_text(encoding="utf-8-sig"))
        except Exception:
            state = None
        st = (state or {}).get("state")
        ocr_ready = st == "evidence_ready"
        vision_file_active = vr.is_file() and not stopfile.is_file()
        vision_trusted = None
        vision_uncertain = False
        reading = None
        if vision_file_active:
            try:
                reading = json.loads(vr.read_text(encoding="utf-8-sig"))
                vision_trusted = reading.get("trusted") if isinstance(reading, dict) else None
            except Exception:
                vision_trusted = None
            # If the first-pass OCR failed but its own auto-rotation/upscale
            # later became trustworthy, prefer that OCR result immediately and
            # let the normal ocr_ready path write vision/stop.json.  Do not
            # return vision_ready merely because the reading file exists.
            if (vision_trusted is True and ocr_ready
                    and (state or {}).get("autoread_ready") is True
                    and ((state or {}).get("evidence_issue_count") or 0) == 0):
                vision_trusted = False
            if vision_trusted is True:
                ocr_cancelled_now = False
                ocr_retrying = bool(ocr_ready and (state or {}).get("auto_retry_done") is False)
                if not ocr_ready or ocr_retrying:
                    # A trusted vision reading wins immediately.  In the new
                    # early-vision gate OCR state is already 'evidence_ready'
                    # while its auto-retry worker is still running; cancel it
                    # here just as we cancel a still-running first OCR pass.
                    try:
                        from types import SimpleNamespace
                        import ocr_job
                        cancel_out = ocr_job.cmd_cancel(cfg, SimpleNamespace(job_id=job_id))
                        ocr_cancelled_now = bool(cancel_out.get("cancelled"))
                    except Exception:
                        ocr_cancelled_now = False
                    try:
                        state = json.loads(state_path.read_text(encoding="utf-8-sig"))
                        st = (state or {}).get("state")
                        ocr_ready = st == "evidence_ready"
                        if not ocr_ready:
                            state["winner"] = "vision"
                            state["vision_won_at"] = now_iso()
                            atomic_write_json(state_path, state)
                    except Exception:
                        pass
                return {"ok": True, "event": "vision_ready", "job_id": job_id,
                        "state": st, "vision_reading": str(vr),
                        "vision_trusted": True, "ocr_ready": ocr_ready,
                        "ocr_cancelled": ocr_cancelled_now,
                        "evidence_issue_count": (state or {}).get("evidence_issue_count"),
                        "evidence_json": (state or {}).get("evidence_json"),
                        "timed_out": False, "winner": "vision",
                        "viewed_images": _viewed_image_paths(reading, job_dir)}
            vision_uncertain = True
        if unavailable.is_file() and not vr.is_file():
            try:
                info = json.loads(unavailable.read_text(encoding="utf-8-sig"))
            except Exception:
                info = {}
            return {"ok": True, "event": "vision_unavailable", "job_id": job_id,
                    "state": st, "reason": (info or {}).get("reason") or "vision agent reported unavailable",
                    "scope": (info or {}).get("scope") or "subagent",
                    "ocr_ready": ocr_ready, "evidence_issue_count": (state or {}).get("evidence_issue_count"),
                    "evidence_json": (state or {}).get("evidence_json"),
                    "timed_out": False}
        if ocr_ready:
            issue_count = (state or {}).get("evidence_issue_count")
            blocking_count = (state or {}).get("evidence_blocking_issue_count") or 0
            clean = issue_count == 0
            auto_ready = None
            if clean:
                akey = ((state or {}).get("evidence_json"), (state or {}).get("tokens_count"))
                if akey not in auto_cache:
                    auto_cache[akey] = _autoread_ready(state)
                auto_ready = auto_cache[akey]
            # evidence_issue_count==0 alone is not enough: rotated tables can have
            # confident but garbled tokens (autoread fails).  Only auto-stop the
            # vision subagent when the deterministic auto reading is actually ready.
            ocr_wins = clean and auto_ready is not False
            stopped_now = False
            if ocr_wins and not stopfile.is_file():
                # Clean OCR evidence is the winner: immediately signal the slow vision
                # subagent to stop (it checks vision/stop.json after each page).
                try:
                    atomic_write_json(stopfile, {"status": "stopped", "reason": "ocr_ready_clean", "at": now_iso()})
                    state["winner"] = "ocr_text"
                    state["vision_stopped_at"] = now_iso()
                    atomic_write_json(state_path, state)
                    stopped_now = True
                    vision_file_active = False
                    vision_uncertain = False
                except Exception:
                    pass
            common = {"ok": True, "job_id": job_id, "state": st, "ocr_ready": True,
                      "vision_reading": str(vr) if vision_file_active else None,
                      "vision_uncertain": bool(vision_uncertain), "vision_trusted": vision_trusted,
                      "evidence_json": (state or {}).get("evidence_json"),
                      "tokens_count": (state or {}).get("tokens_count"),
                      "evidence_issue_count": issue_count,
                      "evidence_blocking_issue_count": blocking_count,
                      "autoread_ready": auto_ready,
                      "winner": (state or {}).get("winner") or ("ocr_text" if ocr_wins else None),
                      "loser_stopped": bool(stopped_now or stopfile.is_file() or (state or {}).get("winner") == "ocr_text"),
                      "vision_stopped": bool(stopfile.is_file()),
                      "stop_signal_now": bool(stopped_now)}
            if vision_file_active:
                common["viewed_images"] = _viewed_image_paths(reading, job_dir)
            if ocr_wins:
                common.update({"event": "ocr_ready", "timed_out": False})
                return common
            # OCR evidence has issues: it is NOT a winner. Keep waiting for the vision
            # subagent (or its unavailable signal) until the bounded timeout.
            if vision_uncertain:
                # The vision subagent returned a reading but marked it untrusted too.
                common.update({"event": "ocr_ready", "timed_out": False,
                               "needs_main_vision": True})
                return common
            if time.time() >= deadline:
                # A timeout is NOT permission for the main agent to ViewImage:
                # the Viewimage subagent has not reported an uncertainty yet.
                common.update({"event": "timeout", "timed_out": True, "needs_main_vision": False})
                return common
            time.sleep(poll)
            continue
        if st in ("failed", "cancelled"):
            return {"ok": False, "event": st, "job_id": job_id, "state": st,
                    "error": (state or {}).get("error"), "timed_out": False}
        if time.time() >= deadline:
            return {"ok": True, "event": "timeout", "job_id": job_id, "state": st or "pending",
                    "ocr_ready": ocr_ready, "vision_reading": str(vr) if vision_file_active else None,
                    "vision_uncertain": bool(vision_uncertain), "vision_trusted": vision_trusted,
                    "evidence_json": (state or {}).get("evidence_json"), "timed_out": True,
                    "evidence_issue_count": (state or {}).get("evidence_issue_count")}
        time.sleep(poll)


def main(argv=None):
    try: sys.stdout.reconfigure(encoding="utf-8")
    except Exception: pass
    ap = argparse.ArgumentParser(description="Bounded race wait: OCR evidence vs vision reading")
    ap.add_argument("--job", required=True)
    ap.add_argument("--config", default=None)
    ap.add_argument("--vision-reading", default=None)
    ap.add_argument("--timeout-ms", type=int, default=3000)
    args = ap.parse_args(argv)
    try:
        from service_ctl import load_config, default_config_path
        cfg = load_config(args.config or default_config_path())
        out = watch(cfg, args.job, args.timeout_ms, args.vision_reading)
    except Exception as exc:
        out = {"ok": False, "event": "error", "error": type(exc).__name__ + ": " + str(exc)}
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
