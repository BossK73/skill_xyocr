#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline tests for ocr_job/race_wait protocols (prepare/run split, cancel, vision prompt, tokens, cache)."""
from __future__ import annotations
import json
import subprocess
import sys
import os
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

os.environ["XYOCR_NO_DEEP_ACCORE_SCAN"] = "1"
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import xyocr_test_temp  # build-stage Windows temp-dir fix (not shipped)
import ocr_job
import batch_job
import race_wait
from ocr_contract import READING_SCHEMA, READING_SCHEMA_VERSION
from reading_submit import submit_to_outputs


def _cfg(td):
    return {"outputDir": str(td), "logDir": str(td / "logs"), "installRoot": str(td),
            "_configPath": str(td / "config.json"), "ocrDpi": 200, "ocrVersion": "PP-OCRv6",
            "ocrDetModel": "PP-OCRv6_det_small", "ocrRecModel": "PP-OCRv6_rec_small",
            "ocrDetLimitSideLen": 960, "ocrDetLimitType": "max", "ocrRecBatchSize": 16,
             "ocrEngineVersion": "5.0.0a18"}


def _viewed_image(job_dir, name='viewed-001.png'):
    from PIL import Image
    p = Path(job_dir) / name
    p.parent.mkdir(parents=True, exist_ok=True)
    Image.new('RGB', (24, 24), 'white').save(p)
    return str(p.resolve())


def _vision_reading(job_dir, sha, trusted=True, viewed_images=True, certainty='high'):
    pts = []
    for i, (x, y) in enumerate([(0, 0), (0, 10), (10, 10), (10, 0)], 1):
        pts.append({'order': i, 'point_id': 'A%d' % i, 'x': x, 'y': y, 'page': 0,
                    'source': 'vision', 'certainty': certainty, 'evidence_refs': ['page-001'], 'notes': ''})
    r = {'schema': READING_SCHEMA, 'input_sha256': sha, 'source': 'vision', 'trusted': trusted,
         'parcels': [{'id': 'parcel_01', 'name': 'A', 'page': 0, 'points': pts}], 'issues': []}
    if viewed_images is True:
        r['viewed_images'] = [_viewed_image(job_dir)]
    elif viewed_images is not None:
        r['viewed_images'] = viewed_images
    return r


def _write_vision(job_dir, sha, **kw):
    vdir = Path(job_dir) / 'vision'
    vdir.mkdir(parents=True, exist_ok=True)
    r = _vision_reading(job_dir, sha, **kw)
    (vdir / 'reading.json').write_text(json.dumps(r, ensure_ascii=False), encoding='utf-8')
    return r


def test_race_wait(td):
    cfg = _cfg(td)
    sha = "a" * 64
    job_id = "J-test-race"
    jd = Path(cfg["outputDir"]) / "jobs" / job_id
    jd.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd, {"job_id": job_id, "state": "ocr", "input_sha256": sha,
                              "evidence_json": str(jd / "evidence.json")})
    r = race_wait.watch(cfg, job_id, timeout_ms=200)
    assert r["event"] == "timeout" and r["timed_out"] is True, r
    assert r.get("needs_main_vision") is False, r
    _write_vision(jd, sha)
    r = race_wait.watch(cfg, job_id, timeout_ms=100)
    assert r["event"] == "vision_ready" and r["vision_trusted"] is True and r["ocr_ready"] is False, r
    assert r.get("viewed_images") and all(Path(p).is_file() for p in r["viewed_images"]), r
    # Even with ready evidence, a legacy state without autoread_ready:true is
    # not an OCR winner; the separately validated vision reading still wins.
    ocr_job._write_state(jd, {"job_id": job_id, "state": "evidence_ready", "input_sha256": sha,
                              "evidence_json": str(jd / "evidence.json"), "tokens_count": 3,
                              "evidence_issue_count": 0, "evidence_blocking_issue_count": 0})
    r = race_wait.watch(cfg, job_id, timeout_ms=100)
    assert r["event"] == "vision_ready" and r["ocr_ready"] is True, r
    # An explicitly untrusted vision reading cannot beat a clean OCR result that
    # is marked autoread_ready:true; OCR wins and writes the stop marker.
    _write_vision(jd, sha, trusted=False)
    ocr_job._write_state(jd, {"job_id": job_id, "state": "evidence_ready", "input_sha256": sha,
                              "evidence_json": str(jd / "evidence.json"), "tokens_count": 3,
                              "evidence_issue_count": 0, "evidence_blocking_issue_count": 0,
                              "autoread_ready": True, "auto_retry_done": True})
    r = race_wait.watch(cfg, job_id, timeout_ms=100)
    assert r["event"] == "ocr_ready" and r["loser_stopped"] is True and r["evidence_issue_count"] == 0, r
    # A late trusted reading after stop is ignored.
    _write_vision(jd, sha, trusted=True)
    r = race_wait.watch(cfg, job_id, timeout_ms=100)
    assert r["event"] == "ocr_ready" and r.get("vision_reading") is None, r
    (jd / "vision" / "reading.json").unlink()
    (jd / "vision" / "stop.json").unlink()
    ocr_job._write_state(jd, {"job_id": job_id, "state": "ocr", "input_sha256": sha,
                              "evidence_json": str(jd / "evidence.json")})
    (jd / "vision" / "unavailable.json").write_text(json.dumps({"reason": "view tool missing"}), encoding="utf-8")
    r = race_wait.watch(cfg, job_id, timeout_ms=100)
    assert r["event"] == "vision_unavailable" and r["reason"] == "view tool missing" and r["ocr_ready"] is False, r
    (jd / "vision" / "unavailable.json").unlink()
    r = race_wait.watch(cfg, job_id, timeout_ms=100)
    assert r["event"] == "timeout" and r["timed_out"] is True and r.get("needs_main_vision") is False, r
    ocr_job._write_state(jd, {"job_id": job_id, "state": "failed", "error": "boom"})
    r = race_wait.watch(cfg, job_id, timeout_ms=100)
    assert r["event"] == "failed" and r["ok"] is False, r
    print("PASS race_wait: timeout, validated vision_ready, strict OCR gate, stop file, unavailable, failed")



def test_auto_discard(td):
    cfg = _cfg(td)
    job_id = "J-test-autostop"
    jd = Path(cfg["outputDir"]) / "jobs" / job_id
    jd.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd, {"job_id": job_id, "state": "evidence_ready", "input_sha256": "e" * 64,
                              "evidence_json": str(jd / "evidence.json"), "tokens_count": 5,
                              "evidence_issue_count": 0, "evidence_blocking_issue_count": 0,
                              "autoread_ready": True, "auto_retry_done": True})
    r = race_wait.watch(cfg, job_id, timeout_ms=100)
    assert r["event"] == "ocr_ready" and r["loser_stopped"] is True and r["vision_stopped"] is True, r
    assert r["evidence_issue_count"] == 0 and r["winner"] == "ocr_text", r
    assert (jd / "vision" / "stop.json").is_file(), "race_wait must write vision stop marker immediately"
    st = json.loads((jd / "state.json").read_text(encoding="utf-8"))
    assert st["winner"] == "ocr_text" and st.get("vision_stopped_at")
    # A late trusted reading after stop must not win.
    _write_vision(jd, "e" * 64)
    r = race_wait.watch(cfg, job_id, timeout_ms=100)
    assert r["event"] == "ocr_ready" and r["vision_reading"] is None, r
    # Evidence with issues does NOT auto-discard the other path.
    job2 = "J-test-issues"
    jd2 = Path(cfg["outputDir"]) / "jobs" / job2
    jd2.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd2, {"job_id": job2, "state": "evidence_ready", "input_sha256": "f" * 64,
                               "evidence_json": str(jd2 / "evidence.json"), "tokens_count": 5,
                               "evidence_issue_count": 1, "evidence_blocking_issue_count": 0,
                               "autoread_ready": False, "auto_retry_done": True})
    r = race_wait.watch(cfg, job2, timeout_ms=100)
    assert r["event"] == "timeout" and r["ocr_ready"] is True and r["evidence_issue_count"] == 1 and r["needs_main_vision"] is False, r
    assert r["loser_stopped"] is False and r["vision_stopped"] is False, r
    assert not (jd2 / "vision" / "stop.json").exists(), "OCR with issues must wait for vision, not stop it"
    # When vision returns trusted, race_wait surfaces it (main still reviews both).
    _write_vision(jd2, "f" * 64)
    r = race_wait.watch(cfg, job2, timeout_ms=100)
    assert r["event"] == "vision_ready" and r["ocr_ready"] is True, r
    # Vision also untrusted -> still doubtful -> main agent may now use ViewImage.
    _write_vision(jd2, "f" * 64, trusted=False)
    r = race_wait.watch(cfg, job2, timeout_ms=100)
    assert r["event"] == "both_untrusted" and r["vision_uncertain"] is True and r["needs_main_vision"] is True, r
    assert r["vision_trusted"] is False and r["auto_retry_done"] is True, r
    assert r["viewed_images"] and all(Path(p).is_file() for p in r["viewed_images"]), r
    assert not (jd2 / "vision" / "stop.json").exists()
    # Missing/None autoread_ready with no evidence is unknown: NEVER a winner.
    job3 = "J-test-autostop-unknown"
    jd3 = Path(cfg["outputDir"]) / "jobs" / job3
    jd3.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd3, {"job_id": job3, "state": "evidence_ready", "input_sha256": "9" * 64,
                                "evidence_json": str(jd3 / "missing-evidence.json"), "tokens_count": 5,
                                "evidence_issue_count": 0, "evidence_blocking_issue_count": 0})
    r = race_wait.watch(cfg, job3, timeout_ms=80)
    assert r["event"] == "timeout" and r["needs_main_vision"] is False, r
    assert not (jd3 / "vision" / "stop.json").exists(), "unknown autoread_ready must not stop vision"
    assert not json.loads((jd3 / "state.json").read_text(encoding="utf-8")).get("winner")
    print("PASS race_wait auto-discard: clean OCR immediately wins; OCR-with-issues waits for vision; both uncertain -> main ViewImage allowed")

def test_vision_first(td):
    """Vision faster: trusted -> auto-cancel OCR immediately; untrusted -> wait for OCR review."""
    cfg = _cfg(td)
    job_id = "J-test-vfirst-trusted"
    jd = Path(cfg["outputDir"]) / "jobs" / job_id
    jd.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd, {"job_id": job_id, "state": "ocr", "input_sha256": "a" * 64,
                              "evidence_json": str(jd / "evidence.json")})
    _write_vision(jd, "a" * 64)
    started = time.time()
    r = race_wait.watch(cfg, job_id, timeout_ms=1000)
    assert time.time() - started < 0.8, "trusted vision must win immediately, not wait for timeout"
    assert r["event"] == "vision_ready" and r["vision_trusted"] is True and r["ocr_ready"] is False, r
    assert r["winner"] == "vision" and r["ocr_cancelled"] is True, r
    st = json.loads((jd / "state.json").read_text(encoding="utf-8"))
    assert st["state"] == "cancelled" and st.get("winner") == "vision" and st.get("vision_won_at"), st
    assert not (jd / "vision" / "stop.json").exists(), "vision win must not signal vision to stop"
    print("PASS vision-first trusted: race_wait auto-cancels the slower OCR and marks winner=vision")

    # The vision-only reading must be submit-ready without OCR evidence after the cancel.
    pts = [{"order": 1, "point_id": "A1", "x": 0, "y": 0, "page": 0, "source": "vision",
            "certainty": "high", "evidence_refs": ["page-001"], "notes": ""},
           {"order": 2, "point_id": "A2", "x": 0, "y": 10, "page": 0, "source": "vision",
            "certainty": "high", "evidence_refs": ["page-001"], "notes": ""},
           {"order": 3, "point_id": "A3", "x": 10, "y": 10, "page": 0, "source": "vision",
            "certainty": "high", "evidence_refs": ["page-001"], "notes": ""},
           {"order": 4, "point_id": "A4", "x": 10, "y": 0, "page": 0, "source": "vision",
            "certainty": "high", "evidence_refs": ["page-001"], "notes": ""}]
    vr = {"schema": READING_SCHEMA, "input_sha256": "a" * 64, "source": "vision", "trusted": True,
          "parcels": [{"id": "parcel_01", "name": "A", "page": 0, "points": pts}], "issues": []}
    dest, vdoc = submit_to_outputs(vr, None, output_dir=td / "objects-vfirst", cfg=cfg)
    assert vdoc["review_state"]["status"] == "ready" and vdoc["source"] == "vision", vdoc["review_state"]
    assert Path(dest).is_file()
    print("PASS vision-first trusted: vision-only reading submits ready without OCR evidence")

    job2 = "J-test-vfirst-uncertain"
    jd2 = Path(cfg["outputDir"]) / "jobs" / job2
    jd2.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd2, {"job_id": job2, "state": "ocr", "input_sha256": "b" * 64,
                               "evidence_json": str(jd2 / "evidence.json")})
    _write_vision(jd2, "b" * 64, trusted=False)
    r = race_wait.watch(cfg, job2, timeout_ms=80)
    assert r["event"] == "both_untrusted" and r["vision_uncertain"] is True and r["vision_trusted"] is False, r
    assert r["needs_main_vision"] is True and r["ocr_state"] == "ocr", r
    st2 = json.loads((jd2 / "state.json").read_text(encoding="utf-8"))
    assert st2["state"] == "ocr" and not st2.get("winner"), "untrusted vision must NOT cancel OCR"
    # The OCR path reaches clean evidence -> OCR now wins and stops the vision subagent.
    ocr_job._write_state(jd2, {"job_id": job2, "state": "evidence_ready", "input_sha256": "b" * 64,
                               "evidence_json": str(jd2 / "evidence.json"), "tokens_count": 5,
                               "evidence_issue_count": 0, "evidence_blocking_issue_count": 0,
                               "autoread_ready": True, "auto_retry_done": True})
    r = race_wait.watch(cfg, job2, timeout_ms=200)
    assert r["event"] == "ocr_ready" and r["loser_stopped"] is True and r["evidence_issue_count"] == 0, r
    assert (jd2 / "vision" / "stop.json").is_file()
    print("PASS vision-first untrusted: OCR is kept running, then wins on clean evidence")

