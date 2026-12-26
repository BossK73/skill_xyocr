#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Manual-only xyocr behaviour visualization builder.

This is deliberately NOT part of install / run / tests / default build.
Only run it after the user explicitly asks for a visualization refresh:

    <py> scripts/visualization/build_flowchart.py

It checks 'docs/VISUAL_CURRENT_VERSION.md', reads 'scripts/VERSION', copies 'flowchart_template.html' to
'build/visualization/<version>/xyocr-flowchart.html', extracts the inline
SVGs to 'flowchart-images/', rasterizes them with resvg (installed under
build/visualization/.deps; npm cache is assets/.npm-cache), and writes a
manifest. It never installs a browser or a global package.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
VERSION_FILE = ROOT / 'scripts' / 'VERSION'
TEMPLATE = HERE / 'flowchart_template.html'
PACKAGE_JSON = HERE / 'package.json'
PNG_WIDTH = 1800


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def die(message: str) -> None:
    print('VISUALIZATION_ERROR: ' + message, file=sys.stderr)
    raise SystemExit(2)


def read_version() -> str:
    version = VERSION_FILE.read_text(encoding='utf-8-sig').strip()
    if not re.fullmatch(r'\d+\.\d+\.\d+', version):
        die('invalid scripts/VERSION: ' + repr(version))
    return version


def extract_diagrams(html: str):
    """Pull (id, number, standalone SVG) from the self-contained template."""
    card_re = re.compile(r'<div class="diagram-card" data-diagram="([^"]+)">')
    matches = list(card_re.finditer(html))
    if not matches:
        die('no diagram-card found in flowchart_template.html')
    out = []
    seen = set()
    for i, match in enumerate(matches):
        diagram_id = match.group(1)
        if diagram_id in seen:
            die('duplicate diagram id: ' + diagram_id)
        seen.add(diagram_id)
        block_end = matches[i + 1].start() if i + 1 < len(matches) else len(html)
        block = html[match.start():block_end]
        svg_start = block.find('<svg')
        svg_end = block.find('</svg>', svg_start) if svg_start >= 0 else -1
        if svg_start < 0 or svg_end < 0:
            die('inline SVG not found for ' + diagram_id)
        svg = block[svg_start:svg_end + len('</svg>')]
        if 'xmlns="http://www.w3.org/2000/svg"' not in svg:
            die('inline SVG missing xmlns for ' + diagram_id)
        numbers = re.findall(r'<span class="sec-num">([^<]+)</span>', html[:match.start()])
        if not numbers or not numbers[-1].strip().isdigit():
            die('missing numeric sec-num for ' + diagram_id)
        number = numbers[-1].strip()
        out.append({'id': diagram_id, 'number': number, 'file': number + '-' + diagram_id, 'svg': svg})
    return out


def ensure_node_dependencies(no_install: bool):
    pkg = json.loads(PACKAGE_JSON.read_text(encoding='utf-8'))
    wanted = (pkg.get('dependencies') or {}).get('@resvg/resvg-js')
    if not wanted:
        die('scripts/visualization/package.json has no @resvg/resvg-js pin')
    deps = ROOT / 'build' / 'visualization' / '.deps'
    cache = ROOT / 'assets' / '.npm-cache'
    installed_pkg = deps / 'node_modules' / '@resvg' / 'resvg-js' / 'package.json'
    need = True
    if installed_pkg.is_file():
        try:
            need = json.loads(installed_pkg.read_text(encoding='utf-8')).get('version') != wanted
        except Exception:
            need = True
    if need:
        if no_install:
            die('build/visualization/.deps missing or stale; rerun without --no-install')
        npm = shutil.which('npm.cmd') or shutil.which('npm')
        if not npm:
            die('npm not found; Node.js/npm is needed only for this manual visualization step')
        deps.mkdir(parents=True, exist_ok=True)
        cache.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(PACKAGE_JSON, deps / 'package.json')
        env = os.environ.copy()
        env['npm_config_cache'] = str(cache)
        env['npm_config_update_notifier'] = 'false'
        cmd = [npm, 'install', '--prefix', str(deps), '--cache', str(cache),
               '--ignore-scripts', '--no-audit', '--no-fund']
        print('[visualization] installing @resvg/resvg-js@%s into %s (cache: %s)' % (wanted, deps, cache))
        rc = subprocess.run(cmd, cwd=str(ROOT), env=env).returncode
        if rc != 0:
            die('npm install failed (exit %s)' % rc)
    node = shutil.which('node')
    if not node:
        die('node not found; Node.js is needed only for this manual visualization step')
    return node, deps, cache


