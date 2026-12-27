#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline contracts for 1.2.6 multi-image merge cache (no OCR/network)."""
from __future__ import annotations
import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import xyocr_test_temp  # build-stage Windows temp-dir fix (not shipped)

from artifact_store import review_token, store_source_copy
from apply_corrections import apply_patch
from ocr_contract import READING_SCHEMA
import batch_job
import merge_cache
import ocr_job
import result_store
from reading_submit import submit_to_outputs
from path_util import atomic_write_json


def _cfg(base):
    return {'outputDir': str(base), 'logDir': str(base / 'logs'), 'installRoot': str(base)}


def _write_config(base):
    path = base / 'config.json'
    path.write_text(json.dumps({'installRoot': str(base), 'outputDir': str(base)}), encoding='utf-8')
    return path


def _img_bytes(label):
    return b'\x89PNG\r\n\x1a\n' + str(label).encode('ascii') + b'\x00' * 24


def _reading(sha, name):
    return {'schema': READING_SCHEMA, 'input_sha256': sha, 'source': 'user', 'file': name,
            'parcels': [{'id': 'parcel_01', 'name': 'A', 'page': 0, 'points': [
                {'order': 1, 'point_id': 'A1', 'x': 0, 'y': 0, 'page': 0},
                {'order': 2, 'point_id': 'A2', 'x': 0, 'y': 10, 'page': 0},
                {'order': 3, 'point_id': 'A3', 'x': 10, 'y': 10, 'page': 0},
                {'order': 4, 'point_id': 'A4', 'x': 10, 'y': 0, 'page': 0}]}]}


def _submit(base, name, label, input_type='image'):
    path = base / name
    data = _img_bytes(label) if input_type == 'image' else b'%PDF-1.4 synthetic ' + str(label).encode('ascii')
    path.write_bytes(data)
    sha = hashlib.sha256(data).hexdigest()
    ev = {'schema': 'xyocr.evidence.v1', 'input_sha256': sha, 'file': name, 'pages': [], 'tokens': [],
          'issues': [], 'meta': {'input_type': input_type, 'selected_pages': []}}
    dest, doc = submit_to_outputs(_reading(sha, name), ev, cfg=_cfg(base), output_dir=base)
    return path, Path(dest), doc


def _rec(base, sha, tier='current'):
    return result_store.read_record(base, tier, sha, {'kind': 'full'})


def _marker(rec):
    return {k: rec.get(k) for k in result_store.MERGE_MARKER_KEYS if rec and k in rec}


def test_input_type_and_legacy(base):
    _path_a, path_a, doc_a = _submit(base, 'single.png', 'single-a')
    sha = doc_a['input_sha256']
    assert doc_a['input_type'] == 'image'
    assert _rec(base, sha)['input_type'] == 'image'
    assert 'merge_id' not in _rec(base, sha)
    pdf_path, pdf_dest, pdf_doc = _submit(base, 'single.pdf', 'single-pdf', input_type='pdf')
    assert pdf_doc['input_type'] == 'pdf' and _rec(base, pdf_doc['input_sha256'])['input_type'] == 'pdf'

    # A 1.2.5-shaped document/index (no input_type, no merge fields) still hits.
    raw = json.loads(path_a.read_text(encoding='utf-8'))
    raw.pop('input_type', None)
    path_a.write_text(json.dumps(raw, ensure_ascii=False), encoding='utf-8')
    rec = _rec(base, sha); rec.pop('input_type', None)
    result_store.write_record(base, 'current', sha, {'kind': 'full'}, rec)
    hit = result_store.lookup(base, sha, {'kind': 'full'})
    assert hit and hit['path'] == str(path_a)
    lo = ocr_job.cmd_lookup(_cfg(base), SimpleNamespace(file=str(_path_a), page=None, force=False))
    assert lo['cache_hit'] is True and lo['input_type'] == 'image' and 'merge_cache' not in lo
    # Legacy classification can also come from the stored source bytes.
    store_source_copy(base, _img_bytes('single-a'), 'mystery.bin')
    assert result_store.effective_input_type(base, sha, {'file': 'mystery.bin'}) == 'image'
    assert result_store.effective_input_type(base, 'f' * 64, {'file': 'x.pdf'}) == 'pdf'
    assert result_store.effective_input_type(base, 'f' * 64, {'file': 'x.dat'}) == 'unknown'
    assert result_store.effective_input_type(base, 'f' * 64, {'input_type': 'unknown', 'file': 'x.png'}) == 'unknown'
    _legacy_b, legacy_b_path, _legacy_b_doc = _submit(base, 'single-b.png', 'single-b')
    legacy_merge = merge_cache.save_merge(base, [path_a, legacy_b_path], note='legacy cache can merge')
    assert legacy_merge['member_count'] == 2 and Path(legacy_merge['merge_path']).is_file()
    assert _rec(base, sha)['merge_order'] == 1
    print('PASS merge input_type: new image/PDF docs + records; 1.2.5 legacy hit/classification')


