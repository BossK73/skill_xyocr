#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build the WorkBuddy xyocr skill release from the build-stage repository.

Build stage (AGENTS.md): docs/, assets/, scripts/, logo/, README.md, LICENSE, NOTICE,
THIRD_PARTY_INVENTORY.csv, third_party_notices/.
Release stage (AGENTS.md): README.md, LICENSE, NOTICE, THIRD_PARTY_INVENTORY.csv,
third_party_notices/, SKILL.md, DEPLOYMENT.md, scripts/, xyocr-avatar-512.png.
Runtime support files live under scripts/ inside the release.

Outputs (generated): build/xyocr/ (stage), build/xyocr-skill-<version>.zip,
                    build/xyocr-skill-<version>.manifest.json, build/SHA256SUMS.txt,
                    logs/build_skill.log

The archive is a flat zip: SKILL.md is at the zip root (no xyocr/ wrapper).
"""
from __future__ import annotations
import argparse
import hashlib
import json
import re
import shutil
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / 'scripts'
DOCS = ROOT / 'docs'
ASSETS = ROOT / 'assets'
LOGO = ROOT / 'logo'
BUILD = ROOT / 'build'
LOGS = ROOT / 'logs'
STAGE_NAME = 'xyocr'
MAX_PACKAGE_BYTES = 3 * 1024 * 1024
STAGE = BUILD / STAGE_NAME
LOG_PATH = LOGS / 'build_skill.log'
REQUIRED_FRONTMATTER = ('name', 'display_name', 'display_name_en', 'description',
                         'description_zh', 'description_en', 'version', 'author')
RELEASE_ROOT_FILES = ('README.md', 'LICENSE', 'NOTICE', 'THIRD_PARTY_INVENTORY.csv',
                      'SKILL.md', 'DEPLOYMENT.md', 'xyocr-avatar-512.png')
RELEASE_TOP_LEVEL = set(RELEASE_ROOT_FILES) | {'third_party_notices', 'scripts'}
REQUIRED_RELEASE_ENTRIES = (
    'xyocr-avatar-512.png',
    'scripts/install_skill.ps1', 'scripts/first_run.py', 'scripts/draw_dwg.py',
    'scripts/BatchPolyLine.lsp', 'scripts/empty_r2010.dwg',
    'scripts/ocr_models.py', 'scripts/ocr_contract.py', 'scripts/ocr_evidence.py',
    'scripts/ocr_job.py', 'scripts/reading_submit.py', 'scripts/result_store.py', 'scripts/parcel_select.py',
    'scripts/result_select.py', 'scripts/race_wait.py', 'scripts/readiness.py',
    'scripts/geometry_rules.py', 'scripts/path_util.py', 'scripts/upgrade_migrate.py', 'scripts/batch_job.py', 'scripts/merge_cache.py', 'scripts/merge_output.py', 'scripts/orientation_retry.py',
    'scripts/install_manifest.json', 'scripts/legacy_owned_files.json', 'scripts/wb_cache_lookup.sh',
    'scripts/pyproject.toml', 'scripts/uv.lock', 'scripts/.python-version',
)
SKILL_SCRIPT_FILES = (
    'apply_corrections.py', 'artifact_store.py', 'auto_reading.py', 'batch_job.py', 'confirm_result.py', 'draw_dwg.py', 'export_coords.py',
    'geometry_rules.py', 'list_inputs.py', 'ocr_call_helpers.py', 'ocr_contract.py',
    'ocr_evidence.py', 'ocr_job.py', 'ocr_models.py', 'orientation_retry.py', 'parcel_select.py', 'path_util.py', 'race_wait.py',
    'reading_submit.py', 'readiness.py', 'result_select.py', 'result_store.py', 'merge_cache.py', 'merge_output.py',
    'review_result.py', 'review_state.py', 'service_ctl.py', 'user_coords.py', 'install_skill.ps1',
    'first_run.py', 'legacy_owned_files.json', 'upgrade_migrate.py', 'wb_cache_lookup.ps1', 'wb_cache_lookup.sh',
    'BatchPolyLine.lsp', 'pyproject.toml', 'uv.lock', '.python-version',
    'config.example.json', 'requirements.lock.txt', 'THIRD_PARTY_NOTICES.md',
)
MANIFEST_REL = 'scripts/install_manifest.json'


def parse_frontmatter(text: str) -> dict:
    if not text.startswith('---'):
        raise ValueError('docs/SKILL.md must start with YAML frontmatter')
    lines = text.splitlines()
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == '---': end = i; break
    if end is None: raise ValueError('docs/SKILL.md frontmatter is not closed')
    out = {}
    i = 1
    while i < end:
        line = lines[i]
        if not line.strip() or line.startswith((' ', '\t')):
            i += 1; continue
        if ':' not in line: raise ValueError('bad frontmatter line: ' + line[:100])
        k, v = line.split(':', 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
        i += 1
    return out


def validate_frontmatter(fm: dict):
    missing = [k for k in REQUIRED_FRONTMATTER if not str(fm.get(k) or '').strip()]
    if missing: raise ValueError('WorkBuddy frontmatter missing required fields: ' + ', '.join(missing))
    if fm['name'] != STAGE_NAME: raise ValueError('frontmatter name must equal ' + STAGE_NAME)
    if not re.fullmatch(r'\d+\.\d+\.\d+', fm['version']): raise ValueError('version must be x.y.z: ' + fm['version'])


def _copy(src: Path, dst: Path):
    if not src.is_file(): raise FileNotFoundError(str(src))
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def assemble() -> list[str]:
    """Build the staged skill directory; return files relative to its root."""
    if STAGE.exists(): shutil.rmtree(STAGE)
    STAGE.mkdir(parents=True)
    skill_text = (DOCS / 'SKILL.md').read_text(encoding='utf-8')
    fm = parse_frontmatter(skill_text); validate_frontmatter(fm)
    # AGENTS.md release stage: docs and licence files at the skill root.
    _copy(DOCS / 'SKILL.md', STAGE / 'SKILL.md')
    _copy(DOCS / 'DEPLOYMENT.md', STAGE / 'DEPLOYMENT.md')
    for name in ('README.md', 'LICENSE', 'NOTICE', 'THIRD_PARTY_INVENTORY.csv'):
        _copy(ROOT / name, STAGE / name)
    for src in sorted((ROOT / 'third_party_notices').glob('*')):
        if src.is_file(): _copy(src, STAGE / 'third_party_notices' / src.name)
    # The release stage has one resource directory: scripts/.
    for name in SKILL_SCRIPT_FILES:
        _copy(SCRIPTS / name, STAGE / 'scripts' / name)
    # The ACAD template lives in build-stage assets/ and ships inside scripts/.
    _copy(ASSETS / 'empty_r2010.dwg', STAGE / 'scripts' / 'empty_r2010.dwg')
    _copy(LOGO / 'xyocr-avatar-512.png', STAGE / 'xyocr-avatar-512.png')
    (STAGE / 'scripts' / 'VERSION').write_text(fm['version'] + '\n', encoding='utf-8', newline='\n')
    files = sorted(p.relative_to(STAGE).as_posix() for p in STAGE.rglob('*') if p.is_file())
    if not files: raise RuntimeError('empty staging directory')
    if any(p.startswith('__') for p in files): raise RuntimeError('cache files leaked into stage')
    # Install manifest: every release file except the manifest itself.
    entries = [{'path': rel, 'size': (STAGE / rel).stat().st_size, 'sha256': sha256(STAGE / rel)} for rel in files]
    manifest = {'schema': 'xyocr.install_manifest.v1', 'version': fm['version'],
                'generatedAt': datetime.now().astimezone().isoformat(timespec='seconds'),
                'files': entries}
    (STAGE / MANIFEST_REL).write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')
    files = sorted(files + [MANIFEST_REL])
    return files


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def build_zip(files: list[str], zip_path: Path, when: datetime):
    if zip_path.exists(): zip_path.unlink()
    with zipfile.ZipFile(zip_path, 'w', compression=zipfile.ZIP_DEFLATED) as z:
        for rel in files:
            zi = zipfile.ZipInfo(rel, date_time=(when.year, when.month, when.day, when.hour, when.minute, when.second))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            z.writestr(zi, (STAGE / rel).read_bytes())


def verify_zip(zip_path: Path):
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
        if 'SKILL.md' not in names: raise RuntimeError('zip missing SKILL.md at the zip top level')
        if any(n.startswith('xyocr/') for n in names): raise RuntimeError('zip must be flat: unexpected xyocr/ wrapper directory')
        deep = [n for n in names if len(n.split('/')) > 2]
        if deep: raise RuntimeError('zip path exceeds two directory levels: ' + ', '.join(deep[:5]))
        if any('..' in n.split('/') or n.startswith('/') for n in names): raise RuntimeError('unsafe zip path')
        top = {n.split('/')[0] for n in names}
        if top != RELEASE_TOP_LEVEL:
            raise RuntimeError('zip top level does not match the AGENTS.md release stage: ' + ', '.join(sorted(top)))
        for entry in REQUIRED_RELEASE_ENTRIES:
            if entry not in names: raise RuntimeError('zip missing required release entry: ' + entry)
        if 'scripts/proxy.py' in names or 'scripts/ocr_call.py' in names:
            raise RuntimeError('zip still contains removed legacy parser entry points')
        if 'scripts/ocr_orientation.py' in names:
            raise RuntimeError('zip still contains removed parser-driven orientation recovery')
        txt = z.read('SKILL.md').decode('utf-8')
        fm = parse_frontmatter(txt); validate_frontmatter(fm)
        try:
            im = json.loads(z.read('scripts/install_manifest.json').decode('utf-8'))
        except Exception as exc:
            raise RuntimeError('install manifest invalid: ' + str(exc))
        mpaths = [e.get('path') for e in (im.get('files') or [])]
        expected = sorted(n for n in names if n != 'scripts/install_manifest.json')
        if sorted(mpaths) != expected:
            raise RuntimeError('install manifest file list does not match zip contents')
        if str(im.get('version')) != fm['version']:
            raise RuntimeError('install manifest version mismatch')
        if any('__pycache__' in n or n.endswith('.pyc') for n in names): raise RuntimeError('zip contains cache files')
        if any(n.startswith('logo/') for n in names): raise RuntimeError('zip must not include the logo source folder; only xyocr-avatar-512.png is allowed')
        if 'THIRD_PARTY_INVENTORY.csv' not in names: raise RuntimeError('zip missing THIRD_PARTY_INVENTORY.csv')
        if z.getinfo('THIRD_PARTY_INVENTORY.csv').file_size <= 0: raise RuntimeError('zip THIRD_PARTY_INVENTORY.csv is empty')
        if zip_path.stat().st_size > MAX_PACKAGE_BYTES: raise RuntimeError('skill zip exceeds 3 MiB limit: %d bytes' % zip_path.stat().st_size)
        return sorted(names)


def log_write(text: str):
    LOGS.mkdir(parents=True, exist_ok=True)
    with LOG_PATH.open('a', encoding='utf-8') as f:
        f.write('[' + datetime.now().astimezone().isoformat(timespec='seconds') + '] ' + text + '\n')


def main(argv=None):
    ap = argparse.ArgumentParser(description='Build the WorkBuddy xyocr skill distribution into the build directory')
    ap.add_argument('--out-dir', default=None, help='optional alternate build directory (mostly for testing)')
    args = ap.parse_args(argv)
    global BUILD, STAGE, LOG_PATH
    if args.out_dir:
        BUILD = Path(args.out_dir); STAGE = BUILD / STAGE_NAME; LOG_PATH = LOGS / 'build_skill.log'
    BUILD.mkdir(parents=True, exist_ok=True)
    try:
        files = assemble()
        fm = parse_frontmatter((DOCS / 'SKILL.md').read_text(encoding='utf-8'))
        version = fm['version']; now = datetime.now(); zip_path = BUILD / ('xyocr-skill-%s.zip' % version)
        build_zip(files, zip_path, now)
        names = verify_zip(zip_path)
        zhash = sha256(zip_path); size = zip_path.stat().st_size
        manifest = {'product': 'xyocr', 'version': version, 'zip': zip_path.name, 'sha256': zhash,
                    'size': size, 'builtAt': now.astimezone().isoformat(timespec='seconds'),
                    'package_root': '', 'skill_entry': 'SKILL.md',
                    'upload_layout': 'flat zip: SKILL.md at zip root, no wrapper directory',
                    'release_layout': 'README.md, LICENSE, NOTICE, THIRD_PARTY_INVENTORY.csv, third_party_notices/, SKILL.md, DEPLOYMENT.md, scripts/, xyocr-avatar-512.png',
                    'size_limit_bytes': MAX_PACKAGE_BYTES, 'within_size_limit': size <= MAX_PACKAGE_BYTES,
                    'frontmatter_fields': list(REQUIRED_FRONTMATTER), 'file_count': len(files),
                    'files': names, 'entrypoint': 'scripts/install_skill.ps1'}
        mp = BUILD / ('xyocr-skill-%s.manifest.json' % version)
        mp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')
        (BUILD / 'SHA256SUMS.txt').write_text('%s  %s\n' % (zhash, zip_path.name), encoding='utf-8', newline='\n')
        log_write('BUILD_OK version=%s files=%d zip=%s size=%d sha256=%s' % (version, len(files), zip_path, size, zhash))
        print('BUILD_OK', zip_path)
        print('  files:', len(files), 'size:', size, 'sha256:', zhash)
        print('  stage:', STAGE)
        return 0
    except Exception as exc:
        log_write('BUILD_FAIL ' + type(exc).__name__ + ': ' + str(exc))
        print('BUILD_FAIL ' + type(exc).__name__ + ': ' + str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
