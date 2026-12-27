#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline tests: reading_submit -> review -> corrections -> confirmation/cache + scope."""
from __future__ import annotations
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import xyocr_test_temp  # build-stage Windows temp-dir fix (not shipped)

from artifact_store import review_token
from apply_corrections import apply_patch
from geometry_rules import polygon_area
from ocr_contract import READING_SCHEMA, READING_SCHEMA_VERSION
from parcel_select import select_subset
from reading_submit import build_result, submit_to_outputs
from review_result import build_markdown
from review_state import open_issues
import result_store

SHA = "b" * 64
PTS = [(100.001, 200.001), (100.001, 200.101), (100.101, 200.101), (100.101, 200.001)]


def _evidence(pages=1, selected_pages=None):
    page_rows = []
    for i in range(pages):
        page_rows.append({"id": "page-%03d" % (i + 1), "page": i, "image": "page-%03d.png" % (i + 1),
                          "width": 800, "height": 600, "dpi": 200, "source": "pdf_render"})
    meta = {"ocr_engine": "RapidOCRLite", "ocr_engine_version": "5.0.0a18",
            "ocr_version": "PP-OCRv6", "ocr_det_model": "PP-OCRv6_det_small",
            "ocr_rec_model": "PP-OCRv6_rec_small", "ocr_dpi": 200,
            "ocr_det_limit_side_len": 960, "ocr_det_limit_type": "max",
            "ocr_rec_batch_size": 16, "ocr_pipeline": "image_ocr",
            "parser_version": READING_SCHEMA_VERSION, "selected_pages": selected_pages or []}
    return {"schema": "xyocr.evidence.v1", "input_sha256": SHA, "file": "synthetic.png",
            "pages": page_rows, "tokens": [{"id": "ocr:t0001", "page": 0, "text": "A1 100.001 200.001",
                                            "bbox": [0, 0, 10, 10], "confidence": 0.99}],
            "issues": [], "meta": meta}


def _point(order, pid, x, y, page=0, **kw):
    d = {"order": order, "point_id": pid, "x": x, "y": y, "page": page, "source": "vision",
         "certainty": "high", "evidence_refs": ["page-001"], "notes": ""}
    d.update(kw)
    return d


def _reading(points=None, page=0, **kw):
    if points is None:
        points = [_point(i + 1, "A%d" % (i + 1), x, y, page) for i, (x, y) in enumerate(PTS)]
    r = {"schema": READING_SCHEMA, "input_sha256": SHA, "source": "vision",
         "parcels": [{"id": "parcel_01", "name": "测试宗地", "page": page, "points": points}],
         "issues": []}
    r.update(kw)
    return r


def test_success_confirm_cache(td):
    out = td / "objects"
    ev = _evidence()
    reading = _reading()
    dest, doc = submit_to_outputs(reading, ev, output_dir=out)
    assert Path(dest).is_file()
    assert doc["review_state"]["status"] == "ready", doc["review_state"]
    assert doc["reading_schema_version"] == READING_SCHEMA_VERSION
    assert len(doc["points"]) == 4 and doc["parcels"][0]["point_count"] == 4
    assert doc["parcels"][0]["area_m2"] == polygon_area(doc["points"])
    assert doc["review_token"] == review_token(doc)
    hit = result_store.lookup(out, SHA, {"kind": "full"})
    assert hit and hit["tier"] == "current" and hit["doc"]["revision"] == 0
    receipt = result_store.confirm_result(out, dest, doc["review_token"])
    assert receipt["revision"] == 0 and receipt["accepted_blocking_issue_ids"] == []
    hit = result_store.lookup(out, SHA, {"kind": "full"})
    assert hit["tier"] == "confirmed"
    assert (out / "latest.json").is_file()
    assert json.loads((out / "latest.json").read_text(encoding="utf-8"))["revision"] == 0

    patch = {"note": "调一个点", "corrections": [{"action": "set_point", "order": 2, "x": 100.002, "y": 200.101}]}
    pf = td / "patch.json"
    pf.write_text(json.dumps(patch, ensure_ascii=False), encoding="utf-8")
    cp = subprocess.run([sys.executable, str(HERE / "apply_corrections.py"), "--input", str(dest), "--patch", str(pf)],
                        capture_output=True, text=True, encoding="utf-8")
    outj = json.loads(cp.stdout)
    assert outj.get("ok"), outj
    assert outj["revision"] == 1 and outj["review_token"] != doc["review_token"]
    assert outj["diff"]["points_changed"], outj["diff"]
    newdest = Path(outj["saved_to"])
    assert newdest.is_file() and newdest.with_suffix(".csv").is_file()
    assert "BLOCKED" not in outj["markdown"]
    hit = result_store.lookup(out, SHA, {"kind": "full"})
    assert hit["tier"] == "current" and hit["doc"]["revision"] == 1
    assert json.loads((out / "latest.json").read_text(encoding="utf-8"))["revision"] == 0
    try:
        result_store.confirm_result(out, dest, doc["review_token"])
        raise AssertionError("old token must be rejected")
    except ValueError as exc:
        assert "STALE_REVIEW_RESULT" in str(exc)
    result_store.confirm_result(out, newdest, outj["review_token"])
    assert json.loads((out / "latest.json").read_text(encoding="utf-8"))["revision"] == 1
    assert result_store.lookup(out, SHA, {"kind": "full"})["tier"] == "confirmed"
    md = build_markdown(json.loads(newdest.read_text(encoding="utf-8")), 0, show_diff=True)
    assert "更正 diff" in md and "100.002" in md
    print("PASS reading submit / confirmation / correction / cache")


def test_geometry_revalidation():
    ev = _evidence()
    two = _reading(points=[_point(1, "A1", *PTS[0]), _point(2, "A2", *PTS[1])])
    doc = build_result(two, ev)
    assert doc["review_state"]["status"] == "needs_correction", doc["review_state"]
    assert any(i["kind"] == "parcel_too_few_points" and i["blocking"] for i in doc["issues"])
    fixed = apply_patch(doc, [{"action": "add_point", "parcel_id": "parcel_01", "point_id": "A3",
                               "x": 100.101, "y": 200.101}], note="补点")
    assert fixed["review_state"]["status"] == "ready", fixed["review_state"]
    assert not [i for i in fixed["issues"] if i["kind"] == "parcel_too_few_points" and i["status"] == "open"]
    assert any(i["kind"] == "parcel_too_few_points" and i["status"] == "resolved" for i in fixed["issues"])
    assert len(doc["points"]) == 2, "original must be unchanged"
    deleted = apply_patch(fixed, [{"action": "delete_point", "order": 3}], note="删点")
    assert deleted["review_state"]["status"] == "needs_correction"
    assert any(i["kind"] == "parcel_too_few_points" and i["status"] == "open" for i in deleted["issues"])
    assert deleted["parcels"][0]["point_count"] == 2 and deleted["parcels"][0]["area_m2"] >= 0
    print("PASS geometry revalidation (too few points <-> ready)")