def test_save_check_confirm_correction_drop(base):
    file_a, path_a, doc_a = _submit(base, 'parcel_a.png', 'A')
    file_b, path_b, doc_b = _submit(base, 'parcel_b.png', 'B')
    file_c, path_c, doc_c = _submit(base, 'parcel_c.png', 'C')
    sha_a, sha_b, sha_c = doc_a['input_sha256'], doc_b['input_sha256'], doc_c['input_sha256']
    assert sha_a != sha_b != sha_c

    # A merge needs at least two distinct current full-scope image results.
    for bad in ([path_a], [path_a, path_a]):
        try:
            merge_cache.save_merge(base, bad)
            raise AssertionError('bad merge was accepted')
        except ValueError:
            pass
    try:
        merge_cache.save_merge(base, [path_a, Path('not-there.json')])
        raise AssertionError('missing item accepted')
    except ValueError:
        pass

    out = merge_cache.save_merge(base, [path_a, path_b], note='user confirmed A then B')
    mid = out['merge_id']; mp = Path(out['merge_path'])
    assert out['member_count'] == 2 and out['order'][0]['input_sha256'] == sha_a
    assert out['order'][1]['input_sha256'] == sha_b
    assert mp.is_file() and mp.stem == mid and mp.parent == (base / 'merges')
    assert ('1-' + sha_a[:12]) in mid and ('2-' + sha_b[:12]) in mid
    rec = json.loads(mp.read_text(encoding='utf-8'))
    assert rec['schema'] == 'xyocr.merge_cache.v1' and rec['input_type'] == 'image'
    assert rec['sha256_order'] == [sha_a, sha_b] and rec['images'][0]['order'] == 1
    assert rec['confirmation_count'] == 1 and rec['confirmed_at']
    assert 'points' not in rec and 'coordinates' not in rec
    assert all(('x' not in i and 'y' not in i) for i in rec['images'])

    for sha, order in ((sha_a, 1), (sha_b, 2)):
        cur = _rec(base, sha)
        assert cur['merge_id'] == mid and cur['merge_path'] == out['merge_path']
        assert cur['merge_order'] == order and cur['merge_count'] == 2
    assert 'merge_id' not in _rec(base, sha_c)
    hint = ocr_job.cmd_lookup(_cfg(base), SimpleNamespace(file=str(file_a), page=None, force=False)).get('merge_cache')
    assert hint and hint['merge_id'] == mid and hint['merge_order'] == 1
    assert [x['file'] for x in hint['order']] == ['parcel_a.png', 'parcel_b.png']
    assert 'merge_cache' not in ocr_job.cmd_lookup(_cfg(base), SimpleNamespace(file=str(file_c), page=None, force=False))

    full = merge_cache.check_inputs(base, [file_a])
    match = full['matches'][0]
    assert full['has_merge_history'] and match['status'] == 'missing_members'
    assert [x['order'] for x in match['missing_inputs']] == [2]
    assert match['order'][0]['present'] is True and match['order'][1]['present'] is False
    full2 = merge_cache.check_inputs(base, [file_a, file_b])
    assert full2['matches'][0]['status'] == 'complete' and full2['matches'][0]['membership_matches'] is True
    assert full2['matches'][0]['missing_inputs'] == [] and full2['matches'][0]['new_inputs'] == []
    # Upload order is not treated as a new confirmed order; the stored order wins.
    reversed_check = merge_cache.check_inputs(base, [file_b, file_a])
    assert [x['order'] for x in reversed_check['matches'][0]['order']] == [1, 2]
    assert reversed_check['matches'][0]['status'] == 'complete'
    with_new = merge_cache.check_inputs(base, [file_a, file_b, file_c])
    assert with_new['matches'][0]['status'] == 'new_inputs'
    assert [x['name'] for x in with_new['matches'][0]['new_inputs']] == ['parcel_c.png']
    assert with_new['matches'][0]['new_inputs'][0]['saved_to'] == str(path_c)

    # Confirm result copies the single-cache marker into the confirmed tier.
    result_store.confirm_result(base, path_a, token=doc_a['review_token'])
    assert _marker(_rec(base, sha_a, 'confirmed')).get('merge_id') == mid
    conf = merge_cache.confirm_merge(base, mid, note='still merge')
    assert conf['confirmation_count'] == 2 and conf['confirmed_at']
    assert merge_cache.load_merge(base, mid)['sha256_order'] == [sha_a, sha_b]

    # A coordinate correction is still stored only in the single-image cache.
    latest = result_store.lookup(base, sha_a, {'kind': 'full'})['doc']
    newdoc = apply_patch(latest, [{'action': 'set_point', 'point_id': 'A1', 'x': 1}], note='correct A1')
    newpath = path_a.with_name(path_a.stem + '-r01.json')
    newdoc['saved_to'] = str(newpath); newdoc['artifact_base'] = newpath.stem; newdoc['review_token'] = review_token(newdoc)
    atomic_write_json(newpath, newdoc)
    result_store.register_current(base, newdoc, newpath)
    assert newdoc['revision'] == 1 and newdoc['points'][0]['x'] == 1
    assert _rec(base, sha_a)['result_json'] == str(newpath.resolve())
    assert _rec(base, sha_a)['merge_id'] == mid, 'correction must carry the single-image merge marker'
    assert _rec(base, sha_a, 'confirmed').get('stale') is True
    hit = result_store.lookup(base, sha_a, {'kind': 'full'})
    assert hit and hit['path'] == str(newpath.resolve()) and hit['doc']['revision'] == 1
    live = merge_cache.check_inputs(base, [file_a, file_b])['matches'][0]['order'][0]
    assert live['saved_to'] == str(newpath.resolve()) and live['revision'] == 1
    # The merge JSON still points at the same single-image key and holds no coordinates.
    assert merge_cache.load_merge(base, mid)['images'][0]['input_sha256'] == sha_a

    # Replacing with a new confirmed order removes the old merge from every member.
    out2 = merge_cache.save_merge(base, [newpath, path_c], note='now A then C')
    mid2 = out2['merge_id']
    assert mid2 != mid and mid in out2['replaced_merge_ids']
    assert not mp.exists() and Path(out2['merge_path']).is_file()
    assert _marker(_rec(base, sha_b)) == {} and _marker(_rec(base, sha_c)).get('merge_order') == 2
    assert _rec(base, sha_a)['merge_id'] == mid2 and _rec(base, sha_a)['merge_order'] == 1
    assert 'merge_cache' not in ocr_job.cmd_lookup(_cfg(base), SimpleNamespace(file=str(file_b), page=None, force=False))
    assert merge_cache.check_inputs(base, [file_b])['has_merge_history'] is False

    # User says stop merging: delete file + reset every single-cache marker.
    dropped = merge_cache.drop_merge(base, mid2, reason='user no longer merge')
    assert dropped['deleted'] is True and not Path(out2['merge_path']).exists()
    for sha in (sha_a, sha_c):
        assert _marker(_rec(base, sha)) == {}, _rec(base, sha)
        assert _marker(_rec(base, sha, 'confirmed')) == {}
    assert _rec(base, sha_a)['result_json'] == str(newpath.resolve()), 'single-image cache remains usable'
    assert ocr_job.cmd_lookup(_cfg(base), SimpleNamespace(file=str(file_a), page=None, force=False))['cache_hit'] is True
    assert merge_cache.check_inputs(base, [file_a, file_c])['has_merge_history'] is False
    # Merging again after the reset is allowed and rebuilds the cache/markers.
    out3 = merge_cache.save_merge(base, [newpath, path_c], note='merge again')
    assert out3['merge_id'] == mid2 and Path(out3['merge_path']).is_file()
    assert _rec(base, sha_a)['merge_id'] == mid2 and _rec(base, sha_c)['merge_id'] == mid2
    print('PASS merge lifecycle: save/check/confirm/correction/replace/drop/resave')



