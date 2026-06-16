"""Assemble rendered frames into a video with ffmpeg."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from typing import Optional


def _ffmpeg_bin() -> str:
    """Locate ffmpeg, preferring the one in the current interpreter's env.

    When the pipeline is launched cross-environment (e.g. from the GUI's conda
    env), PATH may not include this env's bin dir, but ffmpeg installed via conda
    lives next to the Python executable, so check there first.
    """
    env_bin = os.path.dirname(sys.executable)
    for cand in (os.path.join(env_bin, "ffmpeg"),
                 os.path.join(env_bin, "ffmpeg.exe")):
        if os.path.exists(cand):
            return cand
    return shutil.which("ffmpeg") or "ffmpeg"


def frames_to_video(frames_dir: str, out_path: str, fps: float = 30.0,
                    pattern: str = "frame_%06d.jpg", crf: int = 18,
                    interpolate_fps: Optional[float] = None,
                    extra_filters: Optional[str] = None) -> str:
    """Encode the numbered frames in ``frames_dir`` into an H.264 mp4.

    ``interpolate_fps`` (optional) uses ffmpeg's ``minterpolate`` motion
    interpolation to synthesise intermediate frames for smoother playback.
    """
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)

    filters = []
    if extra_filters:
        filters.append(extra_filters)
    if interpolate_fps:
        filters.append(
            f"minterpolate=fps={interpolate_fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1")
    # Ensure even dimensions for yuv420p.
    filters.append("pad=ceil(iw/2)*2:ceil(ih/2)*2")
    vf = ",".join(filters)

    cmd = [
        _ffmpeg_bin(), "-y",
        "-framerate", str(fps),
        "-i", os.path.join(frames_dir, pattern),
        "-vf", vf,
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", str(crf),
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        out_path,
    ]
    subprocess.run(cmd, check=True)
    return out_path


def concat_videos(segment_paths, out_path: str) -> str:
    """Concatenate H.264 segments (identical encoder settings) into one file.

    Uses the concat demuxer with stream copy (no re-encode). A single segment is
    just copied to the output.
    """
    import shutil as _shutil
    segs = [p for p in segment_paths if p and os.path.exists(p)]
    if not segs:
        raise RuntimeError("no video segments to concatenate")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    if len(segs) == 1:
        _shutil.copyfile(segs[0], out_path)
        return out_path

    list_path = out_path + ".concat.txt"
    with open(list_path, "w") as f:
        for p in segs:
            f.write(f"file '{os.path.abspath(p)}'\n")
    cmd = [_ffmpeg_bin(), "-y", "-f", "concat", "-safe", "0",
           "-i", list_path, "-c", "copy", "-movflags", "+faststart", out_path]
    try:
        subprocess.run(cmd, check=True)
    finally:
        try:
            os.remove(list_path)
        except OSError:
            pass
    return out_path