def test_invalid_values_rejected():
    ev = _evidence()
    doc = build_result(_reading(), ev)
    for op in (
        {"action": "add_point", "parcel_id": "parcel_01", "point_id": "X1", "x": 1e20, "y": 1},
        {"action": "set_point", "order": 1, "converted_x": 1e20},
        {"action": "set_point", "order": 1, "x": 1e20},
        {"action": "add_point", "parcel_id": "parcel_01", "point_id": "X2", "x": 1, "y": 2, "converted_y": 1e20},
    ):
        try:
            apply_patch(doc, [op])
            raise AssertionError("accepted invalid op: %r" % (op,))
        except ValueError:
            pass
    print("PASS invalid coordinates rejected for set_point/add_point/converted")


def test_validation_issues():
    ev = _evidence()
    low = _reading(points=[_point(1, "A1", *PTS[0], certainty="low"), _point(2, "A2", *PTS[1]), _point(3, "A3", *PTS[2])])
    d = build_result(low, ev)
    assert any(i["kind"] == "low_certainty_point" and i["blocking"] for i in d["issues"])
    assert d["review_state"]["status"] == "needs_correction"
    norefs = _reading(points=[_point(1, "A1", *PTS[0], evidence_refs=[]), _point(2, "A2", *PTS[1]), _point(3, "A3", *PTS[2])])
    d = build_result(norefs, ev)
    assert any(i["kind"] == "missing_evidence_ref" and i["blocking"] for i in d["issues"])
    huge = _reading(points=[_point(1, "A1", 1e20, 2), _point(2, "A2", *PTS[1]), _point(3, "A3", *PTS[2])])
    d = build_result(huge, ev)
    assert any(i["kind"] == "coordinate_invalid" and i["blocking"] for i in d["issues"])
    assert len(d["points"]) == 2
    noev = _reading(source="ocr_text")
    d = build_result(noev, None)
    assert any(i["kind"] == "missing_evidence" and i["blocking"] for i in d["issues"])
    try:
        build_result(dict(_reading(), input_sha256="c" * 64), ev)
        raise AssertionError("sha mismatch must fail")
    except ValueError:
        pass
    print("PASS validation issues: low certainty, missing evidence refs, invalid coordinate, sha mismatch")


def test_dedupe():
    pts = [_point(1, "A1", 0, 0), _point(2, "A1", 0, 0), _point(3, "A2", 0, 10),
           _point(4, "A3", 10, 10), _point(5, "A1", 0, 0)]
    d = build_result(_reading(points=pts), _evidence())
    assert d["parcels"][0]["point_count"] == 3, d["parcels"][0]["point_count"]
    assert d["parcels"][0]["dedupe_counts"]["adjacent"] == 1
    assert d["parcels"][0]["dedupe_counts"]["closing"] == 1
    assert len(d["points"]) == 3
    assert not any(i.get("kind") == "duplicate_point_id" for i in d["issues"]), d["issues"]
    assert d["review_state"]["status"] == "ready", d["review_state"]
    print("PASS duplicate coordinates counted and deduped (visible in dedupe_counts)")


def test_parcel_subset_and_scope():
    ev = _evidence(pages=2)
    p1 = [_point(1, "A1", 0, 0, 0, evidence_refs=["page-001"]), _point(2, "A2", 0, 10, 0, evidence_refs=["page-001"]),
          _point(3, "A3", 10, 10, 0, evidence_refs=["page-001"])]
    p2 = [_point(1, "B1", 20, 20, 1, evidence_refs=["page-002"]), _point(2, "B2", 20, 30, 1, evidence_refs=["page-002"]),
          _point(3, "B3", 30, 30, 1, evidence_refs=["page-002"])]
    reading = {"schema": READING_SCHEMA, "input_sha256": SHA, "source": "vision",
               "parcels": [{"id": "parcel_01", "name": "第一块", "page": 0, "points": p1},
                           {"id": "parcel_02", "name": "第二块", "page": 1, "points": p2}],
               "issues": [{"id": "issue_0001", "kind": "ambiguous_coordinate", "blocking": True, "page": 1,
                           "parcel_id": "parcel_02", "message": "第二宗存疑"}]}
    doc = build_result(reading, ev)
    assert doc["review_state"]["status"] == "needs_correction"
    before = len(doc["issues"])
    sel = select_subset(doc, [doc["parcels"][0]], "第一块")
    assert [p["id"] for p in sel["parcels"]] == ["parcel_01"]
    assert all(i.get("parcel_id") != "parcel_02" for i in sel["issues"])
    assert sel["review_state"]["status"] == "ready"
    assert sel["page_index"] and all(pg["parcel_ids"] == ["parcel_01"] for pg in sel["page_index"])
    assert sel["page_index"][0]["page"] == 0
    assert len(doc["issues"]) == before, "original must be unchanged (deep copy)"
    assert "selection" in sel and sel["selection"]["matched_parcel_ids"] == ["parcel_01"]

    with tempfile.TemporaryDirectory(dir=str(ROOT / "logs")) as sd:
        out = Path(sd)
        dest, full_doc = submit_to_outputs(reading, ev, output_dir=out)
        full_token = full_doc["review_token"]
        page_ev = _evidence(pages=1, selected_pages=[0])
        pd, page_doc = submit_to_outputs(_reading(), page_ev, output_dir=out)
        assert page_doc["meta"]["selected_pages"] == [0]
        assert result_store.lookup(out, SHA, {"kind": "pages", "pages": [0]}) is not None
        assert result_store.lookup(out, SHA, {"kind": "full"})["doc"]["review_token"] == full_token
        result_store.confirm_result(out, dest, full_token)
        assert result_store.lookup(out, SHA, {"kind": "full"})["tier"] == "confirmed"
        assert result_store.lookup(out, SHA, {"kind": "pages", "pages": [0]})["tier"] == "current"
    print("PASS parcel subset filters issues/page_index; page scope isolated from full cache")


