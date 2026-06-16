"""Map overlay: an OpenStreetMap panel showing the route track and a marker for
the current position, composited onto each video frame.

Tiles are fetched from a slippy-map tile server (OpenStreetMap by default),
stitched once into a static base panel with the track drawn on it, and cached on
disk. Per frame we only redraw the moving position marker, which is cheap.

Respect the tile provider's usage policy: a hyperlapse needs only the handful of
tiles covering the route's bounding box (cached), and a descriptive User-Agent is
sent. See https://operations.osmfoundation.org/policies/tiles/
"""

from __future__ import annotations

import io
import math
import os
from dataclasses import dataclass
from typing import List, Optional, Tuple

import requests
from PIL import Image, ImageDraw

TILE_SIZE = 256
DEFAULT_TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
USER_AGENT = "streetview-hyperlapse/0.1 (route map overlay; https://github.com/)"


def _latlon_to_global_px(lat: float, lon: float, z: int) -> Tuple[float, float]:
    """WGS84 -> global pixel coordinates at zoom ``z`` (256 px tiles)."""
    n = (1 << z) * TILE_SIZE
    x = (lon + 180.0) / 360.0 * n
    lat_rad = math.radians(lat)
    y = (1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * n
    return x, y


@dataclass
class MapStyle:
    track_color: Tuple[int, int, int] = (220, 30, 30)
    track_width: int = 4
    marker_radius: int = 7
    marker_color: Tuple[int, int, int] = (255, 60, 60)
    marker_outline: Tuple[int, int, int] = (255, 255, 255)
    border_color: Tuple[int, int, int] = (255, 255, 255)
    border_width: int = 3
    margin_frac: float = 0.10        # keep the track this far inside the panel
    max_zoom: int = 18
    opacity: int = 255               # 0..255 panel alpha when composited


class MapPanel:
    """A fixed-size OSM panel with the route track drawn on it."""

    def __init__(self, track: List[Tuple[float, float]], width: int, height: int,
                 zoom: Optional[int] = None, style: MapStyle = None,
                 tile_url: str = DEFAULT_TILE_URL, cache_dir: str = "cache/tiles"):
        if len(track) < 1:
            raise ValueError("map track needs at least one point")
        self.track = track
        self.width = int(width)
        self.height = int(height)
        self.style = style or MapStyle()
        self.tile_url = tile_url
        self.cache_dir = cache_dir
        os.makedirs(cache_dir, exist_ok=True)
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": USER_AGENT})

        self.zoom = zoom if zoom is not None else self._auto_zoom()
        self._build_base()

    # -- zoom / geometry ---------------------------------------------------
    def _bbox_px(self, z: int):
        xs, ys = zip(*[_latlon_to_global_px(la, lo, z) for la, lo in self.track])
        return min(xs), min(ys), max(xs), max(ys)

    def _auto_zoom(self) -> int:
        usable_w = self.width * (1 - 2 * self.style.margin_frac)
        usable_h = self.height * (1 - 2 * self.style.margin_frac)
        for z in range(self.style.max_zoom, -1, -1):
            minx, miny, maxx, maxy = self._bbox_px(z)
            if (maxx - minx) <= usable_w and (maxy - miny) <= usable_h:
                return z
        return 0

    def _global_to_panel(self, lat: float, lon: float) -> Tuple[float, float]:
        gx, gy = _latlon_to_global_px(lat, lon, self.zoom)
        return gx - self._origin_x, gy - self._origin_y

    # -- tiles -------------------------------------------------------------
    def _get_tile(self, z: int, x: int, y: int) -> Image.Image:
        n = 1 << z
        if x < 0 or y < 0 or x >= n or y >= n:
            return Image.new("RGB", (TILE_SIZE, TILE_SIZE), (235, 235, 235))
        path = os.path.join(self.cache_dir, f"{z}_{x}_{y}.png")
        if os.path.exists(path) and os.path.getsize(path) > 0:
            try:
                return Image.open(path).convert("RGB")
            except Exception:
                pass
        try:
            url = self.tile_url.format(z=z, x=x, y=y)
            r = self._session.get(url, timeout=20)
            r.raise_for_status()
            img = Image.open(io.BytesIO(r.content)).convert("RGB")
            img.save(path)
            return img
        except Exception:
            return Image.new("RGB", (TILE_SIZE, TILE_SIZE), (235, 235, 235))

    def _build_base(self) -> None:
        minx, miny, maxx, maxy = self._bbox_px(self.zoom)
        cx, cy = (minx + maxx) / 2.0, (miny + maxy) / 2.0
        # top-left of the panel window in global pixels
        self._origin_x = cx - self.width / 2.0
        self._origin_y = cy - self.height / 2.0

        base = Image.new("RGB", (self.width, self.height), (235, 235, 235))
        tx0 = math.floor(self._origin_x / TILE_SIZE)
        ty0 = math.floor(self._origin_y / TILE_SIZE)
        tx1 = math.floor((self._origin_x + self.width) / TILE_SIZE)
        ty1 = math.floor((self._origin_y + self.height) / TILE_SIZE)
        for tx in range(tx0, tx1 + 1):
            for ty in range(ty0, ty1 + 1):
                tile = self._get_tile(self.zoom, tx, ty)
                px = int(tx * TILE_SIZE - self._origin_x)
                py = int(ty * TILE_SIZE - self._origin_y)
                base.paste(tile, (px, py))

        draw = ImageDraw.Draw(base)
        pts = [self._global_to_panel(la, lo) for la, lo in self.track]
        if len(pts) >= 2:
            draw.line(pts, fill=self.style.track_color, width=self.style.track_width,
                      joint="curve")
        bw = self.style.border_width
        if bw > 0:
            draw.rectangle([0, 0, self.width - 1, self.height - 1],
                           outline=self.style.border_color, width=bw)
        self.base = base

    def preview(self) -> Image.Image:
        """Base map with start (green) and end (red) markers — for a GUI preview."""
        img = self.base.copy()
        d = ImageDraw.Draw(img)
        for (lat, lon), color in ((self.track[0], (39, 174, 96)),
                                   (self.track[-1], (192, 57, 43))):
            x, y = self._global_to_panel(lat, lon)
            x = max(0, min(self.width - 1, x)); y = max(0, min(self.height - 1, y))
            r = 7
            d.ellipse([x - r, y - r, x + r, y + r], fill=color,
                      outline=(255, 255, 255), width=2)
        return img

    # -- per-frame ---------------------------------------------------------
    def render(self, lat: float, lon: float) -> Image.Image:
        """Return the panel with the current-position marker drawn."""
        img = self.base.copy()
        d = ImageDraw.Draw(img)
        x, y = self._global_to_panel(lat, lon)
        x = max(0, min(self.width - 1, x))
        y = max(0, min(self.height - 1, y))
        r = self.style.marker_radius
        d.ellipse([x - r, y - r, x + r, y + r], fill=self.style.marker_color,
                  outline=self.style.marker_outline, width=2)
        return img


def composite(frame: Image.Image, panel: Image.Image, position: str = "bottom",
              align: str = "right", margin: int = 16, opacity: int = 255) -> Image.Image:
    """Paste ``panel`` onto ``frame`` at the given edge/alignment with a margin."""
    fw, fh = frame.size
    pw, ph = panel.size
    x = margin if align == "left" else (fw - pw - margin if align == "right"
                                        else (fw - pw) // 2)
    y = margin if position == "top" else fh - ph - margin
    out = frame.convert("RGB")
    if opacity >= 255:
        out.paste(panel, (int(x), int(y)))
    else:
        mask = Image.new("L", panel.size, int(opacity))
        out.paste(panel, (int(x), int(y)), mask)
    return out