def test_check_multi_merge_edges(base):
    files = {}
    docs = {}
    paths = {}
    for label in ('A', 'B', 'C', 'D', 'E'):
        files[label], paths[label], docs[label] = _submit(base, 'edge_%s.png' % label.lower(), 'edge-' + label)
    mid_ab = merge_cache.save_merge(base, [paths['A'], paths['B']])['merge_id']
    mid_cd = merge_cache.save_merge(base, [paths['C'], paths['D']])['merge_id']
    both = merge_cache.check_inputs(base, [files[x] for x in ('A', 'B', 'C', 'D')])
    by_id = {m['merge_id']: m for m in both['matches']}
    assert set(by_id) == {mid_ab, mid_cd}
    assert all(m['status'] == 'complete' and not m['new_inputs'] for m in by_id.values()), by_id
    assert by_id[mid_ab]['membership_matches'] is True and by_id[mid_cd]['membership_matches'] is True
    # A member of a different confirmed merge is not a candidate to append to A+B.
    one_group = merge_cache.check_inputs(base, [files[x] for x in ('A', 'B', 'C')])
    by_id2 = {m['merge_id']: m for m in one_group['matches']}
    assert by_id2[mid_ab]['status'] == 'complete' and by_id2[mid_ab]['new_inputs'] == []
    assert by_id2[mid_cd]['status'] == 'missing_members' and by_id2[mid_cd]['missing_count'] == 1
    # A genuinely extra image is new for the old group; missing+new is explicit.
    missing_new = merge_cache.check_inputs(base, [files['A'], files['E']])
    assert missing_new['matches'][0]['status'] == 'missing_and_new'
    assert [x['name'] for x in missing_new['matches'][0]['new_inputs']] == ['edge_e.png']
    assert [x['file'] for x in missing_new['matches'][0]['missing_inputs']] == ['edge_b.png']
    # Even when only a new image is supplied, a conversation-known old merge id can be inspected.
    only_new = merge_cache.check_inputs(base, [files['E']], merge_ids=[mid_ab])
    assert only_new['has_merge_history'] is True and only_new['matches'][0]['merge_id'] == mid_ab
    assert only_new['matches'][0]['missing_count'] == 2 and only_new['matches'][0]['new_count'] == 1
    assert only_new['matches'][0]['status'] == 'missing_and_new'
    # A present member with no readable single-image cache must not look complete.
    rec_path = result_store.record_path(base, 'current', docs['B']['input_sha256'], {'kind': 'full'})
    saved_rec_text = rec_path.read_text(encoding='utf-8')
    rec_path.unlink()
    broken = merge_cache.check_inputs(base, [files['A'], files['B']])
    ab = [m for m in broken['matches'] if m['merge_id'] == mid_ab][0]
    assert ab['single_caches_available'] is False and ab['status'] == 'single_cache_unavailable'
    assert ab['unavailable_inputs'][0]['order'] == 2
    rec_path.write_text(saved_rec_text, encoding='utf-8')
    assert merge_cache.check_inputs(base, [files['A'], files['B']])['matches'][0]['status'] == 'complete'
    print('PASS merge check edges: independent groups, new+missing, --merge-id, unavailable single cache')