def test_vision_only_without_evidence():
    rd = _reading(); rd["source"] = "vision"; rd["trusted"] = True
    doc = build_result(rd, None)
    assert doc["review_state"]["status"] == "ready", doc["review_state"]
    assert not [i for i in doc["issues"] if i["kind"] == "missing_evidence"]
    assert doc["source"] == "vision" and doc["trusted"] is True
    r2 = _reading(); r2["source"] = "vision"; r2["trusted"] = False
    d2 = build_result(r2, None)
    assert any(i["kind"] == "reading_marked_untrusted" and i["blocking"] for i in d2["issues"])
    cfg = {"ocrVersion": "PP-OCRv6", "ocrDetModel": "PP-OCRv6_det_small",
           "ocrRecModel": "PP-OCRv6_rec_small", "ocrDpi": 200, "ocrDetLimitSideLen": 960,
           "ocrDetLimitType": "max", "ocrRecBatchSize": 16, "ocrEngineVersion": "5.0.0a18"}
    with tempfile.TemporaryDirectory(dir=str(ROOT / "logs")) as sd:
        out = Path(sd)
        dest, doc = submit_to_outputs(rd, None, output_dir=out, cfg=cfg)
        assert result_store.lookup(out, SHA, {"kind": "full"}, cfg) is not None
        result_store.confirm_result(out, dest, doc["review_token"])
        assert result_store.lookup(out, SHA, {"kind": "full"}, cfg)["tier"] == "confirmed"
    print("PASS vision-only reading without OCR evidence: trusted, untrusted flag, confirmed cache")



def test_cli_stdin_and_show_review():
    """reading JSON can go through stdin; --show-review returns the confirmation table in the same call."""
    with tempfile.TemporaryDirectory(dir=str(ROOT / "logs")) as sd:
        out = Path(sd)
        cfg = {"installRoot": str(out), "outputDir": str(out / "objects"), "logDir": str(out / "logs"),
               "ocrVersion": "PP-OCRv6", "ocrDetModel": "PP-OCRv6_det_small",
               "ocrRecModel": "PP-OCRv6_rec_small", "ocrDpi": 200}
        cfgp = out / "config.json"; cfgp.write_text(json.dumps(cfg), encoding="utf-8")
        evp = out / "evidence.json"; evp.write_text(json.dumps(_evidence(), ensure_ascii=False), encoding="utf-8")
        rd = _reading(); rd["source"] = "ocr_text"; rd["trusted"] = True
        cp = subprocess.run([sys.executable, str(HERE / "reading_submit.py"), "--reading", "-", "--evidence", str(evp),
                             "--config", str(cfgp), "--show-review"], input=json.dumps(rd, ensure_ascii=False),
                            text=True, encoding="utf-8", capture_output=True, cwd=str(ROOT))
        assert cp.returncode == 0, (cp.stdout, cp.stderr)
        assert "## 识别结果" in cp.stdout and "REVIEW_TOKEN=" in cp.stdout and "| 1 |" in cp.stdout, cp.stdout[:1000]
        assert not list((out / "objects").glob("*-reading.json")), "no reading file should be required"
        assert "reading_json" not in cp.stdout or "None" not in cp.stdout.split("reading_json")[-1][:20]
    print("PASS CLI stdin reading without a reading file + combined review result")

def _write_cfg(out):
    cfg = {"installRoot": str(out), "outputDir": str(out), "logDir": str(out / "logs")}
    p = out / "config.json"
    p.write_text(json.dumps(cfg), encoding="utf-8")
    return p


def _two_parcel_reading():
    p1 = [_point(1, "A1", 0, 0, 0, evidence_refs=["page-001"]),
          _point(2, "A2", 0, 10, 0, evidence_refs=["page-001"]),
          _point(3, "A3", 10, 10, 0, evidence_refs=["page-001"])]
    p2 = [_point(1, "B1", 20, 20, 1, evidence_refs=["page-002"]),
          _point(2, "B2", 20, 30, 1, evidence_refs=["page-002"]),
          _point(3, "B3", 30, 30, 1, evidence_refs=["page-002"])]
    return {"schema": READING_SCHEMA, "input_sha256": SHA, "source": "vision",
            "parcels": [{"id": "parcel_01", "name": "第一块", "page": 0, "points": p1},
                         {"id": "parcel_02", "name": "第二块", "page": 1, "points": p2}],
            "issues": []}


def test_result_select_provenance_staleness_and_config():
    ev = _evidence(pages=2)
    reading = _two_parcel_reading()
    with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as sd:
        out = Path(sd)
        cfgp = _write_cfg(out)
        dest, doc = submit_to_outputs(reading, ev, output_dir=out)
        result_store.confirm_result(out, dest, doc['review_token'])
        cp = subprocess.run([sys.executable, str(HERE / 'result_select.py'), '--input', str(dest),
                             '--parcel', 'parcel_01', '--config', str(cfgp),
                             '--deliver-dir', str(out / 'deliver')],
                            capture_output=True, text=True, encoding='utf-8')
        assert cp.returncode == 0, cp.stdout + cp.stderr
        selout = json.loads(cp.stdout)
        assert selout.get('ok'), selout
        selpath = Path(selout['saved_to'])
        sel = json.loads(selpath.read_text(encoding='utf-8'))
        assert 'confirmation' not in sel and 'last_diff' not in sel, list(sel)
        df = sel.get('derived_from') or {}
        assert df.get('revision') == 0 and df.get('review_token') == doc['review_token'], df
        assert df.get('scope_key') == 'full', df
        assert '用户确认的修订' not in build_markdown(sel)
        hit = result_store.lookup(out, SHA, {'kind': 'parcel', 'parcel_ids': ['parcel_01']})
        assert hit is not None and hit['tier'] == 'current', hit
        result_store.confirm_result(out, selpath, sel['review_token'])

        patch = {'note': '改一点', 'corrections': [{'action': 'set_point', 'order': 1, 'x': 0.5}]}
        pf = out / 'patch.json'; pf.write_text(json.dumps(patch, ensure_ascii=False), encoding='utf-8')
        cp2 = subprocess.run([sys.executable, str(HERE / 'apply_corrections.py'), '--input', str(dest),
                              '--patch', str(pf), '--config', str(cfgp)],
                             capture_output=True, text=True, encoding='utf-8')
        outj2 = json.loads(cp2.stdout)
        assert outj2.get('ok') and outj2.get('revision') == 1, (outj2, cp2.stderr)
        newfull = Path(outj2['saved_to'])
        assert result_store.lookup(out, SHA, {'kind': 'parcel', 'parcel_ids': ['parcel_01']}) is None
        assert not result_store.is_current_revision(out, sel, selpath)
        try:
            result_store.confirm_result(out, selpath, sel['review_token'])
            raise AssertionError('stale derived subset must not confirm')
        except ValueError as exc:
            assert 'STALE_REVIEW_RESULT' in str(exc)
        cp3 = subprocess.run([sys.executable, str(HERE / 'result_select.py'), '--input', str(dest),
                              '--parcel', 'parcel_01', '--config', str(cfgp)],
                             capture_output=True, text=True, encoding='utf-8')
        o3 = json.loads(cp3.stdout)
        assert o3.get('ok') is False and 'STALE_REVIEW_RESULT' in o3.get('error', ''), o3
        cp4 = subprocess.run([sys.executable, str(HERE / 'apply_corrections.py'), '--input', str(dest),
                              '--patch', str(pf), '--config', str(cfgp)],
                             capture_output=True, text=True, encoding='utf-8')
        o4 = json.loads(cp4.stdout)
        assert o4.get('ok') is False and 'STALE_REVIEW_RESULT' in o4.get('error', ''), o4
        assert result_store.lookup(out, SHA, {'kind': 'full'})['doc']['revision'] == 1
        # Re-selecting from the current revision yields a fresh, confirmable subset.
        cp5 = subprocess.run([sys.executable, str(HERE / 'result_select.py'), '--input', str(newfull),
                              '--parcel', 'parcel_01', '--config', str(cfgp),
                              '--deliver-dir', str(out / 'deliver')],
                             capture_output=True, text=True, encoding='utf-8')
        o5 = json.loads(cp5.stdout)
        assert o5.get('ok'), (o5, cp5.stdout, cp5.stderr)
        sel2 = json.loads(Path(o5['saved_to']).read_text(encoding='utf-8'))
        assert sel2['derived_from']['revision'] == 1, sel2['derived_from']
        result_store.confirm_result(out, Path(o5['saved_to']), o5['review_token'])
    print('PASS result_select provenance: --config, derived_from, stale subset rejected, reselect works')


