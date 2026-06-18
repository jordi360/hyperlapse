"""Camera-rig editor: add/edit cameras (pan/tilt/fov/follow-POIs/map), preview
each camera's view from a panorama on the track, and pick the travel direction(s).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QPushButton, QScrollArea, QSlider, QVBoxLayout, QWidget)

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from svvideo import rig as rigmod  # noqa: E402

from . import config  # noqa: E402


class RigDialog(QDialog):
    def __init__(self, gpx_path, cameras=None, direction="forward", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Camera rig")
        self.resize(900, 560)
        self.gpx_path = gpx_path
        self.cameras = [rigmod.from_dict(rigmod.to_dict(c)) for c in (cameras or [])] \
            or [rigmod.Camera(name="forward")]
        self._loading = False
        self._build()
        self._refresh_list(0)
        self.dir_combo.setCurrentText(direction)

    def _build(self):
        root = QHBoxLayout()

        # left: camera list + editor
        left = QVBoxLayout()
        left.addWidget(QLabel("Cameras (one video each):"))
        self.list = QListWidget(); self.list.currentRowChanged.connect(self._on_select)
        left.addWidget(self.list, 1)
        row = QHBoxLayout()
        add = QPushButton("Add"); add.clicked.connect(self._add)
        dele = QPushButton("Delete"); dele.clicked.connect(self._delete)
        row.addWidget(add); row.addWidget(dele)
        left.addLayout(row)

        edit = QGroupBox("Selected camera"); f = QFormLayout(edit)
        self.name = QLineEdit(); self.name.editingFinished.connect(self._apply)
        f.addRow("Name:", self.name)
        self.pan = QDoubleSpinBox(); self.pan.setRange(-180, 180); self.pan.setSuffix("°")
        self.pan.valueChanged.connect(self._apply)
        f.addRow("Pan (0=fwd, +right):", self.pan)
        self.tilt = QDoubleSpinBox(); self.tilt.setRange(-45, 45); self.tilt.setSuffix("°")
        self.tilt.valueChanged.connect(self._apply)
        f.addRow("Tilt (− up / + down):", self.tilt)
        self.fov = QDoubleSpinBox(); self.fov.setRange(0, 140); self.fov.setSpecialValueText("default")
        self.fov.valueChanged.connect(self._apply)
        f.addRow("FOV (0=default):", self.fov)
        self.follow = QCheckBox("turn toward POIs"); self.follow.toggled.connect(self._apply)
        f.addRow("POIs:", self.follow)
        self.showmap = QComboBox(); self.showmap.addItems(["default", "on", "off"])
        self.showmap.currentIndexChanged.connect(self._apply)
        f.addRow("Map overlay:", self.showmap)
        left.addWidget(edit)

        self.dir_combo = QComboBox(); self.dir_combo.addItems(["forward", "backward", "both"])
        drow = QHBoxLayout(); drow.addWidget(QLabel("Direction:")); drow.addWidget(self.dir_combo)
        left.addLayout(drow)
        root.addLayout(left, 0)

        # right: preview
        right = QVBoxLayout()
        prow = QHBoxLayout()
        prow.addWidget(QLabel("Preview at"))
        self.pos = QSlider(Qt.Orientation.Horizontal); self.pos.setRange(0, 100); self.pos.setValue(50)
        self.poslbl = QLabel("50%"); self.pos.valueChanged.connect(lambda v: self.poslbl.setText(f"{v}%"))
        prow.addWidget(self.pos, 1); prow.addWidget(self.poslbl)
        self.prev_btn = QPushButton("Preview from track"); self.prev_btn.clicked.connect(self._preview)
        prow.addWidget(self.prev_btn)
        right.addLayout(prow)
        self.scroll = QScrollArea(); self.scroll.setWidgetResizable(True)
        self.thumbs = QWidget(); self.thumbs_l = QVBoxLayout(self.thumbs)
        self.scroll.setWidget(self.thumbs)
        right.addWidget(self.scroll, 1)
        self.status = QLabel("Add cameras, then preview from a point on the route.")
        self.status.setStyleSheet("color:#888;"); right.addWidget(self.status)
        root.addLayout(right, 1)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        cont = QWidget(); cont.setLayout(root)
        outer = QVBoxLayout(self)        # dialog's own layout
        outer.addWidget(cont, 1)
        outer.addWidget(bb)

    # -- list/data ---------------------------------------------------------
    def _label(self, i, c):
        extras = []
        if not c.follow_pois:
            extras.append("no-POI")
        return f"{i+1}. {c.name}  pan {c.pan_deg:+.0f}° tilt {c.tilt_deg:+.0f}°" + (
            "  [" + ",".join(extras) + "]" if extras else "")

    def _refresh_list(self, keep=None):
        self._loading = True
        self.list.clear()
        for i, c in enumerate(self.cameras):
            self.list.addItem(self._label(i, c))
        self._loading = False
        if keep is not None and 0 <= keep < len(self.cameras):
            self.list.setCurrentRow(keep)

    def _on_select(self, row):
        if row < 0 or row >= len(self.cameras):
            return
        c = self.cameras[row]
        self._loading = True
        self.name.setText(c.name)
        self.pan.setValue(c.pan_deg); self.tilt.setValue(c.tilt_deg)
        self.fov.setValue(c.fov_x or 0)
        self.follow.setChecked(c.follow_pois)
        self.showmap.setCurrentText("default" if c.show_map is None else ("on" if c.show_map else "off"))
        self._loading = False

    def _apply(self):
        if self._loading:
            return
        row = self.list.currentRow()
        if row < 0 or row >= len(self.cameras):
            return
        c = self.cameras[row]
        c.name = self.name.text() or f"cam{row+1}"
        c.pan_deg = self.pan.value(); c.tilt_deg = self.tilt.value()
        c.fov_x = None if self.fov.value() == 0 else self.fov.value()
        c.follow_pois = self.follow.isChecked()
        c.show_map = {"default": None, "on": True, "off": False}[self.showmap.currentText()]
        self.list.item(row).setText(self._label(row, c))

    def _add(self):
        existing = {c.name for c in self.cameras}
        k = len(self.cameras) + 1
        while f"cam{k}" in existing:          # avoid colliding names after deletes
            k += 1
        self.cameras.append(rigmod.Camera(name=f"cam{k}", pan_deg=90.0, follow_pois=False))
        self._refresh_list(keep=len(self.cameras) - 1)

    def _delete(self):
        row = self.list.currentRow()
        if 0 <= row < len(self.cameras) and len(self.cameras) > 1:
            del self.cameras[row]
            self._refresh_list(keep=min(row, len(self.cameras) - 1))

    # -- preview -----------------------------------------------------------
    def _preview(self):
        if not self.gpx_path:
            self.status.setText("Load a GPX route first.")
            return
        tmp = tempfile.mkdtemp(prefix="rigprev_")
        rigjson = os.path.join(tmp, "rig.json")
        rigmod.save_rig(self.cameras, rigjson)
        meta = os.path.join(tmp, "meta.json")
        cmd = [config.ais_python(), os.path.join(config.REPO_ROOT, "rig_preview.py"),
               "--gpx", self.gpx_path, "--rig", rigjson, "--frac", str(self.pos.value() / 100.0),
               "--out-dir", tmp, "--meta", meta, "--zoom", "3"]
        self.status.setText("Downloading panorama…")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            subprocess.run(cmd, cwd=config.REPO_ROOT, capture_output=True, text=True, timeout=120)
        finally:
            QApplication.restoreOverrideCursor()
        if not os.path.exists(meta):
            self.status.setText("Preview failed (no panorama).")
            return
        m = json.load(open(meta))
        if not m.get("found"):
            self.status.setText("No panorama found near that point — move the slider.")
            return
        self._show_thumbs(m)

    def _show_thumbs(self, m):
        while self.thumbs_l.count():
            w = self.thumbs_l.takeAt(0).widget()
            if w:
                w.deleteLater()
        for cam in m["cameras"]:
            lbl = QLabel(f"{cam['name']}  (pan {cam['pan_deg']:+.0f}°, tilt {cam['tilt_deg']:+.0f}°)")
            lbl.setStyleSheet("font-weight:600;")
            self.thumbs_l.addWidget(lbl)
            img = QLabel()
            if os.path.exists(cam["file"]):
                img.setPixmap(QPixmap(cam["file"]))
            self.thumbs_l.addWidget(img)
        self.thumbs_l.addStretch(1)
        self.status.setText(f"Travel heading {m['travel_deg']:.0f}° — previews from the route.")

    def result_rig(self):
        return list(self.cameras), self.dir_combo.currentText()
