#!/usr/bin/env bash
# Launch the Hyperlapse GUI in the cv-apps conda environment.
# The GUI shells out to the "ais" environment for rendering (see app/config.py;
# override the pipeline interpreter with SV_AIS_PYTHON if your env differs).
set -e
cd "$(dirname "$0")"
source ~/miniconda3/bin/activate cv-apps
exec python -m app.main "$@"
