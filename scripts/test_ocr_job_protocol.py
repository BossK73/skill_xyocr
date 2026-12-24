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


def test_race_wait(td):
    cfg = _cfg(td)
    job_id = "J-test-race"
    jd = Path(cfg["outputDir"]) / "jobs" / job_id
    jd.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd, {"job_id": job_id, "state": "ocr", "input_sha256": "a" * 64,
                              "evidence_json": str(jd / "evidence.json")})
    r = race_wait.watch(cfg, job_id, timeout_ms=200)
    assert r["event"] == "timeout" and r["timed_out"] is True, r
    (jd / "vision").mkdir(exist_ok=True)
    (jd / "vision" / "reading.json").write_text(json.dumps({"trusted": True}), encoding="utf-8")
    r = race_wait.watch(cfg, job_id, timeout_ms=100)
    assert r["event"] == "vision_ready" and r["vision_trusted"] is True and r["ocr_ready"] is False, r
    ocr_job._write_state(jd, {"job_id": job_id, "state": "evidence_ready", "input_sha256": "a" * 64,
                              "evidence_json": str(jd / "evidence.json"), "tokens_count": 3,
                              "evidence_issue_count": 0, "evidence_blocking_issue_count": 0})
    r = race_wait.watch(cfg, job_id, timeout_ms=100)
    assert r["event"] == "vision_ready" and r["ocr_ready"] is True, r
    (jd / "vision" / "reading.json").write_text(json.dumps({"trusted": False}), encoding="utf-8")
    r = race_wait.watch(cfg, job_id, timeout_ms=100)
    assert r["event"] == "ocr_ready" and r["loser_stopped"] is True and r["evidence_issue_count"] == 0, r
    (jd / "vision" / "reading.json").unlink()
    (jd / "vision" / "unavailable.json").write_text(json.dumps({"reason": "view tool missing"}), encoding="utf-8")
    r = race_wait.watch(cfg, job_id, timeout_ms=100)
    assert r["event"] == "vision_unavailable" and r["reason"] == "view tool missing" and r["ocr_ready"] is True, r
    (jd / "vision" / "unavailable.json").unlink()
    r = race_wait.watch(cfg, job_id, timeout_ms=100)
    assert r["event"] == "ocr_ready" and r["timed_out"] is False, r
    # A stop signal makes a late/abandoned vision reading untrusted.
    (jd / "vision" / "reading.json").write_text(json.dumps({"trusted": True}), encoding="utf-8")
    (jd / "vision" / "stop.json").write_text("{}", encoding="utf-8")
    r = race_wait.watch(cfg, job_id, timeout_ms=100)
    assert r["event"] == "ocr_ready", r
    (jd / "vision" / "stop.json").unlink(); (jd / "vision" / "reading.json").unlink()
    ocr_job._write_state(jd, {"job_id": job_id, "state": "failed", "error": "boom"})
    r = race_wait.watch(cfg, job_id, timeout_ms=100)
    assert r["event"] == "failed" and r["ok"] is False, r
    print("PASS race_wait: timeout, vision_ready(trusted), ocr_ready, vision_unavailable, stop file, failed")



