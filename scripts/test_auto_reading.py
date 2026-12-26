#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline tests for deterministic auto-reading of clean measured-table OCR tokens."""
from __future__ import annotations
import contextlib
import io
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import xyocr_test_temp  # build-stage Windows temp-dir fix (not shipped)

import auto_reading
import ocr_job
from reading_submit import build_result


def _tok(i, text, x0, x1, y, page=0, h=20):
    return {"id": "ocr:t%04d" % i, "page": page, "text": text,
            "confidence": 0.99, "bbox": [x0, y, x1, y + h]}


def _evidence():
    tokens = [
        _tok(1, "X", 300, 340, 0), _tok(2, "Y", 600, 640, 0),
        _tok(3, "原J1 100000.000200000.000", 100, 600, 30),
        _tok(4, "原J2 100000.000200010.000", 100, 600, 60),
        _tok(5, "原J3 100010.000200010.000", 100, 600, 90),
    ]
    return {"schema": "xyocr.evidence.v1", "input_sha256": "c" * 64, "file": "synthetic.pdf",
            "artifact_base": "auto-synthetic", "tokens": tokens, "issues": [],
            "pages": [{"id": "page-001", "page": 0}],
            "meta": {"pages_total": 1, "selected_pages": []}}


def _separate_evidence(reverse=False, page=0, rows=None, prefix=0, name=None):
    """Synthetic measured table whose X and Y values are separate tokens."""
    hx, hy = (420, 300) if reverse else (300, 420)
    tokens = [
        _tok(prefix + 1, "实测成果表", 200, 400, 0, page),
        _tok(prefix + 2, "点号", 10, 40, 40, page),
        _tok(prefix + 3, "X", hx - 4, hx + 4, 40, page),
        _tok(prefix + 4, "Y", hy - 4, hy + 4, 40, page),
        _tok(prefix + 5, "边长", 520, 560, 40, page),
    ]
    if name:
        tokens.append(_tok(prefix + 6, name, 500, 720, 18, page))
    if rows is None:
        rows = [("J1", 100000.0, 200000.0), ("J2", 100000.0, 200010.0),
                ("J3", 100010.0, 200010.0), ("J4", 100010.0, 200000.0)]
    for i, row in enumerate(rows):
        pid, x, y = row[0], row[1], row[2]
        y0 = 70 + i * 30
        if pid:
            tokens.append(_tok(prefix + 10 + i, pid, 20, 50, y0, page))
        tokens.append(_tok(prefix + 30 + i, "%.3f" % x, hx - 30, hx + 30, y0, page))
        tokens.append(_tok(prefix + 50 + i, "%.3f" % y, hy - 30, hy + 30, y0, page))
        tokens.append(_tok(prefix + 70 + i, "100.00", 520, 560, y0, page))
    last_y = 70 + len(rows) * 30 + 10
    tokens.append(_tok(prefix + 90, "S=53333.33 平方米 合80.000亩", 250, 450, last_y, page))
    return {"schema": "xyocr.evidence.v1", "input_sha256": "c" * 64, "file": "synthetic.pdf",
            "artifact_base": "auto-synthetic", "tokens": tokens, "issues": [],
            "pages": [{"id": "page-%03d" % (page + 1), "page": page}],
            "meta": {"pages_total": page + 1, "selected_pages": []}}