def test_export_coords_accepts_config():
    with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as sd:
        out = Path(sd)
        cfgp = _write_cfg(out)
        ev = _evidence()
        dest, doc = submit_to_outputs(_reading(), ev, output_dir=out)
        outp = out / 'coords.csv'
        cp = subprocess.run([sys.executable, str(HERE / 'export_coords.py'), '--input', str(dest),
                             '--output', str(outp), '--format', 'csv', '--config', str(cfgp)],
                            capture_output=True, text=True, encoding='utf-8')
        assert cp.returncode == 0, cp.stdout + cp.stderr
        assert json.loads(cp.stdout).get('ok'), cp.stdout
        assert outp.is_file() and 'point_id' in outp.read_text(encoding='utf-8-sig').splitlines()[0]
        assert (out / 'logs' / 'activity.log').is_file(), 'audit log must use cfg.logDir'
    print('PASS export_coords --config: CLI accepts it and writes the audit log')


def test_geometry_self_intersection_duplicate_vertex():
    ev = _evidence()
    bow = [(0, 0), (10, 10), (10, 0), (0, 10)]
    pts = [_point(i + 1, 'A%d' % (i + 1), x, y) for i, (x, y) in enumerate(bow)]
    d = build_result(_reading(points=pts), ev)
    assert any(i['kind'] == 'parcel_self_intersects' and i['blocking'] and i['status'] == 'open'
               for i in d['issues']), d['issues']
    assert d['review_state']['status'] == 'needs_correction'
    fixed = apply_patch(d, [{'action': 'set_point', 'order': 2, 'y': 0},
                            {'action': 'set_point', 'order': 3, 'y': 10}])
    assert fixed['review_state']['status'] == 'ready', fixed['review_state']
    assert not [i for i in fixed['issues'] if i['kind'] == 'parcel_self_intersects' and i['status'] == 'open']
    again = apply_patch(fixed, [{'action': 'set_point', 'order': 2, 'y': 10}])
    assert any(i['kind'] == 'parcel_self_intersects' and i['status'] == 'open' for i in again['issues'])
    # A concave but simple polygon must not be reported.
    concave = [(0, 0), (10, 0), (10, 10), (5, 5), (0, 10)]
    pts = [_point(i + 1, 'C%d' % (i + 1), x, y) for i, (x, y) in enumerate(concave)]
    dc = build_result(_reading(points=pts), ev)
    assert dc['review_state']['status'] == 'ready', dc['review_state']
    # A non-adjacent repeated vertex is blocking.
    dup = [(0, 0), (10, 0), (10, 10), (10, 0), (0, 10)]
    pts = [_point(i + 1, 'D%d' % (i + 1), x, y) for i, (x, y) in enumerate(dup)]
    dd = build_result(_reading(points=pts), ev)
    assert any(i['kind'] == 'duplicate_vertex' and i['blocking'] for i in dd['issues']), dd['issues']
    # Making a neighbouring point land on the same coordinate is caught after a correction.
    base = build_result(_reading(), ev)
    z = apply_patch(base, [{'action': 'set_point', 'order': 2, 'x': 100.001, 'y': 200.001}])
    assert any(i['kind'] == 'duplicate_vertex' and i['blocking'] for i in z['issues']), z['issues']
    assert z['review_state']['status'] == 'needs_correction'
    print('PASS geometry topology: self-intersection, duplicate vertex, concave polygon allowed')

def test_duplicate_id_and_area_revalidation_after_corrections():
    ev = _evidence()
    base = build_result(_reading(), ev)
    dup = apply_patch(base, [{"action": "set_point", "order": 2, "point_id": "A1"}])
    assert any(i["kind"] == "duplicate_point_id" and i["blocking"] and i["status"] == "open"
               for i in dup["issues"]), dup["issues"]
    assert dup["review_state"]["status"] == "needs_correction"
    fixed = apply_patch(dup, [{"action": "set_point", "order": 2, "point_id": "A2"}])
    assert not any(i["kind"] == "duplicate_point_id" and i["status"] == "open" for i in fixed["issues"]), fixed["issues"]
    assert fixed["review_state"]["status"] == "ready", fixed["review_state"]

    rd = _reading(); rd["parcels"][0]["declared_area_m2"] = 100
    doc = build_result(rd, ev)
    assert any(i["kind"] == "area_mismatch" and i["status"] == "open" for i in doc["issues"]), doc["issues"]
    assert doc["review_state"]["status"] == "needs_review"
    # 将当前 0.1x0.1 的方框改成 10x10：重算面积后 area_mismatch 应自动解决。
    sq = [{"action": "set_point", "order": 1, "x": 0, "y": 0},
          {"action": "set_point", "order": 2, "x": 0, "y": 10},
          {"action": "set_point", "order": 3, "x": 10, "y": 10},
          {"action": "set_point", "order": 4, "x": 10, "y": 0}]
    ok = apply_patch(doc, sq)
    assert ok["parcels"][0]["area_m2"] == 100.0
    assert all(i["status"] != "open" for i in ok["issues"] if i["kind"] == "area_mismatch"), ok["issues"]
    assert ok["review_state"]["status"] == "ready", ok["review_state"]
    bad = apply_patch(ok, [{"action": "set_point", "order": 1, "x": 50}])
    assert any(i["kind"] == "area_mismatch" and i["status"] == "open" for i in bad["issues"]), bad["issues"]
    print("PASS post-dedupe validation and correction revalidation: duplicate point id and area mismatch refresh")



