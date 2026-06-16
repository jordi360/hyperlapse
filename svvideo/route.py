"""Resample a polyline route to evenly-spaced points along its arc length.

Distances and bearings are geodesic (WGS84) via pyproj, which streetlevel
already depends on. The output spacing is what ties "speed" to the video:
each output sample becomes one video frame, so

    perceived_speed (m/s)   = spacing_m * fps
    perceived_speed (km/h)  = spacing_m * fps * 3.6
    spacing_m               = speed_kmh / 3.6 / fps
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Tuple

import pyproj

_GEOD = pyproj.Geod(ellps="WGS84")


@dataclass
class RouteSample:
    lat: float
    lon: float
    bearing: float  # geodesic forward azimuth (deg, 0=N, clockwise) toward the next sample
    dist_m: float   # cumulative distance from the route start


def _seg_len(lat1, lon1, lat2, lon2) -> Tuple[float, float]:
    """Return (forward_azimuth_deg, distance_m) from point 1 to point 2."""
    az, _, dist = _GEOD.inv(lon1, lat1, lon2, lat2)
    return az % 360.0, dist


def resample(points: List[Tuple[float, float]], spacing_m: float) -> List[RouteSample]:
    """Return points spaced ``spacing_m`` apart along the route polyline.

    Consecutive duplicate coordinates are collapsed. The first point is always
    emitted; the last point is emitted if it is not already covered.
    """
    if spacing_m <= 0:
        raise ValueError("spacing_m must be > 0")

    # Drop consecutive duplicates that would create zero-length segments.
    clean: List[Tuple[float, float]] = []
    for p in points:
        if not clean or (abs(p[0] - clean[-1][0]) > 1e-9 or abs(p[1] - clean[-1][1]) > 1e-9):
            clean.append(p)
    if len(clean) < 2:
        raise ValueError("need at least two distinct points")

    samples: List[RouteSample] = []
    cum = 0.0          # distance from route start to the current segment start
    carry = 0.0        # distance already walked into the current segment

    # Emit the very first point.
    az0, _ = _seg_len(*clean[0], *clean[1])
    samples.append(RouteSample(clean[0][0], clean[0][1], az0, 0.0))
    next_mark = spacing_m

    for (lat1, lon1), (lat2, lon2) in zip(clean, clean[1:]):
        az, seg = _seg_len(lat1, lon1, lat2, lon2)
        if seg == 0:
            continue
        # Place every sample mark that falls within this segment.
        while next_mark <= cum + seg + 1e-6:
            frac = (next_mark - cum) / seg
            lat = lat1 + (lat2 - lat1) * frac
            lon = lon1 + (lon2 - lon1) * frac
            samples.append(RouteSample(lat, lon, az, next_mark))
            next_mark += spacing_m
        cum += seg

    # Ensure the final point is present (within half a spacing of the end).
    end = clean[-1]
    if (cum - samples[-1].dist_m) > spacing_m * 0.5:
        az_last, _ = _seg_len(*clean[-2], *clean[-1])
        samples.append(RouteSample(end[0], end[1], az_last, cum))

    return samples


def total_length_m(points: List[Tuple[float, float]]) -> float:
    total = 0.0
    for (lat1, lon1), (lat2, lon2) in zip(points, points[1:]):
        _, seg = _seg_len(lat1, lon1, lat2, lon2)
        total += seg
    return total


def bearing_between(lat1, lon1, lat2, lon2) -> float:
    az, _ = _seg_len(lat1, lon1, lat2, lon2)
    return az


def spacing_from_speed(speed_kmh: float, fps: float) -> float:
    """Distance per frame for a desired perceived speed at a given frame rate."""
    return speed_kmh / 3.6 / fps
