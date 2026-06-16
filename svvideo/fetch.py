"""Find and download Street View panoramas along a route.

Strategy: for each evenly-spaced route sample, snap to the nearest panorama
(``find_panorama``). Collapse consecutive duplicates so each physical panorama
appears once, in travel order. Equirectangular images are cached on disk by
pano id + zoom so re-runs and repeated panos are cheap.
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from typing import List, Optional

import numpy as np
from aiohttp import ClientSession, ClientTimeout
from PIL import Image

from streetlevel import streetview

from .route import RouteSample


@dataclass
class FetchedPano:
    pano: object              # streetlevel StreetViewPanorama
    sample_index: int         # index of the route sample it snapped from
    cache_path: Optional[str] = None


async def _find_one(lat, lon, session, radius, locale, sem):
    async with sem:
        for attempt in range(3):
            try:
                return await streetview.find_panorama_async(
                    lat, lon, session, radius=radius, locale=locale)
            except Exception:
                if attempt == 2:
                    return None
                await asyncio.sleep(0.5 * (attempt + 1))
    return None


async def _find_all(samples: List[RouteSample], radius, locale, concurrency):
    sem = asyncio.Semaphore(concurrency)
    timeout = ClientTimeout(total=60)
    async with ClientSession(timeout=timeout) as session:
        tasks = [_find_one(s.lat, s.lon, session, radius, locale, sem) for s in samples]
        return await asyncio.gather(*tasks)


def find_panos_along_route(samples: List[RouteSample], radius: int = 25,
                           locale: str = "en", concurrency: int = 32,
                           progress=None) -> List[FetchedPano]:
    """Snap each route sample to the nearest panorama and dedupe consecutive hits."""
    found = asyncio.run(_find_all(samples, radius, locale, concurrency))

    result: List[FetchedPano] = []
    last_id = None
    for i, pano in enumerate(found):
        if progress is not None:
            progress(i + 1, len(found))
        if pano is None or pano.id == last_id:
            continue
        result.append(FetchedPano(pano=pano, sample_index=i))
        last_id = pano.id
    return result


async def _download_one(fp: FetchedPano, session, zoom, cache_dir, sem, pil_args):
    path = os.path.join(cache_dir, f"{fp.pano.id}_z{zoom}.jpg")
    fp.cache_path = path
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return
    async with sem:
        for attempt in range(3):
            try:
                img = await streetview.get_panorama_async(fp.pano, session, zoom=zoom)
                img.convert("RGB").save(path, **(pil_args or {"quality": 90}))
                return
            except Exception:
                if attempt == 2:
                    fp.cache_path = None
                    return
                await asyncio.sleep(0.5 * (attempt + 1))


async def _download_all(panos: List[FetchedPano], zoom, cache_dir, concurrency, pil_args, progress):
    os.makedirs(cache_dir, exist_ok=True)
    sem = asyncio.Semaphore(concurrency)
    timeout = ClientTimeout(total=180)
    done = 0
    async with ClientSession(timeout=timeout) as session:
        tasks = [asyncio.ensure_future(
                    _download_one(fp, session, zoom, cache_dir, sem, pil_args))
                 for fp in panos]
        for t in asyncio.as_completed(tasks):
            await t
            done += 1
            if progress is not None:
                progress(done, len(tasks))


def download_equirects(panos: List[FetchedPano], zoom: int = 3,
                       cache_dir: str = "cache/panos", concurrency: int = 8,
                       pil_args: dict = None, progress=None) -> None:
    """Download (or reuse cached) equirectangular images for the given panos."""
    if not panos:
        return
    asyncio.run(_download_all(panos, zoom, cache_dir, concurrency, pil_args, progress))


def load_equirect(fp: FetchedPano) -> Optional[np.ndarray]:
    """Load a cached equirectangular image as an HxWx3 uint8 array."""
    if not fp.cache_path or not os.path.exists(fp.cache_path):
        return None
    return np.asarray(Image.open(fp.cache_path).convert("RGB"))
