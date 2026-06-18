# Development progress

The story of how this project grew, from the first script that turned a GPX into
a Street View hyperlapse to the current multi-mode desktop app (hyperlapse,
camera rigs, 3D fly-over, and an interactive route editor).

Each milestone lists **what** was added and the **key decisions / gotchas** that
shaped it. Files are linked where useful.

---

## 1 · Core pipeline — GPX → Street View driving hyperlapse

The first working version: given a GPX route, download the Street View panoramas
along it, turn each 360° panorama into a forward‑facing perspective frame, and
stitch the frames into an MP4.

- **GPX parsing** ([svvideo/gpx.py](svvideo/gpx.py)) — stdlib XML, prefers
  `<trkpt>`.
- **Route resampling** ([svvideo/route.py](svvideo/route.py)) — geodesic
  (WGS84/pyproj) spacing; **each sample = one frame**, so
  `speed_kmh = spacing_m × fps × 3.6` ties "speed" to point spacing.
- **Panorama fetch** ([svvideo/fetch.py](svvideo/fetch.py)) — `streetlevel`
  `find_panorama`, snap each sample to the nearest pano, **dedupe** consecutive
  hits, async download, on‑disk cache by pano‑id+zoom.
- **Equirectangular → perspective** ([svvideo/projection.py](svvideo/projection.py))
  — via **equilib** (`equi2pers`), GPU‑accelerated with PyTorch.
- **Encoding** ([svvideo/video.py](svvideo/video.py)) — ffmpeg H.264.
- **CLI** ([make_video.py](make_video.py)).

**Key decision — the orientation convention.** The riskiest unknown was which
column of the equirectangular image points where. It was pinned empirically by
rendering and *viewing* test frames (the agent can read images): equilib `yaw=0`
shows the centre column, and the centre column points at `pano.heading`.

---

## 2 · The heading bug (and the real fix)

The first convention used `yaw = −pano_heading − H`, whose error grows with
`2 × pano_heading` — so it only looked "forward" near north/south headings and
stared at buildings everywhere else.

**Fix:** `yaw = wrap180(pano_heading − view_heading)`. Verified with a decisive
test — rendering several panoramas of *different* headings toward their GPS
travel bearing and checking which formula keeps the road centred for all of them
(`docs/images/05_heading_test.jpg`). This is the single most important
correctness fix in the project.

---

## 3 · Public README + packaging

Prepared for sharing: a detailed [README.md](README.md) with figures
(equirectangular input, the projection footprint, the compass overlay, the
before/after heading fix, result frames), plus
[requirements.txt](requirements.txt), [environment.yml](environment.yml), and
[.gitignore](.gitignore). Verification artifacts live under `work/_verify/`.

---

## 4 · Map overlay (`--show-map`)

Optional OpenStreetMap panel composited on each frame showing the route track
and a moving position marker, so a viewer always knows where the camera is
([svvideo/mapview.py](svvideo/mapview.py)). Tiles are fetched/cached directly
(no extra deps); the base map is drawn once and only the marker redraws.

---

## 5 · PyQt6 desktop app

A GUI ([app/](app/)) wrapping the pipeline: drag a GPX, preview the track,
tweak settings, and watch a **progress bar with render speed (frames/s) and
ETA**. A **splash screen** shows the logo, app name, version, author, quote, and
a donate link (all editable in [app/config.py](app/config.py)).

**Key decision — two environments.** The GUI (`cv-apps`) only needs PyQt6; the
renderer needs `streetlevel`/`equilib`/PyTorch (`ais`). So the app **shells out**
to the renderer as a subprocess and parses a new machine‑readable
`--progress-json` stream ([app/runner.py](app/runner.py)). A real bug surfaced:
ffmpeg wasn't found across envs → [svvideo/video.py](svvideo/video.py) now locates
ffmpeg next to the running interpreter.

---

## 6 · Long routes: batching + coverage‑gap safety

Rendering a 400 km route in one pass exhausts memory/disk. Added **`--batch-km`**:
each chunk is found → downloaded → rendered → encoded to a segment, then the
segments are concatenated (stream copy). Memory/frame‑disk stay bounded.
**`--cleanup-cache`** deletes a chunk's panos after use.

**Key fallback:** a chunk with no Street View coverage (tunnel, ferry, mountain
pass) is now **skipped** instead of aborting the whole job — the video just jumps
across the gap.

---

## 7 · Points of Interest (POIs)

The camera can **ease its gaze toward a point** while passing it, then ease back
([svvideo/poi.py](svvideo/poi.py)):

- **Look profile:** full look inside the circle (`radius_m`); a smooth ease‑in/out
  band just outside it (`transition_m`) so it's anticipated, never a snap.
- **Heading blend** uses vector interpolation (no 0/360 wrap jumps); pitch eases
  with the same weight (look up/down at the POI).
- **GUI:** click‑drag to place POIs on the map, a management panel
  ([app/poi_panel.py](app/poi_panel.py)), and a **three.js panorama viewer**
  ([app/pano_viewer.py](app/pano_viewer.py)) that loads the route panorama
  closest to the POI ([poi_preview.py](poi_preview.py)) so the pitch can be
  picked by eye.

