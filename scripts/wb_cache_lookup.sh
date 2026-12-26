#!/usr/bin/env bash
# Fast cache lookup via WorkBuddy's bundled Python (stdlib only).
# Bash avoids the several-second startup of WorkBuddy's PowerShell tool.
set -u

path=''
config=''
page=''
output_dir=''
root=''
force=0
show_review=0
find_only=0

while [ "$#" -gt 0 ]; do
    case "$1" in
        --help|-h|'-?')
            echo 'usage: wb_cache_lookup.sh --path FILE [--config CFG] [--page RANGE] [--output-dir DIR] [--force] [--show-review] [--root DIR] [--find-only]'
            exit 0 ;;
        --path|-Path)
            [ "$#" -ge 2 ] || { echo '{"ok":false,"error":"missing value for --path"}'; exit 2; }
            path="$2"; shift 2 ;;
        --config|-Config)
            [ "$#" -ge 2 ] || { echo '{"ok":false,"error":"missing value for --config"}'; exit 2; }
            config="$2"; shift 2 ;;
        --page|-Page)
            [ "$#" -ge 2 ] || { echo '{"ok":false,"error":"missing value for --page"}'; exit 2; }
            page="$2"; shift 2 ;;
        --output-dir|-OutputDir)
            [ "$#" -ge 2 ] || { echo '{"ok":false,"error":"missing value for --output-dir"}'; exit 2; }
            output_dir="$2"; shift 2 ;;
        --root|-Root)
            [ "$#" -ge 2 ] || { echo '{"ok":false,"error":"missing value for --root"}'; exit 2; }
            root="$2"; shift 2 ;;
        --force|-Force) force=1; shift ;;
        --show-review|-ShowReview) show_review=1; shift ;;
        --find-only|-FindOnly) find_only=1; shift ;;
        *) echo '{"ok":false,"error":"unknown argument; use --help"}'; exit 2 ;;
    esac
done

find_in_root() {
    local r="$1" d hit=''
    for d in "$r"/versions/*; do
        [ -f "$d/resources/vendor/python/python.exe" ] && hit="$d/resources/vendor/python/python.exe"
    done
    if [ -n "$hit" ]; then printf '%s' "$hit"; return 0; fi
    if [ -f "$r/resources/vendor/python/python.exe" ]; then printf '%s' "$r/resources/vendor/python/python.exe"; return 0; fi
    if [ -f "$r/vendor/python/python.exe" ]; then printf '%s' "$r/vendor/python/python.exe"; return 0; fi
    return 1
}

py=''
if [ -n "${XYOCR_WORKBUDDY_PYTHON:-}" ] && [ -f "${XYOCR_WORKBUDDY_PYTHON}" ]; then
    py="$XYOCR_WORKBUDDY_PYTHON"
fi
if [ -z "$py" ] && [ -n "$root" ]; then
    py="$(find_in_root "$root" 2>/dev/null || true)"
fi
if [ -z "$py" ]; then
    roots=()
    la="${LOCALAPPDATA:-$HOME/AppData/Local}"
    roots+=("$la/Programs/WorkBuddy" "$la/WorkBuddy")
    pf="${PROGRAMFILES:-${ProgramFiles:-}}"
    [ -n "$pf" ] && roots+=("$pf/WorkBuddy")
    x86="$(printenv 'ProgramFiles(x86)' 2>/dev/null || true)"
    [ -n "$x86" ] && roots+=("$x86/WorkBuddy")
    pd="${PROGRAMDATA:-${ProgramData:-}}"
    [ -n "$pd" ] && roots+=("$pd/WorkBuddy")
    [ -n "${APPDATA:-}" ] && roots+=("$APPDATA/WorkBuddy")
    [ -n "${USERPROFILE:-}" ] && roots+=("$USERPROFILE/WorkBuddy")
    [ -n "${HOME:-}" ] && roots+=("$HOME/WorkBuddy")
    for r in "${roots[@]}"; do
        py="$(find_in_root "$r" 2>/dev/null || true)"
        [ -n "$py" ] && break
    done
fi
if [ -z "$py" ]; then
    wbexe="$(command -v WorkBuddy.exe 2>/dev/null || true)"
    if [ -n "$wbexe" ]; then
        wbdir="$(dirname "$wbexe")"
        py="$(find_in_root "$wbdir" 2>/dev/null || true)"
        [ -z "$py" ] && py="$(find_in_root "$(dirname "$wbdir")" 2>/dev/null || true)"
    fi
fi
if [ -z "$py" ]; then
    py="$(command -v python.exe 2>/dev/null || true)"
fi
if [ -z "$py" ] || [ ! -f "$py" ]; then
    echo '{"ok":false,"error":"workbuddy_python_not_found","hint":"set XYOCR_WORKBUDDY_PYTHON or pass --root"}'
    exit 1
fi
if [ "$find_only" -eq 1 ]; then printf '%s\n' "$py"; exit 0; fi
if [ -z "$path" ]; then echo '{"ok":false,"error":"missing --path input file"}'; exit 1; fi

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
job_script="$script_dir/ocr_job.py"
if [ ! -f "$job_script" ]; then echo '{"ok":false,"error":"ocr_job.py missing next to wb_cache_lookup.sh"}'; exit 1; fi
args=( "$job_script" lookup "$path" )
[ -n "$config" ] && args+=( --config "$config" )
[ -n "$page" ] && args+=( --page "$page" )
[ -n "$output_dir" ] && args+=( --output-dir "$output_dir" )
[ "$force" -eq 1 ] && args+=( --force )
[ "$show_review" -eq 1 ] && args+=( --show-review --env-check )
# -S skips site-package startup: this lookup only uses the standard library.
PYTHONUTF8=1 PYTHONIOENCODING=utf-8 "$py" -S "${args[@]}"
exit $?
