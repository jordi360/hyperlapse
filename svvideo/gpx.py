"""Minimal GPX reader (stdlib only).

We only need the ordered sequence of lat/lon points that define the route.
Track points (``<trkpt>``) are preferred because they trace the actual path;
if a file has no track we fall back to route points and then waypoints.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import List, Tuple


@dataclass
class GpxPoint:
    lat: float
    lon: float
    ele: float | None = None


def _localname(tag: str) -> str:
    """Strip the ``{namespace}`` prefix ElementTree prepends to tags."""
    return tag.rsplit("}", 1)[-1]


def _collect(root: ET.Element, wanted: str) -> List[GpxPoint]:
    pts: List[GpxPoint] = []
    for el in root.iter():
        if _localname(el.tag) != wanted:
            continue
        try:
            lat = float(el.attrib["lat"])
            lon = float(el.attrib["lon"])
        except (KeyError, ValueError):
            continue
        ele = None
        for child in el:
            if _localname(child.tag) == "ele":
                try:
                    ele = float(child.text)
                except (TypeError, ValueError):
                    ele = None
                break
        pts.append(GpxPoint(lat, lon, ele))
    return pts


def read_gpx(path: str) -> List[GpxPoint]:
    """Read a GPX file and return its ordered points.

    Tries track points first, then route points, then waypoints.
    """
    root = ET.parse(path).getroot()
    for tag in ("trkpt", "rtept", "wpt"):
        pts = _collect(root, tag)
        if len(pts) >= 2:
            return pts
    raise ValueError(f"{path}: could not find at least two trkpt/rtept/wpt points")


def to_latlon(points: List[GpxPoint]) -> List[Tuple[float, float]]:
    return [(p.lat, p.lon) for p in points]