def test_cancel(td):
    """Real `ocr_job.py run <job_id>` worker (stub OCR) must be cancellable."""
    from PIL import Image
    import io, hashlib
    cfg = _cfg(td)
    cfg_path = Path(cfg['_configPath'])
    cfg_path.write_text(json.dumps({k: v for k, v in cfg.items() if k != '_configPath'}), encoding='utf-8')
    img = Image.new('RGB', (16, 16), 'white')
    buf = io.BytesIO(); img.save(buf, format='PNG'); data = buf.getvalue()
    inp = Path(td) / 'slow.png'; inp.write_bytes(data)
    cfg['firstRunState'] = {'accoreConsoleState': 'not_found'}
    prep = ocr_job.cmd_prepare(cfg, SimpleNamespace(file=str(inp), type=None, page=None, force=False))
    assert prep.get('ok') and prep.get('job_id'), prep
    job_id = prep['job_id']; jd = Path(prep['job_dir'])
    # sitecustomize makes the real subprocess OCR stub sleep long enough to cancel.
    stubdir = Path(td) / 'ocrstub'; stubdir.mkdir(exist_ok=True)
    (stubdir / 'sitecustomize.py').write_text(
        'import time\nimport ocr_evidence\ndef _slow(cfg, image, page):\n'
        '    time.sleep(30)\n'
        "    return [{'page': page, 'text': 'A1 1.0 2.0', 'confidence': 0.99, 'bbox': [0,0,10,10]}]\n"
        'ocr_evidence.extract_page_tokens = _slow\n', encoding='utf-8')
    env = os.environ.copy()
    env['PYTHONPATH'] = str(stubdir) + os.pathsep + str(HERE) + os.pathsep + env.get('PYTHONPATH', '')
    proc = subprocess.Popen([sys.executable, str(HERE / 'ocr_job.py'), 'run', job_id, '--config', str(cfg_path)],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    import psutil
    try:
        deadline = time.time() + 20
        seen = None
        while time.time() < deadline:
            seen = json.loads((jd / 'state.json').read_text(encoding='utf-8'))
            if seen.get('state') == 'ocr':
                break
            time.sleep(0.1)
        assert seen and seen.get('state') == 'ocr', seen
        out = ocr_job.cmd_cancel(cfg, SimpleNamespace(job_id=job_id))
        assert out.get('cancelled') is True and out.get('killed') is True, out
        proc.wait(timeout=10)
        try: proc.communicate(timeout=5)
        except Exception: pass
        s = json.loads((jd / 'state.json').read_text(encoding='utf-8'))
        assert s['state'] == 'cancelled' and s['cancel_requested'] is True, s
        assert proc.poll() is not None
        out2 = ocr_job.cmd_cancel(cfg, SimpleNamespace(job_id=job_id))
        assert out2.get('already_terminal') is True

        # A pid whose command line is NOT the real run <job_id> worker must not be killed
        # and cancel must not claim success.
        job2 = 'J-test-cancel-foreign'
        jd2 = Path(cfg['outputDir']) / 'jobs' / job2
        jd2.mkdir(parents=True, exist_ok=True)
        foreign = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)', str(jd2)])
        try:
            ocr_job._write_state(jd2, {'job_id': job2, 'state': 'ocr', 'input_sha256': 'b' * 64,
                                       'pid': foreign.pid,
                                       'create_time': psutil.Process(foreign.pid).create_time()})
            out3 = ocr_job.cmd_cancel(cfg, SimpleNamespace(job_id=job2))
            assert out3.get('cancelled') is False and out3.get('ok') is False, out3
            assert foreign.poll() is None, 'foreign process must not be killed'
            s2 = json.loads((jd2 / 'state.json').read_text(encoding='utf-8'))
            assert s2.get('state') != 'cancelled', s2
        finally:
            if foreign.poll() is None:
                foreign.kill()
                foreign.wait(timeout=5)
    finally:
        if proc.poll() is None:
            proc.kill(); proc.wait(timeout=5)
    print('PASS ocr_job cancel: real run <job_id> worker killed + cancelled; foreign pid not killed, no false success')


def test_vision_request(td):
    cfg = _cfg(td)
    job_id = "J-test-vision"
    jd = Path(cfg["outputDir"]) / "jobs" / job_id
    jd.mkdir(parents=True, exist_ok=True)
    img = jd / "page-001.png"; img.write_bytes(b"not really an image")
    ocr_job._write_state(jd, {"job_id": job_id, "state": "ocr", "input_sha256": "c" * 64,
                              "scope_key": "full", "filename": "x.pdf", "artifact_base": "abc",
                              "pages": [{"page": 0, "image": str(img), "width": 10, "height": 10}],
                              "evidence_json": str(jd / "evidence.json"), "selected_pages": []})
    out = ocr_job.cmd_vision_request(cfg, SimpleNamespace(job_id=job_id, timeout_ms=100))
    assert out.get("ok") is True, out
    assert Path(out["request_path"]).is_file() and Path(out["reading_path"]).parent.name == "vision"
    assert "prompt" not in out, "main-agent output stays compact; instructions live in request.json"
    assert "agent_prompt" not in out and out["request_path"].endswith("request.json")
    assert "你是 xyocr 视觉读数子代理" not in json.dumps(out, ensure_ascii=False)
    req = json.loads(Path(out["request_path"]).read_text(encoding="utf-8"))
    assert req.get("instructions_path") and Path(req["instructions_path"]).is_file()
    instr = Path(req["instructions_path"]).read_text(encoding="utf-8")
    assert "instruction" in req["instructions"].lower()
    assert str(img) in instr and "ViewImage" in instr and "禁止" in instr
    assert out["unavailable_path"] in instr and out["unavailable_path"].endswith("unavailable.json")
    assert out["unavailable_path"] == req["unavailable_path"] and req["stop_path"].endswith("stop.json")
    assert "trusted" in instr and "不要等 OCR 结果" in instr and "VISION_UNAVAILABLE" in instr
    assert "input_sha256=" not in instr or "c" * 64 in instr
    assert "\n" in instr and len(instr) > 500
    p = ocr_job.cmd_pages(cfg, SimpleNamespace(job_id=job_id, timeout_ms=100))
    assert p["ok"] and p["pages"][0]["page"] == 0
    # vision_unavailable protocol is visible to race_wait immediately
    Path(out["unavailable_path"]).write_text(json.dumps({"reason": "no vision"}), encoding="utf-8")
    r = race_wait.watch(cfg, job_id, timeout_ms=100)
    assert r["event"] == "vision_unavailable", r
    print("PASS vision request: readable instructions.md, prompt-free compact output, unavailable signal")


def test_tokens_and_stop_vision(td):
    cfg = _cfg(td)
    job_id = "J-test-tokens"
    jd = Path(cfg["outputDir"]) / "jobs" / job_id
    jd.mkdir(parents=True, exist_ok=True)
    evp = jd / "evidence.json"
    evp.write_text(json.dumps({"input_sha256": "d" * 64, "file": "x.png",
                               "pages": [{"page": 0, "image": "p1.png"}],
                               "tokens": [{"id": "ocr:t0001", "page": 0, "text": "A1 1.0 2.0", "confidence": 0.987, "bbox": [1, 2, 3, 4]},
                                          {"id": "ocr:t0002", "page": 0, "text": "A2", "confidence": 0.5, "bbox": [5, 6, 7, 8]}]}),
                      encoding="utf-8")
    ocr_job._write_state(jd, {"job_id": job_id, "state": "evidence_ready", "evidence_json": str(evp),
                              "input_sha256": "d" * 64, "artifact_base": "base"})
    tok = ocr_job.cmd_tokens(cfg, SimpleNamespace(job_id=job_id, page=None, bbox=False))
    assert tok["ok"] and tok["tokens_count"] == 2 and tok["tokens"][0].startswith("ocr:t0001|p0|A1 1.0 2.0|0.99"), tok
    assert "bbox" not in tok["tokens"][0]
    tok2 = ocr_job.cmd_tokens(cfg, SimpleNamespace(job_id=job_id, page=0, bbox=True))
    assert "bbox=1.0,2.0,3.0,4.0" in tok2["tokens"][0]
    stop = ocr_job.cmd_stop_vision(cfg, SimpleNamespace(job_id=job_id, reason="ocr_won"))
    assert stop["ok"] and Path(stop["stop_path"]).is_file()
    st = json.loads((jd / "state.json").read_text(encoding="utf-8"))
    assert st["winner"] == "ocr_text" and st["vision_stopped_at"]
    print("PASS compact tokens command + stop-vision stop marker")


def test_prepare_and_cache_hit(td):
    from PIL import Image
    import io, hashlib
    cfg = _cfg(td)
    img = Image.new("RGB", (16, 16), "white")
    buf = io.BytesIO(); img.save(buf, format="PNG"); data = buf.getvalue()
    inp = Path(td) / "a.png"; inp.write_bytes(data)
    sha = hashlib.sha256(data).hexdigest()
    meta = {"ocr_engine": "RapidOCRLite", "ocr_engine_version": "5.0.0a18", "ocr_version": "PP-OCRv6",
            "ocr_det_model": "PP-OCRv6_det_small", "ocr_rec_model": "PP-OCRv6_rec_small",
            "ocr_dpi": 200, "ocr_det_limit_side_len": 960, "ocr_det_limit_type": "max",
            "ocr_rec_batch_size": 16, "parser_version": READING_SCHEMA_VERSION, "selected_pages": []}
    ev = {"schema": "xyocr.evidence.v1", "input_sha256": sha, "file": "a.png", "pages": [], "tokens": [],
          "issues": [], "meta": meta}
    reading = {"schema": "xyocr.reading.v2", "input_sha256": sha, "source": "user",
               "parcels": [{"id": "parcel_01", "points": [
                   {"order": 1, "point_id": "A1", "x": 0, "y": 0, "page": 0},
                   {"order": 2, "point_id": "A2", "x": 0, "y": 10, "page": 0},
                   {"order": 3, "point_id": "A3", "x": 10, "y": 10, "page": 0}]}]}
    dest, doc = submit_to_outputs(reading, ev, output_dir=Path(td), cfg=cfg)
    out = ocr_job.cmd_prepare(cfg, SimpleNamespace(file=str(inp), type=None, page=None, force=False))
    assert out.get("cache_hit") is True, out
    assert out["saved_to"] == str(dest) and out["review_token"] == doc["review_token"]
    # A fresh input only creates a queued job state; it never spawns a subprocess itself.
    img2 = Image.new("RGB", (17, 17), "white")
    buf2 = io.BytesIO(); img2.save(buf2, format="PNG")
    inp2 = Path(td) / "b.png"; inp2.write_bytes(buf2.getvalue())
    prep = ocr_job.cmd_prepare(cfg, SimpleNamespace(file=str(inp2), type=None, page=None, force=False))
    assert prep.get("ok") and prep.get("prepared") is True, prep
    jd = Path(prep["job_dir"])
    st = json.loads((jd / "state.json").read_text(encoding="utf-8"))
    assert st["state"] == "queued" and st.get("pid") is None, st
    assert prep.get("prepared") is True and "next" not in prep
    assert prep.get("request_path") and prep.get("agent_name", "").startswith("xyocr-vision-"), prep
    assert "agent_prompt" not in prep, prep
    assert Path(prep["request_path"]).is_file(), "prepare must have written vision/request.json"
    req2 = json.loads(Path(prep["request_path"]).read_text(encoding="utf-8"))
    retry = req2.get("retry_images") or []
    assert retry and prep.get("retry_images_count") == len(retry), (prep.get("retry_images_count"), len(retry))
    assert {r["degrees"] for r in retry} >= {90, 180, 270}, retry
    assert any(r["scale"] == 2 for r in retry), "small page should have a 2x upscale candidate"
    assert any(r["scale"] == 2 and r["degrees"] in (90, 180, 270) for r in retry), "small page gets rotated + upscaled interpolation candidates"
    assert all(Path(r["path"]).is_file() for r in retry)
    instr2 = Path(req2["instructions_path"]).read_text(encoding="utf-8")
    assert "旋转" in instr2 and "可选" in instr2
    assert st.get("pages_prepared") is True and st.get("stage") == "pages_ready" and st.get("pages"), st
    assert "next" not in ocr_job._job_payload(st, jd)
    assert "next" not in race_wait.watch(cfg, prep["job_id"], timeout_ms=100)
    # The worker reuses the prepared pages instead of rendering them again; fake tokenizer here.
    import ocr_evidence
    oldextract = ocr_evidence.extract_page_tokens
    ocr_evidence.extract_page_tokens = lambda cfg, image, page: [{"page": page, "text": "A1 1.0 2.0", "confidence": 0.99, "bbox": [0, 0, 10, 10]}]
    try:
        runout = ocr_job.cmd_run(cfg, SimpleNamespace(job_id=prep["job_id"]))
    finally:
        ocr_evidence.extract_page_tokens = oldextract
    assert runout.get("ok") is True, runout
    st2 = json.loads((jd / "state.json").read_text(encoding="utf-8"))
    assert st2["state"] == "evidence_ready" and st2["tokens_count"] == 1, st2
    print("PASS ocr_job prepare: cache hit without job; queued + pages prewarmed + request written; worker reuses pages")