def test_point_id_must_exist_in_ocr_evidence():
    ev = _evidence()
    pts = [_point(1, 'A1', *PTS[0]), _point(2, 'A2', *PTS[1]), _point(3, 'J11', *PTS[2])]
    rd = _reading(points=pts, source='ocr_text')
    rd['trusted'] = True
    d = build_result(rd, ev)
    bad = [i for i in d['issues'] if i['kind'] == 'point_id_unverified' and i.get('point_id') == 'J11']
    assert bad and bad[0]['blocking'], d['issues']
    assert d['review_state']['status'] == 'needs_correction'
    # When every point id exists as an OCR token piece the check passes.
    ev2 = _evidence()
    ev2['tokens'] = list(ev['tokens']) + [
        {'id': 'ocr:t0002', 'page': 0, 'text': 'A2', 'bbox': [0, 0, 1, 1], 'confidence': 0.99},
        {'id': 'ocr:t0003', 'page': 0, 'text': 'A3', 'bbox': [0, 0, 1, 1], 'confidence': 0.99},
    ]
    pts = [_point(1, 'A1', *PTS[0]), _point(2, 'A2', *PTS[1]), _point(3, 'A3', *PTS[2])]
    d2 = build_result(_reading(points=pts, source='ocr_text'), ev2)
    assert not [i for i in d2['issues'] if i['kind'] == 'point_id_unverified'], d2['issues']
    assert d2['review_state']['status'] == 'ready', d2['review_state']
    # A vision reading has no OCR-evidence id constraint.
    d3 = build_result(_reading(points=pts), ev)
    assert not [i for i in d3['issues'] if i['kind'] == 'point_id_unverified']
    print('PASS point id must exist in OCR text for ocr_text/both readings (blocking otherwise)')

def test_preauthorization_gate_and_audit():
    ev = _evidence()
    with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as sd:
        out = Path(sd)
        dest, doc = submit_to_outputs(_reading(), ev, output_dir=out)
        assert result_store.preauthorization_allows(doc) is False
        doc2, receipt = result_store.record_preauthorization(out, dest, '无存疑点的直接绘制，存疑的再确认')
        assert doc2.get('preauthorize_ready') is True
        pa = doc2.get('preauthorization') or {}
        assert pa.get('note') == '无存疑点的直接绘制，存疑的再确认'
        assert pa.get('review_token') == doc['review_token']
        assert Path(pa.get('receipt', '')).is_file()
        assert receipt.get('schema') == 'xyocr.preauthorization.v1'
        assert result_store.preauthorization_allows(doc2) is True
        # An open issue (even warning) disqualifies the preauthorized fast draw.
        d_issue = json.loads(json.dumps(doc2))
        d_issue['issues'] = [{'id': 'x1', 'kind': 'x', 'blocking': False, 'status': 'open', 'message': 'x'}]
        assert result_store.preauthorization_allows(d_issue) is False
        # Tampering with revision / coordinates / scope invalidates the receipt.
        d_rev = json.loads(json.dumps(doc2)); d_rev['revision'] = 9
        assert result_store.preauthorization_allows(d_rev) is False
        d_pts = json.loads(json.dumps(doc2)); d_pts['points'][0]['x'] += 1.0
        assert result_store.preauthorization_allows(d_pts) is False
        # Selecting a parcel is a new scope: the parent's preauthorization is cleared
        # and the subset needs its own explicit confirmation (or a new preauth).
        sub = select_subset(doc2, doc2['parcels'], 'parcel_01', source_saved_to=str(dest))
        assert 'preauthorize_ready' not in sub and 'preauthorization' not in sub, list(sub)
        assert result_store.preauthorization_allows(sub) is False
        # A corrected revision is new data: the old preauthorization does not carry.
        fixed = apply_patch(doc2, [{'action': 'set_point', 'order': 2, 'x': 100.002, 'y': 200.101}])
        assert not fixed.get('preauthorize_ready') and not fixed.get('preauthorization')
        assert review_token(fixed) != doc2['review_token']
        assert result_store.preauthorization_allows(fixed) is False
        # CLI: reading_submit --preauthorize-ready records the authorization receipt.
        cfgp = _write_cfg(out)
        evp = out / 'ev.json'; evp.write_text(json.dumps(ev), encoding='utf-8')
        outp = out / 'preauth-cli.json'
        cp = subprocess.run([sys.executable, str(HERE / 'reading_submit.py'), '--reading', '-',
                             '--evidence', str(evp), '--config', str(cfgp), '--out', str(outp),
                             '--preauthorize-ready', '--preauthorize-note', '用户原话'],
                            input=json.dumps(_reading()), text=True, encoding='utf-8', capture_output=True)
        assert cp.returncode == 0, cp.stdout + cp.stderr
        assert json.loads(cp.stdout).get('ok'), cp.stdout
        d3 = json.loads(outp.read_text(encoding='utf-8'))
        assert d3.get('preauthorize_ready') is True and d3['preauthorization']['note'] == '用户原话'
    print('PASS preauthorization: receipt bound to scope/revision/token; new scope and corrections require fresh confirmation')

def test_missing_point_ids_are_generated_labels_not_blocked():
    ev = _evidence()
    pts = [{'order': i + 1, 'x': x, 'y': y, 'page': 0, 'source': 'ocr_text', 'certainty': 'high',
            'evidence_refs': ['page-001']} for i, (x, y) in enumerate(PTS[:3])]
    rd = {'schema': READING_SCHEMA, 'input_sha256': SHA, 'source': 'ocr_text',
          'parcels': [{'id': 'parcel_01', 'name': '没有点号的表', 'page': 0, 'points': pts}], 'issues': []}
    d = build_result(rd, ev)
    assert not [i for i in d['issues'] if i['kind'] == 'point_id_unverified'], d['issues']
    assert [p['point_id'] for p in d['points']] == ['P1', 'P2', 'P3']
    assert all(p.get('point_id_source') == 'generated' for p in d['points'])
    assert d['review_state']['status'] == 'ready', d['review_state']
    # Declaring generated labels explicitly (while supplying point_id) is accepted too.
    pts2 = [dict(p, point_id='P%d' % (i + 1), point_id_source='generated') for i, p in enumerate(pts)]
    rd2 = dict(rd, parcels=[{'id': 'parcel_01', 'name': 'x', 'page': 0, 'points': pts2}])
    d2 = build_result(rd2, ev)
    assert not [i for i in d2['issues'] if i['kind'] == 'point_id_unverified'], d2['issues']
    assert d2['review_state']['status'] == 'ready'
    # Claiming a real-looking id that is absent from OCR text is still blocking.
    pts3 = [dict(p) for p in pts2]
    pts3[0]['point_id'] = 'J99'; pts3[0]['point_id_source'] = 'reading'
    rd3 = dict(rd, parcels=[{'id': 'parcel_01', 'name': 'x', 'page': 0, 'points': pts3}])
    d3 = build_result(rd3, ev)
    assert any(i['kind'] == 'point_id_unverified' and i['point_id'] == 'J99' and i['blocking'] for i in d3['issues'])
    print('PASS no point-id source: system labels P1..Pn, generated ids not blocking, fabricated ids still blocking')

