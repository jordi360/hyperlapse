"""streetview_video: build driving hyperlapse videos from GPX routes using Google Street View.

Pipeline: GPX -> resample by distance -> find/download panoramas -> project
equirectangular panos to a forward-facing perspective -> assemble with ffmpeg.
"""

__all__ = ["gpx", "route", "fetch", "projection", "video", "pipeline"]
