"""End-to-end pipeline: GPX route -> Street View driving hyperlapse video."""

from __future__ import annotations

import math
import os
import sys
from dataclasses import dataclass, field
from typing import List, Optional

from PIL import Image

from . import gpx, route, fetch, poi as poimod
from .projection import PerspectiveRenderer, smooth_headings


@dataclass
class Config:
    gpx_path: str
    out_path: str = "out.mp4"

    # Route sampling / speed
    spacing_m: float = 10.0          # distance between consecutive panos == per-frame advance
    speed_kmh: Optional[float] = None  # if set, overrides spacing_m via speed/3.6/fps
    start_km: float = 0.0            # clip: skip this many km from the route start
    length_km: Optional[float] = None  # clip: only use this many km of route
    max_frames: Optional[int] = None  # hard cap on number of frames

    # Batching: process long routes in chunks so memory/disk stay bounded. Each
    # chunk is found+downloaded+rendered+encoded to a segment, then all segments
    # are concatenated. Recommended for routes longer than ~50 km.
    batch_km: Optional[float] = None  # chunk size in km (None = single pass)
    cleanup_cache: bool = False       # delete a chunk's downloaded panos after rendering it

    # Panorama lookup / download
    search_radius_m: int = 25
    zoom: int = 3                    # 3 -> 4096x2048 equirect (good quality/speed balance)
    locale: str = "en"
    find_concurrency: int = 32
    download_concurrency: int = 8

    # Perspective / framing
    width: int = 1280
    height: int = 720
    fov_x: float = 100.0
    pitch_deg: float = 6.0           # tilt down a little to show the road
    heading_mode: str = "drive"      # drive | fixed | north
    fixed_heading: Optional[float] = None  # used when heading_mode == "fixed"
    smooth_window: int = 5           # circular moving-average window for drive headings
    device: str = "cpu"              # cpu | cuda

    # Points of interest: the camera eases to look at these while passing them.
    pois: List = field(default_factory=list)  # list of poi.POI

    # Map overlay (OpenStreetMap)
    show_map: bool = False
    map_position: str = "bottom"     # top | bottom
    map_align: str = "right"         # left | center | right
    map_width: int = 380
    map_height: int = 300
    map_zoom: Optional[int] = None   # None = auto-fit the route segment
    map_margin: int = 16             # px from the frame edge
    map_opacity: int = 255           # 0..255
    map_tile_url: str = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"

    # Video
    fps: float = 30.0
    crf: int = 18
    interpolate_fps: Optional[float] = None

    # Paths
    cache_dir: str = "cache/panos"
    tile_cache_dir: str = "cache/tiles"
    frames_dir: Optional[str] = None  # default derived from out_path
    keep_frames: bool = False

    # Machine-readable progress on stdout (for the GUI). Lines look like:
    #   PROGRESS {"event":"stage","stage":"render","done":12,"total":159}
    progress_json: bool = False


def _log(msg: str):
    print(msg, file=sys.stderr, flush=True)


def _bar(done, total, label):
    width = 30
    filled = int(width * done / max(total, 1))
    sys.stderr.write(f"\r{label}: [{'#'*filled}{'.'*(width-filled)}] {done}/{total}")
    if done >= total:
        sys.stderr.write("\n")
    sys.stderr.flush()


def _emit(cfg: "Config", payload: dict):
    """Emit a machine-readable progress line to stdout (consumed by the GUI)."""
    if cfg.progress_json:
        import json
        print("PROGRESS " + json.dumps(payload), flush=True)


# Relative cost of each phase within one batch (used to compute overall %).
_PHASE_WEIGHT = [("find", 0.10), ("download", 0.35), ("render", 0.53), ("encode", 0.02)]
_PHASE_TEXT = {"find": "Finding panoramas", "download": "Downloading panoramas",
               "render": "Rendering frames", "encode": "Encoding video"}


