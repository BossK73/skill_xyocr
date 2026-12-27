#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline contracts for 1.2.6 merged-image output (CSV export + AutoCAD drawing)."""
from __future__ import annotations
import csv
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import xyocr_test_temp  # build-stage Windows temp-dir fix (not shipped)

from apply_corrections import apply_patch
from artifact_store import review_token
from path_util import atomic_write_json
import draw_dwg
import merge_cache
import merge_output
import result_store
from reading_submit import submit_to_outputs
import export_coords


def _image(base, name, label):
    p = base / name
    data = b'\x89PNG\r\n\x1a\n' + str(label).encode('ascii') + b'\x00' * 20
    p.write_bytes(data)
    return p, hashlib.sha256(data).hexdigest()


def _reading(sha, name, points):
    return {'schema': 'xyocr.reading.v2', 'input_sha256': sha, 'source': 'user', 'file': name,
            'parcels': [{'id': 'parcel_01', 'name': '合并测试宗地', 'page': 0, 'points': [
                {'order': i, 'point_id': pid, 'x': x, 'y': y, 'page': 0,
                 'certainty': 'high', 'source': 'vision'}
                for i, (pid, x, y) in enumerate(points, 1)]}]}


def _submit(base, name, label, pts):
    path, sha = _image(base, name, label)
    ev = {'schema': 'xyocr.evidence.v1', 'input_sha256': sha, 'file': name, 'pages': [], 'tokens': [],
          'issues': [], 'meta': {'input_type': 'image', 'selected_pages': []}}
    dest, doc = submit_to_outputs(_reading(sha, name, pts), None, output_dir=base, cfg={'outputDir': str(base)})
    return path, Path(dest), doc


def _write_cfg(base, output_dir):
    exe = base / 'bin' / 'accoreconsole.exe'
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_bytes(b'MZ fake exe')
    cfg = {'installRoot': str(base), 'outputDir': str(output_dir), 'logDir': str(base / 'logs'),
           'accoreConsoleExe': str(exe), 'swapXY': False,
           'firstRunState': {'accoreConsoleState': 'selected', 'drawingPreflightDone': True,
                             'drawingPreflightExe': str(exe), 'hostProbeDone': True}}
    p = base / 'config.json'
    p.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
    return p


def _setup_merge(base):
    out = base / 'objects'
    out.mkdir()
    a_src, a_path, a_doc = _submit(out, 'part_a.png', 'A', [('A1', 0, 0), ('A2', 0, 10), ('A3', 10, 10)])
    b_src, b_path, b_doc = _submit(out, 'part_b.png', 'B', [('B1', 10, 10), ('B2', 10, 0), ('B3', 0, 0)])
    mid = merge_cache.save_merge(out, [a_path, b_path], note='same parcel, user order A then B')['merge_id']
    return out, a_src, a_path, a_doc, b_src, b_path, b_doc, mid


def _confirm(out, path, doc):
    return result_store.confirm_result(out, path, doc['review_token'], note='single image confirmed')