---

## 8 · Camera rig + both directions

Mount a **rig of cameras "on the car"**, each with its own pan/tilt/fov/POI‑follow
— **one video per camera** in a single run (panos downloaded once, all cameras
render from them) ([svvideo/rig.py](svvideo/rig.py)). Great for capturing the
**facades on both sides** plus the forward view. Plus **direction**: forward /
backward / **both** (reversed drive).

- **GUI rig editor** ([app/rig_dialog.py](app/rig_dialog.py)) with per‑camera
  preview thumbnails from a route panorama ([rig_preview.py](rig_preview.py)).
- **Bug fixed:** duplicate camera names collided on the frames directory (the
  encode loop deleted one then re‑encoded an empty dir). The pipeline is now
  **index‑based** with deduped output filenames.

---

## 9 · 3D fly-over videos

A second video type: a **bird's‑eye fly‑over** over satellite imagery + 3D
terrain ([app/flyover.py](app/flyover.py)), built with **MapLibre GL (keyless)** —
ESRI World Imagery draped on free Terrarium elevation.

- **Drone chase camera** (behind + above, looking forward), replacing the first
  "static, world‑slides‑under‑a‑fixed‑point" version. It was then refined to glide
  along a **smoothed camera path** and look at a smoothed point ahead, with the
  whole camera track (position + bearing) **low‑pass filtered over the frames** so
  it orbits the route softly instead of mirroring every wiggle (Relive‑style;
  tunable via a **Path smoothness** control).
- **Growing track:** a green start marker and a bright trail that grows to the
  moving head, over a faint full‑route line.
- Frames are captured from the WebGL canvas (each waits for tiles) and encoded
  with ffmpeg; resolution is normalised independent of window size.

**App became multi‑mode:** Hyperlapse / Fly‑over as **tabs** sharing one loaded
route.

---

## 10 · One map engine + WebEngine that doesn't crash

QtWebEngine segfaulted at launch on the NVIDIA/conda stack. Root cause: setting
`AA_ShareOpenGLContexts`. Mirroring the proven `cv_app` setup fixed it — **import
QtWebEngine before `QApplication`** and **don't** set that attribute; enable WebGL
on the views; load JS from **local assets** (`app/assets/`).

The **Leaflet** POI map was replaced by a **MapLibre** map
([app/poi_map.py](app/poi_map.py)) so both tabs share one satellite engine. A
map‑tile bug was fixed along the way: `file://` pages need
`LocalContentCanAccessRemoteUrls` to fetch remote tiles. Later added **3D terrain**
to the POI map and a **⌖ Flat / North** reset button on both maps.

---

## 11 · KML support + whole‑map drop target

- **KML** in addition to GPX: a reader for `LineString` / `gx:Track` and a
  `read_track()` dispatcher used everywhere ([svvideo/gpx.py](svvideo/gpx.py)).
- The **whole map** is a drop target (no separate box) with an overlay hint that
  hides once a route loads.

---

## 12 · Draw‑a‑route tab (closing the loop)

Build a route from scratch ([app/route_draw.py](app/route_draw.py)):

- Click waypoints on OpenStreetMap; the path **snaps to roads** (centered on
  streets) via **OSRM** driving routing, and anchors are **relocated onto the
  track** (OSRM's snapped waypoint locations).
- **Search** a place (Nominatim) to jump there.
- **Draggable** waypoints; **click the line to insert** a point between two
  others (screen‑space nearest‑point detection with a hover "ghost" snapped onto
  the line); **right‑click a marker to delete**.
- **Pan with either mouse button**, with inertia (left = MapLibre's built‑in;
  right = custom velocity glide); a quick left click still adds a point.
- **Export GPX…** or feed the route straight into **→ Hyperlapse** / **→ Fly‑over**.

**Drag‑and‑drop on every tab:** map web views swallow drops, so a transient
**window‑level overlay** (raised via an app event filter on drag) catches the
file over any tab. A dropped GPX/KML also loads into the Draw tab as the line
plus a few **editable waypoints** (editing re‑snaps to roads).

---

## Architecture at a glance

```
svvideo/   rendering pipeline (env: ais — streetlevel, equilib, torch, ffmpeg)
  gpx.py route.py fetch.py projection.py poi.py rig.py mapview.py video.py pipeline.py
make_video.py · poi_preview.py · rig_preview.py     (CLI + GUI helper scripts)

app/       PyQt6 GUI (env: cv-apps — PyQt6 + QtWebEngine); shells out to the renderer
  main_window.py (tabs, drag-drop)  runner.py (subprocess + progress)  splash.py  config.py
  poi_map.py  poi_panel.py  pano_viewer.py  rig_dialog.py  flyover.py  route_draw.py
  assets/ (logo, maplibre, threejs)
```

Two video products (Street View **hyperlapse** and 3D **fly‑over**), three input
paths (drop a **GPX**/**KML**, or **draw** a road‑snapped route), and a consistent
MapLibre satellite/terrain map across the app.