def test_prepare_show_review_cache_first(td):
    """prepare --show-review is the one-call cache-first front door.

    A hit must print the full review table + REVIEW_TOKEN immediately, without
    rendering pages, creating a job, or starting OCR.  A miss must keep the
    previous queued-job JSON contract.
    """
    import contextlib
    import hashlib
    import io
    import re
    from PIL import Image
    import service_ctl
    from review_result import build_markdown
    from review_state import refresh_review_state

    base = Path(td) / 'cache-first'; base.mkdir(exist_ok=True)
    cfg = _cfg(base)
    Path(cfg['outputDir']).mkdir(parents=True, exist_ok=True)

    img = Image.new('RGB', (19, 19), 'white')
    b = io.BytesIO(); img.save(b, format='PNG'); data = b.getvalue()
    inp = base / 'cached.png'; inp.write_bytes(data)
    sha = hashlib.sha256(data).hexdigest()
    meta = {'ocr_engine': 'RapidOCRLite', 'ocr_engine_version': '5.0.0a18',
            'ocr_version': 'PP-OCRv6', 'ocr_det_model': 'PP-OCRv6_det_small',
            'ocr_rec_model': 'PP-OCRv6_rec_small', 'ocr_dpi': 200,
            'ocr_det_limit_side_len': 960, 'ocr_det_limit_type': 'max',
            'ocr_rec_batch_size': 16, 'parser_version': READING_SCHEMA_VERSION,
            'selected_pages': []}
    ev = {'schema': 'xyocr.evidence.v1', 'input_sha256': sha, 'file': 'cached.png',
          'pages': [], 'tokens': [], 'issues': [], 'meta': meta}
    reading = {'schema': 'xyocr.reading.v2', 'input_sha256': sha, 'source': 'user',
               'parcels': [{'id': 'parcel_01', 'points': [
                   {'order': 1, 'point_id': 'A1', 'x': 0, 'y': 0, 'page': 0},
                   {'order': 2, 'point_id': 'A2', 'x': 0, 'y': 10, 'page': 0},
                   {'order': 3, 'point_id': 'A3', 'x': 10, 'y': 10, 'page': 0}]}]}
    _dest, doc = submit_to_outputs(reading, ev, output_dir=Path(cfg['outputDir']), cfg=cfg)
    jobs_dir = Path(cfg['outputDir']) / 'jobs'
    assert not jobs_dir.exists()

    def run_cli(argv):
        old_load = service_ctl.load_config
        service_ctl.load_config = lambda *_a, **_k: cfg
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                rc = ocr_job.main(argv)
        finally:
            service_ctl.load_config = old_load
        return rc, out.getvalue()

    import ocr_evidence
    old_render = ocr_evidence.render_pages
    def forbidden_render(*_a, **_k):
        raise AssertionError('cache hit must not render pages')
    ocr_evidence.render_pages = forbidden_render
    try:
        rc, text = run_cli(['prepare', str(inp), '--show-review', '--config', 'ignored'])
    finally:
        ocr_evidence.render_pages = old_render
    refresh_review_state(doc)
    expected = build_markdown(doc) + '\n\nREVIEW_TOKEN=' + doc['review_token'] + '\n'
    assert rc == 0 and text == expected, (rc, text[:500])
    assert 'job_id' not in text and not jobs_dir.exists(), 'cache hit is a review response, not a queued job'

    # A cache miss keeps the old prepare JSON contract; only hits replace JSON with the review text.
    img2 = Image.new('RGB', (20, 20), 'black')
    b2 = io.BytesIO(); img2.save(b2, format='PNG')
    inp2 = base / 'fresh.png'; inp2.write_bytes(b2.getvalue())
    rc2, text2 = run_cli(['prepare', str(inp2), '--show-review', '--vision-first', '--config', 'ignored'])
    miss = json.loads(text2)
    assert rc2 == 0 and miss.get('ok') and miss.get('prepared') is True and miss.get('job_id'), miss
    assert 'REVIEW_TOKEN=' not in text2 and not miss.get('cache_hit')
    assert Path(miss['job_dir']).is_dir()
    assert miss.get('vision_first') is True and miss.get('ocr_ready') is False, miss
    assert miss.get('missing_models') or miss.get('missing_modules'), 'readiness reason missing'

    # A forced refresh must bypass the hit path too.
    rc3, text3 = run_cli(['prepare', str(inp), '--force', '--show-review', '--config', 'ignored'])
    forced = json.loads(text3)
    assert rc3 == 0 and forced.get('prepared') is True and not forced.get('cache_hit'), forced
    assert 'REVIEW_TOKEN=' not in text3

    # Stdlib-only lookup (WorkBuddy Python): works without a config and with an explicit
    # outputDir for custom SkillDir/RuntimeDataDir.  A hit prints the same review text.
    rc4, text4 = run_cli(['lookup', str(inp), '--config', 'missing-cfg', '--output-dir', str(Path(cfg['outputDir'])), '--show-review'])
    assert rc4 == 0 and text4 == expected, (rc4, text4[:300])
    rc5, text5 = run_cli(['lookup', str(inp2), '--config', 'missing-cfg', '--output-dir', str(Path(cfg['outputDir']))])
    lo = json.loads(text5)
    assert rc5 == 0 and lo.get('ok') and lo.get('cache_hit') is False and lo.get('config_exists') is False, lo
    direct = ocr_job.cmd_lookup({'outputDir': str(Path(cfg['outputDir']))},
                                 SimpleNamespace(file=str(inp), page=None, force=False))
    assert direct.get('cache_hit') is True and direct.get('saved_to') == str(_dest), direct
    assert direct.get('hostProbeDone') is False, direct
    pcfg = dict(cfg); pcfg['firstRunState'] = {'hostProbeDone': True}
    assert ocr_job.cmd_lookup(pcfg, SimpleNamespace(file=str(inp), page=None, force=False)).get('hostProbeDone') is True

    # WorkBuddy's PowerShell tool drops blank lines from stdout.  A -ShowReview cache
    # hit therefore writes the exact UTF-8 review text and returns its path as JSON;
    # reading that file via Bash cat preserves the GFM table's required blank lines.
    review_file = base / 'review-out.md'
    rc4b, text4b = run_cli(['lookup', str(inp), '--config', 'missing-cfg', '--output-dir',
                            str(Path(cfg['outputDir'])), '--show-review', '--review-out', str(review_file)])
    routed = json.loads(text4b)
    assert rc4b == 0 and routed.get('cache_hit') is True and Path(routed['review_path']) == review_file.resolve(), routed
    routed_text = review_file.read_text(encoding='utf-8')
    assert routed_text == expected, (routed_text[:200], expected[:200])
    assert '## 识别结果（请确认后才可绘制）\n\n- 源文件:' in routed_text
    assert '坐标:None\n\n| order |' in routed_text

    # Cache hit + quick env check: an incomplete dependency set must produce an
    # actionable footer (start background install, still show the cached table).
    import readiness
    old_quick = readiness.quick_readiness
    try:
        readiness.quick_readiness = lambda c: {'envReady': False, 'imageReady': False, 'pdfReady': False,
                                                 'missingModules': ['pypdfium2'], 'missingModels': ['x.onnx']}
        rc4c, text4c = run_cli(['lookup', str(inp), '--config', 'missing-cfg', '--output-dir',
                                str(Path(cfg['outputDir'])), '--show-review', '--env-check'])
        assert rc4c == 0 and text4c.startswith(expected), (rc4c, text4c[:300])
        marker = json.loads(text4c.split('XYOCR_ENV_NOT_READY: ', 1)[1].strip())
        assert marker == {'missing_modules': ['pypdfium2'], 'missing_models': ['x.onnx']}, marker
        readiness.quick_readiness = lambda c: {'envReady': True, 'imageReady': True, 'pdfReady': True,
                                                 'missingModules': [], 'missingModels': []}
        rc4d, text4d = run_cli(['lookup', str(inp), '--config', 'missing-cfg', '--output-dir',
                                str(Path(cfg['outputDir'])), '--show-review', '--env-check'])
        assert rc4d == 0 and text4d == expected and 'XYOCR_ENV_NOT_READY' not in text4d
        readiness.quick_readiness = lambda c: {'envReady': False, 'imageReady': False, 'pdfReady': False,
                                                 'missingModules': ['numpy'], 'missingModels': []}
        env_json_path = base / 'review-out-env.md'
        rc4e, text4e = run_cli(['lookup', str(inp), '--config', 'missing-cfg', '--output-dir',
                                str(Path(cfg['outputDir'])), '--show-review', '--env-check',
                                '--review-out', str(env_json_path)])
        env_out = json.loads(text4e)
        assert rc4e == 0 and env_out.get('env_ready') is False and env_out.get('ocr_ready') is False, env_out
        assert env_out.get('missing_modules') == ['numpy'] and env_out.get('review_path')
        assert env_json_path.is_file() and 'XYOCR_ENV_NOT_READY' not in env_json_path.read_text(encoding='utf-8')
    finally:
        readiness.quick_readiness = old_quick

    # Skip sync flag must prevent the costly accoreconsole scan in the cold path.
    old_sync = service_ctl.sync_accoreconsole
    service_ctl.sync_accoreconsole = lambda *_a, **_k: (_ for _ in ()).throw(AssertionError('sync should be skipped'))
    try:
        rc6, text6 = run_cli(['prepare', str(inp), '--show-review', '--skip-accore-sync', '--config', 'ignored'])
    finally:
        service_ctl.sync_accoreconsole = old_sync
    assert rc6 == 0 and text6 == expected, (rc6, text6[:200])

    # The fast lookup above already missed for a new file.  prepare must accept that
    # known-miss result and NOT run a second result lookup (wasted time/tokens).
    old_lookup = ocr_job.lookup
    lookup_calls = []
    def spy_lookup(*a, **k):
        lookup_calls.append(1)
        return old_lookup(*a, **k)
    ocr_job.lookup = spy_lookup
    try:
        rc7, text7 = run_cli(['prepare', str(inp), '--show-review', '--skip-cache-lookup',
                              '--skip-accore-sync', '--config', 'ignored'])
    finally:
        ocr_job.lookup = old_lookup
    assert rc7 == 0 and lookup_calls == [], lookup_calls
    known_miss = json.loads(text7)
    assert known_miss.get('ok') is True and known_miss.get('job_id') and not known_miss.get('cache_hit'), known_miss
    assert '## 识别结果' not in text7

    # Contract guard: the skill must call the cache-first command and must not tell
    # the model to call review_result again after the one-call hit response.
    skill = (ROOT / 'docs' / 'SKILL.md').read_text(encoding='utf-8')
    compact = re.sub(r'\s+', '', skill)
    for token in ('--show-review', '查找缓存，若有命中直接引用', '结果缓存已命中',
                  '不调`review_result.py`', '不启动vision/OCR/子代理', 'cache_hit:true'):
        assert token in skill or token in compact, 'missing cache-first contract: ' + token
    assert '未命中缓存，准备识别' in skill
    assert '先查识别缓存（命中直接回表）' not in skill
    assert '准备页图并创建识别任务（缓存已查过）' not in skill
    # Descriptions are WorkBuddy UI labels only; keep them short and user-facing.
    assert '只写用户看得懂的一句白话' in skill
    assert 'review_result.py --input <saved_to>' in skill, 'batch cache-hit path must stay documented'
    for token in ('wb_cache_lookup.ps1', 'wb_cache_lookup.sh', 'workbuddy_python_not_found',
                  'vision_first', 'ocr_ready', 'BootstrapOnly', 'PowerShell 工具'):
        assert token in skill, 'missing cold-start contract: ' + token
    for token in ('review_path', '--review-out', 'PowerShell 工具会吞空行', 'cat "<review_path>"'):
        assert token in skill, 'missing review-file bridge contract: ' + token
    for token in ('XYOCR_ENV_NOT_READY', 'env_ready', 'missing_*', '--skip-cache-lookup', 'hostProbeDone'):
        assert token in skill, 'missing cache-hit env-check contract: ' + token
    assert 'powershell.exe -NoProfile' not in skill, 'WorkBuddy rejects powershell.exe launched from Bash'
    assert 'allowed-tools:' in skill and 'PowerShell' in skill.split('allowed-tools:', 1)[1].splitlines()[0]
    # 1.2.4: --skip-cache-lookup cannot return a cache-hit table, so the stale
    # "若命中→§4" branch must be gone and the marker-only semantics stay explicit.
    assert '若命中→§4' not in skill, 'stale cache-hit branch contradicts --skip-cache-lookup'
    assert '不会返回命中表' in skill and '只回这个标记' in skill and 'by_key / evidence' in skill
    print('PASS prepare --show-review: one-call cache hit table, no render/job/OCR; miss and --force preserved')