def test_user_coords_csv_and_text_fast_path():
    import user_coords
    csv_text = '点号,X(m),Y(m)\nJ1,100.001,200.001\nJ2,100.001,200.101\nJ3,100.101,200.101\n'
    rd = user_coords.build_user_reading(csv_text, filename='coords.csv')
    assert rd['source'] == 'user' and rd['parcels'][0]['points'][0]['point_id'] == 'J1'
    d = build_result(rd, None)
    assert d['review_state']['status'] == 'ready', d['review_state']
    assert all(p['source'] == 'user' for p in d['points'])
    # Headerless whitespace text: point_id x y per line.
    txt = 'J1 100.001 200.001\nJ2 100.001 200.101\nJ3 100.101 200.101\n'
    d2 = build_result(user_coords.build_user_reading(txt), None)
    assert [p['point_id'] for p in d2['points']] == ['J1', 'J2', 'J3']
    assert d2['review_state']['status'] == 'ready'
    # No point ids at all: two numeric columns -> generated P labels (not blocked as user source).
    d3 = build_result(user_coords.build_user_reading('100.001 200.001\n100.001 200.101\n100.101 200.101\n'), None)
    assert [p['point_id'] for p in d3['points']] == ['P1', 'P2', 'P3']
    assert d3['review_state']['status'] == 'ready', d3['review_state']
    # Bad numbers fail with a clear row error.
    try:
        user_coords.parse_coordinate_text('J1 100.0 abc\n')
        raise AssertionError('non-numeric must fail')
    except ValueError:
        pass
    with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as sd:
        out = Path(sd)
        cfgp = _write_cfg(out)
        cp = subprocess.run([sys.executable, str(HERE / 'user_coords.py'), '--input', '-',
                             '--config', str(cfgp), '--show-review'], input=csv_text,
                            text=True, encoding='utf-8', capture_output=True)
        assert cp.returncode == 0, cp.stdout + cp.stderr
        assert '## 识别结果' in cp.stdout and 'REVIEW_TOKEN=' in cp.stdout, cp.stdout[:800]
        assert '| 1 |' in cp.stdout and 'J1' in cp.stdout
    print('PASS user-provided CSV/text: no OCR path, validated, table + token; P labels when ids absent')

def test_user_coords_order_column():
    import user_coords
    csv_text = 'order,point_id,x,y\n3,C,4,1\n1,A,0,0\n4,D,0,1\n2,B,4,0\n'
    rd = user_coords.build_user_reading(csv_text, filename='ordered.csv')
    d = build_result(rd, None)
    assert d['review_state']['status'] == 'ready', d['review_state']
    assert [p['point_id'] for p in d['points']] == ['A', 'B', 'C', 'D']
    assert [round(p['order']) for p in d['points']] == [1, 2, 3, 4]
    assert d['parcels'][0]['area_m2'] == 4.0, d['parcels'][0]['area_m2']
    # Headerless numeric first column is also an order column.
    rd2 = user_coords.build_user_reading('3,4,1\n1,0,0\n4,0,1\n2,4,0\n')
    d2 = build_result(rd2, None)
    assert d2['review_state']['status'] == 'ready'
    assert [(p['x'], p['y']) for p in d2['points']] == [(0.0, 0.0), (4.0, 0.0), (4.0, 1.0), (0.0, 1.0)]
    # Duplicate, missing and non-integer orders are blocking (not silently renumbered).
    for bad_text, kind in (
            ('order,x,y\n1,0,0\n1,4,0\n2,4,1\n3,0,1\n', 'user_order_duplicate'),
            ('order,x,y\n1,0,0\n2,4,0\n4,4,1\n5,0,1\n', 'user_order_invalid'),
            ('order,x,y\n1,0,0\n,4,0\n2,4,1\n3,0,1\n', 'user_order_invalid'),
            ('order,x,y\n1,0,0\n1.5,4,0\n2,4,1\n3,0,1\n', 'user_order_invalid')):
        db = build_result(user_coords.build_user_reading(bad_text), None)
        assert db['review_state']['status'] != 'ready', (bad_text, db['review_state'])
        assert any(i['kind'] == kind and i['blocking'] for i in db['issues']), (bad_text, db['issues'])
    # The same integer order values in different parcels do not conflict.
    both = ('parcel,order,point_id,x,y\n'
            'A,2,A2,4,0\nA,1,A1,0,0\nA,3,A3,4,1\n'
            'B,1,B1,0,0\nB,3,B3,4,1\nB,2,B2,0,1\n')
    dboth = build_result(user_coords.build_user_reading(both), None)
    assert dboth['review_state']['status'] == 'ready', dboth['review_state']
    assert [p['point_id'] for p in dboth['points']][:3] == ['A1', 'A2', 'A3']
    print('PASS user coords order: per-parcel integer order validated, sorted; duplicate/gap/non-integer blocking')



def test_out_no_overwrite_and_sha_validation():
    import hashlib as _hashlib
    ev = _evidence()
    with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as sd:
        out = Path(sd)
        cfgp = _write_cfg(out)
        evp = out / 'ev.json'; evp.write_text(json.dumps(ev), encoding='utf-8')
        outp = out / 'fixed-out.json'
        cmd = [sys.executable, str(HERE / 'reading_submit.py'), '--reading', '-',
               '--evidence', str(evp), '--config', str(cfgp), '--out', str(outp)]
        cp = subprocess.run(cmd, input=json.dumps(_reading()), text=True, encoding='utf-8', capture_output=True)
        assert cp.returncode == 0, cp.stdout + cp.stderr
        before = _hashlib.sha256(outp.read_bytes()).hexdigest()
        cp2 = subprocess.run(cmd, input=json.dumps(_reading()), text=True, encoding='utf-8', capture_output=True)
        assert cp2.returncode != 0, cp2.stdout
        assert 'already exists' in cp2.stdout, cp2.stdout[:500]
        assert _hashlib.sha256(outp.read_bytes()).hexdigest() == before
    # input_sha256 is a strict filename/receipt key, not arbitrary text.
    bad = _reading()
    bad['input_sha256'] = '../' + 'a' * 61
    try:
        build_result(bad, None)
        raise AssertionError('malformed input_sha256 must be rejected')
    except ValueError as exc:
        assert 'input_sha256' in str(exc)
    good = _reading()
    good['input_sha256'] = 'A' * 64
    # Uppercase hex is normalized before validation.
    assert build_result(good, None)['input_sha256'] == 'a' * 64
    print('PASS --out never overwrites; input_sha256 must be 64 hex chars')


