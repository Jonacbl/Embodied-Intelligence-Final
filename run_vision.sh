#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
umask 077
if [[ ${1:-} == --closed-loop ]]; then
    shift
    export MUJOCO_GL=osmesa
    export PYOPENGL_PLATFORM=osmesa
    exec .venv/bin/python -u closed_loop.py "$@"
fi
exec .venv/bin/python vision_check.py "$@"