def test_source_hash_result_cache_reuse(td):
    """A completed result reuses by source hash+scope regardless of OCR settings."""
    import hashlib
    import io
    from PIL import Image
    from ocr_contract import READING_SCHEMA_VERSION

    base = Path(td) / 'source-hash-reuse'; base.mkdir(exist_ok=True)
    cfg = _cfg(base); cfg['ocrRecBatchSize'] = 8
    img = Image.new('RGB', (21, 21), 'white'); b = io.BytesIO(); img.save(b, format='PNG'); data = b.getvalue()
    inp = base / 'tuned.png'; inp.write_bytes(data); sha = hashlib.sha256(data).hexdigest()
    meta = {'ocr_engine': 'RapidOCRLite', 'ocr_engine_version': '5.0.0a18',
            'ocr_version': 'PP-OCRv6', 'ocr_det_model': 'PP-OCRv6_det_small',
            'ocr_rec_model': 'PP-OCRv6_rec_small', 'ocr_dpi': 200,
            'ocr_det_limit_side_len': 960, 'ocr_det_limit_type': 'max',
            'ocr_rec_batch_size': 8, 'parser_version': READING_SCHEMA_VERSION, 'selected_pages': []}
    ev = {'schema': 'xyocr.evidence.v1', 'input_sha256': sha, 'file': 'tuned.png',
          'pages': [], 'tokens': [], 'issues': [], 'meta': meta}
    reading = {'schema': 'xyocr.reading.v2', 'input_sha256': sha, 'source': 'user',
               'parcels': [{'id': 'parcel_01', 'points': [
                   {'order': 1, 'point_id': 'A1', 'x': 0, 'y': 0, 'page': 0},
                   {'order': 2, 'point_id': 'A2', 'x': 0, 'y': 10, 'page': 0},
                   {'order': 3, 'point_id': 'A3', 'x': 10, 'y': 10, 'page': 0}]}]}
    dest, doc = submit_to_outputs(reading, ev, output_dir=base, cfg=cfg)
    args = SimpleNamespace(file=str(inp), page=None, force=False)
    # This is exactly the minimal cfg passed by `lookup` when config.json is missing.
    cold = ocr_job.cmd_lookup({'outputDir': str(base)}, args)
    assert cold.get('cache_hit') is True and cold.get('saved_to') == str(dest), cold
    # After BootstrapOnly config exists but hostProbeDone=false (batch default 16).
    boot_cfg = dict(cfg); boot_cfg['ocrRecBatchSize'] = 16; boot_cfg['firstRunState'] = {'hostProbeDone': False}
    p = ocr_job.cmd_prepare(boot_cfg, SimpleNamespace(file=str(inp), type=None, page=None, force=False, skip_accore_sync=True))
    assert p.get('cache_hit') is True and p.get('saved_to') == str(dest), p
    # After host probing, engine/model/DPI/tuning may be changed; this already
    # completed result is still reusable for the same source hash+scope (provenance,
    # not correctness) and is shown to the user for confirmation.
    probed_cfg = dict(boot_cfg); probed_cfg['firstRunState'] = {'hostProbeDone': True}
    for field, value in (('ocrRecBatchSize', 16), ('ocrDpi', 300), ('ocrEngineVersion', '9.9.9-test'),
                         ('ocrRecModel', 'PP-OCRv5_rec_mobile')):
        changed = dict(probed_cfg); changed[field] = value
        hit = ocr_job.cmd_lookup(changed, args)
        assert hit.get('cache_hit') is True and hit.get('saved_to') == str(dest), (field, hit)
    # A different source file (different hash) must not use that result.
    other = base / 'other.png'; other.write_bytes(data + b'x')
    miss = ocr_job.cmd_lookup(probed_cfg, SimpleNamespace(file=str(other), page=None, force=False))
    assert miss.get('cache_hit') is False, miss
    print('PASS completed result reuses by source hash + scope despite OCR setting changes; new file misses')


def test_batch_job_prepare_dir(td):
    from PIL import Image
    import io
    bdir = Path(td) / 'batchdir'; bdir.mkdir(exist_ok=True)
    for nm, color, size in (('a.png', 'red', 18), ('b.png', 'blue', 19)):
        img = Image.new('RGB', (size, size), color)
        buf = io.BytesIO(); img.save(buf, format='PNG')
        (bdir / nm).write_bytes(buf.getvalue())
    (bdir / 'ignore.txt').write_text('not an input', encoding='utf-8')
    cfg = _cfg(td)
    out = batch_job.cmd_prepare_dir(cfg, SimpleNamespace(directory=str(bdir), recursive=False, limit=0, force=False))
    assert out['ok'] and out['count'] == 2, out
    items = out['items']
    assert all(i.get('ok') and i.get('job_id') and i.get('request_path') and i.get('page_count') == 1 for i in items), items
    assert all(i.get('agent_name', '').startswith('xyocr-vision-') for i in items)
    out2 = batch_job.cmd_prepare_dir(cfg, SimpleNamespace(directory=str(bdir), recursive=False, limit=0, force=False))
    assert sorted(i['job_id'] for i in out2['items']) == sorted(i['job_id'] for i in items)
    assert all(i.get('request_path') for i in out2['items']), out2
    sta = batch_job.cmd_status(cfg, SimpleNamespace(job_ids=[i['job_id'] for i in items]))
    assert sta['count'] == 2 and all(x['state'] == 'queued' for x in sta['items']), sta
    assert all(x['ocr_clean'] is False for x in sta['items'])
    # The same batch flow works for files pasted directly in the chat (explicit paths),
    # without any directory arg.
    of = batch_job.cmd_prepare_files(cfg, SimpleNamespace(files=[str(bdir / 'a.png'), str(bdir / 'b.png')],
                                                        recursive=False, limit=0, force=False))
    assert of['ok'] and of['count'] == 2, of
    assert sorted(i['job_id'] for i in of['items']) == sorted(i['job_id'] for i in items)
    assert all(i.get('request_path') for i in of['items'])
    miss = batch_job.cmd_prepare_files(cfg, SimpleNamespace(files=[str(bdir / 'nope.pdf')],
                                                           recursive=False, limit=0, force=False))
    assert miss['ok'] is False and miss['items'][0]['ok'] is False and 'not found' in miss['items'][0]['error']
    # status must expose the autoread gate and detect dead workers.
    j1 = items[0]['job_id']; jd1 = Path(cfg['outputDir']) / 'jobs' / j1
    ocr_job._write_state(jd1, {'job_id': j1, 'state': 'evidence_ready', 'input_sha256': 'a' * 64,
                               'evidence_issue_count': 0, 'evidence_blocking_issue_count': 0,
                               'tokens_count': 5, 'autoread_ready': False, 'autoread_reason': 'needs review'})
    st1 = batch_job.cmd_status(cfg, SimpleNamespace(job_ids=[j1]))['items'][0]
    assert st1['ocr_clean'] is True and st1['autoread_ready'] is False, st1
    assert st1['ocr_winner_ready'] is False and st1['autoread_reason'] == 'needs review', st1
    j2 = items[1]['job_id']; jd2 = Path(cfg['outputDir']) / 'jobs' / j2
    ocr_job._write_state(jd2, {'job_id': j2, 'state': 'ocr', 'pid': 999999, 'create_time': 1.0})
    st2 = batch_job.cmd_status(cfg, SimpleNamespace(job_ids=[j2]))['items'][0]
    assert st2['state'] == 'failed' and st2['error'], st2
    print('PASS batch_job prepare-dir/prepare-files: directory or explicit attachments; status summarises jobs; prompts rehydrate')

def test_autoread_gate_no_premature_vision_stop(td):
    cfg = _cfg(td)
    jid = 'J-test-autogate'
    jd = Path(cfg['outputDir']) / 'jobs' / jid; jd.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd, {'job_id': jid, 'state': 'evidence_ready', 'input_sha256': 'a' * 64,
                               'evidence_json': str(jd / 'evidence.json'), 'tokens_count': 5,
                               'evidence_issue_count': 0, 'evidence_blocking_issue_count': 0,
                               'autoread_ready': False, 'autoread_reason': 'needs review'})
    r = race_wait.watch(cfg, jid, timeout_ms=100)
    assert r['event'] == 'timeout' and r['ocr_ready'] is True and r['autoread_ready'] is False, r
    assert r.get('needs_main_vision') is False, r
    assert not (jd / 'vision' / 'stop.json').exists(), 'must not stop vision when autoread is not ready'
    _write_vision(jd, 'a' * 64)
    r = race_wait.watch(cfg, jid, timeout_ms=100)
    assert r['event'] == 'vision_ready' and r.get('ocr_ready') is True, r
    # Genuinely ready auto reading still auto-stops the slow vision path as before.
    jid2 = 'J-test-autogate-ready'
    jd2 = Path(cfg['outputDir']) / 'jobs' / jid2; jd2.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd2, {'job_id': jid2, 'state': 'evidence_ready', 'input_sha256': 'a' * 64,
                                'evidence_json': str(jd2 / 'evidence.json'), 'tokens_count': 5,
                                'evidence_issue_count': 0, 'evidence_blocking_issue_count': 0,
                                'autoread_ready': True})
    r = race_wait.watch(cfg, jid2, timeout_ms=100)
    assert r['event'] == 'ocr_ready' and r['loser_stopped'] is True and r['vision_stopped'] is True, r
    # Without a recorded flag the gate recomputes from the evidence file: garbage -> not ready.
    jid3 = 'J-test-autogate-compute'
    jd3 = Path(cfg['outputDir']) / 'jobs' / jid3; jd3.mkdir(parents=True, exist_ok=True)
    evp3 = jd3 / 'evidence.json'
    evp3.write_text(json.dumps({'tokens': [{'id': 'ocr:t0001', 'page': 0, 'text': 'hello',
                                              'confidence': 0.5, 'bbox': [0, 0, 2, 2]}], 'issues': []}), encoding='utf-8')
    ocr_job._write_state(jd3, {'job_id': jid3, 'state': 'evidence_ready', 'input_sha256': 'a' * 64,
                                'evidence_json': str(evp3), 'tokens_count': 1,
                                'evidence_issue_count': 0, 'evidence_blocking_issue_count': 0})
    r = race_wait.watch(cfg, jid3, timeout_ms=100)
    assert r['event'] == 'timeout' and r['autoread_ready'] is False, r
    assert not (jd3 / 'vision' / 'stop.json').exists()
    print('PASS autoread gate: clean OCR only auto-stops vision when auto reading is actually ready')


def test_rotate_retry_applies_ready_candidate(td):
    import orientation_retry
    import test_auto_reading as tar
    cfg = _cfg(td)
    jid = 'J-test-rotate'
    jd = Path(cfg['outputDir']) / 'jobs' / jid; jd.mkdir(parents=True, exist_ok=True)
    evdir = Path(cfg['outputDir']) / 'evidence' / 'rottest'; evdir.mkdir(parents=True, exist_ok=True)
    evp = evdir / 'evidence.json'
    base = {'schema': 'xyocr.evidence.v1', 'input_sha256': 'a' * 64, 'file': 'x.png', 'pages': [],
            'tokens': [{'id': 'ocr:t0001', 'page': 0, 'text': 'hello', 'confidence': 0.5, 'bbox': [0, 0, 2, 2]}],
            'issues': []}
    evp.write_text(json.dumps(base), encoding='utf-8')
    ocr_job._write_state(jd, {'job_id': jid, 'state': 'evidence_ready', 'input_sha256': 'a' * 64,
                                'evidence_json': str(evp), 'evidence_dir': str(evdir), 'tokens_count': 1,
                                'evidence_issue_count': 0, 'evidence_blocking_issue_count': 0,
                                'autoread_ready': False})
    good = tar._evidence()
    calls = []
    def fake_build(cfg2, ev, degrees=90, scale=1.0, out_dir=None):
        calls.append(degrees)
        return json.loads(json.dumps(good))
    old = orientation_retry.build_candidate
    orientation_retry.build_candidate = fake_build
    try:
        out = ocr_job.cmd_rotate_retry(cfg, SimpleNamespace(job_id=jid, degrees='90', upscale=1.0))
    finally:
        orientation_retry.build_candidate = old
    assert out.get('ok') and out.get('applied') and out.get('autoread_ready') is True, out
    assert out.get('point_count') == 3, out
    st = json.loads((jd / 'state.json').read_text(encoding='utf-8'))
    assert st['autoread_ready'] is True and st['rotation_retry']['degrees'] == 90, st.get('rotation_retry')
    assert Path(st['evidence_json']).is_file() and st['rotation_retry']['evidence_json'] == st['evidence_json']
    assert (jd / 'vision' / 'stop.json').is_file(), 'ready rotation candidate should stop vision'
    print('PASS rotate-retry: applies a ready rotated candidate, state/evidence updated, vision stopped')