def test_auto_discard(td):
    cfg = _cfg(td)
    job_id = "J-test-autostop"
    jd = Path(cfg["outputDir"]) / "jobs" / job_id
    jd.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd, {"job_id": job_id, "state": "evidence_ready", "input_sha256": "e" * 64,
                              "evidence_json": str(jd / "evidence.json"), "tokens_count": 5,
                              "evidence_issue_count": 0, "evidence_blocking_issue_count": 0})
    r = race_wait.watch(cfg, job_id, timeout_ms=100)
    assert r["event"] == "ocr_ready" and r["loser_stopped"] is True and r["vision_stopped"] is True, r
    assert r["evidence_issue_count"] == 0 and r["winner"] == "ocr_text", r
    assert (jd / "vision" / "stop.json").is_file(), "race_wait must write vision stop marker immediately"
    st = json.loads((jd / "state.json").read_text(encoding="utf-8"))
    assert st["winner"] == "ocr_text" and st.get("vision_stopped_at")
    # A late trusted reading after stop must not win.
    (jd / "vision" / "reading.json").write_text(json.dumps({"trusted": True}), encoding="utf-8")
    r = race_wait.watch(cfg, job_id, timeout_ms=100)
    assert r["event"] == "ocr_ready" and r["vision_reading"] is None, r
    # Evidence with issues does NOT auto-discard the other path.
    job2 = "J-test-issues"
    jd2 = Path(cfg["outputDir"]) / "jobs" / job2
    jd2.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd2, {"job_id": job2, "state": "evidence_ready", "input_sha256": "f" * 64,
                               "evidence_json": str(jd2 / "evidence.json"), "tokens_count": 5,
                               "evidence_issue_count": 1, "evidence_blocking_issue_count": 0})
    r = race_wait.watch(cfg, job2, timeout_ms=100)
    assert r["event"] == "timeout" and r["ocr_ready"] is True and r["evidence_issue_count"] == 1 and r["needs_main_vision"] is False, r
    assert r["loser_stopped"] is False and r["vision_stopped"] is False, r
    assert not (jd2 / "vision" / "stop.json").exists(), "OCR with issues must wait for vision, not stop it"
    # When vision returns trusted, race_wait surfaces it (main still reviews both).
    (jd2 / "vision").mkdir(exist_ok=True)
    (jd2 / "vision" / "reading.json").write_text(json.dumps({"trusted": True}), encoding="utf-8")
    r = race_wait.watch(cfg, job2, timeout_ms=100)
    assert r["event"] == "vision_ready" and r["ocr_ready"] is True, r
    # Vision also untrusted -> still doubtful -> main agent may now use ViewImage.
    (jd2 / "vision" / "reading.json").write_text(json.dumps({"trusted": False}), encoding="utf-8")
    r = race_wait.watch(cfg, job2, timeout_ms=100)
    assert r["event"] == "ocr_ready" and r["vision_uncertain"] is True and r["needs_main_vision"] is True, r
    assert not (jd2 / "vision" / "stop.json").exists()
    print("PASS race_wait auto-discard: clean OCR immediately wins; OCR-with-issues waits for vision; both uncertain -> main ViewImage allowed")

def test_vision_first(td):
    """Vision faster: trusted -> auto-cancel OCR immediately; untrusted -> wait for OCR review."""
    cfg = _cfg(td)
    job_id = "J-test-vfirst-trusted"
    jd = Path(cfg["outputDir"]) / "jobs" / job_id
    jd.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd, {"job_id": job_id, "state": "ocr", "input_sha256": "a" * 64,
                              "evidence_json": str(jd / "evidence.json")})
    (jd / "vision").mkdir(exist_ok=True)
    (jd / "vision" / "reading.json").write_text(json.dumps({"trusted": True}), encoding="utf-8")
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
    (jd2 / "vision").mkdir(exist_ok=True)
    (jd2 / "vision" / "reading.json").write_text(json.dumps({"trusted": False}), encoding="utf-8")
    r = race_wait.watch(cfg, job2, timeout_ms=80)
    assert r["event"] == "timeout" and r["vision_uncertain"] is True and r["vision_trusted"] is False, r
    st2 = json.loads((jd2 / "state.json").read_text(encoding="utf-8"))
    assert st2["state"] == "ocr" and not st2.get("winner"), "untrusted vision must NOT cancel OCR"
    # The OCR path reaches clean evidence -> OCR now wins and stops the vision subagent.
    ocr_job._write_state(jd2, {"job_id": job2, "state": "evidence_ready", "input_sha256": "b" * 64,
                               "evidence_json": str(jd2 / "evidence.json"), "tokens_count": 5,
                               "evidence_issue_count": 0, "evidence_blocking_issue_count": 0})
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
    (jd / 'vision').mkdir(exist_ok=True)
    (jd / 'vision' / 'reading.json').write_text(json.dumps({'trusted': True}), encoding='utf-8')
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
    jid = 'J-wait-trusted'
    jd = Path(cfg['outputDir']) / 'jobs' / jid
    jd.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd, {'job_id': jid, 'state': 'ocr', 'launched_at_epoch': time.time(),
                               'autoread_ready': False})
    t0 = time.time()
    out = ocr_job.cmd_wait_trusted(cfg, SimpleNamespace(job_id=jid, timeout_ms=150))
    assert out.get('event') == 'launch_vision' and out.get('timed_out') is True, out
    assert out.get('trusted') is False and 'needs_main_vision' not in out, out
    assert time.time() - t0 >= 0.1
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
    print('PASS wait-trusted gate: trusted OCR wins; otherwise launch_vision at deadline (or earlier on failure)')