def test_pdf_isolated_from_image_merge(base):
    """The 1.2.6 merge scope stays image-only: PDF caches are never members."""
    p_a, path_a, doc_a = _submit(base, 'iso_a.png', 'ISOA')
    p_b, path_b, doc_b = _submit(base, 'iso_b.png', 'ISOB')
    p_pdf, path_pdf, doc_pdf = _submit(base, 'iso.pdf', 'ISOPDF', input_type='pdf')
    sha_pdf = doc_pdf['input_sha256']
    pdf_bytes = path_pdf.read_bytes()
    pdf_idx = result_store.record_path(base, 'current', sha_pdf, {'kind': 'full'})
    idx_bytes = pdf_idx.read_bytes()
    try:
        merge_cache.save_merge(base, [path_a, path_pdf])
        raise AssertionError('PDF joined merge cache')
    except ValueError as exc:
        assert 'image inputs only' in str(exc), exc
    mid = merge_cache.save_merge(base, [path_a, path_b])['merge_id']
    alone = merge_cache.check_inputs(base, [str(p_pdf)])
    assert alone['has_merge_history'] is False and alone['matches'] == [], alone
    mixed = merge_cache.check_inputs(base, [str(p_a), str(p_b), str(p_pdf)])
    group = mixed['matches'][0]
    assert [m['input_sha256'] for m in group['order']] == [doc_a['input_sha256'], doc_b['input_sha256']]
    assert group['new_inputs'] == [] and group['status'] == 'complete'
    hit = ocr_job.cmd_lookup(_cfg(base), SimpleNamespace(file=str(p_pdf), page=None, force=False))
    assert hit['cache_hit'] is True and hit['input_type'] == 'pdf' and 'merge_cache' not in hit, hit
    assert pdf_idx.read_bytes() == idx_bytes
    merge_cache.drop_merge(base, mid, reason='isolation check')
    assert path_pdf.read_bytes() == pdf_bytes
    assert pdf_idx.read_bytes() == idx_bytes
    assert _marker(_rec(base, sha_pdf)) == {}
    print('PASS PDF isolation: cannot join merge, no merged table hint, drop leaves PDF cache untouched')