def test_merged_xy():
    ev = _evidence()
    cand = auto_reading.reading_from_evidence(ev)
    assert cand.get("ok") is True, cand
    r = cand["reading"]
    assert cand["parcel_count"] == 1 and cand["point_count"] == 3, cand
    pts = r["parcels"][0]["points"]
    assert [p["point_id"] for p in pts] == ["原J1", "原J2", "原J3"], [p["point_id"] for p in pts]
    assert [(p["x"], p["y"]) for p in pts] == [(100000.0, 200000.0), (100000.0, 200010.0), (100010.0, 200010.0)]
    assert all(p["evidence_refs"] for p in pts)
    doc = build_result(r, ev)
    assert doc["review_state"]["status"] == "ready", doc["review_state"]
    # Evidence with issues must not enter the auto path.
    bad = dict(ev); bad["issues"] = [{"kind": "no_ocr_text", "blocking": False}]
    assert auto_reading.reading_from_evidence(bad).get("ok") is False

    # A closing row that only repeats the point id is a table convention: it
    # must reconcile to the existing complete point, not fail or add a point.
    ev2 = json.loads(json.dumps(ev))
    ev2["tokens"].append(_tok(6, "原J1", 100, 140, 120))
    cand2 = auto_reading.reading_from_evidence(ev2)
    assert cand2.get("ok") is True and cand2["point_count"] == 3, cand2


def test_separate_columns_and_reverse_header():
    for reverse in (False, True):
        ev = _separate_evidence(reverse=reverse)
        cand = auto_reading.reading_from_evidence(ev)
        assert cand.get("ok") is True, (reverse, cand)
        assert cand["point_count"] == 4 and cand["parcel_count"] == 1, cand
        pts = cand["reading"]["parcels"][0]["points"]
        assert [p["point_id"] for p in pts] == ["J1", "J2", "J3", "J4"]
        assert [(p["x"], p["y"]) for p in pts] == [(100000.0, 200000.0), (100000.0, 200010.0),
                                                    (100010.0, 200010.0), (100010.0, 200000.0)]
        doc = build_result(cand['reading'], ev)
        assert doc["review_state"]["status"] == "ready", doc["review_state"]


def test_area_text_is_not_xy():
    assert auto_reading._split_xy("S=53333.33 平方米 合80.000亩") is None
    assert auto_reading._split_xy("170.51") is None
    assert auto_reading._split_xy("123456.789 654321.123") == (123456.789, 654321.123)


def test_fail_closed_on_bad_rows():
    # A row that looks like J5 but is truncated/garbled must fail the fast path
    # (the caller falls back to tokens -> model), not silently drop the point.
    ev = _evidence()
    ev["tokens"].append(_tok(7, "J5 100005.000200015.000abc", 100, 600, 120))
    cand = auto_reading.reading_from_evidence(ev)
    assert cand.get("ok") is False, cand
    assert "reconciliation failed" in cand.get("reason", ""), cand
    # A point id token without coordinates.
    ev = _evidence()
    ev["tokens"].append(_tok(8, "J5", 100, 140, 120))
    assert auto_reading.reading_from_evidence(ev).get("ok") is False
    # A coordinate row without a point id (separate-column layout).
    rows = [("J1", 100000.0, 200000.0), ("J2", 100000.0, 200010.0),
            ("J3", 100010.0, 200010.0), (None, 100010.0, 200000.0)]
    ev = _separate_evidence(rows=rows)
    cand = auto_reading.reading_from_evidence(ev)
    assert cand.get("ok") is False, cand
    # A garbled coordinate cell in an otherwise complete column layout.
    ev = _separate_evidence()
    for t in ev['tokens']:
        if t.get("text") == "200010.000" and t.get("id") == "ocr:t0051":
            t["text"] = "200010.000abc"
    cand = auto_reading.reading_from_evidence(ev)
    assert cand.get("ok") is False, cand


def _merge_pages(ev, other):
    ev["tokens"].extend(other["tokens"])
    ev["pages"] = [{"id": "page-%03d" % (i + 1), "page": i} for i in range(max(t.get("page", 0) for t in ev["tokens"]) + 1)]
    ev["meta"] = {"pages_total": len(ev["pages"]), "selected_pages": []}


