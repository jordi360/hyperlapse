# Street View Hyperlapse

Turn a **GPX route** into a smooth, forward‑facing **driving hyperlapse video**
built from Google Street View panoramas.

Give it a GPS track and a target spacing/speed; it walks the route, downloads the
360° panoramas along the way, re‑projects each one into a normal camera view that
**looks ahead in the direction you're travelling**, and stitches the frames into
an MP4 with `ffmpeg`.

<p align="center">
  <img src="docs/images/demo.gif" width="600" alt="Driving hyperlapse demo">
</p>

<p align="center"><em>1.6 km of a route near Sabadell (Catalonia), rendered at 1280×720.</em></p>

---

## Table of contents

- [How it works](#how-it-works)
  - [1. Parse the GPX route](#1-parse-the-gpx-route)
  - [2. Resample by distance — this is your "speed"](#2-resample-by-distance--this-is-your-speed)
  - [3. Find & download the panoramas](#3-find--download-the-panoramas)
  - [4. Equirectangular → perspective](#4-equirectangular--perspective)
  - [5. Looking forward: the heading convention](#5-looking-forward-the-heading-convention)
  - [6. Encode the video](#6-encode-the-video)
- [Installation](#installation)
- [Usage](#usage)
- [Desktop app (GUI)](#desktop-app-gui)
- [Options](#options)
- [Speed and spacing](#speed-and-spacing)
- [Project layout](#project-layout)
- [Future ideas](#future-ideas-not-implemented)
- [Tips & limitations](#tips--limitations)
- [Legal & attribution](#legal--attribution)
- [Acknowledgements](#acknowledgements)

---

## How it works

The pipeline has six stages, one module each:

```
GPX track ─▶ resample by distance ─▶ snap to nearest panoramas ─▶ download 360°
          ─▶ project each to a forward perspective frame ─▶ ffmpeg ─▶ video.mp4
```

### 1. Parse the route (GPX **or KML**)

A tiny stdlib XML reader ([`svvideo/gpx.py`](svvideo/gpx.py)) extracts the ordered
list of `lat/lon` points. For GPX it prefers track points (`<trkpt>`), falling
back to route points and waypoints; for KML it reads `LineString` / `gx:Track`
geometry. `read_track()` dispatches by extension, so the CLI, the GUI drop, and
the file dialog all accept `.gpx` and `.kml`.

### 2. Resample by distance — this is your "speed"

The raw track is unevenly spaced, so [`svvideo/route.py`](svvideo/route.py)
resamples it to points that are an exact **geodesic distance apart** (WGS84, via
`pyproj`). **Each resampled point becomes one video frame**, so the spacing
between points is what controls the apparent driving speed:

```
perceived_speed (km/h) = spacing_m × fps × 3.6
spacing_m              = speed_kmh / 3.6 / fps
```

Bigger spacing ⇒ fewer panoramas downloaded ⇒ faster traversal. You can set the
spacing directly (`--spacing`) or ask for an apparent speed (`--speed-kmh`).

### 3. Find & download the panoramas

For each resampled point, [`svvideo/fetch.py`](svvideo/fetch.py) snaps to the
nearest Street View panorama with [`streetlevel`](https://github.com/sk-zk/streetlevel),
then drops consecutive duplicates so each physical panorama is used once, in
travel order. Lookups and downloads run concurrently (async `aiohttp`), and every
equirectangular image is cached on disk by pano‑id + zoom, so re‑runs and
overlapping segments are essentially free.

A downloaded panorama is a full 360° **equirectangular** image — the whole sphere
flattened into a 2:1 rectangle:

<p align="center">
  <img src="docs/images/01_equirectangular.jpg" width="760" alt="Equirectangular Street View panorama">
</p>

### 4. Equirectangular → perspective

We can't put a fisheye 360° image straight into a video — we need a normal,
flat camera view. [`svvideo/projection.py`](svvideo/projection.py) uses
[`equilib`](https://github.com/haruishi43/equilib) (PyTorch, GPU‑accelerated) to
sample a perspective "pinhole camera" view out of the sphere: pick a direction
(yaw/pitch) and a field of view, and it renders the flat image you'd see looking
that way.

The red outline below is the slice of the sphere that becomes one output frame;
underneath is the rendered result:

<p align="center">
  <img src="docs/images/02_projection.jpg" width="560" alt="Equirectangular to perspective projection">
</p>

### 5. Looking forward: the heading convention

The whole point is to **always look in the direction of travel**. For each
panorama we compute the geodesic bearing to the next one (the travel direction),
optionally smooth it across a few frames to remove jitter, and aim the camera
there.

Getting this exactly right requires knowing how the equirectangular image is
oriented. We verified it empirically:

> **The centre column of streetlevel's panorama points at `pano.heading`, and
> compass heading increases left → right across the image.**

<p align="center">
  <img src="docs/images/03_compass_overlay.jpg" width="820" alt="Compass overlay on the panorama">
</p>

Since `equilib`'s `yaw` is `0` at the centre column and increases to the *left*,
the yaw needed to look toward an absolute compass heading `H` is:

```
yaw = wrap180( pano_heading − H )
```

On a straight road the travel bearing equals the pano heading, so `yaw ≈ 0` (look
straight down the centre = forward). On turns the difference rotates the view to
keep facing where you're going.

**This is the part that's easy to get subtly wrong.** An earlier version used
`yaw = −pano_heading − H`, whose error grows with twice the heading — so it only
looked forward by coincidence on roughly north/south roads and stared at walls
everywhere else:

<p align="center">
  <img src="docs/images/04_before_after.jpg" width="820" alt="Heading bug before/after">
</p>

To pin the correct formula we rendered several panoramas of **different headings**,
each aimed at its known GPS travel bearing, under four candidate formulas. Only
`yaw = pano_heading − H` keeps the road centred for *every* heading:

<p align="center">
  <img src="docs/images/05_heading_test.jpg" width="620" alt="Heading formula verification grid">
</p>

The result: every frame looks straight down the road, through intersections and
turns alike.

<p align="center">
  <img src="docs/images/06_result_frames.jpg" width="900" alt="Forward-facing result frames">
</p>

You can also lock the camera to a fixed compass heading (`--heading-mode fixed`)
or always face north (`--heading-mode north`) instead of following the road.

### 6. Encode the video

[`svvideo/video.py`](svvideo/video.py) feeds the numbered frames to `ffmpeg`
(H.264, `yuv420p`, `+faststart`). Optional motion interpolation
(`--interpolate-fps`) can synthesise in‑between frames for smoother playback.

### Optional: map overlay (`--show-map`)

Add `--show-map` to overlay an OpenStreetMap panel showing the route track and a
marker for the current position, so a viewer always knows where the camera is.
[`svvideo/mapview.py`](svvideo/mapview.py) fetches and caches the few OSM tiles
covering the segment, draws the track once, and redraws only the moving marker
per frame.

<p align="center">
  <img src="docs/images/demo_map.gif" width="520" alt="Hyperlapse with map overlay">
</p>

The panel is configurable: `--map-position top|bottom`,
`--map-align left|center|right`, `--map-width`, `--map-height`, `--map-zoom`
(auto‑fit by default), `--map-opacity`, and `--map-tile-url` for an alternative
tile provider.

```bash
python make_video.py "gpx-files/dia 1.gpx" -o with_map.mp4 \
    --start-km 0 --length-km 2 --device cuda \
    --show-map --map-position bottom --map-align right --map-width 360 --map-height 280
```

---

## Installation

Everything is pure‑Python plus an `ffmpeg` binary.

**With conda (recommended — also installs ffmpeg):**

```bash
conda env create -f environment.yml
conda activate streetview-hyperlapse
```

**With pip / venv:**

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
# ffmpeg must be installed separately (apt/brew/conda) and on PATH
```

**GPU acceleration (optional but recommended for long routes):** `equilib` runs on
PyTorch. Install the CUDA build matching your driver and pass `--device cuda`:

```bash
pip install torch==2.8.0 --index-url https://download.pytorch.org/whl/cu128
```

---

## Usage

```bash
# Quick 2 km test clip from the start of a route, on the GPU
python make_video.py "gpx-files/dia 1.gpx" -o dia1_test.mp4 \
    --start-km 0 --length-km 2 --spacing 6 --zoom 3 --device cuda

# Whole route — bigger spacing = fewer panos = faster traversal
python make_video.py "gpx-files/dia 1.gpx" -o dia1.mp4 --spacing 10 --device cuda

# Control apparent speed instead of raw spacing
python make_video.py "gpx-files/dia 1.gpx" -o dia1.mp4 --speed-kmh 600 --fps 30

# Keep a fixed orientation (always face north)
python make_video.py "gpx-files/dia 1.gpx" -o north.mp4 --heading-mode north
```

The first run downloads and caches panoramas under `--cache-dir`; later runs over
the same area reuse them.

---

## Desktop app (GUI)

A PyQt6 desktop app wraps the same pipeline: **drop a GPX or KML file onto any
tab** (a "drop to load" overlay appears while dragging), see the track on
satellite imagery, tweak the settings, and watch a progress bar with
live **render speed (frames/s)** and **ETA**. One GPX, two output modes shown as
tabs: **Hyperlapse** (Street View) and **Fly-over (3D)** (satellite + terrain).

<p align="center">
  <img src="docs/images/08_gui.jpg" width="820" alt="Hyperlapse desktop app">
</p>

```bash
conda create -n hyperlapse-gui python=3.11
conda activate hyperlapse-gui
pip install -r requirements-gui.txt
./run_gui.sh          # or: python -m app.main
```

The GUI and the renderer live in **separate environments**: the renderer needs
`streetlevel`/`equilib`/PyTorch, while the GUI only needs PyQt6. The app launches
the renderer as a subprocess using the interpreter in
[`app/config.py`](app/config.py) (`DEFAULT_AIS_PYTHON`, overridable with the
`SV_AIS_PYTHON` environment variable), parsing its `--progress-json` output to
drive the progress bar.

**Map & POIs:** both tabs use the same **MapLibre GL** map (ESRI World Imagery
satellite + place labels + Terrarium 3D terrain). The Hyperlapse tab opens
top-down for placing Points of Interest (see below); right-drag tilts it into 3D
relief, and the **⌖ Flat / North** button resets to a flat, north-up view. The
Fly-over tab uses the same scene with the drone camera.
The 3D panorama preview uses three.js. All run on QtWebEngine, set up the way the
proven `cv_app` project does — QtWebEngine is imported before `QApplication` and
we do **not** set `AA_ShareOpenGLContexts` (that combination is what kept crashing
the GPU process). Remote tiles are enabled via `LocalContentCanAccessRemoteUrls`.

**Customising the splash / branding:** edit the values at the top of
[`app/config.py`](app/config.py) — `APP_NAME`, `VERSION`, `AUTHOR`, `QUOTE`,
`DONATE_URL`, `PROJECT_URL` — and replace `app/assets/logo.png` with your own
logo. These appear on the splash screen and the About dialog.

---

## Options

| Option | Default | Meaning |
|---|---|---|
| `--spacing` | 10 | metres between panoramas / per frame |
| `--speed-kmh` | – | set spacing from a target speed (needs `--fps`) |
| `--start-km`, `--length-km` | 0, all | clip a sub‑segment of the route |
| `--max-frames` | – | hard cap on frame count |
| `--batch-km` | – | process the route in chunks of this many km (long routes) |
| `--cleanup-cache` | off | delete each chunk's downloaded panos after rendering it |
| `--radius` | 25 | panorama snap search radius (m) |
| `--zoom` | 3 | equirect resolution 0–5 (3 = 4096×2048) |
| `--width`, `--height` | 1280, 720 | output frame size |
| `--fov` | 100 | horizontal field of view (deg) |
| `--pitch` | 6 | downward tilt (deg) — shows more road |
| `--heading-mode` | drive | `drive` \| `fixed` \| `north` |
| `--fixed-heading` | – | compass heading for `--heading-mode fixed` |
| `--smooth` | 5 | heading smoothing window (drive mode) |
| `--device` | cpu | `cpu` \| `cuda` (GPU strongly recommended) |
| `--pois` | – | JSON file of points of interest (camera eases to look at each) |
| `--rig` | – | JSON camera-rig file; one video per camera (own pan/tilt/fov) |
| `--direction` | forward | `forward` \| `backward` \| `both` |
| `--show-map` | off | overlay an OpenStreetMap route panel with a position marker |
| `--map-position` | bottom | `top` \| `bottom` |
| `--map-align` | right | `left` \| `center` \| `right` |
| `--map-width`, `--map-height` | 380, 300 | map panel size (px) |
| `--map-zoom` | auto | OSM zoom level (auto‑fits the segment) |
| `--map-opacity` | 255 | panel opacity 0–255 |
| `--map-tile-url` | OSM | slippy‑map tile URL template |
| `--fps` | 30 | output frame rate |
| `--crf` | 18 | x264 quality (lower = better) |
| `--interpolate-fps` | – | motion‑interpolate to this fps |
| `--cache-dir` | cache/panos | on‑disk panorama cache |
| `--keep-frames` | off | keep the rendered frame images |

Run `python make_video.py --help` for the full list.

---

## Speed and spacing

Because each panorama is one frame and panoramas sit ~5–15 m apart on roads, this
is inherently a **hyperlapse** — even `--spacing 6 --fps 30` is ~650 km/h. To
calm it down:

- use a **smaller spacing** with a **lower `--fps`**, or
- add **`--interpolate-fps`** for motion‑smoothed tweening between panoramas.

Asking for a realistic speed like `--speed-kmh 50` at 30 fps would need ~0.5 m
spacing — far finer than Street View coverage — so frames would just repeat. The
tool warns when the requested spacing is finer than coverage.

---

## Project layout

```
svvideo/
  gpx.py         GPX reader (stdlib xml)
  route.py       geodesic resampling + bearings + speed↔spacing
  fetch.py       async panorama find/download + disk cache
  projection.py  equirect→perspective via equilib (the verified convention)
  mapview.py     OpenStreetMap overlay (tiles + track + position marker)
  poi.py         points of interest: model, weight, heading/pitch blend
  rig.py         camera rig: model + JSON (pan/tilt/fov per camera)
  video.py       ffmpeg frame→mp4 assembly + concat
  pipeline.py    orchestration + config (multi-camera, both directions, batches)
make_video.py    command-line interface
poi_preview.py   downloads the pano closest to a POI (for the GUI pitch picker)
rig_preview.py   renders each rig camera's view from a track pano (GUI preview)
app/             PyQt6 desktop GUI
  main.py        entry point (splash → main window)
  main_window.py drag-drop, options, progress, POI wiring
  poi_map.py     interactive MapLibre satellite map + POI click/drag (QWebChannel)
  route_draw.py  draw a route on OSM, snap to roads (OSRM), export/feed GPX
  poi_panel.py   POI list + editor
  pano_viewer.py three.js equirectangular panorama viewer (pitch picker)
  rig_dialog.py  camera-rig editor + per-camera preview thumbnails
  flyover.py     MapLibre 3D fly-over (satellite+terrain, growing track) → mp4
  runner.py      runs the pipeline subprocess, parses progress
  splash.py      splash screen
  config.py      branding + runtime config (EDIT THIS)
  assets/        logo / icon, leaflet/, threejs/
run_gui.sh       launch the GUI in the cv-apps env
gpx-files/       example GPX routes
docs/images/     figures used in this README
```

---

## Future ideas (not implemented)

### Depth‑based view synthesis for smoother transitions

When the spacing is large the hyperlapse can feel jumpy. A way to make
transitions cinematic *without* fetching more panoramas:

- Download the **depth map** alongside the RGB panorama. Street View exposes a
  per‑panorama equirectangular depth map, and `streetlevel` can fetch it:
  `find_panorama(..., download_depth=True)` / `find_panorama_by_id(..., download_depth=True)`
  populate `pano.depth` (a `DepthMap` with `.data` in metres, `-1` = horizon). So
  we'd have **two equirectangular images per position**: RGB + depth.
- **Back‑project to a point cloud**: for each equirect pixel, its ray direction
  times the depth gives an XYZ position; the RGB pixel gives its colour.
- **Re‑render from a moved camera**: translate the virtual camera to an
  intermediate position and re‑project the point cloud to a new image. Sweeping
  the camera between two panoramas synthesises in‑between frames, so motion
  becomes continuous — and it supports **curved** transitions (move the camera
  along the actual route path), not just straight lines.

Deliberately left as a note: the current perspective approach already gives a good
cinematic result for far less computation. Lighter‑weight approximations that
need no 3D are already available: `--interpolate-fps` (optical‑flow tweening) or
per‑pair crossfades.

---

## Draw a route (no GPX needed)

The **Draw route** tab lets you build a route from scratch on an OpenStreetMap
map; the path is **snapped to roads** (centered on streets) via
[OSRM](https://project-osrm.org/) driving routing:

- **Search** a city/address (Nominatim) to jump there.
- **Click** to add a waypoint, **click the route line** to insert one between
  two existing points, **drag** a marker to move it, **right-click** a marker to
  delete it; plus **Undo** / **Clear**.
- **Export GPX…** to a file, or send it straight into the system with
  **→ Hyperlapse** / **→ Fly-over** (it's written to a GPX and loaded like any route).
- You can also **drop a GPX/KML here** to import it as the line plus a handful of
  editable waypoints, then tweak it (editing re-snaps to roads).

Routing uses the public OSRM demo by default (light use); set `SV_OSRM_URL` to
self-host or use another server. (Geocoding uses the public Nominatim service.)

---

## Camera rig & both directions

Instead of a single forward camera, you can mount a **rig of cameras on the
"car"** (the panorama) — each with its own **pan** (relative to travel: 0 =
forward, +90 = right, −90 = left, 180 = backward) and **tilt** — and get **one
video per camera** in a single run (the panoramas are downloaded once and every
camera renders from them). Great for capturing the **building facades on both
sides** plus the forward view at the same time.

You can also render the route in **both travel directions** (forward and the
reversed drive) — useful since the panoramas already exist.

In the **desktop app**: **Camera rig…** opens an editor where you add cameras
(name, pan, tilt, fov, follow‑POIs, map‑overlay), choose the direction
(forward / backward / both), and **Preview from track** to download one
panorama and see each camera's view before rendering. Each camera/direction
becomes its own output file (`<out>_<camera>[_rev].mp4`); per‑camera you keep all
the usual options (map overlay, etc.).

On the **command line**:

```bash
python make_video.py "route.gpx" -o out.mp4 --rig rig.json --direction both
```

```json
[
  {"name": "forward", "pan_deg": 0,   "tilt_deg": 0, "follow_pois": true},
  {"name": "left",    "pan_deg": -90, "tilt_deg": 0, "follow_pois": false},
  {"name": "right",   "pan_deg": 90,  "tilt_deg": 0, "follow_pois": false}
]
```

By default `follow_pois` is on for the forward camera only; side/back cameras
stay fixed relative to travel (so facade views don't swing toward POIs).

---

## 3D fly-over videos

A second kind of video: a **bird's-eye fly-over** of the route over satellite
imagery and 3D terrain, with the track **growing** along the path as a **drone
chase camera** follows the rider (think Relive / Google Earth).

The app has two modes as tabs sharing the same GPX — **Hyperlapse** and
**Fly-over (3D)**. On the Fly-over tab the route previews live; set the options
and press **Render fly-over**.

It uses **MapLibre GL** with **ESRI World Imagery** (satellite) draped over free
**Terrarium** elevation — no API key required. The camera does **not** rigidly
track the rider; instead it glides along a **smoothed camera path** and looks at
a smoothed point ahead, and the whole camera track (position + bearing) is
**low-pass filtered over the frames** so it turns slowly and softly — orbiting
the route rather than mirroring every wiggle (Relive‑style). Controls: duration,
fps, **closeness (zoom)**, **camera tilt**, **look-ahead**, **path smoothness**
(how much the camera path is smoothed), **cinematic motion** (gentle height/tilt
breathing), terrain exaggeration, track colour, resolution. A faint line shows
the full route while a bright trail grows from the start marker to the moving
head. Frames are captured from the WebGL canvas and encoded with ffmpeg
([app/flyover.py](app/flyover.py)).

> Quality depends on your GPU (it renders WebGL terrain in real time). Higher
> resolutions and longer durations take proportionally longer because each frame
> waits for its imagery/terrain tiles to load before capture.

---

## Points of interest (POIs)

A POI is a place the camera should turn to look at as it drives past — a
monument, a viewpoint, a building. Instead of facing straight ahead, the camera
**eases its gaze toward the POI** while near it, then eases back to the road.

How the look behaves:

```
weight
  1            ┌──────────────┐          ← full look at the POI inside the circle
              /                \
  0  ___band_/   circle (full)  \_band___
     approach        inside        leave
     r+T ───────────► r ──────────► r+T
```

* Inside the **circle** (`radius_m`) the camera looks fully at the POI.
* A **transition band** (`transition_m`, auto ≈ ½·radius) just outside the circle
  eases the look in *before* arriving and out *after* leaving, so it is always
  soft and anticipated — never a snap. The pan uses vector interpolation (no
  wrap‑around jumps) and the whole motion is smoothed.
* **Pitch** (`pitch_deg`, − up / + down) lets the camera look up at a tower or
  down at something low; it eases in/out with the same weight.

In the **desktop app**: click **“+ Add POI”** on the map, then click to drop a
point (default radius) or click‑drag to set the radius. Edit radius / pitch /
ease‑band / name in the **Points of interest** panel. **“Preview pano / set
pitch…”** downloads the panorama on the route closest to the POI and opens a
three.js viewer so you can pick the pitch by eye.

On the **command line**, pass a JSON file:

```bash
python make_video.py "route.gpx" -o out.mp4 --pois pois.json
```

```json
[
  {"lat": 42.199, "lon": 2.191, "radius_m": 45, "pitch_deg": -10, "name": "church"},
  {"lat": 42.543, "lon": 1.733, "radius_m": 80, "pitch_deg": 4, "transition_m": 40}
]
```

---

## Long routes & batching

Rendering a 400 km route in one pass means holding tens of thousands of
panoramas and frames at once — enough to exhaust RAM or disk and take the machine
down. Use **`--batch-km`** to process the route in chunks: each chunk is
found → downloaded → rendered → encoded to its own segment, and the segments are
concatenated at the end (stream copy, no re‑encode). Memory and frame‑disk stay
bounded to one chunk regardless of route length.

```bash
# 400 km route, 25 km chunks, delete each chunk's panos after use
python make_video.py "gpx-files/dia 1.gpx" -o full.mp4 \
    --spacing 12 --device cuda --batch-km 25 --cleanup-cache
```

- **`--cleanup-cache`** removes each chunk's downloaded panoramas once it has been
  rendered, so the pano cache doesn't grow to tens of GB on a long route. (Omit it
  to keep panoramas cached for fast re‑runs.)
- **Coverage gaps are safe.** If a whole chunk has no Street View coverage (a
  tunnel, mountain pass, ferry, private road…), that chunk is skipped and the run
  continues — the final video simply jumps across the gap. Individual missing
  panoramas within a chunk are skipped the same way.

## Where files are stored

| Location | Contents |
|---|---|
| `cache/panos/<panoid>_z<zoom>.jpg` | downloaded equirectangular panoramas |
| `cache/tiles/<z>_<x>_<y>.png` | OpenStreetMap tiles for the map overlay |
| `<output>_frames/` | rendered frames (deleted after encoding unless `--keep-frames`) |
| `<output>_segments/` | per‑batch videos (deleted after concatenation) |

## Tips & limitations

- **Render a clip first.** Use `--start-km`/`--length-km`/`--max-frames` to test,
  and `--batch-km` for the full thing.
- **The pano cache grows** (~1–2 MB per panorama at zoom 3) unless you pass
  `--cleanup-cache`. It lives in `--cache-dir`.
- **Coverage gaps** (no panorama within `--radius`) are skipped automatically;
  widen `--radius` if a route runs along streets with sparse coverage.
- **Dense urban grids** can occasionally snap to a panorama on a parallel/cross
  street within the radius; a smaller `--radius` reduces this.
- **GPU strongly recommended** for anything beyond a short clip — projection is
  the per‑frame bottleneck and runs several times faster on `--device cuda`.

---

## Legal & attribution

This project downloads imagery from Google Street View via `streetlevel`. Street
View imagery is **© Google** and subject to
[Google's Terms of Service](https://www.google.com/intl/en/help/terms_maps/).
Use it responsibly and only where permitted — it is intended for personal,
research, and educational use. You are responsible for how you use the downloaded
imagery and any videos you produce or publish.

> No license has been chosen for this repository's own code yet — add a `LICENSE`
> file before publishing if you want to set the terms for the code itself.

The example GPX files under `gpx-files/` are personal route tracks; remove or
replace them if you don't want to publish them.

---

## Acknowledgements

- [**streetlevel**](https://github.com/sk-zk/streetlevel) by sk‑zk — Street View
  metadata and panorama downloading.
- [**equilib**](https://github.com/haruishi43/equilib) by haruishi43 —
  equirectangular ↔ perspective transforms.
- **ffmpeg** for video encoding.