class _Progress:
    """Computes a single overall percentage across all batches and phases."""

    def __init__(self, cfg: "Config", n_batches: int):
        self.cfg = cfg
        self.n = max(1, n_batches)
        self.bi = 0
        import time
        self._time = time.monotonic
        self.render_t0 = None
        self.render_done = 0

    def set_batch(self, i):
        self.bi = i

    def _label(self, phase, done=None, total=None):
        base = _PHASE_TEXT.get(phase, phase)
        if self.n > 1:
            base = f"Batch {self.bi + 1}/{self.n} · {base}"
        if total:
            base += f" ({done}/{total})"
        return base + "…"

    def emit(self, phase, done=1, total=1):
        _bar(done, total, phase)
        cum = 0.0
        for p, w in _PHASE_WEIGHT:
            if p == phase:
                break
            cum += w
        weight = dict(_PHASE_WEIGHT).get(phase, 0.0)
        intra = cum + weight * (done / max(1, total))
        pct = (self.bi + intra) / self.n * 100.0
        payload = {"event": "progress", "pct": round(pct, 1), "label": self._label(phase, done, total)}
        if phase == "render":
            if self.render_t0 is None:
                self.render_t0 = self._time()   # start the clock at the first frame
            else:
                self.render_done += 1
                elapsed = self._time() - self.render_t0
                if elapsed >= 1.0:               # ignore noisy sub-second warmup
                    payload["fps"] = round(self.render_done / elapsed, 2)
        _emit(self.cfg, payload)

    def cb(self, phase):
        return lambda d, t: self.emit(phase, d, t)


def _clip_route(points, start_km, length_km):
    """Return the sub-polyline between start_km and start_km+length_km."""
    if start_km <= 0 and length_km is None:
        return points
    start_m = start_km * 1000.0
    end_m = None if length_km is None else start_m + length_km * 1000.0
    out, cum = [], 0.0
    from .route import _seg_len
    prev = points[0]
    for cur in points[1:]:
        _, seg = _seg_len(prev[0], prev[1], cur[0], cur[1])
        a, b = cum, cum + seg
        if (b >= start_m) and (end_m is None or a <= end_m):
            if not out:
                out.append(prev)
            out.append(cur)
        cum = b
        prev = cur
        if end_m is not None and cum > end_m:
            break
    return out if len(out) >= 2 else points


def compute_headings(panos: List[fetch.FetchedPano], cfg: Config) -> List[float]:
    """One view heading (deg) per pano, according to the heading mode."""
    coords = [(fp.pano.lat, fp.pano.lon) for fp in panos]
    n = len(coords)
    if n == 0:
        return []

    drive = []
    for i in range(n):
        j = min(i + 1, n - 1)
        if i == j:  # last pano: reuse previous bearing
            drive.append(drive[-1] if drive else 0.0)
        else:
            drive.append(route.bearing_between(*coords[i], *coords[j]))

    if cfg.heading_mode == "north":
        return [0.0] * n
    if cfg.heading_mode == "fixed":
        h = cfg.fixed_heading if cfg.fixed_heading is not None else drive[0]
        return [h % 360.0] * n
    # drive
    return smooth_headings(drive, cfg.smooth_window)


def _split_pts(pts, batch_km):
    """Split a polyline into contiguous chunks ~batch_km long (sharing seams)."""
    if not batch_km or batch_km <= 0:
        return [pts]
    from .route import _seg_len
    step = batch_km * 1000.0
    batches, cur, cum, nextcut, prev = [], [pts[0]], 0.0, batch_km * 1000.0, pts[0]
    for p in pts[1:]:
        _, d = _seg_len(prev[0], prev[1], p[0], p[1])
        cum += d
        cur.append(p)
        if cum >= nextcut:
            batches.append(cur)
            cur = [p]            # next batch starts at the shared boundary point
            nextcut += step
        prev = p
    if len(cur) >= 2:
        batches.append(cur)
    elif cur and batches:
        batches[-1].append(cur[-1])
    return [b for b in batches if len(b) >= 2] or [pts]