def test_multipage_continuation_and_reset():
    ev = _separate_evidence(page=0, rows=[("J1", 100000.0, 200000.0),
                                                ("J2", 100000.0, 200010.0),
                                                ("J3", 100010.0, 200010.0)], prefix=0,
                            name="一号地块范围")
    ev2 = _separate_evidence(page=1, rows=[("J4", 100010.0, 200000.0),
                                                 ("J5", 100000.0, 200000.0),
                                                 ("J6", 100010.0, 200010.0)], prefix=1000,
                             name="一号地块范围")
    _merge_pages(ev, ev2)
    cand = auto_reading.reading_from_evidence(ev)
    assert cand.get("ok") is True, cand
    assert cand["parcel_count"] == 1 and cand["point_count"] == 6, cand
    par = cand["reading"]["parcels"][0]
    assert par["pages"] == [0, 1] and [p["point_id"] for p in par["points"]][-1] == "J6"
    # A different range title starts a new parcel even when point ids run on.
    ev3 = _separate_evidence(page=1, rows=[("J4", 100200.0, 200200.0),
                                                 ("J5", 100200.0, 200220.0),
                                                 ("J6", 100220.0, 200220.0)], prefix=1000,
                             name="二号地块范围")
    ev['tokens'] = [t for t in ev['tokens'] if t.get('page') == 0] + ev3['tokens']
    cand = auto_reading.reading_from_evidence(ev)
    assert cand.get("ok") is True and cand["parcel_count"] == 2, cand
    assert [p["name"] for p in cand["reading"]["parcels"]] == ["一号地块范围", "二号地块范围"]

    # A continuation page WITHOUT a title must not be silently skipped: the
    # auto path fails closed (model path) because the parcel boundary is unclear.
    ev4 = _separate_evidence(page=1, rows=[("J4", 100010.0, 200000.0),
                                                 ("J5", 100000.0, 200000.0),
                                                 ("J6", 100010.0, 200010.0)], prefix=1000)
    ev4["tokens"] = [t for t in ev4["tokens"] if t.get("text") != "实测成果表"]
    ev5 = _separate_evidence(page=0, rows=[("J1", 100000.0, 200000.0),
                                                 ("J2", 100000.0, 200010.0),
                                                 ("J3", 100010.0, 200010.0)], prefix=0,
                             name="一号地块范围")
    _merge_pages(ev5, ev4)
    cand = auto_reading.reading_from_evidence(ev5)
    assert cand.get("ok") is False and "ambiguous" in cand.get("reason", ""), cand
    # Missing page in the evidence metadata also fails closed.
    ev6 = _separate_evidence(page=0)
    ev6["meta"]["pages_total"] = 2
    assert auto_reading.reading_from_evidence(ev6).get("ok") is False

    # Same measured-table title but no range title: title is a valid continuation name.
    evt1 = _separate_evidence(page=0)
    evt2 = _separate_evidence(page=1, rows=[("J4", 100010.0, 200000.0),
                                                  ("J5", 100000.0, 200000.0),
                                                  ("J6", 100010.0, 200010.0)], prefix=1000)
    _merge_pages(evt1, evt2)
    tc = auto_reading.reading_from_evidence(evt1)
    assert tc.get("ok") is True and tc["parcel_count"] == 1, tc

    # A non-table map/cover page (no X/Y header) must not cause a table-only auto fail.
    table = _separate_evidence(page=1, rows=[("A1", 100000.0, 200000.0),
                                                ("A2", 100000.0, 200010.0),
                                                ("A3", 100010.0, 200010.0)], prefix=2000)
    mapev = {"schema": "xyocr.evidence.v1", "input_sha256": "c" * 64, "file": "synthetic.pdf",
             "artifact_base": "auto-synthetic", "issues": [],
             "tokens": [_tok(7001, "宗地图", 10, 200, 10, 0), _tok(7002, "J1", 10, 50, 40, 0)] + table["tokens"],
             "pages": [{"id": "page-001", "page": 0}, {"id": "page-002", "page": 1}],
             "meta": {"pages_total": 2, "selected_pages": []}}
    mc = auto_reading.reading_from_evidence(mapev)
    assert mc.get("ok") is True and mc["point_count"] == 3, mc

    # Range-word legends below the header are not a second table title.
    evl = _separate_evidence(name="一号地块范围")
    evl["tokens"].append(_tok(7999, "二号地块范围：", 500, 700, 200))
    lc = auto_reading.reading_from_evidence(evl)
    assert lc.get("ok") is True, lc


    # Mixed point-id styles within one parcel are real; only two substantial
    # prefix runs look like two same-page tables.
    evm = _separate_evidence(rows=[("T1", 100000.0, 200000.0), ("T2", 100000.0, 200010.0),
                                   ("T3", 100010.0, 200010.0), ("20", 100010.0, 200000.0),
                                   ("32", 100005.0, 200015.0)])
    mm = auto_reading.reading_from_evidence(evm)
    assert mm.get("ok") is True and mm["point_count"] == 5, mm
    assert auto_reading._has_mixed_prefix_blocks([{"point_id": x} for x in ("A1", "A2", "A3", "A4", "B1", "B2", "B3", "B4")]) is True