def test_launch_and_wait_trusted_detached(td):
    from PIL import Image
    import io, hashlib, copy
    import test_auto_reading as tar
    d = Path(td) / 'launch-detached'; d.mkdir(exist_ok=True)
    cfg = _cfg(d)
    cfg['firstRunState'] = {'accoreConsoleState': 'not_found'}
    im = Image.new('RGB', (18, 18), 'white'); buf = io.BytesIO(); im.save(buf, format='PNG')
    inp = d / 'launch.png'; inp.write_bytes(buf.getvalue())
    prep = ocr_job.cmd_prepare(cfg, SimpleNamespace(file=str(inp), type=None, page=None, force=False))
    assert prep.get('ok') and prep.get('job_id'), prep
    # cmd_launch reads the config file path from cfg._configPath.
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
    oldpp = os.environ.get('PYTHONPATH')
    os.environ['PYTHONPATH'] = str(stubdir) + os.pathsep + str(HERE) + os.pathsep + (oldpp or '')
    try:
        t0 = time.time()
        la = ocr_job.cmd_launch(cfg, SimpleNamespace(job_id=prep['job_id']))
        assert la.get('ok') and la.get('launched') is True and la.get('worker_pid'), la
        assert time.time() - t0 < 3.0, 'launch must return quickly while OCR continues'
        wt = ocr_job.cmd_wait_trusted(cfg, SimpleNamespace(job_id=prep['job_id'], timeout_ms=20000))
        assert wt.get('event') == 'ocr_trusted' and wt.get('autoread_ready') is True, wt
        pid = la.get('worker_pid')
        deadline = time.time() + 15
        while time.time() < deadline and ocr_job._pid_alive(pid, None):
            time.sleep(0.1)
        assert not ocr_job._pid_alive(pid, None), 'detached worker did not exit'
    finally:
        if oldpp is None: os.environ.pop('PYTHONPATH', None)
        else: os.environ['PYTHONPATH'] = oldpp
    print('PASS launch + wait-trusted: detached OCR worker starts fast, trusted result is returned before deadline')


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
        st['state'] = 'ocr'; st['launched_at_epoch'] = time.time()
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
    ocr_job._write_state(jd3, {'job_id': jid3, 'state': 'ocr', 'launched_at_epoch': time.time()})
    t3 = time.time()
    r3 = ocr_job.cmd_wait_trusted(cfg, SimpleNamespace(job_id=jid3, timeout_ms=60000, stall_ms=250))
    assert r3.get('event') == 'launch_vision' and r3.get('ocr_signal') == 'stalled', r3
    assert 0.15 < time.time() - t3 < 2.0
    print('PASS wait-trusted event gate: first-pass untrusted launches immediately; trusted event awakens; only stalled worker hits watchdog')


def test_batch_gate_and_race_select(td):
    cfg = _cfg(td)
    ids = ['J-batchpar-a', 'J-batchpar-b']
    for jid in ids:
        jd = Path(cfg['outputDir']) / 'jobs' / jid; jd.mkdir(parents=True, exist_ok=True)
        ocr_job._write_state(jd, {'job_id': jid, 'state': 'ocr', 'launched_at_epoch': time.time()})
    t = time.time()
    items = batch_job._parallel_wait_trusted(cfg, ids, timeout_ms=400, stall_ms=100000)
    dur = time.time() - t
    assert len(items) == 2 and all(x.get('event') == 'launch_vision' and x.get('timed_out') for x in items), items
    assert dur < 0.8, 'parallel wait should take one timeout, not two: %.2fs' % dur
    # gate() with two trusted synthetic jobs returns both immediately and independently.
    gids = ['J-batchgate-a', 'J-batchgate-b']
    for jid in gids:
        jd = Path(cfg['outputDir']) / 'jobs' / jid; jd.mkdir(parents=True, exist_ok=True)
        ocr_job._write_state(jd, {'job_id': jid, 'state': 'evidence_ready', 'autoread_ready': True,
                                    'evidence_issue_count': 0, 'evidence_json': str(jd / 'evidence.json')})
    g = batch_job.cmd_gate(cfg, SimpleNamespace(job_ids=gids, timeout_ms=2000, stall_ms=2000, full=True))
    assert g.get('ok') and g.get('trusted_job_ids') == gids, g
    assert all(x.get('event') == 'ocr_trusted' for x in g['items']), g['items']
    # Default gate output must stay concise and carry no instruction-like agent_prompt.
    cg = batch_job.cmd_gate(cfg, SimpleNamespace(job_ids=gids, timeout_ms=2000, stall_ms=2000, full=False))
    assert 'items' not in cg and cg.get('trusted_job_ids') == gids, cg
    assert 'agent_prompt' not in json.dumps(cg, ensure_ascii=False), cg
    # select-style race-wait returns one ready event immediately and leaves the other pending.
    rid = 'J-race-select-ready'; pid = 'J-race-select-pending'
    rjd = Path(cfg['outputDir']) / 'jobs' / rid; (rjd / 'vision').mkdir(parents=True, exist_ok=True)
    used = rjd / 'vision' / 'used.png'; used.write_bytes(b'x')
    ocr_job._write_state(rjd, {'job_id': rid, 'state': 'evidence_ready', 'autoread_ready': False,
                                 'evidence_issue_count': 0, 'evidence_json': str(rjd / 'evidence.json')})
    (rjd / 'vision' / 'reading.json').write_text(json.dumps(
        {'trusted': True, 'viewed_images': [str(used)]}), encoding='utf-8')
    pjd = Path(cfg['outputDir']) / 'jobs' / pid; pjd.mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(pjd, {'job_id': pid, 'state': 'ocr'})
    r = batch_job.cmd_race_wait_many(cfg, SimpleNamespace(job_ids=[rid, pid], timeout_ms=1000))
    assert r['events'] and r['events'][0]['job_id'] == rid and r['events'][0]['event'] == 'vision_ready', r
    assert r['events'][0].get('viewed_images') == [str(used)], r['events'][0]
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
    print('PASS vision retry enhance: size-safe zoom tiles replace oversized 3840px candidates')



