"""Camera rig: one or more cameras "attached to the car" (the panorama).

Each camera has a pan (relative to the travel direction: 0 = forward, +90 = right,
-90 = left, 180 = backward) and a tilt (added to the base pitch; positive = down).
Each camera renders its own video. Dependency-light so the GUI can import it too.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, asdict
from typing import List, Optional


@dataclass
class Camera:
    name: str = "forward"
    pan_deg: float = 0.0            # relative to travel direction
    tilt_deg: float = 0.0           # added to base pitch (positive = down)
    fov_x: Optional[float] = None   # None = use the global field of view
    follow_pois: bool = True        # turn toward POIs (usually only the forward cam)
    show_map: Optional[bool] = None  # None = use the global map-overlay setting

    def safe_name(self) -> str:
        return re.sub(r"[^A-Za-z0-9_-]+", "_", self.name).strip("_") or "cam"


def to_dict(c: Camera) -> dict:
    return asdict(c)


def from_dict(d: dict) -> Camera:
    return Camera(
        name=str(d.get("name", "cam")),
        pan_deg=float(d.get("pan_deg", 0.0)),
        tilt_deg=float(d.get("tilt_deg", 0.0)),
        fov_x=(None if d.get("fov_x") in (None, "", 0) else float(d["fov_x"])),
        follow_pois=bool(d.get("follow_pois", True)),
        show_map=(None if d.get("show_map") is None else bool(d["show_map"])),
    )


def load_rig(path: str) -> List[Camera]:
    with open(path) as f:
        data = json.load(f)
    if isinstance(data, dict):
        data = data.get("cameras", [])
    return [from_dict(d) for d in data]


def save_rig(cameras: List[Camera], path: str) -> None:
    with open(path, "w") as f:
        json.dump([to_dict(c) for c in cameras], f, indent=2)