def test_validation_and_cli(base):
    file_a, path_a, doc_a = _submit(base, 'v_a.png', 'VA')
    file_b, path_b, doc_b = _submit(base, 'v_b.png', 'VB')
    file_p, path_p, doc_p = _submit(base, 'v_doc.pdf', 'VP', input_type='pdf')
    try:
        merge_cache.save_merge(base, [path_a, path_p])
        raise AssertionError('PDF joined merge cache')
    except ValueError as exc:
        assert 'image inputs only' in str(exc)
    out = merge_cache.save_merge(base, [path_a, path_b])
    mid = out['merge_id']
    assert merge_cache.drop_merge(base, 'merge-not-there')['deleted'] is False
    try:
        merge_cache.confirm_merge(base, 'merge-not-there')
        raise AssertionError('confirmed missing merge')
    except ValueError:
        pass

    cfgp = _write_config(base)
    env = dict(os.environ); env['PYTHONUTF8'] = '1'
    def run(script, args):
        cp = subprocess.run([sys.executable, str(HERE / script), *args], capture_output=True,
                            text=True, encoding='utf-8', errors='replace', env=env)
        return cp.returncode, cp.stdout, cp.stderr
    rc, out_s, err = run('merge_cache.py', ['check', '--config', str(cfgp), '--image', str(file_a), '--image', str(file_b)])
    assert rc == 0, (rc, out_s, err)
    val = json.loads(out_s); assert val['ok'] and val['matches'][0]['merge_id'] == mid
    rc, out_s, err = run('merge_cache.py', ['confirm', '--config', str(cfgp), '--merge-id', mid])
    assert rc == 0 and json.loads(out_s)['confirmation_count'] == 2, (out_s, err)

    # Show-review adds only the internal footer; the table/review token stay the same.
    rc, text, err = run('ocr_job.py', ['lookup', str(file_a), '--config', str(cfgp), '--show-review'])
    assert rc == 0, (rc, text[:500], err)
    assert text.startswith('## 识别结果') and 'REVIEW_TOKEN=' in text
    assert '\n\nXYOCR_MERGE_CACHE: ' in text
    footer = text.split('\n\nXYOCR_MERGE_CACHE: ', 1)[1].strip()
    parsed = json.loads(footer)
    assert parsed['merge_id'] == mid and parsed['order'][1]['input_sha256'] == doc_b['input_sha256']
    rc, ptext, err = run('ocr_job.py', ['prepare', str(file_a), '--config', str(cfgp),
                                         '--show-review', '--skip-accore-sync'])
    assert rc == 0 and 'REVIEW_TOKEN=' in ptext and '\n\nXYOCR_MERGE_CACHE: ' in ptext, (ptext[:500], err)
    review_file = base / 'review-out-merge.md'
    rc, rjson, err = run('ocr_job.py', ['lookup', str(file_a), '--config', str(cfgp),
                                         '--show-review', '--review-out', str(review_file)])
    routed = json.loads(rjson)
    assert rc == 0 and routed.get('merge_cache', {}).get('merge_id') == mid, (rjson[:500], err)
    assert 'XYOCR_MERGE_CACHE: ' in review_file.read_text(encoding='utf-8')
    rc, text2, err = run('ocr_job.py', ['lookup', str(file_b), '--config', str(cfgp)])
    assert rc == 0 and json.loads(text2)['merge_cache']['merge_id'] == mid
    rc, out_s, err = run('merge_cache.py', ['drop', '--config', str(cfgp), '--merge-id', mid, '--reason', 'stop'])
    assert rc == 0 and json.loads(out_s)['deleted'] is True, (out_s, err)
    rc, text3, err = run('ocr_job.py', ['lookup', str(file_a), '--config', str(cfgp), '--show-review'])
    assert rc == 0 and 'XYOCR_MERGE_CACHE' not in text3 and 'REVIEW_TOKEN=' in text3

    # Batch prepare forwards the cache-hit input type and merge hint.
    mid2 = merge_cache.save_merge(base, [path_a, path_b])['merge_id']
    out_prepare = ocr_job.cmd_prepare({**_cfg(base), 'firstRunState': {'hostProbeDone': True}},
                                       SimpleNamespace(file=str(file_a), type=None, page=None, force=False,
                                                       skip_accore_sync=True, skip_cache_lookup=False))
    assert out_prepare['cache_hit'] and out_prepare['merge_cache']['merge_id'] == mid2
    assert out_prepare['input_type'] == 'image'
    compact = batch_job._compact_prepare(_cfg(base), file_a, dict(out_prepare))
    assert compact['input_type'] == 'image' and compact['merge_cache']['merge_id'] == mid2
    print('PASS merge validation + CLI + show-review footer + batch forwarding')


