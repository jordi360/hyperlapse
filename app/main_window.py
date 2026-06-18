"""Main application window: drag a GPX file, preview the track on OpenStreetMap,
choose options, and render the hyperlapse with a live progress bar."""

from __future__ import annotations

import json
import math
import os
import sys

import subprocess
import tempfile

from PyQt6.QtCore import Qt, QUrl, QEvent, pyqtSignal
from PyQt6.QtGui import QAction, QDesktopServices
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSpinBox,
    QStackedLayout, QTabWidget, QVBoxLayout, QWidget)

_TRACK_EXTS = (".gpx", ".kml")


def _has_track_url(md) -> bool:
    return bool(md) and md.hasUrls() and any(
        u.toLocalFile().lower().endswith(_TRACK_EXTS) for u in md.urls())


class _DragOverlay(QWidget):
    """Transient full-window overlay shown while a GPX/KML is dragged over the
    app, so a drop is caught on any tab (the map web views otherwise eat it)."""
    fileDropped = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.hide()
        self.setStyleSheet("background: rgba(39,174,96,0.28);")
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl = QLabel("Drop a GPX / KML file to load the route")
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet("color:#fff;font:700 20px sans-serif;background:rgba(0,0,0,0.55);"
                          "border:3px dashed #fff;border-radius:14px;padding:26px 44px;")
        lay.addWidget(lbl)

    def dragEnterEvent(self, e):
        e.acceptProposedAction() if _has_track_url(e.mimeData()) else e.ignore()

    def dragMoveEvent(self, e):
        if _has_track_url(e.mimeData()):
            e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self.hide()

    def dropEvent(self, e):
        self.hide()
        for u in e.mimeData().urls():
            p = u.toLocalFile()
            if p.lower().endswith(_TRACK_EXTS):
                self.fileDropped.emit(p)
                break


class _DropOverlay(QWidget):
    """Transparent overlay over the map that accepts a dropped GPX/KML file."""
    fileDropped = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self._idle = "background: rgba(18,22,29,0.72);"
        self._hot = "background: rgba(39,174,96,0.30);"
        self.setStyleSheet(self._idle)
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label = QLabel("Drop a GPX or KML file here\nto load your route\n\n(or File ▸ Open)")
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label.setStyleSheet(
            "color:#fff;font:600 17px sans-serif;background:transparent;"
            "border:2px dashed rgba(255,255,255,0.6);border-radius:12px;padding:28px 40px;")
        lay.addWidget(self.label)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and any(
                u.toLocalFile().lower().endswith(_TRACK_EXTS) for u in e.mimeData().urls()):
            self.setStyleSheet(self._hot)
            e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self.setStyleSheet(self._idle)

    def dropEvent(self, e):
        self.setStyleSheet(self._idle)
        for u in e.mimeData().urls():
            p = u.toLocalFile()
            if p.lower().endswith(_TRACK_EXTS):
                self.fileDropped.emit(p)
                break

# svvideo.gpx / svvideo.poi are dependency-light, safe to import in the GUI env.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from svvideo import gpx as gpxmod  # noqa: E402
from svvideo import poi as poimod  # noqa: E402

from . import config  # noqa: E402
from .runner import PipelineRunner  # noqa: E402
from .poi_map import PoiMapView  # noqa: E402
from .poi_panel import PoiPanel  # noqa: E402
from .pano_viewer import PanoViewerDialog  # noqa: E402


