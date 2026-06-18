#!/usr/bin/env python
"""Render a preview of each rig camera from one downloaded panorama, for the
GUI's rig editor. Run in the rendering ("ais") environment.

Saves one thumbnail per camera to --out-dir and metadata to --meta (JSON).
"""

import argparse
import json
import os
import sys

import numpy as np

from svvideo import gpx, route, rig as rigmod
from svvideo.projection import PerspectiveRenderer
from streetlevel import streetview
from PIL import Image


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gpx", required=True)
    ap.add_argument("--rig", required=True)
    ap.add_argument("--frac", type=float, default=0.5, help="position along route 0..1")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--meta", required=True)
    ap.add_argument("--zoom", type=int, default=3)
    ap.add_argument("--width", type=int, default=360)
    ap.add_argument("--height", type=int, default=203)
    ap.add_argument("--pitch", type=float, default=6.0)
    ap.add_argument("--fov", type=float, default=100.0)
    args = ap.parse_args()
    os.makedirs(args.out_dir, exist_ok=True)

    meta = {"found": False}
    try:
        pts = gpx.to_latlon(gpx.read_track(args.gpx))
        samples = route.resample(pts, 5.0)
        idx = max(0, min(len(samples) - 1, int(args.frac * (len(samples) - 1))))
        s = samples[idx]
        travel = s.bearing
        pano = streetview.find_panorama(s.lat, s.lon, radius=40) \
            or streetview.find_panorama(s.lat, s.lon, radius=250)
        if pano is not None:
            equi = np.asarray(streetview.get_panorama(pano, zoom=args.zoom).convert("RGB"))
            cameras = rigmod.load_rig(args.rig)
            cams_meta = []
            for cam in cameras:
                r = PerspectiveRenderer(args.width, args.height, cam.fov_x or args.fov,
                                        pitch_deg=args.pitch, device="cpu")
                img = r.render(equi, pano.heading or 0.0, travel + cam.pan_deg,
                               extra_pitch_deg=cam.tilt_deg)
                fn = os.path.join(args.out_dir, f"cam_{cam.safe_name()}.jpg")
                Image.fromarray(img).save(fn, quality=88)
                cams_meta.append({"name": cam.name, "file": fn,
                                  "pan_deg": cam.pan_deg, "tilt_deg": cam.tilt_deg})
            meta = {"found": True, "travel_deg": round(travel, 1),
                    "pano_lat": pano.lat, "pano_lon": pano.lon, "cameras": cams_meta}
    except Exception as e:  # noqa: BLE001
        meta = {"found": False, "error": str(e)}

    with open(args.meta, "w") as f:
        json.dump(meta, f)
    print(json.dumps(meta))
    return 0 if meta.get("found") else 1


if __name__ == "__main__":
    sys.exit(main())