def test_rotate_retry_preserves_missing_page_issue(td):
    from PIL import Image
    import copy
    import test_auto_reading as tar
    import ocr_evidence
    cfg = _cfg(td)
    jid = 'J-test-rotate-missing'
    jd = Path(cfg['outputDir']) / 'jobs' / jid
    jd.mkdir(parents=True, exist_ok=True)
    evdir = Path(cfg['outputDir']) / 'evidence' / 'rotmissing'
    pagedir = evdir / 'pages'
    pagedir.mkdir(parents=True, exist_ok=True)
    img = pagedir / 'page-001.png'
    Image.new('RGB', (40, 30), 'white').save(img)
    ev = {'schema': 'xyocr.evidence.v1', 'input_sha256': 'a' * 64, 'file': 'x.pdf',
          'pages': [{'id': 'page-001', 'page': 0, 'image': str(img), 'width': 40, 'height': 30}],
          'tokens': [{'id': 'ocr:t0001', 'page': 0, 'text': 'hello', 'confidence': 0.5, 'bbox': [0, 0, 2, 2]}],
          'issues': [{'kind': 'page_render_failed', 'blocking': False, 'page': 1, 'message': 'page 2 failed'}],
          'meta': {'pages_total': 2, 'selected_pages': []}}
    evp = evdir / 'evidence.json'
    evp.write_text(json.dumps(ev), encoding='utf-8')
    ocr_job._write_state(jd, {'job_id': jid, 'state': 'evidence_ready', 'input_sha256': 'a' * 64,
                              'evidence_json': str(evp), 'evidence_dir': str(evdir), 'tokens_count': 1,
                              'evidence_issue_count': 1, 'evidence_blocking_issue_count': 0,
                              'autoread_ready': False})
    good_tokens = copy.deepcopy([t for t in tar._separate_evidence()['tokens'] if t.get('page') == 0])
    old = ocr_evidence.extract_page_tokens
    ocr_evidence.extract_page_tokens = lambda cfg2, image, page: copy.deepcopy(good_tokens)
    try:
        out = ocr_job.cmd_rotate_retry(cfg, SimpleNamespace(job_id=jid, degrees='90', upscale=1.0))
    finally:
        ocr_evidence.extract_page_tokens = old
    # Even if the rotated OCR tokens look like a readable table, the missing page
    # issue and the blocking coverage issue must survive.
    assert out.get('autoread_ready') is False, out
    st = json.loads((jd / 'state.json').read_text(encoding='utf-8'))
    ev2 = json.loads(Path(st['evidence_json']).read_text(encoding='utf-8'))
    assert any(i.get('kind') == 'page_render_failed' for i in ev2['issues']), ev2['issues']
    assert any(i.get('kind') == 'page_coverage_incomplete' and i.get('blocking') for i in ev2['issues']), ev2['issues']
    assert st.get('evidence_blocking_issue_count', 0) >= 1
    assert not (jd / 'vision' / 'stop.json').exists(), 'a missing-page candidate must not stop vision'
    assert st.get('winner') != 'ocr_text'
    print('PASS rotate-retry keeps unresolved page issue + blocking coverage issue; never ready / never stops vision')


def test_by_key_cache_version_gate(td):
    from PIL import Image
    import io
    import ocr_evidence
    for field, value in (('ocrDpi', 300), ('ocrEngineVersion', '9.9.9-test')):
        d = Path(td) / ('gate-' + field); d.mkdir()
        cfg = _cfg(d)
        im = Image.new('RGB', (17, 17), 'white'); buf = io.BytesIO(); im.save(buf, format='PNG')
        inp = d / 'in.png'; inp.write_bytes(buf.getvalue())
        prep = ocr_job.cmd_prepare(cfg, SimpleNamespace(file=str(inp), type=None, page=None, force=False))
        assert prep.get('ok') and prep.get('job_id'), prep
        old = ocr_evidence.extract_page_tokens
        ocr_evidence.extract_page_tokens = lambda c, image, page: [
            {'page': page, 'text': 'hello', 'confidence': 0.99, 'bbox': [0, 0, 4, 4]}]
        try:
            out = ocr_job.cmd_run(cfg, SimpleNamespace(job_id=prep['job_id']))
        finally:
            ocr_evidence.extract_page_tokens = old
        assert out.get('ok') is True, out
        again = ocr_job.cmd_prepare(cfg, SimpleNamespace(file=str(inp), type=None, page=None, force=False))
        assert again.get('job_id') == prep['job_id'], 'same config may reuse by_key evidence'
        changed = dict(cfg); changed[field] = value
        fresh = ocr_job.cmd_prepare(changed, SimpleNamespace(file=str(inp), type=None, page=None, force=False))
        assert fresh.get('job_id') != prep['job_id'], (field, fresh)
        assert fresh.get('state') == 'queued', fresh
    print('PASS by_key cache gate: changed ocrDpi/ocrEngineVersion no longer reuses old evidence_ready job')



def test_run_auto_rotation(td):
    from PIL import Image
    import copy
    import io
    import ocr_evidence
    import test_auto_reading as tar
    cfg = _cfg(td)
    im = Image.new('RGB', (20, 20), 'white'); buf = io.BytesIO(); im.save(buf, format='PNG')
    inp = Path(td) / 'rot.png'; inp.write_bytes(buf.getvalue())
    prep = ocr_job.cmd_prepare(cfg, SimpleNamespace(file=str(inp), type=None, page=None, force=False))
    assert prep.get('ok') and prep.get('job_id'), prep
    good = copy.deepcopy([t for t in tar._separate_evidence()['tokens'] if t.get('page') == 0])
    old = ocr_evidence.extract_page_tokens
    def fake(c, image, page):
        if 'rot' in Path(image).name.lower():
            return copy.deepcopy(good)
        return [{'page': page, 'text': 'hello', 'confidence': 0.5, 'bbox': [0, 0, 2, 2]}]
    ocr_evidence.extract_page_tokens = fake
    try:
        out = ocr_job.cmd_run(cfg, SimpleNamespace(job_id=prep['job_id']))
    finally:
        ocr_evidence.extract_page_tokens = old
    assert out.get('ok') is True, out
    assert out.get('autoread_ready') is True, out
    assert out.get('auto_rotation', {}).get('applied') is True, out
    assert out['auto_rotation'].get('autoread_ready') is True, out
    assert 'evidence_rot' in str(out.get('evidence_json') or ''), out
    print('PASS cmd_run auto rotation: not-ready OCR tries rotated page candidates and adopts the ready one')



def test_source_copy_hash_dedupe(td):
    from PIL import Image
    import io, hashlib
    cfg = _cfg(td)
    im = Image.new('RGB', (23, 23), 'orange'); buf = io.BytesIO(); im.save(buf, format='PNG'); data = buf.getvalue()
    a = Path(td) / '原件.png'; b = Path(td) / 'same content renamed.png'
    a.write_bytes(data); b.write_bytes(data)
    out1 = ocr_job.cmd_prepare(cfg, SimpleNamespace(file=str(a), type=None, page=None, force=False))
    assert out1.get('ok') and out1.get('source_copy'), out1
    h = hashlib.sha256(data).hexdigest()
    assert Path(out1['source_copy']).name.startswith(h[:12]), out1['source_copy']
    assert Path(out1['source_copy']).read_bytes() == data
    out2 = ocr_job.cmd_prepare(cfg, SimpleNamespace(file=str(b), type=None, page=None, force=False))
    assert out2.get('source_copy') == out1['source_copy'], (out1.get('source_copy'), out2.get('source_copy'))
    srcs = [x for x in (Path(cfg['outputDir']) / 'sources').glob('*.png') if x.name.startswith(h[:12])]
    assert len(srcs) == 1, srcs
    idx = json.loads((Path(cfg['outputDir']) / 'sources' / 'index.json').read_text(encoding='utf-8'))
    assert h in idx and idx[h]['path'] == out1['source_copy']
    st = json.loads((Path(cfg['outputDir']) / 'jobs' / out1['job_id'] / 'state.json').read_text(encoding='utf-8'))
    assert st.get('source_copy') == out1['source_copy']
    # different content with a different name gets its own hash prefix
    im2 = Image.new('RGB', (24, 24), 'purple'); buf2 = io.BytesIO(); im2.save(buf2, format='PNG'); data2 = buf2.getvalue()
    c = Path(td) / '另一张.png'; c.write_bytes(data2)
    out3 = ocr_job.cmd_prepare(cfg, SimpleNamespace(file=str(c), type=None, page=None, force=False))
    assert out3.get('source_copy') != out1.get('source_copy')
    assert Path(out3['source_copy']).name.startswith(hashlib.sha256(data2).hexdigest()[:12])
    print('PASS source copy: objects/sources hash-prefixed name, full-sha dedupe via index, payload/state wired')

def test_wait_trusted_gate(td):
    cfg = _cfg(td)
    # No pid during the whole wait: the 20ms stall watchdog must NOT launch vision;
    # the startup grace ends with ocr_not_started and leaves state untouched.
    jid = 'J-wait-trusted-not-started'
    jd = Path(cfg['outputDir']) / 'jobs' / jid
    jd.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd, {'job_id': jid, 'state': 'ocr', 'autoread_ready': False})
    before = (jd / 'state.json').read_bytes()
    t0 = time.monotonic()
    out = ocr_job.cmd_wait_trusted(cfg, SimpleNamespace(job_id=jid, timeout_ms=5000, stall_ms=20, startup_ms=250))
    elapsed = time.monotonic() - t0
    assert out.get('event') == 'ocr_not_started' and out.get('ok') is False, out
    assert out.get('ocr_signal') == 'worker_not_started' and out.get('timed_out') is False, out
    assert out.get('worker_seen') is False and elapsed >= 0.2, (elapsed, out)
    assert 'ocr_job.py run' in str(out.get('hint') or ''), out
    assert (jd / 'state.json').read_bytes() == before, 'ocr_not_started must not mutate state'
    assert not (jd / 'vision' / 'stop.json').exists()

    # A shorter safety cap without any pid is still NOT vision permission.
    jid_cap = 'J-wait-trusted-no-pid-cap'
    jd_cap = Path(cfg['outputDir']) / 'jobs' / jid_cap; jd_cap.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd_cap, {'job_id': jid_cap, 'state': 'ocr'})
    out_cap = ocr_job.cmd_wait_trusted(cfg, SimpleNamespace(job_id=jid_cap, timeout_ms=120, stall_ms=20, startup_ms=5000))
    assert out_cap.get('event') == 'timeout' and out_cap.get('timed_out') is True, out_cap
    assert out_cap.get('needs_main_vision') is False and out_cap.get('worker_seen') is False, out_cap
    assert out_cap.get('event') != 'launch_vision', out_cap

    jid2 = 'J-wait-trusted-ok'
    jd2 = Path(cfg['outputDir']) / 'jobs' / jid2; jd2.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd2, {'job_id': jid2, 'state': 'evidence_ready', 'autoread_ready': True,
                               'evidence_issue_count': 0, 'evidence_json': str(jd2 / 'evidence.json')})
    t1 = time.time()
    out2 = ocr_job.cmd_wait_trusted(cfg, SimpleNamespace(job_id=jid2, timeout_ms=20000))
    assert out2.get('event') == 'ocr_trusted' and out2.get('trusted') is True, out2
    assert time.time() - t1 < 1.0
    jid3 = 'J-wait-trusted-failed'
    jd3 = Path(cfg['outputDir']) / 'jobs' / jid3; jd3.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd3, {'job_id': jid3, 'state': 'failed', 'error': 'boom'})
    t2 = time.time()
    out3 = ocr_job.cmd_wait_trusted(cfg, SimpleNamespace(job_id=jid3, timeout_ms=20000))
    assert out3.get('event') == 'launch_vision' and out3.get('timed_out') is False, out3
    assert time.time() - t2 < 1.0
    jid4 = 'J-wait-trusted-retry-done'
    jd4 = Path(cfg['outputDir']) / 'jobs' / jid4; jd4.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd4, {'job_id': jid4, 'state': 'evidence_ready', 'autoread_ready': False,
                                'evidence_issue_count': 0, 'auto_retry_done': True,
                                'launched_at_epoch': time.time()})
    t3 = time.time()
    out4 = ocr_job.cmd_wait_trusted(cfg, SimpleNamespace(job_id=jid4, timeout_ms=20000))
    assert out4.get('event') == 'launch_vision' and out4.get('ocr_retry_done') is True, out4
    assert time.time() - t3 < 1.0, 'finished OCR retries should return launch_vision early'
    print('PASS wait-trusted gate: trusted OCR wins; no-pid grace/watchdog split; neutral timeout without vision permission')


