#!/bin/sh
# One-command setup for a new Mac: installs the exact environment from uv.lock, then checks the machine.
set -e
cd "$(dirname "$0")"
mkdir -p codegrits_out  # CodeGRITS's output folder (config.toml, output_root)
if [ -L .venv ]; then
    echo "Using an existing linked environment. No packages will be changed."
    exec ./studytrace doctor
fi
command -v uv >/dev/null 2>&1 || { echo "uv is not installed. Install it first: https://docs.astral.sh/uv/getting-started/installation/"; exit 1; }
uv sync --frozen --all-extras
./studytrace doctor
