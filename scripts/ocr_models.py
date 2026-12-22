#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PP-OCRv6 model manifest, verification and download for RapidOCRLite.

Only the official PP-OCRv6 ONNX models and their dictionaries (Apache-2.0,
RapidAI/RapidOCR v3.10.0 distribution URLs) are listed here. The RapidOCRLite
wheel also bundles optional Indra OCR lite weights under a modified OpenRAIL-M
license; xyocr never uses them (install removes that unused directory).
"""
from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path

MODEL_SOURCE = 'RapidAI/RapidOCR v3.10.0 (ModelScope)'
_BASE = 'https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0'

# key = config value (ocrDetModel / ocrRecModel), value = file metadata.
MODEL_FILES = {
    'PP-OCRv6_det_tiny': {
        'kind': 'det', 'file': 'PP-OCRv6_det_tiny.onnx', 'bytes': 1829618,
        'sha256': 'f42c0fbd294d95eac1a550e131b277dac97462c8025fa4b6c3cec1b7894bd3d5',
        'url': _BASE + '/onnx/PP-OCRv6/det/PP-OCRv6_det_tiny.onnx', 'license': 'Apache-2.0',
    },
    'PP-OCRv6_det_small': {
        'kind': 'det', 'file': 'PP-OCRv6_det_small.onnx', 'bytes': 9929594,
        'sha256': '090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f',
        'url': _BASE + '/onnx/PP-OCRv6/det/PP-OCRv6_det_small.onnx', 'license': 'Apache-2.0',
    },
    'PP-OCRv6_det_medium': {
        'kind': 'det', 'file': 'PP-OCRv6_det_medium.onnx', 'bytes': 0,
        'sha256': '92078b7355007ccfffcd4c8cd441a3afd4538904d06881b29a155e1e679907c2',
        'url': _BASE + '/onnx/PP-OCRv6/det/PP-OCRv6_det_medium.onnx', 'license': 'Apache-2.0',
    },
    'PP-OCRv6_rec_tiny': {
        'kind': 'rec', 'file': 'PP-OCRv6_rec_tiny.onnx', 'bytes': 4489813,
        'sha256': 'e16e242de5937ad92609223f19bc2aff3727ee40b095f996907c24749bad251b',
        'url': _BASE + '/onnx/PP-OCRv6/rec/PP-OCRv6_rec_tiny.onnx', 'license': 'Apache-2.0',
        'dict': 'ppocrv6_tiny_dict.txt', 'dict_bytes': 27156,
        'dict_sha256': 'c5cbe34ef40c29c4df07ed012bf96569cb69a2d2a01a07027e9f13cb832bd9cd',
        'dict_url': _BASE + '/paddle/PP-OCRv6/rec/PP-OCRv6_rec_tiny/ppocrv6_tiny_dict.txt',
    },
    'PP-OCRv6_rec_small': {
        'kind': 'rec', 'file': 'PP-OCRv6_rec_small.onnx', 'bytes': 21234383,
        'sha256': '6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884',
        'url': _BASE + '/onnx/PP-OCRv6/rec/PP-OCRv6_rec_small.onnx', 'license': 'Apache-2.0',
        'dict': 'ppocrv6_dict.txt', 'dict_bytes': 74947,
        'dict_sha256': 'b5f2bfe2bdd9448429e3e82b51c789775d9b42f2403d082b00662eb77e401c5d',
        'dict_url': _BASE + '/paddle/PP-OCRv6/rec/PP-OCRv6_rec_small/ppocrv6_dict.txt',
    },
    'PP-OCRv6_rec_medium': {
        'kind': 'rec', 'file': 'PP-OCRv6_rec_medium.onnx', 'bytes': 0,
        'sha256': 'eef444829dbbe18d7fea59a3f6eb75647518d2b3a9568d27c92e42940204894b',
        'url': _BASE + '/onnx/PP-OCRv6/rec/PP-OCRv6_rec_medium.onnx', 'license': 'Apache-2.0',
        'dict': 'ppocrv6_dict.txt', 'dict_bytes': 74947,
        'dict_sha256': 'b5f2bfe2bdd9448429e3e82b51c789775d9b42f2403d082b00662eb77e401c5d',
        'dict_url': _BASE + '/paddle/PP-OCRv6/rec/PP-OCRv6_rec_medium/ppocrv6_dict.txt',
    },
}

DEFAULT_DET_MODEL = 'PP-OCRv6_det_small'
DEFAULT_REC_MODEL = 'PP-OCRv6_rec_small'


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fp:
        for chunk in iter(lambda: fp.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def model_specs(det_model=None, rec_model=None):
    """Return [det spec, rec spec, dict spec] or raise ValueError on unknown names."""
    det_model = det_model or DEFAULT_DET_MODEL
    rec_model = rec_model or DEFAULT_REC_MODEL
    det = MODEL_FILES.get(det_model); rec = MODEL_FILES.get(rec_model)
    if det is None or det.get('kind') != 'det':
        raise ValueError('unsupported ocrDetModel: %r (supported: %s)' % (det_model, ', '.join(sorted(k for k, v in MODEL_FILES.items() if v['kind'] == 'det'))))
    if rec is None or rec.get('kind') != 'rec':
        raise ValueError('unsupported ocrRecModel: %r (supported: %s)' % (rec_model, ', '.join(sorted(k for k, v in MODEL_FILES.items() if v['kind'] == 'rec'))))
    det_spec = {'kind': 'det', 'file': det['file'], 'bytes': det['bytes'], 'sha256': det['sha256'], 'url': det['url'], 'license': det['license'], 'model': det_model}
    rec_spec = {'kind': 'rec', 'file': rec['file'], 'bytes': rec['bytes'], 'sha256': rec['sha256'], 'url': rec['url'], 'license': rec['license'], 'model': rec_model}
    dict_spec = {'kind': 'dict', 'file': rec['dict'], 'bytes': rec['dict_bytes'], 'sha256': rec['dict_sha256'], 'url': rec['dict_url'], 'license': det['license'], 'model': rec_model}
    return [det_spec, rec_spec, dict_spec]


def model_paths(model_dir, det_model=None, rec_model=None):
    root = Path(model_dir)
    return {s['kind']: root / s['file'] for s in model_specs(det_model, rec_model)}


def verify_file(path, spec):
    try:
        if not Path(path).is_file(): return False
        if spec.get('bytes') and Path(path).stat().st_size != int(spec['bytes']): return False
        return sha256_file(path).lower() == spec['sha256'].lower()
    except OSError:
        return False


def _download(url, dest, spec, log=None):
    import requests
    dest = Path(dest); dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + '.part-' + str(os.getpid()))
    log = log or (lambda message: None)
    log('MODEL_DOWNLOAD file=%s url=%s expected_bytes=%s' % (spec['file'], url, spec.get('bytes') or '?'))
    try:
        with requests.get(url, stream=True, timeout=(20, 120)) as resp:
            resp.raise_for_status()
            h = hashlib.sha256(); n = 0
            with open(tmp, 'wb') as fp:
                for chunk in resp.iter_content(1024 * 1024):
                    if not chunk: continue
                    fp.write(chunk); h.update(chunk); n += len(chunk)
        if spec.get('bytes') and n != int(spec['bytes']):
            raise RuntimeError('model size mismatch for %s: got %d expected %d' % (spec['file'], n, int(spec['bytes'])))
        if h.hexdigest().lower() != spec['sha256'].lower():
            raise RuntimeError('model SHA256 mismatch for %s: got %s expected %s' % (spec['file'], h.hexdigest(), spec['sha256']))
        os.replace(str(tmp), str(dest))
        log('MODEL_DOWNLOADED file=%s bytes=%d sha256=%s' % (spec['file'], n, spec['sha256']))
        return True
    finally:
        try:
            if tmp.exists(): tmp.unlink()
        except OSError:
            pass


def ensure_models(model_dir, det_model=None, rec_model=None, log=None, force=False):
    """Verify all three PP-OCRv6 files; download missing/invalid files atomically.

    Returns a list of dicts: kind, file, path, bytes, sha256, status
    (status = 'verified' or 'downloaded'), model, license.
    """
    log = log or (lambda message: None)
    root = Path(model_dir); root.mkdir(parents=True, exist_ok=True)
    out = []
    for spec in model_specs(det_model, rec_model):
        dest = root / spec['file']
        ok = (not force) and verify_file(dest, spec)
        status = 'verified'
        if not ok:
            _download(spec['url'], dest, spec, log=log)
            status = 'downloaded'
        else:
            log('MODEL_VERIFIED file=%s bytes=%d sha256=%s' % (spec['file'], dest.stat().st_size, spec['sha256']))
        out.append({'kind': spec['kind'], 'file': spec['file'], 'path': str(dest), 'bytes': dest.stat().st_size,
                    'sha256': spec['sha256'], 'status': status, 'model': spec.get('model'),
                    'license': spec.get('license', 'Apache-2.0')})
    return out


def manifest(det_model=None, rec_model=None):
    """Serializable description of the selected model files (no network access)."""
    specs = model_specs(det_model, rec_model)
    return {'source': MODEL_SOURCE, 'license': 'Apache-2.0', 'models': [
        {'kind': s['kind'], 'file': s['file'], 'bytes': s['bytes'] or None, 'sha256': s['sha256'],
         'url': s['url'], 'license': s['license'], 'model': s.get('model')} for s in specs]}