def test_managed_run_and_deprecated_launch(td):
    from PIL import Image
    import io, copy
    import test_auto_reading as tar
    d = Path(td) / 'managed-run'; d.mkdir(exist_ok=True)
    cfg = _cfg(d)
    cfg['firstRunState'] = {'accoreConsoleState': 'not_found'}
    im = Image.new('RGB', (18, 18), 'white'); buf = io.BytesIO(); im.save(buf, format='PNG')
    inp = d / 'managed.png'; inp.write_bytes(buf.getvalue())
    prep = ocr_job.cmd_prepare(cfg, SimpleNamespace(file=str(inp), type=None, page=None, force=False))
    assert prep.get('ok') and prep.get('job_id'), prep
    job_id = prep['job_id']; jd = Path(prep['job_dir'])

    # The legacy subcommand is only a deprecated compatibility reply: no state
    # change, no pid, no worker.log and no child process.
    state_before = (jd / 'state.json').read_bytes()
    dep = ocr_job.cmd_launch(cfg, SimpleNamespace(job_id=job_id))
    assert dep.get('ok') is False and dep.get('deprecated') is True and dep.get('job_id') == job_id, dep
    assert 'removed' in dep.get('error', '') and 'run' in dep.get('hint', ''), dep
    assert (jd / 'state.json').read_bytes() == state_before
    assert not (jd / 'worker.log').exists() and not (jd / 'worker.heartbeat.json').exists()

    # WorkBuddy Bash run_in_background=true runs this same real `run` entry in
    # a separate process.  The foreground wait-trusted must see its pid and
    # wake on the trusted OCR event (here with a stub tokenizer).
    Path(cfg['_configPath']).write_text(
        json.dumps({k: v for k, v in cfg.items() if k != '_configPath'}, ensure_ascii=False), encoding='utf-8')
    good = copy.deepcopy([t for t in tar._separate_evidence()['tokens'] if t.get('page') == 0])
    stubdir = d / 'stub'; stubdir.mkdir(exist_ok=True)
    tp = stubdir / 'tokens.json'; tp.write_text(json.dumps(good), encoding='utf-8')
    (stubdir / 'sitecustomize.py').write_text(
        'import json, pathlib, ocr_evidence\n'
        '_tokens = json.loads(pathlib.Path(' + json.dumps(str(tp)) + ').read_text(encoding="utf-8"))\n'
        'def _fake(cfg, image, page):\n'
        '    return [dict(t, page=page) for t in _tokens]\n'
        'ocr_evidence.extract_page_tokens = _fake\n', encoding='utf-8')
    env = os.environ.copy()
    env['PYTHONPATH'] = str(stubdir) + os.pathsep + str(HERE) + os.pathsep + env.get('PYTHONPATH', '')
    proc = subprocess.Popen([sys.executable, str(HERE / 'ocr_job.py'), 'run', job_id, '--config', str(cfg['_configPath'])],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        wt = ocr_job.cmd_wait_trusted(cfg, SimpleNamespace(job_id=job_id, timeout_ms=20000))
        assert wt.get('event') == 'ocr_trusted' and wt.get('autoread_ready') is True, wt
        st = json.loads((jd / 'state.json').read_text(encoding='utf-8'))
        pid = st.get('pid')
        assert pid and pid != os.getpid() and st.get('worker_started_at_epoch'), st
        assert (jd / 'worker.heartbeat.json').is_file()
        hb = json.loads((jd / 'worker.heartbeat.json').read_text(encoding='utf-8'))
        assert hb.get('pid') == pid and hb.get('epoch'), hb
        assert ('worker started pid=%s' % pid) in (jd / 'job.log').read_text(encoding='utf-8')
        proc.communicate(timeout=30)
        assert proc.returncode == 0, 'run worker exit=%s' % proc.returncode
    finally:
        if proc.poll() is None:
            proc.kill(); proc.wait(timeout=5)
    print('PASS managed run + wait-trusted sees real pid and trusted event; legacy launch is deprecated and inert')


def test_auto_upscale_after_rotation_fails(td):
    from PIL import Image
    import io, copy
    import ocr_evidence
    import test_auto_reading as tar
    d = Path(td) / 'auto-upscale'; d.mkdir(exist_ok=True)
    cfg = _cfg(d)
    cfg['firstRunState'] = {'accoreConsoleState': 'not_found'}
    im = Image.new('RGB', (20, 20), 'white'); buf = io.BytesIO(); im.save(buf, format='PNG')
    inp = d / 'up.png'; inp.write_bytes(buf.getvalue())
    prep = ocr_job.cmd_prepare(cfg, SimpleNamespace(file=str(inp), type=None, page=None, force=False))
    assert prep.get('ok') and prep.get('job_id'), prep
    good = copy.deepcopy([t for t in tar._separate_evidence()['tokens'] if t.get('page') == 0])
    old = ocr_evidence.extract_page_tokens
    def fake(c, image, page):
        # Only the 2x upscaled candidate is readable; rotations alone fail.
        if 's2_0' in Path(image).name:
            return copy.deepcopy(good)
        return [{'page': page, 'text': 'hello', 'confidence': 0.5, 'bbox': [0, 0, 2, 2]}]
    ocr_evidence.extract_page_tokens = fake
    try:
        out = ocr_job.cmd_run(cfg, SimpleNamespace(job_id=prep['job_id']))
    finally:
        ocr_evidence.extract_page_tokens = old
    assert out.get('ok') is True and out.get('autoread_ready') is True, out
    assert out.get('auto_rotation', {}).get('applied') is False, out
    assert out.get('auto_upscale', {}).get('applied') is True, out
    assert out.get('auto_upscale', {}).get('autoread_ready') is True, out
    assert 'rot000_s2' in str(out.get('evidence_json') or ''), out
    print('PASS auto upscale: after rotations fail, OCR tries a 2x LANCZOS candidate and adopts the ready one')



def test_batch_each_job_has_own_wait_trusted_gate(td):
    from PIL import Image
    import io
    bdir = Path(td) / 'batchgate'; bdir.mkdir(exist_ok=True)
    for nm, size in (('a.png', 21), ('b.png', 22)):
        im = Image.new('RGB', (size, size), 'green'); buf = io.BytesIO(); im.save(buf, format='PNG')
        (bdir / nm).write_bytes(buf.getvalue())
    cfg = _cfg(td)
    out = batch_job.cmd_prepare_dir(cfg, SimpleNamespace(directory=str(bdir), recursive=False, limit=0, force=False))
    assert out['ok'] and out['count'] == 2, out
    for item in out['items']:
        jd = Path(cfg['outputDir']) / 'jobs' / item['job_id']
        st = ocr_job._read_state(jd) or {}
        st['state'] = 'ocr'; st['pid'] = os.getpid()
        ocr_job._write_state(jd, st)
    for item in out['items']:
        r = ocr_job.cmd_wait_trusted(cfg, SimpleNamespace(job_id=item['job_id'], timeout_ms=30))
        assert r.get('event') == 'launch_vision' and r.get('timed_out') is True, (item['job_id'], r)
    print('PASS batch: each prepared job has its own wait-trusted gate (not one gate for the whole batch)')



def test_wait_trusted_event_signal(td):
    cfg = _cfg(td)
    jid = 'J-wait-event-firstpass'
    jd = Path(cfg['outputDir']) / 'jobs' / jid; jd.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd, {'job_id': jid, 'state': 'evidence_ready', 'autoread_ready': False,
                                'autoread_reason': 'not ready', 'auto_retry_done': False,
                                'evidence_issue_count': 0, 'launched_at_epoch': time.time()})
    t = time.time()
    r = ocr_job.cmd_wait_trusted(cfg, SimpleNamespace(job_id=jid, timeout_ms=60000, stall_ms=60000))
    assert r.get('event') == 'launch_vision' and r.get('timed_out') is False, r
    assert r.get('ocr_signal') == 'first_pass_untrusted' and r.get('ocr_retries_in_progress') is True, r
    assert time.time() - t < 1.0, 'first-pass untrusted must launch vision immediately, not at a timer'
    # A running OCR job that keeps reporting progress is awaited for the event, not a fixed deadline.
    jid2 = 'J-wait-event-flip'
    jd2 = Path(cfg['outputDir']) / 'jobs' / jid2; jd2.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd2, {'job_id': jid2, 'state': 'ocr', 'launched_at_epoch': time.time()})
    import threading
    def flip():
        time.sleep(0.3)
        ocr_job._write_state(jd2, {'job_id': jid2, 'state': 'evidence_ready', 'autoread_ready': True,
                                    'evidence_issue_count': 0, 'launched_at_epoch': time.time()})
    th = threading.Thread(target=flip); th.start()
    r2 = ocr_job.cmd_wait_trusted(cfg, SimpleNamespace(job_id=jid2, timeout_ms=5000, stall_ms=5000))
    th.join(2)
    assert r2.get('event') == 'ocr_trusted' and r2.get('trusted') is True, r2
    # No progress for the watchdog interval -> launch vision (not a deadlock).
    jid3 = 'J-wait-event-stall'
    jd3 = Path(cfg['outputDir']) / 'jobs' / jid3; jd3.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd3, {'job_id': jid3, 'state': 'ocr', 'pid': os.getpid()})
    t3 = time.time()
    r3 = ocr_job.cmd_wait_trusted(cfg, SimpleNamespace(job_id=jid3, timeout_ms=60000, stall_ms=250))
    assert r3.get('event') == 'launch_vision' and r3.get('ocr_signal') == 'stalled', r3
    assert r3.get('ocr_alive') is True and r3.get('worker_seen') is True, r3
    assert json.loads((jd3 / 'state.json').read_text(encoding='utf-8')).get('state') == 'ocr'
    assert not (jd3 / 'vision' / 'stop.json').exists()
    assert 0.15 < time.time() - t3 < 2.0
    print('PASS wait-trusted event gate: first-pass untrusted launches immediately; trusted event awakens; only stalled worker hits watchdog')


def test_batch_gate_and_race_select(td):
    cfg = _cfg(td)
    ids = ['J-batchpar-a', 'J-batchpar-b']
    for jid in ids:
        jd = Path(cfg['outputDir']) / 'jobs' / jid; jd.mkdir(parents=True, exist_ok=True)
        ocr_job._write_state(jd, {'job_id': jid, 'state': 'ocr', 'launched_at_epoch': time.time()})
    t = time.time()
    items = batch_job._parallel_wait_trusted(cfg, ids, timeout_ms=2000, stall_ms=100000, startup_ms=300)
    dur = time.time() - t
    assert len(items) == 2 and all(x.get('event') == 'ocr_not_started' and not x.get('timed_out') for x in items), items
    assert dur < 0.8, 'parallel wait should take one timeout, not two: %.2fs' % dur
    # gate() with two trusted synthetic jobs returns both immediately and independently.
    gids = ['J-batchgate-a', 'J-batchgate-b']
    for jid in gids:
        jd = Path(cfg['outputDir']) / 'jobs' / jid; jd.mkdir(parents=True, exist_ok=True)
        ocr_job._write_state(jd, {'job_id': jid, 'state': 'evidence_ready', 'autoread_ready': True,
                                    'evidence_issue_count': 0, 'evidence_json': str(jd / 'evidence.json')})
    real_launch = ocr_job.cmd_launch
    def forbidden_launch(*a, **k):
        raise AssertionError('batch_job.cmd_gate must never call cmd_launch')
    ocr_job.cmd_launch = forbidden_launch
    try:
        g = batch_job.cmd_gate(cfg, SimpleNamespace(job_ids=gids, timeout_ms=2000, stall_ms=2000, full=True))
    finally:
        ocr_job.cmd_launch = real_launch
    assert g.get('ok') and g.get('trusted_job_ids') == gids, g
    assert all(x.get('event') == 'ocr_trusted' for x in g['items']), g['items']
    assert all('launch' not in x for x in g['items']), 'gate must not carry old launch metadata'
    assert g.get('not_started_job_ids') == [], g
    # Default gate output must stay concise and carry no instruction-like agent_prompt.
    cg = batch_job.cmd_gate(cfg, SimpleNamespace(job_ids=gids, timeout_ms=2000, stall_ms=2000, full=False))
    assert 'items' not in cg and cg.get('trusted_job_ids') == gids, cg
    assert 'agent_prompt' not in json.dumps(cg, ensure_ascii=False), cg
    # select-style race-wait returns one ready event immediately and leaves the other pending.
    rid = 'J-race-select-ready'; pid = 'J-race-select-pending'
    rjd = Path(cfg['outputDir']) / 'jobs' / rid
    sha_r = 'c' * 64
    used = _viewed_image(rjd, 'vision/used.png')
    ocr_job._write_state(rjd, {'job_id': rid, 'state': 'evidence_ready', 'input_sha256': sha_r,
                                 'autoread_ready': False, 'auto_retry_done': True,
                                 'evidence_issue_count': 0, 'evidence_json': str(rjd / 'evidence.json')})
    _write_vision(rjd, sha_r, viewed_images=[used])
    pjd = Path(cfg['outputDir']) / 'jobs' / pid; pjd.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(pjd, {'job_id': pid, 'state': 'ocr'})
    r = batch_job.cmd_race_wait_many(cfg, SimpleNamespace(job_ids=[rid, pid], timeout_ms=1000))
    assert r['events'] and r['events'][0]['job_id'] == rid and r['events'][0]['event'] == 'vision_ready', r
    assert r['events'][0].get('viewed_images') == [used], r['events'][0]
    assert r['pending'] == [pid], r
    print('PASS batch gate + race-wait: parallel waiting; select-style event returns viewed_images and pending ids')