def _render_segment(cfg, seg_pts, seg_out, renderer, map_panel, map_composite,
                    prog, prev_last_id, frame_budget):
    """Find→download→render→encode one batch.

    Returns (path, last_pano_id, n_frames) or None if the segment had no usable
    Street View coverage (so the caller can skip it without aborting the job).
    """
    import shutil
    samples = route.resample(seg_pts, cfg.spacing_m)
    panos = fetch.find_panos_along_route(
        samples, radius=cfg.search_radius_m, locale=cfg.locale,
        concurrency=cfg.find_concurrency, progress=prog.cb("find"))
    # de-duplicate the seam with the previous batch
    if prev_last_id and panos and panos[0].pano.id == prev_last_id:
        panos = panos[1:]
    if frame_budget is not None:
        panos = panos[:max(0, frame_budget)]
    if not panos:
        return None

    fetch.download_equirects(panos, zoom=cfg.zoom, cache_dir=cfg.cache_dir,
                             concurrency=cfg.download_concurrency,
                             progress=prog.cb("download"))
    panos = [fp for fp in panos if fp.cache_path and os.path.exists(fp.cache_path)]
    if not panos:
        return None

    headings, pitches = compute_view_sequence(panos, cfg)
    frames_dir = os.path.splitext(seg_out)[0] + "_frames"
    os.makedirs(frames_dir, exist_ok=True)
    n = 0
    for i, fp in enumerate(panos):
        equi = fetch.load_equirect(fp)
        if equi is None:
            continue
        frame = Image.fromarray(renderer.render(
            equi, fp.pano.heading or 0.0, headings[i], extra_pitch_deg=pitches[i]))
        if map_panel is not None:
            panel = map_panel.render(fp.pano.lat, fp.pano.lon)
            frame = map_composite(frame, panel, position=cfg.map_position,
                                  align=cfg.map_align, margin=cfg.map_margin,
                                  opacity=cfg.map_opacity)
        frame.save(os.path.join(frames_dir, f"frame_{n:06d}.jpg"), quality=92)
        n += 1
        prog.emit("render", i + 1, len(panos))
    if n == 0:
        shutil.rmtree(frames_dir, ignore_errors=True)
        return None

    from .video import frames_to_video
    prog.emit("encode", 1, 1)
    frames_to_video(frames_dir, seg_out, fps=cfg.fps, crf=cfg.crf,
                    interpolate_fps=cfg.interpolate_fps)
    last_id = panos[-1].pano.id

    if not cfg.keep_frames:
        shutil.rmtree(frames_dir, ignore_errors=True)
    if cfg.cleanup_cache:
        for fp in panos:
            try:
                if fp.cache_path and os.path.exists(fp.cache_path):
                    os.remove(fp.cache_path)
            except OSError:
                pass
    return seg_out, last_id, n


def _poi_view(base_heading: float, lat: float, lon: float, cfg: Config):
    """Blend the base heading/pitch toward the strongest nearby POI.

    Returns (view_heading_deg, extra_pitch_deg) where extra_pitch is added on top
    of the renderer's base pitch so the total eases from base to the POI pitch.
    """
    best_w, best, best_az = 0.0, None, 0.0
    for p in cfg.pois:
        az, d = route._seg_len(lat, lon, p.lat, p.lon)
        w = poimod.weight(d, p)
        if w > best_w:
            best_w, best, best_az = w, p, az
    if not best or best_w <= 0.0:
        return base_heading, 0.0
    heading = poimod.nlerp_heading(base_heading, best_az, best_w)
    extra_pitch = best_w * (best.pitch_deg - cfg.pitch_deg)
    return heading, extra_pitch


def _smooth_series(values, window):
    n = len(values)
    if window <= 1 or n == 0:
        return list(values)
    half = window // 2
    out = []
    for i in range(n):
        a, b = max(0, i - half), min(n, i + half + 1)
        out.append(sum(values[a:b]) / (b - a))
    return out


def compute_view_sequence(panos, cfg: Config):
    """Per-frame (heading, extra_pitch) for a batch, with POI look blended in and
    the resulting motion softened so passes are cinematic rather than abrupt."""
    base = compute_headings(panos, cfg)
    pitches = [0.0] * len(panos)
    if not cfg.pois:
        return base, pitches
    headings = list(base)
    for i, fp in enumerate(panos):
        headings[i], pitches[i] = _poi_view(base[i], fp.pano.lat, fp.pano.lon, cfg)
    headings = smooth_headings(headings, cfg.smooth_window)
    pitches = _smooth_series(pitches, cfg.smooth_window)
    return headings, pitches


