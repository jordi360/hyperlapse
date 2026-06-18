"""App metadata and runtime configuration.

EDIT THE VALUES IN THIS FILE to customise the splash screen and branding.
Everything a publisher would want to change lives here.
"""

from __future__ import annotations

import os

# ----------------------------------------------------------------------------
# Branding — shown on the splash screen and About dialog. Edit freely.
# ----------------------------------------------------------------------------
APP_NAME = "Hyperlapse"
VERSION = "0.1.0"
AUTHOR = "Jordi"                       # TODO: set your full name
QUOTE = "The journey is the destination."   # TODO: your tagline / quote
DONATE_URL = "https://www.buymeacoffee.com/"  # TODO: your donate link
PROJECT_URL = "https://github.com/"           # TODO: your repo URL

# Logo shown on the splash screen (PNG with alpha). Replace with your own.
ASSETS_DIR = os.path.join(os.path.dirname(__file__), "assets")
LOGO_PATH = os.path.join(ASSETS_DIR, "logo.png")

# ----------------------------------------------------------------------------
# Runtime — how the GUI invokes the rendering pipeline.
# ----------------------------------------------------------------------------
# The GUI (PyQt6, conda env "cv-apps") shells out to the rendering pipeline,
# which needs streetlevel/equilib/torch from the "ais" env. We therefore run
# make_video.py with that env's Python. Override with the SV_AIS_PYTHON env var.
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_AIS_PYTHON = os.path.expanduser("~/miniconda3/envs/ais/bin/python")


def ais_python() -> str:
    return os.environ.get("SV_AIS_PYTHON", DEFAULT_AIS_PYTHON)


def make_video_script() -> str:
    return os.path.join(REPO_ROOT, "make_video.py")


# OSRM routing server for the "Draw route" tab (road snapping). The public demo
# is for light use; override with SV_OSRM_URL or self-host for heavy use.
def osrm_url() -> str:
    return os.environ.get("SV_OSRM_URL", "https://router.project-osrm.org")