def test_same_page_two_tables_rejected():
    ev = _separate_evidence(name="一号地块范围")
    other = _separate_evidence(rows=[("B1", 300000.0, 400000.0), ("B2", 300000.0, 400010.0),
                                     ("B3", 300010.0, 400010.0), ("B4", 300010.0, 400000.0)],
                               prefix=5000, name="二号地块范围")
    for t in other["tokens"]:
        t["bbox"] = [t["bbox"][0], t["bbox"][1] + 300, t["bbox"][2], t["bbox"][3] + 300]
    ev["tokens"].extend(other["tokens"])
    cand = auto_reading.reading_from_evidence(ev)
    assert cand.get("ok") is False, cand
    assert "multiple" in cand.get("reason", "") or "ambiguous" in cand.get("reason", ""), cand


def test_unconsumed_tokens_fail_closed():
    ev = _separate_evidence()
    ev["tokens"].append(_tok(999, "J4100010.000200000.000", 100, 600, 200))
    cand = auto_reading.reading_from_evidence(ev)
    assert cand.get("ok") is False and "reconciliation failed" in cand.get("reason", ""), cand
    ev2 = _separate_evidence()
    ev2["tokens"].append(_tok(998, "100.5", 800, 900, 200))
    assert auto_reading.reading_from_evidence(ev2).get("ok") is False


def test_confidence_gate():
    ev = _separate_evidence()
    for t in ev["tokens"]:
        t["confidence"] = 0.21
    cand = auto_reading.reading_from_evidence(ev)
    assert cand.get("ok") is True, cand
    pts = cand["reading"]["parcels"][0]["points"]
    assert all(p["certainty"] == "low" for p in pts), pts
    doc = build_result(cand["reading"], ev)
    assert doc["review_state"]["status"] != "ready", doc["review_state"]
    assert any(i["kind"] == "low_certainty_point" and i["blocking"] for i in doc["issues"])
    assert ocr_job.autoread_ready_from_evidence(ev)[0] is False
    # Exact threshold is accepted; just below is not.
    ev90 = _separate_evidence()
    for t in ev90["tokens"]:
        t["confidence"] = 0.90
    assert ocr_job.autoread_ready_from_evidence(ev90)[0] is True
    ev89 = _separate_evidence()
    for t in ev89["tokens"]:
        t["confidence"] = 0.899
    assert ocr_job.autoread_ready_from_evidence(ev89)[0] is False
    # One low coordinate or one low point-id token blocks the whole auto path.
    evmix = _separate_evidence()
    evmix["tokens"][5]["confidence"] = 0.21
    assert ocr_job.autoread_ready_from_evidence(evmix)[0] is False
    evid = _separate_evidence()
    for t in evid["tokens"]:
        if t.get("text") == "J2":
            t["confidence"] = 0.21
    assert ocr_job.autoread_ready_from_evidence(evid)[0] is False


