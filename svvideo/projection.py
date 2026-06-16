"""Equirectangular -> perspective projection using equilib.

Convention (verified empirically against streetlevel's Google Street View
output; see work/_verify/heading_formula_test.png, which renders several panos
of differing heading and checks which formula keeps the road centred):

* The equirectangular image's centre column points at compass heading
  ``center = pano.heading deg`` (mod 360). Compass increases to the right.
* equilib's ``yaw`` is 0 at the centre column and increases to the LEFT
  (i.e. toward lower compass headings).
* Therefore, to look toward absolute compass heading ``view_heading``:

      yaw_deg = wrap180( pano_heading_deg - view_heading_deg )

  For straight driving the travel bearing equals the pano heading, so
  yaw ~= 0 (look down the centre column = forward). On turns the difference
  rotates the view to keep facing the travel direction.

* equilib ``pitch`` > 0 tilts the view downward (shows more road).
* ``fov_x`` is the horizontal field of view in degrees.
"""

from __future__ import annotations

import math
from typing import Optional

import numpy as np
from equilib import equi2pers

try:  # GPU is optional; equilib picks the device from the input tensor type.
    import torch
    _HAS_TORCH = True
except Exception:  # pragma: no cover
    _HAS_TORCH = False


def _wrap180(deg: float) -> float:
    return ((deg + 180.0) % 360.0) - 180.0


def center_heading_deg(pano_heading_rad: float) -> float:
    """Compass heading (deg) that the equirectangular centre column points at."""
    return math.degrees(pano_heading_rad) % 360.0


def view_to_yaw_deg(pano_heading_rad: float, view_heading_deg: float) -> float:
    """equilib yaw (deg) needed to look toward ``view_heading_deg`` compass."""
    return _wrap180(center_heading_deg(pano_heading_rad) - view_heading_deg)


class PerspectiveRenderer:
    """Renders perspective frames from equirectangular panoramas.

    Set ``device='cuda'`` to run the sampling on the GPU (equilib reads the
    device from the tensor passed in).
    """

    def __init__(self, width: int, height: int, fov_x: float,
                 pitch_deg: float = 0.0, device: str = "cpu"):
        self.width = int(width)
        self.height = int(height)
        self.fov_x = float(fov_x)
        self.pitch_deg = float(pitch_deg)
        self.device = device
        if device != "cpu" and not _HAS_TORCH:
            raise RuntimeError("torch is required for non-CPU devices")

    def _to_equi(self, equi_hwc: np.ndarray):
        """Convert an HxWxC uint8 array to the CHW form equilib expects."""
        chw = np.ascontiguousarray(np.transpose(equi_hwc, (2, 0, 1)))
        if self.device == "cpu":
            return chw
        return torch.from_numpy(chw).to(self.device)

    def render(self, equi_hwc: np.ndarray, pano_heading_rad: float,
               view_heading_deg: float, roll_deg: float = 0.0,
               extra_pitch_deg: float = 0.0) -> np.ndarray:
        """Return an HxWx3 uint8 perspective image looking toward ``view_heading_deg``."""
        yaw = math.radians(view_to_yaw_deg(pano_heading_rad, view_heading_deg))
        rots = {
            "roll": math.radians(roll_deg),
            "pitch": math.radians(self.pitch_deg + extra_pitch_deg),
            "yaw": yaw,
        }
        equi = self._to_equi(equi_hwc)
        pers = equi2pers(equi=equi, rots=rots, height=self.height,
                         width=self.width, fov_x=self.fov_x, mode="bilinear")
        if not isinstance(pers, np.ndarray):  # torch tensor -> numpy
            pers = pers.detach().to("cpu").numpy()
        pers = np.transpose(pers, (1, 2, 0))
        if pers.dtype != np.uint8:
            pers = np.clip(pers, 0, 255).astype(np.uint8)
        return pers


def smooth_headings(headings_deg, window: int):
    """Circular moving-average smoothing of a heading sequence (degrees).

    Averaging on the unit circle avoids the 359->1 wraparound discontinuity.
    ``window`` is the full window size; <=1 returns the input unchanged.
    """
    n = len(headings_deg)
    if window <= 1 or n == 0:
        return list(headings_deg)
    rad = np.radians(np.asarray(headings_deg, dtype=float))
    sin, cos = np.sin(rad), np.cos(rad)
    half = window // 2
    out = []
    for i in range(n):
        a, b = max(0, i - half), min(n, i + half + 1)
        ang = math.atan2(sin[a:b].mean(), cos[a:b].mean())
        out.append(math.degrees(ang) % 360.0)
    return out