def test_build_and_export(base):
    out, a_src, a_path, a_doc, b_src, b_path, b_doc, mid = _setup_merge(base)
    # Before single-image confirmations the draw gate's required view must fail.
    try:
        merge_output.build_merged_document(out, mid, require_confirmed=True)
        raise AssertionError('unconfirmed members accepted by merged builder')
    except ValueError as exc:
        assert 'MERGED_MEMBER_UNCONFIRMED' in str(exc), exc
    doc = merge_output.build_merged_document(out, mid)
    assert doc['merge_id'] == mid and doc['source'] == 'merged'
    assert doc['input_type'] == 'image' and doc['artifact_base'] == mid
    assert len(doc['parcels']) == 1
    par = doc['parcels'][0]
    assert par['id'] == 'parcel_01' and par['point_count'] == 4 and par['point_orders'] == [1, 2, 3, 4]
    assert [p['point_id'] for p in doc['points']] == ['A1', 'A2', 'A3', 'B2']
    assert [p['order'] for p in doc['points']] == [1, 2, 3, 4]
    assert [p['page'] for p in doc['points']] == [0, 0, 0, 1]
    assert par['area_m2'] == 100.0 and par['area_mu'] == 0.15
    assert doc['merge_dedupe'] == {'adjacent': 1, 'cross_page_overlap': 0, 'closing': 1, 'total': 2}
    members = doc['derived_from_merge']['members']
    assert [m['order'] for m in members] == [1, 2]
    assert [m['input_sha256'] for m in members] == [a_doc['input_sha256'], b_doc['input_sha256']]
    assert [m['cache_tier'] for m in members] == ['current', 'current']
    assert doc['review_state']['status'] == 'ready', doc['issues']
    # The source docs and merge index are only read; no combined cache is persisted.
    assert len(json.loads(a_path.read_text(encoding='utf-8'))['points']) == 3
    assert len(json.loads(b_path.read_text(encoding='utf-8'))['points']) == 3
    merge_text = Path(merge_cache.merge_path(out, mid)).read_text(encoding='utf-8')
    assert 'points' not in merge_text and 'A1' not in merge_text and 'B2' not in merge_text

    _confirm(out, a_path, a_doc); _confirm(out, b_path, b_doc)
    confirmed = merge_output.build_merged_document(out, mid, require_confirmed=True)
    assert confirmed['derived_from_merge']['members'][0]['cache_tier'] == 'confirmed'
    assert confirmed['derived_from_merge']['members'][1]['cache_tier'] == 'confirmed'
    cfgp = _write_cfg(base, out)

    # CSV: one merged file, one header, rows in confirmed merge order after dedupe.
    csvdir = base / 'export'; csvdir.mkdir()
    cp = subprocess.run([sys.executable, str(HERE / 'export_coords.py'), '--merge-id', mid,
                         '--format', 'csv', '--output', str(csvdir / 'merged.csv'), '--config', str(cfgp)],
                        capture_output=True, text=True, encoding='utf-8', errors='replace')
    assert cp.returncode == 0, (cp.stdout, cp.stderr)
    got = json.loads(cp.stdout)
    assert got['ok'] is True and got['rows'] == 4 and got['parcels'] == 1 and got['merge_id'] == mid, got
    csv_files = list(csvdir.glob('*.csv'))
    assert len(csv_files) == 1 and csv_files[0].name == 'merged.csv'
    with csv_files[0].open('r', encoding='utf-8-sig', newline='') as fp:
        rows = list(csv.DictReader(fp))
    assert [r['order'] for r in rows] == ['1', '2', '3', '4']
    assert [r['point_id'] for r in rows] == ['A1', 'A2', 'A3', 'B2']
    assert [(float(r['x']), float(r['y'])) for r in rows] == [(0.0, 0.0), (0.0, 10.0), (10.0, 10.0), (10.0, 0.0)]
    assert [r['page'] for r in rows] == ['0', '0', '0', '1']
    assert {r['parcel_id'] for r in rows} == {'parcel_01'}
    assert len({r['parcel_name'] for r in rows}) == 1

    # Single-image export stays single (old --input path unchanged).
    one_dir = base / 'export_one'; one_dir.mkdir()
    cp1 = subprocess.run([sys.executable, str(HERE / 'export_coords.py'), '--input', str(a_path),
                          '--format', 'csv', '--output', str(one_dir / 'one.csv'), '--config', str(cfgp)],
                         capture_output=True, text=True, encoding='utf-8', errors='replace')
    assert cp1.returncode == 0, (cp1.stdout, cp1.stderr)
    one = json.loads(cp1.stdout)
    assert one['ok'] is True and one['rows'] == 3 and 'merge_id' not in one
    with (one_dir / 'one.csv').open('r', encoding='utf-8-sig', newline='') as fp:
        assert len(list(csv.DictReader(fp))) == 3

    # Correction stays in the single-image cache, flows into the view, and its confirmation is required again.
    fresh_b = json.loads(b_path.read_text(encoding='utf-8'))
    newer = apply_patch(fresh_b, [{'action': 'set_point', 'point_id': 'B2', 'x': 11}], note='B2 correction')
    new_b = b_path.with_name(b_path.stem + '-r01.json')
    newer['saved_to'] = str(new_b); newer['artifact_base'] = new_b.stem
    newer['review_token'] = review_token(newer)
    atomic_write_json(new_b, newer)
    result_store.register_current(out, newer, new_b)
    try:
        merge_output.build_merged_document(out, mid, require_confirmed=True)
        raise AssertionError('corrected but unconfirmed member accepted for drawing')
    except ValueError as exc:
        assert 'MERGED_MEMBER_UNCONFIRMED' in str(exc), exc
    live = merge_output.build_merged_document(out, mid)
    assert next(p for p in live['points'] if p['point_id'] == 'B2')['x'] == 11.0
    assert live['parcels'][0]['area_m2'] == 105.0
    result_store.confirm_result(out, new_b, newer['review_token'], note='corrected single confirmed')
    assert merge_output.build_merged_document(out, mid, require_confirmed=True)['points'][3]['x'] == 11.0
    cp2 = subprocess.run([sys.executable, str(HERE / 'export_coords.py'), '--merge-id', mid,
                          '--format', 'csv', '--output', str(csvdir / 'merged_after_fix.csv'), '--config', str(cfgp)],
                         capture_output=True, text=True, encoding='utf-8', errors='replace')
    assert cp2.returncode == 0 and json.loads(cp2.stdout)['rows'] == 4, (cp2.stdout, cp2.stderr)
    with (csvdir / 'merged_after_fix.csv').open('r', encoding='utf-8-sig', newline='') as fp:
        latest_rows = list(csv.DictReader(fp))
    assert float(latest_rows[3]['x']) == 11.0
    # Invalid / deleted merge ids fail; export never creates a partial file silently.
    cp3 = subprocess.run([sys.executable, str(HERE / 'export_coords.py'), '--merge-id', 'merge-not-found',
                          '--output', str(csvdir / 'bad.csv'), '--config', str(cfgp)],
                         capture_output=True, text=True, encoding='utf-8', errors='replace')
    assert cp3.returncode == 1 and json.loads(cp3.stdout).get('ok') is False
    assert not (csvdir / 'bad.csv').exists()
    print('PASS merge output builder + combined CSV export + correction flow')


