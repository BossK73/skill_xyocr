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
    return p


def atomic_write_json(path, obj, indent=2):
    return atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=indent) + '\n')


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def now_iso():
    from datetime import datetime
    return datetime.now().astimezone().isoformat(timespec='seconds')