def test_duplicate_parcel_id_is_blocking_without_merging():
    ev = _evidence(pages=2)
    rd = _two_parcel_reading()
    rd['parcels'][1]['id'] = 'parcel_01'
    d = build_result(rd, ev)
    assert any(i['kind'] == 'duplicate_parcel_id' and i['blocking'] for i in d['issues']), d['issues']
    assert d['review_state']['status'] != 'ready', d['review_state']
    assert [len(p['point_orders']) for p in d['parcels']] == [3, 3], d['parcels']
    # Correcting one parcel's point must not merge both point_orders lists.
    fixed = apply_patch(d, [{'action': 'set_point', 'order': 1, 'x': 0.25}])
    assert [len(p['point_orders']) for p in fixed['parcels']] == [3, 3], fixed['parcels']
    assert fixed['parcels'][0]['point_orders'] != fixed['parcels'][1]['point_orders']
    print('PASS duplicate parcel ids blocked; membership uses point_orders, never parcel_id joins')



def test_geometry_translation_invariance():
    from geometry_rules import geometry_conditions, polygon_area
    bow = [(0, 0), (100, 0), (50, -0.04), (50.1, 0.04), (0, 100)]

    def _doc(ps, pid='parcel_01'):
        return {'points': [{'order': i + 1, 'x': x, 'y': y, 'parcel_id': pid} for i, (x, y) in enumerate(ps)],
                'parcels': [{'id': pid, 'order': 1, 'point_orders': list(range(1, len(ps) + 1))}]}

    base_area = polygon_area([{'x': x, 'y': y} for x, y in bow])
    assert base_area == 2505.0, base_area
    for tx, ty in ((0, 0), (3000000, 500000), (10000000, 10000000), (200000000, 100000000)):
        d = _doc([(x + tx, y + ty) for x, y in bow])
        assert any(c['kind'] == 'parcel_self_intersects' for c in geometry_conditions(d)), (tx, ty)
        assert polygon_area(d['points']) == base_area, (tx, ty, polygon_area(d['points']))
    concave = [(0, 0), (10, 0), (10, 10), (5, 5), (0, 10)]
    for tx, ty in ((0, 0), (10000000, 10000000)):
        d = _doc([(x + tx, y + ty) for x, y in concave])
        assert geometry_conditions(d) == [], (tx, ty, geometry_conditions(d))
        assert polygon_area(d['points']) == 75.0
    print('PASS geometry translation invariance: self-intersection, concave polygon and area are stable under large offsets')



def test_review_result_limit_is_partial_without_token():
    ev = _evidence()
    with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as sd:
        out = Path(sd)
        cfgp = _write_cfg(out)
        dest, doc = submit_to_outputs(_reading(), ev, output_dir=out)
        cp = subprocess.run([sys.executable, str(HERE / 'review_result.py'), '--input', str(dest),
                             '--limit', '1', '--json', '--config', str(cfgp)],
                            capture_output=True, text=True, encoding='utf-8')
        assert cp.returncode == 0, cp.stdout + cp.stderr
        j = json.loads(cp.stdout)
        assert j.get('partial') is True and j.get('review_token') is None, j
        assert 'PARTIAL' in j.get('markdown', '')
        cp2 = subprocess.run([sys.executable, str(HERE / 'review_result.py'), '--input', str(dest),
                              '--limit', '1', '--config', str(cfgp)],
                             capture_output=True, text=True, encoding='utf-8')
        assert cp2.returncode == 0 and 'REVIEW_TOKEN=' not in cp2.stdout and 'PARTIAL' in cp2.stdout, cp2.stdout[-500:]
        cp3 = subprocess.run([sys.executable, str(HERE / 'review_result.py'), '--input', str(dest),
                              '--json', '--config', str(cfgp)],
                             capture_output=True, text=True, encoding='utf-8')
        j3 = json.loads(cp3.stdout)
        assert j3.get('partial') is False and j3.get('review_token') == doc['review_token'], j3
    print('PASS review_result --limit: partial view withholds drawable token; full view issues token')



def test_result_select_never_overwrites_csv():
    ev = _evidence(pages=2)
    with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as sd:
        out = Path(sd)
        cfgp = _write_cfg(out)
        dest, doc = submit_to_outputs(_two_parcel_reading(), ev, output_dir=out)
        args = [sys.executable, str(HERE / 'result_select.py'), '--input', str(dest),
                '--parcel', 'parcel_01', '--config', str(cfgp), '--deliver-dir', str(out / 'deliver')]
        cp = subprocess.run(args, capture_output=True, text=True, encoding='utf-8')
        assert cp.returncode == 0, cp.stdout + cp.stderr
        o1 = json.loads(cp.stdout); dest1 = Path(o1['saved_to'])
        deliver = out / 'deliver'
        assert (deliver / (dest1.stem + '.csv')).is_file()
        sentinel = deliver / (dest1.stem + '-2.csv')
        sentinel.write_text('KEEP', encoding='utf-8')
        cp2 = subprocess.run(args, capture_output=True, text=True, encoding='utf-8')
        assert cp2.returncode == 0, cp2.stdout + cp2.stderr
        o2 = json.loads(cp2.stdout); dest2 = Path(o2['saved_to'])
        assert dest2 != dest1 and dest2.stem != dest1.stem + '-2'
        assert sentinel.read_text(encoding='utf-8') == 'KEEP', 'result_select must not overwrite an existing CSV'
        assert (deliver / (dest2.stem + '.csv')).is_file()
    print('PASS result_select never overwrites an existing CSV; allocates a fresh JSON+CSV pair')