def test_merged_draw(base):
    out, a_src, a_path, a_doc, b_src, b_path, b_doc, mid = _setup_merge(base)
    cfgp = _write_cfg(base, out)
    calls = []

    def fake_run(cmd, **kwargs):
        cmd = [str(x) for x in cmd]
        dwg = Path(cmd[cmd.index('/i') + 1])
        script = Path(cmd[cmd.index('/s') + 1])
        tmp = script.parent
        pfs = sorted(tmp.glob('points_*.txt'))
        rows = []
        for pf in pfs:
            lines = [ln for ln in pf.read_text(encoding='ascii').splitlines() if ln.strip()]
            rows.append([tuple(float(x) for x in ln.split()) for ln in lines])
            idx = pf.stem.split('_')[1]
            (tmp / ('status_%s.txt' % idx)).write_text('OK vertices=%d\n' % len(lines), encoding='ascii')
        calls.append({'points': rows, 'draw_calls': script.read_text(encoding='utf-8').count('xyocr-draw-file')})
        dwg.write_bytes(b'AC1024' + b'\x00' * 2000)
        (tmp / 'draw.dxf').write_text('0\nSECTION\n' + '0\n' * 2000, encoding='ascii')
        return SimpleNamespace(returncode=0, stdout=b'')

    old_run, old_restore = draw_dwg.subprocess.run, draw_dwg.restore_filedia
    draw_dwg.subprocess.run = fake_run
    draw_dwg.restore_filedia = lambda *a, **k: {'ok': True, 'value': '1', 'error': ''}
    try:
        # No member is confirmed yet: --merge-id draw must not invoke AutoCAD or write files.
        before = json.loads(draw_dwg.main(['--merge-id', mid, '--config', str(cfgp),
                                           '--deliver-dir', str(base / 'draw_before')]))
        assert before['ok'] is False and before.get('needs_confirmation') is True, before
        assert 'MERGED_MEMBER_UNCONFIRMED' in before['error'] and calls == []
        assert not (base / 'draw_before').exists()

        _confirm(out, a_path, a_doc); _confirm(out, b_path, b_doc)
        raw = draw_dwg.main(['--merge-id', mid, '--config', str(cfgp),
                             '--deliver-dir', str(base / 'draw_ok')])
        got = json.loads(raw)
        assert got['ok'] is True and got['artifacts_written'] is True, got
        assert got['merge_id'] == mid and got['parcels_drawn'] == 1 and got['points_drawn'] == 4, got
        assert got['orders'] == [1, 2, 3, 4] and got['merged_members'] == 2, got
        assert got['merged_dedupe'] == {'adjacent': 1, 'cross_page_overlap': 0, 'closing': 1, 'total': 2}
        assert Path(got['dwg_path']).is_file() and Path(got['dxf_path']).is_file()
        assert len(calls) == 1 and len(calls[0]['points']) == 1 and calls[0]['draw_calls'] == 1
        pts = calls[0]['points'][0]
        # swapXY=false: draw_dwg writes (table y, table x) per line.
        assert [(x, y) for y, x in pts] == [(0.0, 0.0), (0.0, 10.0), (10.0, 10.0), (10.0, 0.0)]
        print('PASS merged draw: confirmation gate, single LISP call, combined 4-vertex parcel')
    finally:
        draw_dwg.subprocess.run = old_run
        draw_dwg.restore_filedia = old_restore


