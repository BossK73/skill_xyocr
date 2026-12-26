#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline contract tests for draw_dwg confirmation ordering and FILEDIA tail state."""
from __future__ import annotations
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import xyocr_test_temp  # build-stage Windows temp-dir fix (not shipped)

from reading_submit import submit_to_outputs
import result_store
import draw_dwg

SHORT_SHA = "c" * 64


def _reading():
    points = [
        {"order": 1, "point_id": "A1", "x": 0, "y": 0, "page": 0,
         "source": "vision", "certainty": "high", "evidence_refs": ["page-001"]},
        {"order": 2, "point_id": "A2", "x": 0, "y": 10, "page": 0,
         "source": "vision", "certainty": "high", "evidence_refs": ["page-001"]},
        {"order": 3, "point_id": "A3", "x": 10, "y": 10, "page": 0,
         "source": "vision", "certainty": "high", "evidence_refs": ["page-001"]},
    ]
    return {"schema": "xyocr.reading.v2", "input_sha256": SHORT_SHA, "source": "vision",
            "parcels": [{"id": "parcel_01", "name": "测试宗地", "page": 0, "points": points}],
            "issues": []}


def _write_cfg(base):
    exe = base / 'bin' / 'accoreconsole.exe'
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_bytes(b'x')
    cfg = {'installRoot': str(base), 'outputDir': str(base / 'objects'),
           'logDir': str(base / 'logs'), 'accoreConsoleExe': str(exe),
           'firstRunState': {'accoreConsoleState': 'selected', 'drawingPreflightDone': True,
                             'drawingPreflightExe': str(exe), 'hostProbeDone': True}}
    p = base / 'config.json'
    p.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
    return p


def _fake_accore_run(cmd, **kwargs):
    cmd = [str(x) for x in cmd]
    dwg = Path(cmd[cmd.index('/i') + 1])
    script = Path(cmd[cmd.index('/s') + 1])
    tmp = script.parent
    for pf in sorted(tmp.glob('points_*.txt')):
        idx = pf.stem.split('_')[1]
        (tmp / ('status_%s.txt' % idx)).write_text('OK vertices=3\n', encoding='ascii')
    dwg.write_bytes(b'AC1024' + b'\x00' * 2000)
    (tmp / 'draw.dxf').write_text('0\nSECTION\n' + '0\n' * 2000, encoding='ascii')
    return SimpleNamespace(returncode=0, stdout=b'')


def _run_draw(argv, restore_ok=True):
    old_run, old_restore = draw_dwg.subprocess.run, draw_dwg.restore_filedia
    draw_dwg.subprocess.run = _fake_accore_run
    if restore_ok:
        draw_dwg.restore_filedia = lambda *a, **k: {'ok': True, 'value': '1', 'error': ''}
    else:
        draw_dwg.restore_filedia = lambda *a, **k: {'ok': False, 'value': '0', 'error': 'forced FILEDIA failure'}
    try:
        return json.loads(draw_dwg.main(argv))
    finally:
        draw_dwg.subprocess.run, draw_dwg.restore_filedia = old_run, old_restore


def main():
    (ROOT / 'logs').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as sd:
        base = Path(sd)
        out = base / 'objects'
        cfgp = _write_cfg(base)
        dest, doc = submit_to_outputs(_reading(), None, output_dir=out)
        token = doc['review_token']
        assert doc['review_state']['status'] == 'ready'

        # Invalid --parcel / --order must fail before a confirmation receipt exists.
        bad = _run_draw(['--input', str(dest), '--confirm-token', token, '--parcel', '没有这个宗地',
                         '--config', str(cfgp), '--deliver-dir', str(base / 'deliver-bad')])
        assert bad.get('ok') is False and '未匹配宗地' in bad.get('error', ''), bad
        assert 'confirmation' not in json.loads(dest.read_text(encoding='utf-8'))
        assert not list((out / 'confirmations').glob('*.json'))
        assert result_store.read_record(out, 'confirmed', SHORT_SHA, {'kind': 'full'}) is None
        bad2 = _run_draw(['--input', str(dest), '--confirm-token', token, '--order', '999',
                          '--config', str(cfgp), '--deliver-dir', str(base / 'deliver-bad2')])
        assert bad2.get('ok') is False, bad2
        assert not list((out / 'confirmations').glob('*.json')), 'invalid --order must not confirm'
        print('PASS draw_dwg: invalid --parcel / --order fail before confirmation receipt/index')

        # Explicit confirm_result then draw with the same token: one receipt, same timestamp.
        receipt = result_store.confirm_result(out, dest, token, note='first confirmation')
        receipt_path = Path(json.loads(dest.read_text(encoding='utf-8'))['confirmation']['receipt'])
        receipts_before = sorted(p.name for p in (out / 'confirmations').glob('*.json'))
        confirmed_at = receipt['confirmed_at']
        ok = _run_draw(['--input', str(dest), '--confirm-token', token, '--config', str(cfgp),
                        '--deliver-dir', str(base / 'deliver-ok')])
        assert ok.get('ok') is True and ok.get('artifacts_written') is True, ok
        assert Path(ok['dwg_path']).is_file() and Path(ok['dxf_path']).is_file()
        receipts_after = sorted(p.name for p in (out / 'confirmations').glob('*.json'))
        assert receipts_after == receipts_before, (receipts_before, receipts_after)
        assert json.loads(dest.read_text(encoding='utf-8'))['confirmation']['confirmed_at'] == confirmed_at
        assert json.loads(dest.read_text(encoding='utf-8'))['confirmation']['receipt'] == str(receipt_path)
        print('PASS draw_dwg: prior confirm_result is reused (no duplicate receipt / timestamp change)')

        # FILEDIA cannot be restored after both attempts: report failure but keep the files.
        badf = _run_draw(['--input', str(dest), '--confirm-token', token, '--config', str(cfgp),
                          '--deliver-dir', str(base / 'deliver-filedia')], restore_ok=False)
        assert badf.get('ok') is False, badf
        assert 'FILEDIA_NOT_RESTORED' in badf.get('error', ''), badf
        assert badf.get('artifacts_written') is True, badf
        assert Path(badf['dwg_path']).is_file() and Path(badf['dxf_path']).is_file()
        assert badf.get('filedia_restored') is False
        print('PASS draw_dwg: FILEDIA failure returns ok:false, keeps artifacts, artifacts_written=true')

    print('PASS all draw confirmation contract tests')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