def _haversine_km(track):
    R = 6371.0088
    total = 0.0
    for (a1, o1), (a2, o2) in zip(track, track[1:]):
        dlat = math.radians(a2 - a1)
        dlon = math.radians(o2 - o1)
        s = (math.sin(dlat / 2) ** 2
             + math.cos(math.radians(a1)) * math.cos(math.radians(a2)) * math.sin(dlon / 2) ** 2)
        total += 2 * R * math.asin(math.sqrt(s))
    return total


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{config.APP_NAME} — Street View Hyperlapse")
        self.resize(1100, 740)
        self.setMinimumSize(820, 480)   # keep it freely resizable (not just maximize)
        self.setAcceptDrops(True)

        self.gpx_path = None
        self.track = None
        self.rig_cameras = []        # [] = single forward camera
        self.rig_direction = "forward"
        self.runner = PipelineRunner(self)
        self._build_ui()
        self._build_menu()
        self._wire_runner()

        # Catch GPX/KML drops over ANY tab (map web views swallow drops, so we
        # raise a transient overlay on drag, detected via an app-wide filter).
        self._drag_overlay = _DragOverlay(self)
        self._drag_overlay.fileDropped.connect(self._load_gpx)
        app = QApplication.instance()
        if app:
            app.installEventFilter(self)

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t in (QEvent.Type.DragEnter, QEvent.Type.DragMove):
            md = ev.mimeData() if hasattr(ev, "mimeData") else None
            if _has_track_url(md) and not self._drag_overlay.isVisible():
                self._drag_overlay.setGeometry(self.centralWidget().geometry())
                self._drag_overlay.show()
                self._drag_overlay.raise_()
        return super().eventFilter(obj, ev)

    # -- UI ----------------------------------------------------------------
    def _build_ui(self):
        # The whole hyperlapse UI is one tab; the fly-over is a second tab.
        hyper = QWidget()
        root = QHBoxLayout(hyper)
        self._hyper_tab = hyper

        # Left: the map fills the area; a drop overlay sits on top until a route
        # is loaded (the whole map is the drop target — no separate box).
        left = QVBoxLayout()
        self.map_view = PoiMapView()
        self.map_view.poiCreated.connect(self._on_poi_created)
        self.map_view.poiSelected.connect(self._on_poi_selected)

        mapwrap = QWidget()
        mapwrap.setMinimumSize(320, 320)
        stack = QStackedLayout(mapwrap)
        stack.setStackingMode(QStackedLayout.StackingMode.StackAll)
        stack.addWidget(self.map_view)
        self.drop_overlay = _DropOverlay()
        self.drop_overlay.fileDropped.connect(self._load_gpx)
        stack.addWidget(self.drop_overlay)
        stack.setCurrentWidget(self.drop_overlay)
        left.addWidget(mapwrap, 1)

        self.info = QLabel("No route loaded.")
        self.info.setStyleSheet("color:#555;")
        left.addWidget(self.info)
        root.addLayout(left, 3)

        # Right: settings + POI panel inside a scroll area (so a small window
        # can still reach everything), with the Run/progress controls pinned below.
        right = QVBoxLayout()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        iv = QVBoxLayout(inner)
        iv.setContentsMargins(0, 0, 0, 0)
        iv.addWidget(self._options_panel())
        self.poi_panel = PoiPanel()
        self.poi_panel.poisChanged.connect(self._on_pois_changed)
        self.poi_panel.previewRequested.connect(self._on_preview_poi)
        iv.addWidget(self.poi_panel)
        iv.addStretch(0)
        scroll.setWidget(inner)
        scroll.setMinimumWidth(380)
        right.addWidget(scroll, 1)
        right.addWidget(self._progress_panel())
        root.addLayout(right, 2)

        # Tabs: Draw route, Hyperlapse, 3D fly-over — all share the loaded route.
        from .flyover import FlyoverWidget
        from .route_draw import RouteDrawWidget
        self.flyover = FlyoverWidget()
        self.route_draw = RouteDrawWidget()
        self.route_draw.useRoute.connect(self._use_drawn_route)
        self.tabs = QTabWidget()
        self.tabs.addTab(hyper, "Hyperlapse")
        self.tabs.addTab(self.flyover, "Fly-over (3D)")
        self.tabs.addTab(self.route_draw, "Draw route")
        self.setCentralWidget(self.tabs)

    def _use_drawn_route(self, track, target):
        self.set_track_coords(track, "drawn_route")
        self.tabs.setCurrentIndex(1 if target == "flyover" else 0)

    def _options_panel(self) -> QWidget:
        box = QGroupBox("Settings")
        form = QFormLayout(box)

        # output
        out_row = QHBoxLayout()
        self.out_edit = QLineEdit(os.path.join(os.path.expanduser("~"), "hyperlapse.mp4"))
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_out)
        out_row.addWidget(self.out_edit)
        out_row.addWidget(browse)
        out_w = QWidget(); out_w.setLayout(out_row)
        form.addRow("Output:", out_w)

        self.spacing = QDoubleSpinBox()
        self.spacing.setRange(1, 200); self.spacing.setValue(10); self.spacing.setSuffix(" m")
        self.spacing.valueChanged.connect(self._update_speed)
        form.addRow("Spacing (per frame):", self.spacing)

        self.fps = QSpinBox(); self.fps.setRange(1, 60); self.fps.setValue(30)
        self.fps.valueChanged.connect(self._update_speed)
        form.addRow("FPS:", self.fps)

        self.speed_lbl = QLabel()
        form.addRow("Apparent speed:", self.speed_lbl)

        self.start_km = QDoubleSpinBox(); self.start_km.setRange(0, 100000); self.start_km.setSuffix(" km")
        form.addRow("Start at:", self.start_km)
        self.length_km = QDoubleSpinBox(); self.length_km.setRange(0, 100000)
        self.length_km.setSpecialValueText("whole route"); self.length_km.setSuffix(" km")
        form.addRow("Length (0 = all):", self.length_km)

        self.device = QComboBox(); self.device.addItems(["cuda", "cpu"])
        form.addRow("Device:", self.device)

        # advanced (collapsible)
        adv = QGroupBox("Advanced"); adv.setCheckable(True); adv.setChecked(False)
        af = QFormLayout(adv)
        self.zoom = QSpinBox(); self.zoom.setRange(0, 5); self.zoom.setValue(3)
        af.addRow("Pano zoom (0-5):", self.zoom)
        wh = QHBoxLayout()
        self.width = QSpinBox(); self.width.setRange(160, 7680); self.width.setValue(1280)
        self.height = QSpinBox(); self.height.setRange(120, 4320); self.height.setValue(720)
        wh.addWidget(self.width); wh.addWidget(QLabel("×")); wh.addWidget(self.height)
        wh_w = QWidget(); wh_w.setLayout(wh)
        af.addRow("Frame size:", wh_w)
        self.fov = QSpinBox(); self.fov.setRange(30, 140); self.fov.setValue(100)
        af.addRow("Field of view:", self.fov)
        self.pitch = QSpinBox(); self.pitch.setRange(-30, 30); self.pitch.setValue(6)
        af.addRow("Pitch (down):", self.pitch)
        self.heading = QComboBox(); self.heading.addItems(["drive", "fixed", "north"])
        af.addRow("Heading mode:", self.heading)
        self.smooth = QSpinBox(); self.smooth.setRange(1, 31); self.smooth.setValue(5)
        af.addRow("Heading smoothing:", self.smooth)
        self.batch_km = QSpinBox(); self.batch_km.setRange(0, 1000); self.batch_km.setValue(0)
        self.batch_km.setSpecialValueText("off"); self.batch_km.setSuffix(" km")
        af.addRow("Batch size (long routes):", self.batch_km)
        self.cleanup = QCheckBox("delete downloaded panos after each batch")
        af.addRow("Save disk:", self.cleanup)
        form.addRow(adv)

        # map overlay
        self.map_group = QGroupBox("Map overlay"); self.map_group.setCheckable(True)
        self.map_group.setChecked(False)
        mf = QFormLayout(self.map_group)
        self.map_pos = QComboBox(); self.map_pos.addItems(["bottom", "top"])
        mf.addRow("Position:", self.map_pos)
        self.map_align = QComboBox(); self.map_align.addItems(["right", "left", "center"])
        mf.addRow("Align:", self.map_align)
        mwh = QHBoxLayout()
        self.map_w = QSpinBox(); self.map_w.setRange(120, 1920); self.map_w.setValue(380)
        self.map_h = QSpinBox(); self.map_h.setRange(120, 1080); self.map_h.setValue(300)
        mwh.addWidget(self.map_w); mwh.addWidget(QLabel("×")); mwh.addWidget(self.map_h)
        mwh_w = QWidget(); mwh_w.setLayout(mwh)
        mf.addRow("Panel size:", mwh_w)
        form.addRow(self.map_group)

        rig_row = QHBoxLayout()
        self.rig_btn = QPushButton("Camera rig…"); self.rig_btn.clicked.connect(self._open_rig)
        self.rig_lbl = QLabel("1 camera · forward"); self.rig_lbl.setStyleSheet("color:#888;")
        rig_row.addWidget(self.rig_btn); rig_row.addWidget(self.rig_lbl, 1)
        rig_w = QWidget(); rig_w.setLayout(rig_row)
        form.addRow("Rig:", rig_w)

        self._update_speed()
        return box

    def _open_rig(self):
        from .rig_dialog import RigDialog
        dlg = RigDialog(self.gpx_path, self.rig_cameras, self.rig_direction, self)
        if dlg.exec():
            self.rig_cameras, self.rig_direction = dlg.result_rig()
            n = len(self.rig_cameras)
            self.rig_lbl.setText(f"{n} camera{'s' if n != 1 else ''} · {self.rig_direction}")

    def _progress_panel(self) -> QWidget:
        box = QFrame()
        v = QVBoxLayout(box)
        btns = QHBoxLayout()
        self.run_btn = QPushButton("▶  Create hyperlapse")
        self.run_btn.setStyleSheet("font-weight:bold;padding:8px;")
        self.run_btn.clicked.connect(self._run)
        self.run_btn.setEnabled(False)
        self.cancel_btn = QPushButton("Cancel"); self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.runner.stop)
        btns.addWidget(self.run_btn); btns.addWidget(self.cancel_btn)
        v.addLayout(btns)

        self.bar = QProgressBar(); self.bar.setRange(0, 100)
        v.addWidget(self.bar)
        stat = QHBoxLayout()
        self.phase_lbl = QLabel("Idle")
        self.eta_lbl = QLabel("")
        self.eta_lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
        stat.addWidget(self.phase_lbl); stat.addWidget(self.eta_lbl)
        v.addLayout(stat)

        self.logbox = QPlainTextEdit(); self.logbox.setReadOnly(True)
        self.logbox.setMaximumBlockCount(500)
        self.logbox.setStyleSheet("font-family:monospace;font-size:11px;")
        self.logbox.setMinimumHeight(70)
        self.logbox.setMaximumHeight(160)
        v.addWidget(self.logbox)
        return box

    def _build_menu(self):
        m = self.menuBar().addMenu("&File")
        a = QAction("&Open GPX…", self); a.triggered.connect(self._open_dialog)
        m.addAction(a)
        m.addSeparator()
        q = QAction("E&xit", self); q.triggered.connect(self.close); m.addAction(q)
        h = self.menuBar().addMenu("&Help")
        about = QAction("&About", self); about.triggered.connect(self._about)
        h.addAction(about)
        donate = QAction("♥ Donate", self)
        donate.triggered.connect(lambda: QDesktopServices.openUrl(QUrl(config.DONATE_URL)))
        h.addAction(donate)

    # -- behaviour ---------------------------------------------------------
    def _update_speed(self):
        kmh = self.spacing.value() * self.fps.value() * 3.6
        warn = "  ⚠ finer than coverage" if self.spacing.value() < 3 else ""
        self.speed_lbl.setText(f"≈ {kmh:,.0f} km/h{warn}")

    def _browse_out(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save video as", self.out_edit.text(),
                                              "MP4 video (*.mp4)")
        if path:
            self.out_edit.setText(path)

    def _open_dialog(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open route", "", "Routes (*.gpx *.kml);;GPX (*.gpx);;KML (*.kml)")
        if path:
            self._load_gpx(path)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and any(u.toLocalFile().lower().endswith(_TRACK_EXTS)
                                          for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            p = u.toLocalFile()
            if p.lower().endswith(_TRACK_EXTS):
                self._load_gpx(p)
                break

    def _load_gpx(self, path):
        try:
            track = gpxmod.to_latlon(gpxmod.read_track(path))
        except Exception as ex:
            QMessageBox.critical(self, "Route error", f"Could not read route:\n{ex}")
            return
        self._apply_track(track, path, os.path.splitext(os.path.basename(path))[0],
                          update_draw=True)

    def set_track_coords(self, track, label="drawn_route"):
        """Adopt an in-memory route (e.g. from the Draw tab): write it to a GPX
        the renderer can read, and load it like a dropped file."""
        path = os.path.join(config.REPO_ROOT, "work", "drawn_route.gpx")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        gpxmod.write_gpx(track, path, name=label)
        self._apply_track(track, path, label, update_draw=False)

    def _apply_track(self, track, path, label, update_draw=True):
        self.gpx_path = path
        self.track = track
        km = _haversine_km(track)
        self.info.setText(f"{label} — {len(track):,} points, {km:,.1f} km")
        self.drop_overlay.hide()
        home = os.path.expanduser("~")
        self.out_edit.setText(os.path.join(home, f"{label}_hyperlapse.mp4"))
        self.map_view.set_route(track)
        self.flyover.set_track(track, os.path.join(home, f"{label}_flyover.mp4"))
        if update_draw:
            self.route_draw.load_track(track)
        self.run_btn.setEnabled(True)

    # -- POIs --------------------------------------------------------------
    def _on_poi_created(self, lat, lon, radius):
        self.poi_panel.add_poi(lat, lon, radius)

    def _on_poi_selected(self, idx):
        self.poi_panel.list.setCurrentRow(idx)

    def _on_pois_changed(self):
        self.map_view.set_pois(self.poi_panel.pois)

    def _on_preview_poi(self, idx):
        if not self.gpx_path or not (0 <= idx < len(self.poi_panel.pois)):
            return
        p = self.poi_panel.pois[idx]
        tmpdir = tempfile.mkdtemp(prefix="poi_preview_")
        img = os.path.join(tmpdir, "pano.jpg")
        meta = os.path.join(tmpdir, "meta.json")
        cmd = [config.ais_python(), os.path.join(config.REPO_ROOT, "poi_preview.py"),
               "--gpx", self.gpx_path, "--lat", str(p.lat), "--lon", str(p.lon),
               "--out", img, "--meta", meta, "--zoom", "3"]
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            r = subprocess.run(cmd, cwd=config.REPO_ROOT, capture_output=True,
                               text=True, timeout=120)
        except Exception as ex:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Preview failed", str(ex))
            return
        QApplication.restoreOverrideCursor()
        if not os.path.exists(meta):
            QMessageBox.warning(self, "Preview failed",
                                r.stderr[-500:] if r else "no metadata produced")
            return
        with open(meta) as f:
            m = json.load(f)
        if not m.get("found"):
            QMessageBox.information(self, "No panorama",
                                    "No Street View panorama found near this POI.")
            return
        dlg = PanoViewerDialog(m["image"], m["heading_deg"], m["bearing_deg"],
                               p.pitch_deg, self)
        if dlg.exec():
            self.poi_panel.set_pitch(dlg.result_pitch())

    def _write_pois_json(self):
        if not self.poi_panel.pois:
            return None
        path = os.path.join(config.REPO_ROOT, "work", "gui_pois.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        poimod.save_pois(self.poi_panel.pois, path)
        return path

    def _collect_opts(self) -> dict:
        opts = {
            "spacing": self.spacing.value(),
            "fps": self.fps.value(),
            "device": self.device.currentText(),
            "zoom": self.zoom.value(),
            "width": self.width.value(),
            "height": self.height.value(),
            "fov": self.fov.value(),
            "pitch": self.pitch.value(),
            "heading_mode": self.heading.currentText(),
            "smooth": self.smooth.value(),
        }
        if self.start_km.value() > 0:
            opts["start_km"] = self.start_km.value()
        if self.length_km.value() > 0:
            opts["length_km"] = self.length_km.value()
        if self.batch_km.value() > 0:
            opts["batch_km"] = self.batch_km.value()
        if self.cleanup.isChecked():
            opts["cleanup_cache"] = True
        if self.map_group.isChecked():
            opts.update({
                "show_map": True,
                "map_position": self.map_pos.currentText(),
                "map_align": self.map_align.currentText(),
                "map_width": self.map_w.value(),
                "map_height": self.map_h.value(),
            })
        pois_path = self._write_pois_json()
        if pois_path:
            opts["pois"] = pois_path
        if self.rig_direction != "forward":
            opts["direction"] = self.rig_direction
        if len(self.rig_cameras) > 1:
            from svvideo import rig as rigmod
            path = os.path.join(config.REPO_ROOT, "work", "gui_rig.json")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            rigmod.save_rig(self.rig_cameras, path)
            opts["rig"] = path
        return opts

    def _run(self):
        if not self.gpx_path:
            return
        out = self.out_edit.text().strip()
        if not out:
            QMessageBox.warning(self, "Output", "Choose an output file.")
            return
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        self._set_running(True)
        self.logbox.clear()
        self.bar.setValue(0)
        self.runner.start(self.gpx_path, out, self._collect_opts())

    def _set_running(self, running: bool):
        self.run_btn.setEnabled(not running and self.gpx_path is not None)
        self.cancel_btn.setEnabled(running)
        for w in (self.spacing, self.fps, self.device, self.start_km, self.length_km):
            w.setEnabled(not running)

    def closeEvent(self, e):
        self.runner.stop()
        super().closeEvent(e)

    def _wire_runner(self):
        self.runner.phaseChanged.connect(self.phase_lbl.setText)
        self.runner.progress.connect(self.bar.setValue)
        self.runner.renderStats.connect(self._on_stats)
        self.runner.log.connect(self._append_log)
        self.runner.finished.connect(self._on_finished)
        self.runner.failed.connect(self._on_failed)

    def _on_stats(self, fps, eta):
        m, s = divmod(int(eta), 60)
        parts = []
        if fps > 0:
            parts.append(f"{fps:.1f} frames/s")
        if eta > 0:
            parts.append(f"ETA {m:d}:{s:02d}")
        self.eta_lbl.setText("   •   ".join(parts))

    def _append_log(self, line):
        self.logbox.appendPlainText(line)

    def _on_finished(self, payload):
        self._set_running(False)
        self.phase_lbl.setText("Done ✓")
        self.eta_lbl.setText("")
        out = payload.get("out", self.out_edit.text())
        msg = QMessageBox(self)
        msg.setWindowTitle("Hyperlapse ready")
        msg.setText(f"Saved {payload.get('frames','?')} frames "
                    f"({payload.get('duration_s',0):.1f}s, {payload.get('km','?')} km)\n\n{out}")
        open_btn = msg.addButton("Open folder", QMessageBox.ButtonRole.AcceptRole)
        msg.addButton("Close", QMessageBox.ButtonRole.RejectRole)
        msg.exec()
        if msg.clickedButton() == open_btn:
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(os.path.abspath(out))))

    def _on_failed(self, why):
        self._set_running(False)
        self.phase_lbl.setText("Failed ✗")
        QMessageBox.critical(self, "Render failed", why)

    def _about(self):
        QMessageBox.about(
            self, f"About {config.APP_NAME}",
            f"<b>{config.APP_NAME}</b> v{config.VERSION}<br>"
            f"by {config.AUTHOR}<br><br><i>“{config.QUOTE}”</i><br><br>"
            f'<a href="{config.PROJECT_URL}">Project</a> &nbsp; '
            f'<a href="{config.DONATE_URL}">♥ Donate</a>')