def test_public_contract_and_skill():
    text = (ROOT / 'docs' / 'SKILL.md').read_text(encoding='utf-8')
    for token in ('merge_cache.py', 'XYOCR_MERGE_CACHE', 'merge_id', 'sha256_order', 'missing_inputs',
                  'new_inputs', 'merge_cache', 'input_type', 'check', 'confirm', 'drop',
                  '两道独立确认', '未获用户明确确认', '--merge-id', 'single_cache_unavailable',
                  '合并组待复核表（1.2.6 设计）', '不得只展示本次上传的单图表',
                  '只绘制这一张/只画本图，不合并'):
        assert token in text, 'SKILL missing merge-cache contract token: ' + token
    # Ensure the new rules still explicitly preserve the old safety/communication contracts.
    for token in ('不写任何 Markdown 日志', '不要输出思考过程', '不得显示 `REVIEW_TOKEN=` 行或 token 值',
                  '请确认是否按以上结果绘制？', '不整段粘贴 `--show-review` 原文'):
        assert token in text, 'existing contract lost: ' + token
    assert '不得把两句确认合并' in text
    assert len(text.splitlines()) <= 200, 'shipped SKILL.md exceeds the 200-line cap'
    print('PASS merge public SKILL contract and existing safety contracts')


def main():
    (ROOT / 'logs').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as td:
        base = Path(td) / 'type'; base.mkdir()
        test_input_type_and_legacy(base)
    with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as td:
        base = Path(td) / 'lifecycle'; base.mkdir()
        test_save_check_confirm_correction_drop(base)
    with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as td:
        base = Path(td) / 'edges'; base.mkdir()
        test_check_multi_merge_edges(base)
    with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as td:
        base = Path(td) / 'pdf_isolation'; base.mkdir()
        test_pdf_isolated_from_image_merge(base)
    with tempfile.TemporaryDirectory(dir=str(ROOT / 'logs')) as td:
        base = Path(td) / 'cli'; base.mkdir()
        test_validation_and_cli(base)
    test_public_contract_and_skill()
    print('PASS all merge cache tests')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
