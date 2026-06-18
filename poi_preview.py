#!/usr/bin/env python
"""Download the Street View panorama on a route closest to a POI, for the GUI's
panorama viewer / pitch picker. Run in the rendering ("ais") environment.

Writes the equirectangular image to --out and metadata (pano position, heading,
bearing to the POI) to --meta as JSON.
"""

import argparse
import json
import sys

from svvideo import gpx, route
from streetlevel import streetview
import math


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gpx", required=True)
    ap.add_argument("--lat", type=float, required=True)
    ap.add_argument("--lon", type=float, required=True)
    ap.add_argument("--out", required=True, help="equirectangular image output (jpg)")
    ap.add_argument("--meta", required=True, help="metadata output (json)")
    ap.add_argument("--zoom", type=int, default=2)
    ap.add_argument("--radius", type=int, default=60)
    args = ap.parse_args()

    meta = {"found": False}
    try:
        pts = gpx.to_latlon(gpx.read_track(args.gpx))
        # nearest route vertex to the POI
        best, best_d = None, 1e18
        for la, lo in pts:
            _, d = route._seg_len(la, lo, args.lat, args.lon)
            if d < best_d:
                best_d, best = d, (la, lo)
        pano = streetview.find_panorama(best[0], best[1], radius=args.radius)
        if pano is None:
            pano = streetview.find_panorama(args.lat, args.lon, radius=200)
        if pano is not None:
            img = streetview.get_panorama(pano, zoom=args.zoom)
            img.convert("RGB").save(args.out, quality=90)
            az, dist = route._seg_len(pano.lat, pano.lon, args.lat, args.lon)
            meta = {
                "found": True,
                "pano_lat": pano.lat, "pano_lon": pano.lon,
                "heading_deg": math.degrees(pano.heading or 0.0) % 360.0,
                "bearing_deg": az % 360.0,
                "dist_m": round(dist, 1),
                "image": args.out,
            }
    except Exception as e:  # noqa: BLE001
        meta = {"found": False, "error": str(e)}

    with open(args.meta, "w") as f:
        json.dump(meta, f)
    print(json.dumps(meta))
    return 0 if meta.get("found") else 1


if __name__ == "__main__":
    sys.exit(main())
