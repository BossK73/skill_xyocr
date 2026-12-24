#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Record an explicit user confirmation for the current revision (writes receipt + index)."""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path


def main(argv=None):
    try: sys.stdout.reconfigure(encoding="utf-8")
    except Exception: pass
    ap = argparse.ArgumentParser(description="Record explicit user confirmation of the current review token and revision")
    ap.add_argument("--input", required=True, help="saved_to result JSON")
    ap.add_argument("--token", required=True, help="current review_token shown to the user")
    ap.add_argument("--note", default="", help="optional note from the user")
    ap.add_argument("--config", default=None)
    args = ap.parse_args(argv)
    try:
        from service_ctl import load_config, default_config_path
        from result_store import confirm_result
        try:
            cfg = load_config(args.config or default_config_path())
            out_dir = cfg["outputDir"]
        except Exception:
            out_dir = str(Path(args.input).expanduser().resolve().parent)
        receipt = confirm_result(out_dir, args.input, args.token, note=args.note)
        print(json.dumps({"ok": True, "saved_to": str(Path(args.input).expanduser().resolve()),
                          "revision": receipt["revision"], "review_token": receipt["review_token"],
                          "confirmed_at": receipt["confirmed_at"],
                          "accepted_blocking_issue_ids": receipt["accepted_blocking_issue_ids"]}, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__ + ": " + str(exc),
                          "hint": "token 必须等于当前修订的 review_token；旧修订的确认会被拒绝（STALE_REVIEW_RESULT）。"}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