def run(cfg: Config) -> str:
    import shutil
    if cfg.speed_kmh is not None:
        cfg.spacing_m = route.spacing_from_speed(cfg.speed_kmh, cfg.fps)
        _log(f"speed {cfg.speed_kmh} km/h @ {cfg.fps} fps -> spacing {cfg.spacing_m:.2f} m/frame")
    if cfg.spacing_m < 2.0:
        _log(f"WARNING: spacing {cfg.spacing_m:.2f} m is finer than Street View coverage "
             f"(~5-15 m); frames will repeat. Consider higher speed/spacing or lower fps.")

    pts = gpx.to_latlon(gpx.read_gpx(cfg.gpx_path))
    full_len = route.total_length_m(pts) / 1000.0
    _log(f"route: {len(pts)} points, {full_len:.1f} km total")
    pts = _clip_route(pts, cfg.start_km, cfg.length_km)
    clip_len = route.total_length_m(pts) / 1000.0
    _log(f"using {clip_len:.2f} km of route")

    renderer = PerspectiveRenderer(cfg.width, cfg.height, cfg.fov_x,
                                   pitch_deg=cfg.pitch_deg, device=cfg.device)

    # Optional OpenStreetMap overlay built once from the whole route.
    map_panel = map_composite = None
    if cfg.show_map:
        from .mapview import MapPanel, MapStyle, composite as map_composite
        _log("building map overlay...")
        map_panel = MapPanel(pts, cfg.map_width, cfg.map_height, zoom=cfg.map_zoom,
                             style=MapStyle(), tile_url=cfg.map_tile_url,
                             cache_dir=cfg.tile_cache_dir)

    batches = _split_pts(pts, cfg.batch_km)
    prog = _Progress(cfg, len(batches))
    _log(f"processing {len(batches)} batch(es) "
         f"({'~%.0f km each' % cfg.batch_km if cfg.batch_km else 'single pass'}), "
         f"device={cfg.device}, map={cfg.show_map}")
    _emit(cfg, {"event": "info", "batches": len(batches)})

    single = len(batches) == 1
    base = os.path.splitext(cfg.out_path)[0]
    seg_dir = base + "_segments"
    if not single:
        os.makedirs(seg_dir, exist_ok=True)

    seg_files, prev_last, total_frames, skipped = [], None, 0, 0
    for bi, bpts in enumerate(batches):
        prog.set_batch(bi)
        _emit(cfg, {"event": "batch", "index": bi + 1, "total": len(batches)})
        seg_out = cfg.out_path if single else os.path.join(seg_dir, f"seg_{bi:04d}.mp4")
        budget = None if not cfg.max_frames else max(0, cfg.max_frames - total_frames)
        _log(f"--- batch {bi + 1}/{len(batches)} ({len(bpts)} pts) ---")
        info = _render_segment(cfg, bpts, seg_out, renderer, map_panel,
                               map_composite, prog, prev_last, budget)
        if info is None:
            skipped += 1
            _log(f"batch {bi + 1}: no Street View coverage in this stretch — skipped")
            continue
        seg_path, prev_last, n = info
        seg_files.append(seg_path)
        total_frames += n
        if cfg.max_frames and total_frames >= cfg.max_frames:
            _log(f"reached max_frames={cfg.max_frames}; stopping")
            break

    if not seg_files:
        raise RuntimeError("No Street View coverage found along this route.")

    from .video import concat_videos
    if single:
        out = seg_files[0]
    else:
        _log(f"concatenating {len(seg_files)} segment(s)...")
        out = concat_videos(seg_files, cfg.out_path)
        shutil.rmtree(seg_dir, ignore_errors=True)

    dur = total_frames / cfg.fps
    _log(f"done: {out}  ({total_frames} frames, {dur:.1f}s @ {cfg.fps} fps, "
         f"~{clip_len:.1f} km, {skipped} empty batch(es) skipped)")
    _emit(cfg, {"event": "done", "out": out, "frames": total_frames, "fps": cfg.fps,
                "duration_s": dur, "km": round(clip_len, 2), "skipped_batches": skipped})
    return out