def test_minimal_xy_vision_and_certainty_boundaries():
    def xy_reading(points, **extra):
        r = {'schema': READING_SCHEMA, 'input_sha256': SHA, 'source': 'vision', 'trusted': True,
             'file': 'minimal.png',
             'parcels': [{'id': 'parcel_01', 'name': '最小宗地',
                          'points': [{'x': x, 'y': y} for x, y in points]}], 'issues': []}
        r.update(extra)
        return r

    tri = [(0, 0), (0, 10), (10, 10)]
    square = tri + [(10, 0)]
    for pts in (tri, square):
        doc = build_result(xy_reading(pts), None)
        assert doc['review_state']['status'] == 'ready', doc['issues']
        assert len(doc['points']) == len(pts)
        assert [p['point_id'] for p in doc['points']] == ['P%d' % (i + 1) for i in range(len(pts))]
        assert [p['order'] for p in doc['points']] == list(range(1, len(pts) + 1))
        assert all(p['page'] == 0 for p in doc['points'])
        assert all(p['certainty'] == 'unknown' for p in doc['points'])
        assert all(p['evidence_refs'] == [] for p in doc['points'])
        assert not any(i.get('blocking') for i in doc['issues']), doc['issues']

    with tempfile.TemporaryDirectory() as sd:
        out = Path(sd) / 'objects'
        dest, doc = submit_to_outputs(xy_reading(tri), None, output_dir=out)
        assert doc['review_state']['status'] == 'ready' and doc['review_token'], doc
        assert Path(dest).is_file() and '| 1 |' in build_markdown(doc)
        dest2, doc2 = submit_to_outputs(xy_reading(tri[:2]), None, output_dir=out)
        assert doc2['review_state']['status'] == 'needs_correction'
        assert len(doc2['points']) == 2 and doc2['review_token'], doc2
        md2 = build_markdown(doc2)
        assert 'P1' in md2 and 'P2' in md2 and '识别结果' in md2
        assert Path(dest2).is_file()

    low = xy_reading(tri)
    low['parcels'][0]['points'][0]['certainty'] = 'Low'
    dlow = build_result(low, None)
    assert dlow['points'][0]['certainty'] == 'low'
    assert any(i['kind'] == 'low_certainty_point' and i['blocking'] for i in dlow['issues'])
    assert dlow['review_state']['status'] == 'needs_correction'

    med = xy_reading(tri)
    med['parcels'][0]['points'][0]['certainty'] = 'MeDiUm'
    dmed = build_result(med, None)
    assert dmed['points'][0]['certainty'] == 'medium'
    assert not any(i.get('blocking') for i in dmed['issues'])
    assert dmed['review_state']['status'] == 'ready'

    missing = xy_reading(tri)
    missing['parcels'][0]['points'][0]['certainty'] = None
    missing.pop('trusted')
    dmiss = build_result(missing, None)
    assert all(p['certainty'] == 'unknown' for p in dmiss['points'])
    assert not any(i.get('blocking') for i in dmiss['issues']), dmiss['issues']
    assert dmiss['review_state']['status'] == 'ready' and dmiss['trusted'] is None

    bad = xy_reading(tri)
    bad['parcels'][0]['points'][0]['certainty'] = '绝对可能'
    dbad = build_result(bad, None)
    assert dbad['points'][0]['certainty'] == 'unknown'
    warn = [i for i in dbad['issues'] if i['kind'] == 'certainty_unrecognized']
    assert warn and warn[0]['blocking'] is False, dbad['issues']
    assert not any(i.get('blocking') for i in dbad['issues']), dbad['issues']
    assert dbad['review_state']['status'] == 'needs_review'
    print('PASS minimal XY-only vision + certainty boundaries (low/medium/missing/unknown) + 2-point draft token')


def test_reading_submit_rules_and_skill_decision_table():
    """--show-rules is the self-service rule reference; SKILL §3 carries the same decision table."""
    cp = subprocess.run([sys.executable, str(HERE / "reading_submit.py"), "--show-rules"],
                        text=True, encoding="utf-8", capture_output=True, cwd=str(ROOT))
    assert cp.returncode == 0, (cp.stdout, cp.stderr)
    rules = cp.stdout
    for needle in ("ocr_text", "both", "vision", "point_id_unverified",
                   "missing_evidence_ref", "certainty_unrecognized",
                   "input_sha256", "page-NNN", "--show-rules"):
        assert needle in rules, needle
    assert "不要 Read/Grep reading_submit.py 源码" in rules
    # --show-rules needs no reading/config; normal submit still requires --reading.
    bad = subprocess.run([sys.executable, str(HERE / "reading_submit.py")],
                         capture_output=True, cwd=str(ROOT))
    assert bad.returncode != 0
    text = (ROOT / "docs" / "SKILL.md").read_text(encoding="utf-8")
    for needle in ("读数提交（先看此表", "ocr_text", "both", "vision",
                   "point_id_unverified", "missing_evidence_ref",
                   "vision_ref_unverified", "--show-rules"):
        assert needle in text, needle
    # The table says source=vision + --evidence is allowed and skips OCR point-id checks.
    ev = _evidence()
    r = _reading(); r["source"] = "both"
    r["parcels"][0]["points"][1]["point_id"] = "NOT_IN_OCR"
    d = build_result(r, ev)
    assert any(i["kind"] == "point_id_unverified" and i["blocking"] for i in d["issues"])
    r2 = _reading(); r2["source"] = "vision"
    r2["parcels"][0]["points"][1]["point_id"] = "NOT_IN_OCR"
    d2 = build_result(r2, ev)
    assert not any(i["kind"] == "point_id_unverified" for i in d2["issues"])
    r3 = _reading(); r3["source"] = "vision"
    r3["parcels"][0]["points"][0]["evidence_refs"] = ["t0001"]
    d3 = build_result(r3, ev)
    assert any(i["kind"] == "unknown_evidence_ref" and not i["blocking"] for i in d3["issues"]), d3["issues"]
    print("PASS reading_submit --show-rules + SKILL decision table")


def main():
    (ROOT / "logs").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(ROOT / "logs")) as td:
        test_success_confirm_cache(Path(td))
    test_geometry_revalidation()
    test_invalid_values_rejected()
    test_validation_issues()
    test_dedupe()
    test_parcel_subset_and_scope()
    test_vision_only_without_evidence()
    test_cli_stdin_and_show_review()
    test_result_select_provenance_staleness_and_config()
    test_export_coords_accepts_config()
    test_geometry_self_intersection_duplicate_vertex()
    test_duplicate_id_and_area_revalidation_after_corrections()
    test_point_id_must_exist_in_ocr_evidence()
    test_preauthorization_gate_and_audit()
    test_missing_point_ids_are_generated_labels_not_blocked()
    test_user_coords_csv_and_text_fast_path()
    test_user_coords_order_column()
    test_out_no_overwrite_and_sha_validation()
    test_duplicate_parcel_id_is_blocking_without_merging()
    test_geometry_translation_invariance()
    test_review_result_limit_is_partial_without_token()
    test_result_select_never_overwrites_csv()
    test_minimal_xy_vision_and_certainty_boundaries()
    test_reading_submit_rules_and_skill_decision_table()
    print("PASS all reading workflow tests")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
