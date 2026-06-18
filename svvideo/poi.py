"""Points of Interest (POI): places the camera should turn to look at.

A POI has a location, an activation ``radius`` (the panorama looks fully at the
POI while inside this circle) and a ``transition`` band *outside* the circle
where the look eases in/out so the motion is soft and anticipated:

    weight
      1            ┌──────────────┐
                  /                \\
      0  ___band_/   circle (full)  \\_band___
         approach        inside        leave
         r+T ───────────► r ──────────► r+T

* ``pitch_deg`` is how far up/down to look at the POI (our convention: positive
  is down, like the base pitch). It eases in/out with the same weight.

This module is dependency-light (no pyproj/torch) so both the renderer and the
GUI can import it. Geodesic distance/bearing are supplied by the caller.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, asdict
from typing import List, Optional


@dataclass
class POI:
    lat: float
    lon: float
    radius_m: float = 40.0          # full-look zone
    pitch_deg: float = 6.0          # up/down look at the POI (positive = down)
    transition_m: Optional[float] = None  # ease band outside the circle (None = auto)
    name: str = ""

    def transition(self) -> float:
        if self.transition_m is not None and self.transition_m > 0:
            return self.transition_m
        return max(15.0, 0.5 * self.radius_m)


def weight(distance_m: float, poi: POI) -> float:
    """Smooth POI influence in [0,1]: 1 inside the circle, easing to 0 across
    the transition band just outside it (smoothstep)."""
    r = poi.radius_m
    t = poi.transition()
    if distance_m <= r:
        return 1.0
    if distance_m >= r + t:
        return 0.0
    x = (r + t - distance_m) / t          # 1 at the circle edge, 0 at the band edge
    return x * x * (3.0 - 2.0 * x)


def nlerp_heading(base_deg: float, target_deg: float, w: float) -> float:
    """Interpolate between two compass headings by weight ``w`` using normalised
    vector lerp — continuous through the 0/360 wrap (no angle-flip jumps)."""
    if w <= 0.0:
        return base_deg % 360.0
    if w >= 1.0:
        return target_deg % 360.0
    br, tr = math.radians(base_deg), math.radians(target_deg)
    e = (1.0 - w) * math.sin(br) + w * math.sin(tr)
    n = (1.0 - w) * math.cos(br) + w * math.cos(tr)
    if e == 0.0 and n == 0.0:           # exactly opposite at w=0.5: keep base
        return base_deg % 360.0
    return math.degrees(math.atan2(e, n)) % 360.0


# -- (de)serialisation -------------------------------------------------------

def to_dict(poi: POI) -> dict:
    return asdict(poi)


def from_dict(d: dict) -> POI:
    return POI(
        lat=float(d["lat"]), lon=float(d["lon"]),
        radius_m=float(d.get("radius_m", 40.0)),
        pitch_deg=float(d.get("pitch_deg", 6.0)),
        transition_m=(None if d.get("transition_m") in (None, "", 0)
                      else float(d["transition_m"])),
        name=str(d.get("name", "")),
    )


def load_pois(path: str) -> List[POI]:
    with open(path) as f:
        data = json.load(f)
    if isinstance(data, dict):
        data = data.get("pois", [])
    return [from_dict(d) for d in data]


def save_pois(pois: List[POI], path: str) -> None:
    with open(path, "w") as f:
        json.dump([to_dict(p) for p in pois], f, indent=2)