def _submit_parcels(base, name, label, parcel_defs):
    path, sha = _image(base, name, label)
    parcels = []
    for pi, pts in enumerate(parcel_defs, 1):
        parcels.append({'id': 'parcel_%02d' % pi, 'name': '宗地%d' % pi, 'page': 0,
                        'points': [{'order': j, 'point_id': pid, 'x': x, 'y': y, 'page': 0,
                                    'certainty': 'high', 'source': 'vision'}
                                   for j, (pid, x, y) in enumerate(pts, 1)]})
    reading = {'schema': 'xyocr.reading.v2', 'input_sha256': sha, 'source': 'user',
               'file': name, 'parcels': parcels}
    ev = {'schema': 'xyocr.evidence.v1', 'input_sha256': sha, 'file': name, 'pages': [], 'tokens': [],
          'issues': [], 'meta': {'input_type': 'image', 'selected_pages': []}}
    dest, doc = submit_to_outputs(reading, None, output_dir=base, cfg={'outputDir': str(base)})
    return path, Path(dest), doc


def test_confirm_before_new_merge_save(base):
    """The staged flow confirms single members first, then saves a new relation."""
    out = base / 'objects'; out.mkdir()
    a_src, a_path, a_doc = _submit(out, 'flow_a.png', 'FLOWA',
                                   [('A1', 0, 0), ('A2', 0, 10), ('A3', 10, 10)])
    b_src, b_path, b_doc = _submit(out, 'flow_b.png', 'FLOWB',
                                   [('B1', 10, 10), ('B2', 10, 0), ('B3', 0, 0)])
    merges_dir = out / 'merges'
    assert not merges_dir.exists() or not any(merges_dir.glob('*.json'))
    _confirm(out, a_path, a_doc); _confirm(out, b_path, b_doc)
    mid = merge_cache.save_merge(out, [a_path, b_path])['merge_id']
    rec = merge_cache.load_merge(out, mid)
    assert rec['confirmation_count'] == 1, rec
    view = merge_output.build_merged_document(out, mid, require_confirmed=True)
    assert [m['cache_tier'] for m in view['derived_from_merge']['members']] == ['confirmed', 'confirmed']
    assert [p['point_id'] for p in view['points']] == ['A1', 'A2', 'A3', 'B2']
    print('PASS new-merge order: confirm_result -> save -> merged draw gate')


def test_merged_blocked_and_multi_parcel(base):
    out = base / 'objects'; out.mkdir()
    a_src, a_path, a_doc = _submit(out, 'dup_a.png', 'DUPA',
                                   [('A1', 0, 0), ('A2', 0, 10), ('A3', 10, 10)])
    # B2 reuses A1 as its point id; each single result is valid, combined view is not.
    b_src, b_path, b_doc = _submit(out, 'dup_b.png', 'DUPB',
                                   [('B1', 10, 10), ('A1', 10, 0), ('B3', 0, 0)])
    for p, doc in ((a_path, a_doc), (b_path, b_doc)):
        assert doc['review_state']['status'] == 'ready', doc['issues']
        _confirm(out, p, doc)
    mid = merge_cache.save_merge(out, [a_path, b_path])['merge_id']
    plain = merge_output.build_merged_document(out, mid)
    assert 'duplicate_point_id' in [i.get('kind') for i in plain.get('issues') or []], plain.get('issues')
    try:
        merge_output.build_merged_document(out, mid, require_confirmed=True)
        raise AssertionError('duplicate point id merged blocking issue was not gated')
    except ValueError as exc:
        assert 'MERGED_VIEW_BLOCKED' in str(exc) and 'A1' in str(exc), exc

    # If any source image contains more than one parcel, the cache has no
    # correspondence map: refuse rather than guessing same-id= same parcel.
    m1, p1, d1 = _submit_parcels(out, 'multi_a.png', 'MULTIA', [
        [('M1', 0, 0), ('M2', 0, 4), ('M3', 4, 4)],
        [('N1', 20, 0), ('N2', 20, 4), ('N3', 24, 4)]])
    m2, p2, d2 = _submit_parcels(out, 'multi_b.png', 'MULTIB', [
        [('X1', 4, 4), ('X2', 4, 8), ('X3', 8, 8)]])
    _confirm(out, p1, d1); _confirm(out, p2, d2)
    mid2 = merge_cache.save_merge(out, [p1, p2])['merge_id']
    try:
        merge_output.build_merged_document(out, mid2)
        raise AssertionError('multi-parcel merge was guessed instead of refused')
    except ValueError as exc:
        assert 'MERGED_MULTI_PARCEL_UNSUPPORTED' in str(exc), exc
    print('PASS merge output gates: new merged blocking issue refused; multi-parcel ambiguity refused')


def main():
    (ROOT / 'logs').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as td:
        base = Path(td) / 'export'; base.mkdir()
        test_build_and_export(base)
    with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as td:
        base = Path(td) / 'draw'; base.mkdir()
        test_merged_draw(base)
    with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as td:
        base = Path(td) / 'newflow'; base.mkdir()
        test_confirm_before_new_merge_save(base)
    with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as td:
        base = Path(td) / 'blocked'; base.mkdir()
        test_merged_blocked_and_multi_parcel(base)
    print('PASS all merged-output tests')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