def test_multi_xy_header_columns_rejected():
    # A coordinate-conversion table has two X and two Y columns and is NOT a
    # measured boundary table: no header center means no auto reading.
    ev = _separate_evidence()
    ev["tokens"].append(_tok(200, "X坐标值", 560, 700, 40))
    ev["tokens"].append(_tok(201, "Y坐标值", 720, 860, 40))
    cand = auto_reading.reading_from_evidence(ev)
    assert cand.get("ok") is False, cand


def test_autoread_failure_does_not_write_current():
    with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as sd:
        outdir = Path(sd)
        jd = outdir / 'jobs' / 'j-auto'
        jd.mkdir(parents=True)
        ev = _evidence()
        ev["tokens"].append(_tok(7, "J5 100005.000200015.000abc", 100, 600, 120))
        evp = outdir / 'evidence.json'; evp.write_text(json.dumps(ev), encoding='utf-8')
        ocr_job._write_state(jd, {"job_id": "j-auto", "state": "evidence_ready", "evidence_issue_count": 0,
                                   "evidence_json": str(evp), "input_sha256": "c" * 64,
                                   "filename": "synthetic.pdf", "artifact_base": "auto-synthetic"})
        cfg = {"outputDir": str(outdir), "logDir": str(outdir / "logs"), "installRoot": str(outdir)}
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            out = ocr_job.cmd_autoread(cfg, SimpleNamespace(job_id="j-auto"))
        assert out.get("ok") is False and out.get("fallback") == "model", out
        assert not out.get("saved_to") and not buf.getvalue(), buf.getvalue()[:200]
        import result_store
        assert result_store.lookup(outdir, "c" * 64, {"kind": "full"}) is None


def test_autoread_success_cli():
    ev = _evidence()
    with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as sd:
        outdir = Path(sd)
        jd = outdir / 'jobs' / 'j-auto'
        jd.mkdir(parents=True)
        evp = outdir / 'evidence.json'; evp.write_text(json.dumps(ev), encoding='utf-8')
        ocr_job._write_state(jd, {"job_id": "j-auto", "state": "evidence_ready", "evidence_issue_count": 0,
                                   "evidence_json": str(evp), "input_sha256": "c" * 64,
                                   "filename": "synthetic.pdf", "artifact_base": "auto-synthetic"})
        cfg = {"outputDir": str(outdir), "logDir": str(outdir / "logs"), "installRoot": str(outdir)}
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            out = ocr_job.cmd_autoread(cfg, SimpleNamespace(job_id="j-auto"))
        assert out.get("ok") is True and out.get("auto") == "measured_table", out
        assert out["point_count"] == 3 and out["parcel_count"] == 1
        assert "REVIEW_TOKEN=" in buf.getvalue() and "## 识别结果" in buf.getvalue()
        assert Path(out["saved_to"]).is_file()


def test_unassigned_coordinate_like_number_fails_closed():
    ev = _separate_evidence()
    ev['tokens'].append(_tok(999, '3849487.426', 800, 900, 200))
    cand = auto_reading.reading_from_evidence(ev)
    assert cand.get('ok') is False, cand
    print('PASS unassigned coordinate-like numbers fail closed (no partial second-table reading)')

def main():
    test_merged_xy()
    test_separate_columns_and_reverse_header()
    test_area_text_is_not_xy()
    test_fail_closed_on_bad_rows()
    test_multipage_continuation_and_reset()
    test_multi_xy_header_columns_rejected()
    test_autoread_failure_does_not_write_current()
    test_autoread_success_cli()
    test_unassigned_coordinate_like_number_fails_closed()
    test_same_page_two_tables_rejected()
    test_unconsumed_tokens_fail_closed()
    test_confidence_gate()
    print("PASS auto reading: clean measured-table tokens -> ready 3-point reading without model submission")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
