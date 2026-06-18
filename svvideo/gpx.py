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


def _parse_coord_tuple(tok: str, alt_first: bool = False):
    """Parse a KML coordinate token. ``coordinates`` use ``lon,lat,alt``;
    gx:coord uses space-separated ``lon lat alt``."""
    parts = tok.replace(",", " ").split() if not alt_first else tok.split()
    if len(parts) < 2:
        return None
    try:
        lon, lat = float(parts[0]), float(parts[1])
    except ValueError:
        return None
    ele = None
    if len(parts) > 2:
        try:
            ele = float(parts[2])
        except ValueError:
            ele = None
    return GpxPoint(lat, lon, ele)


def read_kml(path: str) -> List[GpxPoint]:
    """Read a KML file's path geometry.

    Prefers LineString / gx:Track / LinearRing geometry (the route line); falls
    back to every ``<coordinates>`` block if none is found.
    """
    root = ET.parse(path).getroot()

    def collect(container_tags):
        pts: List[GpxPoint] = []
        for el in root.iter():
            if container_tags is not None and _localname(el.tag) not in container_tags:
                continue
            scope = el.iter() if container_tags is not None else [el]
            for sub in scope:
                ln = _localname(sub.tag)
                if ln == "coordinates" and sub.text:
                    for tok in sub.text.split():
                        p = _parse_coord_tuple(tok)
                        if p:
                            pts.append(p)
                elif ln == "coord" and sub.text:   # gx:coord "lon lat alt"
                    p = _parse_coord_tuple(sub.text, alt_first=True)
                    if p:
                        pts.append(p)
        return pts

    pts = collect({"LineString", "Track", "LinearRing"})
    if len(pts) < 2:
        pts = collect(None)   # any coordinates anywhere
    if len(pts) < 2:
        raise ValueError(f"{path}: could not find a KML path with at least two points")
    return pts


def read_track(path: str) -> List[GpxPoint]:
    """Read a route from a GPX or KML file (dispatched by extension/content)."""
    if path.lower().endswith(".kml"):
        return read_kml(path)
    try:
        return read_gpx(path)
    except Exception:
        return read_kml(path)   # mislabeled extension fallback


def to_latlon(points: List[GpxPoint]) -> List[Tuple[float, float]]:
    return [(p.lat, p.lon) for p in points]


def write_gpx(latlon, path: str, name: str = "route") -> str:
    """Write a list of (lat, lon) tuples as a single-track GPX file."""
    import xml.sax.saxutils as _x
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<gpx version="1.1" creator="streetview-hyperlapse" '
             'xmlns="http://www.topografix.com/GPX/1/1">',
             f'  <trk><name>{_x.escape(name)}</name><trkseg>']
    for la, lo in latlon:
        lines.append(f'    <trkpt lat="{la:.7f}" lon="{lo:.7f}"></trkpt>')
    lines += ['  </trkseg></trk>', '</gpx>', '']
    with open(path, "w") as f:
        f.write("\n".join(lines))
    return path