def test_vision_retry_enhance(td):
    from PIL import Image
    d = Path(td) / 'vr-enhance'; d.mkdir(exist_ok=True)
    img = d / 'big.png'; Image.new('RGB', (1654, 300), 'white').save(img)
    pages = [{'page': 0, 'image': str(img)}]
    base = ocr_job._vision_retry_images(d / 'v', pages, enhance=False)
    assert any(r['degrees'] == 90 and r['scale'] == 1 for r in base), base
    assert not any(r['scale'] == 2 for r in base), 'large page waits for enhance (avoid huge prepare work)'
    en = ocr_job._vision_retry_images(d / 'v', pages, enhance=True)
    assert any(r['kind'] == 'zoom' for r in en), en
    assert not any(r['kind'] == 'upscale' for r in en), 'oversized full-page 3840px candidate must not be listed'
    assert all(max(r['width'], r['height']) <= ocr_job.VISION_MAX_SIDE for r in en), en
    assert all(Path(r['path']).is_file() for r in en)
    # A page whose BOTH sides exceed half the limit used to yield no usable zoom tile:
    # fix it with an overview plus a two-dimensional size-safe tile grid.
    huge = d / 'huge.png'; Image.new('RGB', (2600, 1800), 'white').save(huge)
    hbase = ocr_job._vision_retry_images(d / 'vh', [{'page': 0, 'image': str(huge)}], enhance=False)
    assert not any(r['kind'] in ('overview', 'zoom') for r in hbase), hbase
    hen = ocr_job._vision_retry_images(d / 'vh', [{'page': 0, 'image': str(huge)}], enhance=True)
    assert any(r['kind'] == 'overview' for r in hen), hen
    zooms = [r for r in hen if r['kind'] == 'zoom']
    assert zooms and all(r['scale'] > 1 for r in zooms), zooms
    assert all(max(r['width'], r['height']) <= ocr_job.VISION_MAX_SIDE for r in hen), hen
    assert all(Path(r['path']).is_file() for r in hen)
    assert all(r.get('row') and r.get('col') for r in zooms)
    assert len({(r['degrees'], r['row'], r['col']) for r in zooms}) == len(zooms)
    for deg in (0, 90, 180, 270):
        zz = [r for r in zooms if r['degrees'] == deg]
        assert zz, deg
        logical = sum((r['width'] / float(r['scale'])) * (r['height'] / float(r['scale'])) for r in zz)
        assert abs(logical - 2600 * 1800) <= 2600 * 1800 * 0.02, (deg, logical)
    # When the cap cannot be met even at the 1.05 floor, keep overview only (never partial).
    old_cap0 = ocr_job.VISION_ZOOM_MAX_TILES
    try:
        ocr_job.VISION_ZOOM_MAX_TILES = 1
        ovonly = ocr_job._vision_retry_images(d / 'vo', [{'page': 0, 'image': str(huge)}], enhance=True)
    finally:
        ocr_job.VISION_ZOOM_MAX_TILES = old_cap0
    assert any(r['kind'] == 'overview' for r in ovonly), ovonly
    assert not any(r['kind'] == 'zoom' for r in ovonly), ovonly
    # Regression: the tile-cap loop used to land at tscale~1.044 (<1.05) and then skip
    # every zoom tile.  The floor must still yield a usable zoom.
    square = d / 'square.png'; Image.new('RGB', (3301, 3301), 'white').save(square)
    sq = ocr_job._vision_retry_images(d / 'vq', [{'page': 0, 'image': str(square)}], enhance=True)
    sqz = [r for r in sq if r['kind'] == 'zoom']
    assert sqz, 'large square page must not lose all zoom tiles to the scale floor'
    assert any(r['scale'] >= 1.05 for r in sqz), sqz[:3]
    # Rounding at the 1.05 floor can shrink the effective scale to ~1.0499 for a
    # 1905px tile; it must still be kept (4/4 tiles, not 1/4).
    tricky = d / 'tricky.png'; Image.new('RGB', (3809, 3809), 'white').save(tricky)
    old_cap = ocr_job.VISION_ZOOM_MAX_TILES
    try:
        ocr_job.VISION_ZOOM_MAX_TILES = 8  # force the 1.05-floor rounding path
        tt = ocr_job._vision_retry_images(d / 'vt', [{'page': 0, 'image': str(tricky)}], enhance=True)
    finally:
        ocr_job.VISION_ZOOM_MAX_TILES = old_cap
    tz = [r for r in tt if r['kind'] == 'zoom']
    assert len([r for r in tz if r['degrees'] == 0]) == 4, [r for r in tz if r['degrees'] == 0]
    for deg in (0, 90, 180, 270):
        zz = [r for r in tz if r['degrees'] == deg]
        logical = sum((r['width'] / float(r['scale'])) * (r['height'] / float(r['scale'])) for r in zz)
        assert abs(logical - 3809 * 3809) <= 3809 * 3809 * 0.02, (deg, logical)
    assert all(max(r['width'], r['height']) <= ocr_job.VISION_MAX_SIDE for r in tt), tt
    # RGBA pages must also get JPEG candidates (flatten alpha onto white first).
    rgba = d / 'rgba.png'; Image.new('RGBA', (2600, 1800), (0, 0, 0, 0)).save(rgba)
    ra = ocr_job._vision_retry_images(d / 'va', [{'page': 0, 'image': str(rgba)}], enhance=True)
    assert any(r['kind'] == 'overview' for r in ra) and any(r['kind'] == 'zoom' for r in ra), ra
    ov = next(r for r in ra if r['kind'] == 'overview' and r['degrees'] == 0)
    with Image.open(ov['path']) as opened:
        assert opened.mode == 'RGB' and opened.getpixel((0, 0))[0] >= 250, opened.mode
    print('PASS vision retry enhance: size-safe zoom grid + overview for both-axis oversized pages')



def test_vision_win_cancel_and_ocr_late_win(td):
    cfg = _cfg(td)
    # Vision becomes trusted while OCR is still doing its auto rotation/upscale.
    jid = 'J-vision-wins-retrying'
    sha1 = '7' * 64
    jd = Path(cfg['outputDir']) / 'jobs' / jid
    ocr_job._write_state(jd, {'job_id': jid, 'state': 'evidence_ready', 'input_sha256': sha1,
                               'autoread_ready': False,
                               'auto_retry_done': False, 'auto_retry_plan': 'rotation/upscale',
                               'evidence_issue_count': 0, 'evidence_json': str(jd / 'evidence.json')})
    _write_vision(jd, sha1)
    r = race_wait.watch(cfg, jid, timeout_ms=100)
    assert r['event'] == 'vision_ready' and r.get('ocr_cancelled') is True, r
    st = json.loads((jd / 'state.json').read_text(encoding='utf-8'))
    assert st['state'] == 'cancelled' and st.get('cancel_requested'), st
    assert r.get('ocr_ready') is False, r
    # A late trustworthy OCR result (after its first pass failed) wins over a
    # vision reading that became ready around the same time: use OCR, stop vision.
    jid2 = 'J-ocr-late-win'
    sha2 = '8' * 64
    jd2 = Path(cfg['outputDir']) / 'jobs' / jid2
    ocr_job._write_state(jd2, {'job_id': jid2, 'state': 'evidence_ready', 'input_sha256': sha2,
                                 'autoread_ready': True,
                                 'auto_retry_done': True, 'evidence_issue_count': 0,
                                 'evidence_json': str(jd2 / 'evidence.json')})
    _write_vision(jd2, sha2)
    r2 = race_wait.watch(cfg, jid2, timeout_ms=100)
    assert r2['event'] == 'ocr_ready' and r2.get('autoread_ready') is True, r2
    assert r2.get('winner') == 'ocr_text' and r2.get('vision_stopped') is True, r2
    assert (jd2 / 'vision' / 'stop.json').is_file()
    # A completed OCR (auto_retry_done true, not trusted) does not get spuriously cancel-called.
    jid3 = 'J-vision-wins-done-ocr'
    sha3 = '6' * 64
    jd3 = Path(cfg['outputDir']) / 'jobs' / jid3
    ocr_job._write_state(jd3, {'job_id': jid3, 'state': 'evidence_ready', 'input_sha256': sha3,
                                 'autoread_ready': False,
                                 'auto_retry_done': True, 'evidence_issue_count': 0,
                                 'evidence_json': str(jd3 / 'evidence.json')})
    _write_vision(jd3, sha3)
    r3 = race_wait.watch(cfg, jid3, timeout_ms=100)
    assert r3['event'] == 'vision_ready' and r3.get('ocr_cancelled') is False, r3
    print('PASS vision-wins cancels still-retrying OCR; late trusted OCR stops vision and wins')