def check_release_zip(version: str) -> list:
    """Return matching zips and fail if a zip ever contains visualization data."""
    zips = sorted((ROOT / 'build').glob('xyocr-skill-%s.zip' % version))
    for z in zips:
        try:
            with zipfile.ZipFile(z) as zf:
                names = zf.namelist()
        except Exception as exc:
            die('cannot read release zip for exclusion check: %s: %s' % (z, exc))
        bad = [n for n in names if 'visualization' in n.lower() or 'flowchart' in n.lower()]
        if bad:
            die('visualization content found in release zip %s: %r' % (z, bad[:3]))
    return zips


def png_size(path: Path):
    data = path.read_bytes()[:24]
    if len(data) < 24 or data[:8] != b'\x89PNG\r\n\x1a\n':
        die('not a PNG: ' + str(path))
    return struct.unpack('>II', data[16:24])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='Manual-only xyocr behavior visualization builder')
    ap.add_argument('--no-install', action='store_true', help='reuse build/visualization/.deps without npm install')
    ap.add_argument('--png-width', type=int, default=PNG_WIDTH)
    args = ap.parse_args(argv)
    version = read_version()
    out_dir = ROOT / 'build' / 'visualization' / version
    images_dir = out_dir / 'flowchart-images'
    doc = ROOT / 'docs' / 'VISUAL_CURRENT_VERSION.md'
    if not TEMPLATE.is_file():
        die('missing template: ' + str(TEMPLATE))
    if not doc.is_file():
        die('missing current-version analysis doc: ' + str(doc))
    if version not in doc.read_text(encoding='utf-8'):
        die('VISUAL_CURRENT_VERSION.md does not mention version ' + version)
    html = TEMPLATE.read_text(encoding='utf-8')
    if ('xyocr ' + version) not in html:
        die('flowchart_template.html does not declare version ' + version)
    diagrams = extract_diagrams(html)
    node, deps, cache = ensure_node_dependencies(args.no_install)

    out_dir.mkdir(parents=True, exist_ok=True)
    if images_dir.exists():
        # This directory is generated output only. Never delete outside build/visualization.
        if not str(images_dir.resolve()).startswith(str((ROOT / 'build' / 'visualization').resolve()) + os.sep):
            die('refusing to replace unexpected images path: ' + str(images_dir))
        shutil.rmtree(images_dir)
    images_dir.mkdir(parents=True, exist_ok=True)
    for d in diagrams:
        (images_dir / (d['file'] + '.svg')).write_text('<?xml version="1.0" encoding="UTF-8"?>\n' + d['svg'], encoding='utf-8')
    html_path = out_dir / 'xyocr-flowchart.html'
    shutil.copyfile(TEMPLATE, html_path)  # byte-for-byte copy; no newline translation

    env = os.environ.copy()
    env['NODE_PATH'] = str(deps / 'node_modules')
    cmd = [node, str(HERE / 'render_png.cjs'), str(images_dir), str(images_dir), str(args.png_width)]
    print('[visualization] rendering %d SVG files to %dpx PNG (no browser)' % (len(diagrams), args.png_width))
    if subprocess.run(cmd, cwd=str(ROOT), env=env).returncode != 0:
        die('PNG rendering failed')
    for d in diagrams:
        png = images_dir / (d['file'] + '.png')
        if not png.is_file():
            die('missing rendered PNG: ' + str(png))
        w, h = png_size(png)
        if w != args.png_width:
            die('unexpected PNG width for %s: %s != %s' % (png.name, w, args.png_width))

    manifest = {
        'schema': 'xyocr.visualization.v1',
        'version': version,
        'generated_at': datetime.now().astimezone().isoformat(timespec='seconds'),
        'manual_only': True,
        'doc': 'docs/VISUAL_CURRENT_VERSION.md',
        'template': 'scripts/visualization/flowchart_template.html',
        'generator': 'scripts/visualization/build_flowchart.py',
        'html': {'path': 'xyocr-flowchart.html', 'sha256': sha256(html_path), 'bytes': html_path.stat().st_size},
        'template_sha256': sha256(TEMPLATE),
        'doc_sha256': sha256(doc),
        'npm_cache': 'assets/.npm-cache',
        'png_width': args.png_width,
        'diagram_count': len(diagrams),
        'diagrams': [
            {'id': d['id'], 'number': d['number'], 'svg': 'flowchart-images/' + d['file'] + '.svg',
             'png': 'flowchart-images/' + d['file'] + '.png',
             'svg_sha256': sha256(images_dir / (d['file'] + '.svg')),
             'png_sha256': sha256(images_dir / (d['file'] + '.png'))}
            for d in diagrams
        ],
        'release_exclusion': 'build/ is ignored and build_skill.py whitelist does not copy build/visualization/*',
    }
    manifest_path = out_dir / 'manifest.json'
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    zips = check_release_zip(version)
    print('VISUALIZATION_OK version=%s diagrams=%d output=%s' % (version, len(diagrams), out_dir))
    print('manifest: %s' % manifest_path)
    print('npm cache: %s (ignored)' % cache)
    if zips:
        print('release exclusion check: %d zip(s) contain no visualization/flowchart files' % len(zips))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
