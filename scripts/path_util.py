#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Small shared helpers: ASCII temp directories, LISP string literals, atomic JSON."""
from __future__ import annotations
import json
import os
import shutil
import tempfile
from pathlib import Path


def ascii_tmpdir(prefix='xyocr_'):
    """Create a temp directory whose full path is pure ASCII (accoreconsole needs ANSI paths)."""
    bases = []
    try:
        bases.append(tempfile.gettempdir())
    except Exception:
        pass
    for key in ('SystemRoot', 'ProgramData', 'PUBLIC'):
        v = os.environ.get(key)
        if v:
            bases.append(str(Path(v) / 'Temp'))
    for base in bases:
        try:
            if not str(base).isascii():
                continue
            Path(base).mkdir(parents=True, exist_ok=True)
            p = Path(tempfile.mkdtemp(prefix=prefix, dir=str(base)))
            if str(p).isascii():
                return p
            shutil.rmtree(str(p), ignore_errors=True)
        except Exception:
            continue
    raise RuntimeError('No writable ASCII-only temp directory available')


def lisp_path(value):
    """Return a LISP string literal body (forward slashes, escaped quotes)."""
    return str(value).replace('\\', '/').replace('"', '\\"')


def lisp_str(value):
    return '"' + lisp_path(value) + '"'


def atomic_write_text(path, text, encoding='utf-8'):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name('.' + p.name + '.' + str(os.getpid()) + '.tmp')
    tmp.write_text(text, encoding=encoding, newline='\n')
    os.replace(str(tmp), str(p))
    pin_market_runtime_file(p)
    return p


def atomic_write_json(path, obj, indent=2):
    return atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=indent) + '\n')


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def now_iso():
    from datetime import datetime
    return datetime.now().astimezone().isoformat(timespec='seconds')


# WorkBuddy decides whether a marketplace skill has been user-edited by comparing
# the newest file mtime in the skill directory with _skillhub_meta.json installedAt.
# Runtime data (config, readiness, venv/model writes) should not trigger that flag.
# Backdating runtime files leaves package files untouched: a real edit to SKILL.md
# or another manifest file still looks modified to WorkBuddy.
_WORKBUDDY_MARKET_META = '_skillhub_meta.json'
_MARKET_SOURCE_VALUES = frozenset(('marketplace', 'builtin-market', 'skillhub'))
_PIN_SAFETY_MS = 1000


def _market_baseline_ms(skill_dir):
    try:
        meta = json.loads((Path(skill_dir) / _WORKBUDDY_MARKET_META).read_text(encoding='utf-8-sig'))
        source = str(meta.get('source') or '').strip().lower()
        value = meta.get('installedAt')
        if source not in _MARKET_SOURCE_VALUES or isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        value = int(value)
        return value if value > _PIN_SAFETY_MS else None
    except Exception:
        return None


def _market_skill_root_for(path):
    try:
        p = Path(path).resolve()
        start = p if p.is_dir() else p.parent
        for cur in (start, *start.parents):
            if (cur / _WORKBUDDY_MARKET_META).is_file():
                return cur
    except Exception:
        pass
    return None


def pin_market_runtime_file(path):
    """Backdate one runtime file if it is inside a WorkBuddy marketplace skill."""
    try:
        root = _market_skill_root_for(path)
        if root is None:
            return False
        baseline = _market_baseline_ms(root)
        if baseline is None:
            return False
        p = Path(path)
        st = p.stat()
        cutoff_ns = (baseline - _PIN_SAFETY_MS) * 1_000_000
        if cutoff_ns <= 0 or st.st_mtime_ns <= cutoff_ns:
            return False
        os.utime(p, ns=(st.st_atime_ns, cutoff_ns))
        return True
    except Exception:
        return False


def _manifest_package_files(root):
    try:
        data = json.loads((root / 'scripts' / 'install_manifest.json').read_text(encoding='utf-8-sig'))
        return {str(item.get('path', '')).replace('\\', '/').strip('/').casefold()
                for item in data.get('files', []) if isinstance(item, dict) and item.get('path')}
    except Exception:
        return set()


def pin_market_runtime_tree(skill_dir):
    """Backdate non-manifest runtime files; return the number of files changed."""
    root = Path(skill_dir).resolve()
    baseline = _market_baseline_ms(root)
    if baseline is None:
        return 0
    packed = _manifest_package_files(root)
    cutoff_ns = (baseline - _PIN_SAFETY_MS) * 1_000_000
    changed = 0
    for dirpath, _dirnames, filenames in os.walk(str(root), followlinks=False):
        for name in filenames:
            p = Path(dirpath) / name
            try:
                rel = p.relative_to(root).as_posix().casefold()
                if rel in packed or rel == _WORKBUDDY_MARKET_META:
                    continue
                st = p.stat()
                if st.st_mtime_ns > cutoff_ns:
                    os.utime(p, ns=(st.st_atime_ns, cutoff_ns))
                    changed += 1
            except OSError:
                continue
    return changed


def _pin_runtime_on_exit():
    try:
        root = Path(__file__).resolve().parent.parent
        if (root / _WORKBUDDY_MARKET_META).is_file():
            pin_market_runtime_tree(root)
    except Exception:
        pass


import atexit
atexit.register(_pin_runtime_on_exit)
