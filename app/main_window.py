"""Main application window: drag a GPX file, preview the track on OpenStreetMap,
choose options, and render the hyperlapse with a live progress bar."""

from __future__ import annotations

import json
import math
import os
import sys

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QAction, QDesktopServices, QImage, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QFrame,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QSpinBox, QVBoxLayout, QWidget)

# svvideo.gpx is stdlib-only, safe to import in the GUI environment.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from svvideo import gpx as gpxmod  # noqa: E402

from . import config  # noqa: E402
from .runner import PipelineRunner  # noqa: E402

# Interactive Leaflet preview uses QtWebEngine (Chromium). On some GPU/driver
# combinations its GPU process segfaults at launch, so it is OFF by default and
# we use a static OpenStreetMap render instead. Opt in with SV_GUI_WEBMAP=1.
_WEB_ENABLED = os.environ.get("SV_GUI_WEBMAP", "0") == "1"
if _WEB_ENABLED:
    try:
        from PyQt6.QtWebEngineWidgets import QWebEngineView
        _HAS_WEB = True
    except Exception:
        _HAS_WEB = False
else:
    _HAS_WEB = False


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


def _leaflet_html(track):
    step = max(1, len(track) // 1500)
    pts = track[::step]
    if pts[-1] != track[-1]:
        pts.append(track[-1])
    coords = json.dumps([[la, lo] for la, lo in pts])
    start = json.dumps(list(track[0]))
    end = json.dumps(list(track[-1]))
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<style>html,body,#map{{height:100%;margin:0;background:#222}}</style></head>
<body><div id="map"></div><script>
var map=L.map('map');
L.tileLayer('https://tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png',
  {{maxZoom:19, attribution:'© OpenStreetMap contributors'}}).addTo(map);
var line=L.polyline({coords},{{color:'#dc1e1e',weight:4}}).addTo(map);
L.circleMarker({start},{{radius:6,color:'#fff',fillColor:'#27ae60',fillOpacity:1}})
  .addTo(map).bindTooltip('Start');
L.circleMarker({end},{{radius:6,color:'#fff',fillColor:'#c0392b',fillOpacity:1}})
  .addTo(map).bindTooltip('End');
map.fitBounds(line.getBounds(),{{padding:[20,20]}});
</script></body></html>"""


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{config.APP_NAME} — Street View Hyperlapse")
        self.resize(1040, 720)
        self.setAcceptDrops(True)

        self.gpx_path = None
        self.track = None
        self.runner = PipelineRunner(self)
        self._build_ui()
        self._build_menu()
        self._wire_runner()

    # -- UI ----------------------------------------------------------------
    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)

        # Left: map preview + drop hint
        left = QVBoxLayout()
        self.drop_hint = QLabel("⬇  Drag a .gpx file here  (or File ▸ Open)")
        self.drop_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.drop_hint.setStyleSheet(
            "padding:10px;border:2px dashed #88a;border-radius:8px;color:#88a;")
        left.addWidget(self.drop_hint)

        self._web_ok = False
        if _HAS_WEB:
            try:
                self.map_view = QWebEngineView()
                self.map_view.setHtml("<body style='background:#222'></body>")
                self._web_ok = True
            except Exception:
                self.map_view = None
        if not self._web_ok:
            self.map_view = QLabel("Drop a .gpx file to preview the route")
            self.map_view.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.map_view.setStyleSheet("background:#222;color:#888;")
        self.map_view.setMinimumSize(520, 520)
        left.addWidget(self.map_view, 1)

        self.info = QLabel("No route loaded.")
        self.info.setStyleSheet("color:#555;")
        left.addWidget(self.info)
        root.addLayout(left, 3)

        # Right: options + progress
        right = QVBoxLayout()
        right.addWidget(self._options_panel())
        right.addStretch(1)
        right.addWidget(self._progress_panel())
        root.addLayout(right, 2)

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

        self._update_speed()
        return box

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
        self.logbox.setMinimumHeight(150)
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
        path, _ = QFileDialog.getOpenFileName(self, "Open GPX", "", "GPX files (*.gpx)")
        if path:
            self._load_gpx(path)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and any(u.toLocalFile().lower().endswith(".gpx")
                                          for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            p = u.toLocalFile()
            if p.lower().endswith(".gpx"):
                self._load_gpx(p)
                break

    def _load_gpx(self, path):
        try:
            track = gpxmod.to_latlon(gpxmod.read_gpx(path))
        except Exception as ex:
            QMessageBox.critical(self, "GPX error", f"Could not read GPX:\n{ex}")
            return
        self.gpx_path = path
        self.track = track
        km = _haversine_km(track)
        self.info.setText(f"{os.path.basename(path)} — {len(track):,} points, {km:,.1f} km")
        self.drop_hint.setText(f"✓ {os.path.basename(path)} loaded")
        base = os.path.splitext(os.path.basename(path))[0]
        self.out_edit.setText(os.path.join(os.path.expanduser("~"), f"{base}_hyperlapse.mp4"))
        if self._web_ok:
            self.map_view.setHtml(_leaflet_html(track))
        else:
            self._render_static_map(track)
        self.run_btn.setEnabled(True)

    def _render_static_map(self, track):
        """Render the route on OpenStreetMap to the preview label (no WebEngine)."""
        try:
            from svvideo.mapview import MapPanel, MapStyle
            w = max(360, self.map_view.width())
            h = max(360, self.map_view.height())
            self.map_view.setText("Loading map…")
            panel = MapPanel(track, w, h, style=MapStyle(border_width=0),
                             cache_dir=os.path.join(config.REPO_ROOT, "cache", "tiles"))
            img = panel.preview().convert("RGB")
            qimg = QImage(img.tobytes(), img.width, img.height,
                          img.width * 3, QImage.Format.Format_RGB888)
            self.map_view.setPixmap(QPixmap.fromImage(qimg))
            self.map_view.setScaledContents(False)
        except Exception as ex:
            self.map_view.setText(f"Map preview unavailable:\n{ex}")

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