def test_vision_win_cancel_and_ocr_late_win(td):
    cfg = _cfg(td)
    # Vision becomes trusted while OCR is still doing its auto rotation/upscale.
    jid = 'J-vision-wins-retrying'
    jd = Path(cfg['outputDir']) / 'jobs' / jid; (jd / 'vision').mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd, {'job_id': jid, 'state': 'evidence_ready', 'autoread_ready': False,
                               'auto_retry_done': False, 'auto_retry_plan': 'rotation/upscale',
                               'evidence_issue_count': 0, 'evidence_json': str(jd / 'evidence.json')})
    (jd / 'vision' / 'reading.json').write_text(json.dumps({'trusted': True, 'viewed_images': []}), encoding='utf-8')
    r = race_wait.watch(cfg, jid, timeout_ms=100)
    assert r['event'] == 'vision_ready' and r.get('ocr_cancelled') is True, r
    st = json.loads((jd / 'state.json').read_text(encoding='utf-8'))
    assert st['state'] == 'cancelled' and st.get('cancel_requested'), st
    assert r.get('ocr_ready') is False, r
    # A late trustworthy OCR result (after its first pass failed) wins over a
    # vision reading that became ready around the same time: use OCR, stop vision.
    jid2 = 'J-ocr-late-win'
    jd2 = Path(cfg['outputDir']) / 'jobs' / jid2; (jd2 / 'vision').mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd2, {'job_id': jid2, 'state': 'evidence_ready', 'autoread_ready': True,
                                 'auto_retry_done': True, 'evidence_issue_count': 0,
                                 'evidence_json': str(jd2 / 'evidence.json')})
    (jd2 / 'vision' / 'reading.json').write_text(json.dumps({'trusted': True}), encoding='utf-8')
    r2 = race_wait.watch(cfg, jid2, timeout_ms=100)
    assert r2['event'] == 'ocr_ready' and r2.get('autoread_ready') is True, r2
    assert r2.get('winner') == 'ocr_text' and r2.get('vision_stopped') is True, r2
    assert (jd2 / 'vision' / 'stop.json').is_file()
    # A completed OCR (auto_retry_done true, not trusted) does not get spuriously cancel-called.
    jid3 = 'J-vision-wins-done-ocr'
    jd3 = Path(cfg['outputDir']) / 'jobs' / jid3; (jd3 / 'vision').mkdir(parents=True, exist_ok=True)
    ocr_job._write_state(jd3, {'job_id': jid3, 'state': 'evidence_ready', 'autoread_ready': False,
                                 'auto_retry_done': True, 'evidence_issue_count': 0,
                                 'evidence_json': str(jd3 / 'evidence.json')})
    (jd3 / 'vision' / 'reading.json').write_text(json.dumps({'trusted': True}), encoding='utf-8')
    r3 = race_wait.watch(cfg, jid3, timeout_ms=100)
    assert r3['event'] == 'vision_ready' and r3.get('ocr_cancelled') is False, r3
    print('PASS vision-wins cancels still-retrying OCR; late trusted OCR stops vision and wins')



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
        test_batch_job_prepare_dir(td)
        test_autoread_gate_no_premature_vision_stop(td)
        test_rotate_retry_applies_ready_candidate(td)
        test_rotate_retry_preserves_missing_page_issue(td)
        test_run_auto_rotation(td)
        test_wait_trusted_gate(td)
        test_batch_each_job_has_own_wait_trusted_gate(td)
        test_launch_and_wait_trusted_detached(td)
        test_auto_upscale_after_rotation_fails(td)
        test_source_copy_hash_dedupe(td)
        test_by_key_cache_version_gate(td)
        test_wait_trusted_event_signal(td)
        test_batch_gate_and_race_select(td)
        test_vision_retry_enhance(td)
        test_vision_win_cancel_and_ocr_late_win(td)
    print("PASS all ocr_job protocol tests")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