def test_vision_prevalidation_and_both_untrusted(td):
    cfg = _cfg(td)

    def mk(jid, sha, **state_extra):
        jd = Path(cfg['outputDir']) / 'jobs' / jid
        st = {'job_id': jid, 'state': 'ocr', 'input_sha256': sha,
              'evidence_json': str(jd / 'evidence.json')}
        st.update(state_extra)
        ocr_job._write_state(jd, st)
        return jd

    # trusted:true is not enough: low certainty is blocking in the same pure
    # build_result(evidence=None) validation, so vision must not win/cancel OCR.
    sha = '1' * 64
    jid = 'J-val-low-certainty'; jd = mk(jid, sha)
    _write_vision(jd, sha, certainty='low')
    r = race_wait.watch(cfg, jid, timeout_ms=80)
    assert r['event'] == 'both_untrusted' and r['vision_trusted'] is False, r
    assert r['vision_uncertain'] is True and r['needs_main_vision'] is True, r
    assert r.get('viewed_images') and Path(r['viewed_images'][0]).is_file(), r
    assert not (jd / 'vision' / 'stop.json').exists()
    st = json.loads((jd / 'state.json').read_text(encoding='utf-8'))
    assert st.get('state') == 'ocr' and not st.get('winner') and not st.get('cancel_requested'), st

    # Missing viewed_images cannot borrow request.json images for trust.  The
    # fallback list is only for the main-view gate after explicit uncertainty.
    sha = '2' * 64
    jid = 'J-val-no-viewed'; jd = mk(jid, sha)
    req_img = _viewed_image(jd, 'vision/request-page.png')
    (jd / 'vision' / 'request.json').write_text(json.dumps(
        {'images': [{'page': 0, 'path': req_img}]}), encoding='utf-8')
    rd = _vision_reading(jd, sha, viewed_images=None)
    (jd / 'vision' / 'reading.json').write_text(json.dumps(rd, ensure_ascii=False), encoding='utf-8')
    r = race_wait.watch(cfg, jid, timeout_ms=80)
    assert r['event'] == 'both_untrusted' and r['vision_trusted'] is False, r
    assert req_img in r.get('viewed_images', []), r
    assert not (jd / 'vision' / 'stop.json').exists()

    # A path that does not exist, or a reading with mismatched task metadata,
    # also fails the local prevalidation without reading OCR evidence.
    jid = 'J-val-bad-viewed'; sha = '2' * 64; jd = mk(jid, sha)
    rd = _vision_reading(jd, sha)
    rd['viewed_images'] = [str(jd / 'not-there.png')]
    (jd / 'vision').mkdir(exist_ok=True)
    (jd / 'vision' / 'reading.json').write_text(json.dumps(rd, ensure_ascii=False), encoding='utf-8')
    r = race_wait.watch(cfg, jid, timeout_ms=60)
    assert r['event'] == 'both_untrusted' and r['vision_trusted'] is False, r
    jid = 'J-val-sha-mismatch'; sha = '2' * 64; jd = mk(jid, sha)
    _write_vision(jd, '9' * 64)
    r = race_wait.watch(cfg, jid, timeout_ms=60)
    assert r['event'] == 'both_untrusted' and r['vision_trusted'] is False, r

    # Minimal XY-only vision reading is valid with evidence=None (generated
    # point ids/order, default page 0, no certainty = unknown, no refs/area).
    sha = '3' * 64
    jid = 'J-val-minimal-xy'; jd = mk(jid, sha)
    img = _viewed_image(jd)
    rd = {'schema': READING_SCHEMA, 'input_sha256': sha, 'source': 'vision', 'trusted': True,
          'viewed_images': [img],
          'parcels': [{'id': 'p1', 'points': [{'x': 0, 'y': 0}, {'x': 0, 'y': 10}, {'x': 10, 'y': 10}]}]}
    (jd / 'vision').mkdir(exist_ok=True)
    (jd / 'vision' / 'reading.json').write_text(json.dumps(rd, ensure_ascii=False), encoding='utf-8')
    r = race_wait.watch(cfg, jid, timeout_ms=100)
    assert r['event'] == 'vision_ready' and r['vision_trusted'] is True, r
    assert r.get('viewed_images') == [img], r

    # Vision explicitly uncertain + OCR auto retry still running: keep waiting.
    # Only when auto_retry_done becomes true does both_untrusted return the
    # main-view permission fields (and never writes stop/winner).
    sha = '4' * 64
    jid = 'J-val-retry-wait'; jd = mk(jid, sha, state='evidence_ready', autoread_ready=False,
                                       auto_retry_done=False, evidence_issue_count=0, tokens_count=5)
    _write_vision(jd, sha, trusted=False)
    import threading
    def finish_retry():
        time.sleep(0.28)
        s = ocr_job._read_state(jd) or {}
        s['auto_retry_done'] = True
        ocr_job._write_state(jd, s)
    th = threading.Thread(target=finish_retry); th.start()
    t0 = time.monotonic()
    r = race_wait.watch(cfg, jid, timeout_ms=2000)
    elapsed = time.monotonic() - t0
    th.join(2)
    assert elapsed >= 0.2, 'must wait for auto_retry_done instead of returning early'
    assert r['event'] == 'both_untrusted' and r['timed_out'] is False, r
    assert r['needs_main_vision'] is True and r['vision_uncertain'] is True and r['vision_trusted'] is False, r
    assert r['ocr_state'] == 'evidence_ready' and r['autoread_ready'] is False and r['auto_retry_done'] is True, r
    assert r['evidence_issue_count'] == 0 and r['evidence_json'] == str(jd / 'evidence.json'), r
    assert r.get('viewed_images') and all(Path(p).is_file() for p in r['viewed_images']), r
    assert not (jd / 'vision' / 'stop.json').exists()
    assert not json.loads((jd / 'state.json').read_text(encoding='utf-8')).get('winner')

    # Safety timeout while retries are still flagged in-progress also yields
    # both_untrusted (with timed_out=true), never plain timeout permission.
    sha = '5' * 64
    jid = 'J-val-retry-timeout'; jd = mk(jid, sha, state='evidence_ready', autoread_ready=False,
                                           auto_retry_done=False, evidence_issue_count=0, tokens_count=5)
    _write_vision(jd, sha, trusted=False)
    r = race_wait.watch(cfg, jid, timeout_ms=120)
    assert r['event'] == 'both_untrusted' and r['timed_out'] is True and r['needs_main_vision'] is True, r
    assert r['auto_retry_done'] is False and r['ocr_state'] == 'evidence_ready', r
    assert not (jd / 'vision' / 'stop.json').exists()

    # OCR failed/cancelled plus an explicit uncertain vision reading is reported
    # as both_untrusted, not masqueraded as a failed/cancelled request.
    for i, stname in enumerate(('failed', 'cancelled')):
        sha = ('%x' % (10 + i)) * 64
        jid = 'J-val-ocr-' + stname; jd = mk(jid, sha, state=stname,
                                             error='boom' if stname == 'failed' else None)
        _write_vision(jd, sha, trusted=False)
        r = race_wait.watch(cfg, jid, timeout_ms=80)
        assert r['event'] == 'both_untrusted' and r['ok'] is True, r
        assert r['ocr_state'] == stname and r['timed_out'] is False, r
        assert r['needs_main_vision'] is True and r['vision_uncertain'] is True, r

    # Malformed reading JSON is still an explicit vision-uncertain report.
    sha = 'd' * 64
    jid = 'J-val-malformed'; jd = mk(jid, sha, state='failed', error='boom')
    (jd / 'vision').mkdir(parents=True, exist_ok=True)
    (jd / 'vision' / 'reading.json').write_text('{not json', encoding='utf-8')
    r = race_wait.watch(cfg, jid, timeout_ms=80)
    assert r['event'] == 'both_untrusted' and r['vision_uncertain'] is True, r

    # Prevalidation is cached by reading path/mtime and always passes evidence=None.
    import reading_submit
    sha = 'e' * 64
    jid = 'J-val-cache'; jd = mk(jid, sha)
    _write_vision(jd, sha)
    real_build = reading_submit.build_result
    calls = []
    def fake_build(reading, evidence=None, **kw):
        calls.append(evidence)
        return {'review_state': {'status': 'needs_correction'}}
    reading_submit.build_result = fake_build
    try:
        r = race_wait.watch(cfg, jid, timeout_ms=350)
    finally:
        reading_submit.build_result = real_build
    assert r['event'] == 'both_untrusted' and r['vision_uncertain'] is True, r
    assert calls == [None], 'build_result must be called once (path/mtime cache) with evidence=None: %r' % calls
    print('PASS vision prevalidation + both_untrusted retry/timeout/failure fields + cache')

def test_heartbeat_startup_and_p1_fields(td):
    import io
    from PIL import Image
    cfg = _cfg(td)

    # A live worker that only refreshes its independent heartbeat (as during a
    # slow OCR model load) must not be reported as stalled.
    jid = 'J-hb-slow-load'
    jd = Path(cfg['outputDir']) / 'jobs' / jid
    ocr_job._write_state(jd, {'job_id': jid, 'state': 'ocr', 'pid': os.getpid(),
                               'input_sha256': 'a' * 64})
    old_hb = ocr_job.OCR_HEARTBEAT_MS
    ocr_job.OCR_HEARTBEAT_MS = 50
    stop = None
    try:
        stop = ocr_job._start_worker_heartbeat(jd)
        hb0 = json.loads((jd / 'worker.heartbeat.json').read_text(encoding='utf-8'))
        assert hb0.get('pid') == os.getpid() and hb0.get('epoch'), hb0
        seen = {}
        import threading
        def probe_and_flip():
            time.sleep(0.30)
            hb1 = json.loads((jd / 'worker.heartbeat.json').read_text(encoding='utf-8'))
            seen['hb1'] = hb1.get('epoch')
            seen['state_at_probe'] = (ocr_job._read_state(jd) or {}).get('state')
            time.sleep(0.35)
            s = ocr_job._read_state(jd) or {}
            s.update({'state': 'evidence_ready', 'autoread_ready': True,
                      'auto_retry_done': True, 'evidence_issue_count': 0})
            ocr_job._write_state(jd, s)
        th = threading.Thread(target=probe_and_flip); th.start()
        t0 = time.monotonic()
        r = ocr_job.cmd_wait_trusted(cfg, SimpleNamespace(job_id=jid, timeout_ms=4000, stall_ms=180))
        elapsed = time.monotonic() - t0
        th.join(2)
        assert r.get('event') == 'ocr_trusted' and r.get('trusted') is True, r
        assert elapsed >= 0.55, 'heartbeat should keep a slow loading worker alive; elapsed=%.2f' % elapsed
        assert seen.get('state_at_probe') == 'ocr', seen
        assert seen.get('hb1', 0) > hb0.get('epoch', 0), (hb0, seen)

        # status / batch status expose worker_alive + heartbeat_age_ms.
        ss = ocr_job.cmd_status(cfg, SimpleNamespace(job_id=jid))
        assert ss.get('worker_alive') is True, ss
        assert isinstance(ss.get('heartbeat_age_ms'), int) and ss['heartbeat_age_ms'] >= 0, ss
        bs = batch_job.cmd_status(cfg, SimpleNamespace(job_ids=[jid]))['items'][0]
        assert bs.get('worker_alive') is True and isinstance(bs.get('heartbeat_age_ms'), int), bs
        assert bs.get('ocr_winner_ready') is True, bs
    finally:
        ocr_job.OCR_HEARTBEAT_MS = old_hb
        if stop is not None:
            stop.set()

    # Missing autoread_ready is never enough in batch status either.
    jid_missing = 'J-hb-status-unknown'
    jd_missing = Path(cfg['outputDir']) / 'jobs' / jid_missing
    ocr_job._write_state(jd_missing, {'job_id': jid_missing, 'state': 'evidence_ready',
                                       'evidence_issue_count': 0, 'evidence_json': str(jd_missing / 'missing.json'),
                                       'tokens_count': 1})
    bs2 = batch_job.cmd_status(cfg, SimpleNamespace(job_ids=[jid_missing]))['items'][0]
    assert bs2.get('ocr_winner_ready') is False and bs2.get('autoread_ready') is None, bs2

    # Explicit cancel of a queued/no-pid job says plainly that no worker existed
    # and nothing was killed.
    cdir = Path(td) / 'queued-cancel'; cdir.mkdir(exist_ok=True)
    ccfg = _cfg(cdir)
    im = Image.new('RGB', (17, 17), 'white'); buf = io.BytesIO(); im.save(buf, format='PNG')
    inp = cdir / 'queued-cancel.png'; inp.write_bytes(buf.getvalue())
    prep = ocr_job.cmd_prepare(ccfg, SimpleNamespace(file=str(inp), type=None, page=None, force=False))
    assert prep.get('ok') and prep.get('job_id'), prep
    cj = Path(prep['job_dir'])
    out = ocr_job.cmd_cancel(ccfg, SimpleNamespace(job_id=prep['job_id']))
    assert out.get('cancelled') is True and out.get('killed') is False, out
    assert out.get('worker_present') is False and out.get('reason'), out
    assert 'no worker pid' in out.get('reason', ''), out
    cst = json.loads((cj / 'state.json').read_text(encoding='utf-8'))
    assert cst.get('state') == 'cancelled' and cst.get('cancel_requested') is True, cst

    # prepare --force must replace an orphan queued/no-pid job with a new id,
    # but a live rendering/ocr pid is never duplicated even under --force.
    fdir = Path(td) / 'force-prepare'; fdir.mkdir(exist_ok=True)
    fcfg = _cfg(fdir)
    im2 = Image.new('RGB', (18, 18), 'orange'); buf2 = io.BytesIO(); im2.save(buf2, format='PNG')
    finp = fdir / 'force.png'; finp.write_bytes(buf2.getvalue())
    p1 = ocr_job.cmd_prepare(fcfg, SimpleNamespace(file=str(finp), type=None, page=None, force=False))
    assert p1.get('ok') and p1.get('job_id') and p1.get('state') == 'queued', p1
    p2 = ocr_job.cmd_prepare(fcfg, SimpleNamespace(file=str(finp), type=None, page=None, force=True))
    assert p2.get('ok') and p2.get('job_id') and p2['job_id'] != p1['job_id'], (p1, p2)
    jd2 = Path(p2['job_dir'])
    st2 = ocr_job._read_state(jd2) or {}
    st2.update({'state': 'rendering', 'pid': os.getpid()})
    ocr_job._write_state(jd2, st2)
    p3 = ocr_job.cmd_prepare(fcfg, SimpleNamespace(file=str(finp), type=None, page=None, force=True))
    assert p3.get('ok') and p3.get('job_id') == p2['job_id'], (p2, p3)
    print('PASS heartbeat keeps slow load alive; status fields; queued cancel honesty; prepare --force orphan vs live pid')


def main():
    (ROOT / "logs").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(ROOT / "logs")) as t:
        td = Path(t)
        test_race_wait(td)
        test_auto_discard(td)
        test_vision_first(td)
        test_cancel(td)
        test_vision_request(td)
        test_tokens_and_stop_vision(td)
        test_prepare_and_cache_hit(td)
        test_prepare_show_review_cache_first(td)
        test_source_hash_result_cache_reuse(td)
        test_batch_job_prepare_dir(td)
        test_autoread_gate_no_premature_vision_stop(td)
        test_rotate_retry_applies_ready_candidate(td)
        test_rotate_retry_preserves_missing_page_issue(td)
        test_run_auto_rotation(td)
        test_wait_trusted_gate(td)
        test_batch_each_job_has_own_wait_trusted_gate(td)
        test_managed_run_and_deprecated_launch(td)
        test_auto_upscale_after_rotation_fails(td)
        test_source_copy_hash_dedupe(td)
        test_by_key_cache_version_gate(td)
        test_wait_trusted_event_signal(td)
        test_batch_gate_and_race_select(td)
        test_vision_retry_enhance(td)
        test_vision_win_cancel_and_ocr_late_win(td)
        test_vision_prevalidation_and_both_untrusted(td)
        test_heartbeat_startup_and_p1_fields(td)
    print("PASS all ocr_job protocol tests")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
