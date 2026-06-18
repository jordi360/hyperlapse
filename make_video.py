#!/usr/bin/env python
"""Build a driving hyperlapse video from a GPX route using Google Street View.

Examples
--------
    # quick 2 km test clip from the start of a route
    python make_video.py "gpx-files/dia 1.gpx" -o dia1_test.mp4 \
        --start-km 0 --length-km 2 --spacing 10 --fps 30

    # control the apparent driving speed instead of raw spacing
    python make_video.py "gpx-files/dia 1.gpx" -o dia1.mp4 --speed-kmh 600 --fps 30

    # keep a fixed compass orientation (e.g. always look north)
    python make_video.py "gpx-files/dia 1.gpx" -o north.mp4 --heading-mode north
"""

import argparse
import sys

from svvideo.pipeline import Config, run
from svvideo import poi as poimod
from svvideo import rig as rigmod


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("gpx", help="path to the route file (GPX or KML)")
    p.add_argument("-o", "--out", default="out.mp4", help="output video path")

    g = p.add_argument_group("route / speed")
    g.add_argument("--spacing", type=float, default=10.0,
                   help="metres between panos == per-frame advance (default 10)")
    g.add_argument("--speed-kmh", type=float, default=None,
                   help="apparent speed; sets spacing = speed/3.6/fps (overrides --spacing)")
    g.add_argument("--start-km", type=float, default=0.0,
                   help="skip this many km from the route start")
    g.add_argument("--length-km", type=float, default=None,
                   help="only use this many km of the route")
    g.add_argument("--max-frames", type=int, default=None,
                   help="hard cap on the number of frames")
    g.add_argument("--batch-km", type=float, default=None,
                   help="process the route in chunks of this many km (recommended "
                        "for long routes; bounds memory/disk). Segments are concatenated.")
    g.add_argument("--cleanup-cache", action="store_true",
                   help="delete each batch's downloaded panoramas after rendering it "
                        "(bounds disk usage on very long routes)")

    g = p.add_argument_group("panorama lookup")
    g.add_argument("--radius", type=int, default=25, help="snap search radius in m (default 25)")
    g.add_argument("--zoom", type=int, default=3,
                   help="equirect zoom 0..5 (3=4096x2048, default 3)")
    g.add_argument("--locale", default="en")
    g.add_argument("--find-concurrency", type=int, default=32)
    g.add_argument("--download-concurrency", type=int, default=8)
    g.add_argument("--cache-dir", default="cache/panos")

    g = p.add_argument_group("framing")
    g.add_argument("--width", type=int, default=1280)
    g.add_argument("--height", type=int, default=720)
    g.add_argument("--fov", type=float, default=100.0, help="horizontal field of view in degrees")
    g.add_argument("--pitch", type=float, default=6.0, help="downward tilt in degrees")
    g.add_argument("--heading-mode", choices=["drive", "fixed", "north"], default="drive")
    g.add_argument("--fixed-heading", type=float, default=None,
                   help="compass heading for --heading-mode fixed")
    g.add_argument("--smooth", type=int, default=5, help="heading smoothing window (drive mode)")
    g.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    g.add_argument("--pois", default=None,
                   help="path to a JSON file of points of interest (camera eases to look "
                        "at each while passing it)")
    g.add_argument("--rig", default=None,
                   help="path to a JSON camera-rig file; renders one video per camera "
                        "(each with its own pan/tilt/fov)")
    g.add_argument("--direction", choices=["forward", "backward", "both"], default="forward",
                   help="travel direction(s) to render (both = forward + reversed)")

    g = p.add_argument_group("map overlay (OpenStreetMap)")
    g.add_argument("--show-map", action="store_true",
                   help="overlay a route map with a moving position marker")
    g.add_argument("--map-position", choices=["top", "bottom"], default="bottom")
    g.add_argument("--map-align", choices=["left", "center", "right"], default="right")
    g.add_argument("--map-width", type=int, default=380)
    g.add_argument("--map-height", type=int, default=300)
    g.add_argument("--map-zoom", type=int, default=None,
                   help="OSM zoom level (default: auto-fit the segment)")
    g.add_argument("--map-margin", type=int, default=16, help="px from the frame edge")
    g.add_argument("--map-opacity", type=int, default=255, help="0-255 panel opacity")
    g.add_argument("--map-tile-url", default="https://tile.openstreetmap.org/{z}/{x}/{y}.png",
                   help="slippy-map tile URL template")

    g = p.add_argument_group("video")
    g.add_argument("--fps", type=float, default=30.0)
    g.add_argument("--crf", type=int, default=18, help="x264 quality (lower=better, 18 default)")
    g.add_argument("--interpolate-fps", type=float, default=None,
                   help="motion-interpolate to this fps for smoother playback")
    g.add_argument("--keep-frames", action="store_true", help="do not delete the frame images")
    g.add_argument("--progress-json", action="store_true",
                   help="emit machine-readable progress lines on stdout (for the GUI)")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    cfg = Config(
        gpx_path=args.gpx, out_path=args.out,
        spacing_m=args.spacing, speed_kmh=args.speed_kmh,
        start_km=args.start_km, length_km=args.length_km, max_frames=args.max_frames,
        batch_km=args.batch_km, cleanup_cache=args.cleanup_cache,
        search_radius_m=args.radius, zoom=args.zoom, locale=args.locale,
        find_concurrency=args.find_concurrency, download_concurrency=args.download_concurrency,
        cache_dir=args.cache_dir,
        width=args.width, height=args.height, fov_x=args.fov, pitch_deg=args.pitch,
        heading_mode=args.heading_mode, fixed_heading=args.fixed_heading,
        smooth_window=args.smooth, device=args.device,
        pois=poimod.load_pois(args.pois) if args.pois else [],
        cameras=rigmod.load_rig(args.rig) if args.rig else [],
        direction=args.direction,
        show_map=args.show_map, map_position=args.map_position, map_align=args.map_align,
        map_width=args.map_width, map_height=args.map_height, map_zoom=args.map_zoom,
        map_margin=args.map_margin, map_opacity=args.map_opacity,
        map_tile_url=args.map_tile_url,
        fps=args.fps, crf=args.crf, interpolate_fps=args.interpolate_fps,
        keep_frames=args.keep_frames, progress_json=args.progress_json,
    )
    out = run(cfg)
    print(out)


if __name__ == "__main__":
    sys.exit(main())
