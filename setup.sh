#!/bin/sh
set -eu

LAGNIAPPE_REPOSITORY_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
LAGNIAPPE_VENV_PYTHON="$LAGNIAPPE_REPOSITORY_ROOT/venv/bin/python"
cd -- "$LAGNIAPPE_REPOSITORY_ROOT"

supported_python() {
    "$1" -E -c 'import sys; raise SystemExit(sys.version_info[:2] != (3, 15))' \
        >/dev/null 2>&1
}

if [ -x "$LAGNIAPPE_VENV_PYTHON" ] && ! supported_python "$LAGNIAPPE_VENV_PYTHON"; then
    printf '%s\n' "This checkout's venv must use Python 3.15." \
        "Delete the existing venv directory (or move it outside this checkout), then rerun ./setup.sh to create it with Python 3.15."
    exit 1
fi

if [ ! -x "$LAGNIAPPE_VENV_PYTHON" ]; then
    printf '%s\n' "Preparing Lagniappe's isolated Python environment..."
    LAGNIAPPE_BOOTSTRAP_PYTHON=""

    for LAGNIAPPE_PYTHON_CANDIDATE in python3.15 python3 python; do
        if command -v "$LAGNIAPPE_PYTHON_CANDIDATE" >/dev/null 2>&1 \
            && supported_python "$LAGNIAPPE_PYTHON_CANDIDATE"; then
            LAGNIAPPE_BOOTSTRAP_PYTHON=$LAGNIAPPE_PYTHON_CANDIDATE
            break
        fi
    done

    if [ -z "$LAGNIAPPE_BOOTSTRAP_PYTHON" ] \
        && command -v gcloud >/dev/null 2>&1; then
        LAGNIAPPE_BOOTSTRAP_PYTHON=$(
            gcloud info --format=value\(basic.python_location\) 2>/dev/null || true
        )
        if [ -z "$LAGNIAPPE_BOOTSTRAP_PYTHON" ] \
            || [ ! -x "$LAGNIAPPE_BOOTSTRAP_PYTHON" ] \
            || ! supported_python "$LAGNIAPPE_BOOTSTRAP_PYTHON"; then
            LAGNIAPPE_BOOTSTRAP_PYTHON=""
        fi
    fi

    if [ -z "$LAGNIAPPE_BOOTSTRAP_PYTHON" ]; then
        printf '%s\n' \
            "" \
            "[X] Lagniappe needs Python 3.15." \
            "Install Python 3.15, reopen this terminal, and run ./setup.sh again."
        exit 1
    fi

    if ! "$LAGNIAPPE_BOOTSTRAP_PYTHON" -E -m venv \
        "$LAGNIAPPE_REPOSITORY_ROOT/venv"; then
        printf '%s\n' \
            "" \
            "[X] Python could not create Lagniappe's isolated environment" \
            "Repair or reinstall Python or Google Cloud CLI, then run ./setup.sh again."
        exit 1
    fi
    printf '%s\n\n' "[OK] Lagniappe's isolated Python environment is ready"
fi

exec "$LAGNIAPPE_VENV_PYTHON" -E -m installer "$@"
