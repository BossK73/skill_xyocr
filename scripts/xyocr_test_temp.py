#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build-stage test support: make tempfile.TemporaryDirectory usable on this host.

On this Windows Python build tempfile.mkdtemp's 0o700 mode reaches os.mkdir and
leaves a directory ACL without a usable entry for the creating user.  A plain
os.mkdir(path) inherits the parent logs/ ACL and works.  Import this module once
in a test that uses tempfile.TemporaryDirectory; only tempfile.mkdtemp is
replaced and this helper is excluded from the release whitelist (never shipped).
"""
from __future__ import annotations
import os
import tempfile


def _mkdtemp_inherit(suffix=None, prefix=None, dir=None):
    """Like tempfile.mkdtemp, but let os.mkdir inherit the parent directory ACL."""
    prefix, suffix, dirpath, output_type = tempfile._sanitize_params(prefix, suffix, dir)
    names = tempfile._get_candidate_names()
    if output_type is bytes:
        names = map(os.fsencode, names)
    for _ in range(tempfile.TMP_MAX):
        name = next(names)
        candidate = os.path.join(dirpath, prefix + name + suffix)
        try:
            os.mkdir(candidate)  # no 0o700: inherit the parent ACL on Windows
        except FileExistsError:
            continue
        except PermissionError:
            if os.name == 'nt' and os.path.isdir(dirpath) and os.access(dirpath, os.W_OK):
                continue
            raise
        return os.path.abspath(candidate)
    raise FileExistsError('No usable temporary directory name found')


tempfile.mkdtemp = _mkdtemp_inherit