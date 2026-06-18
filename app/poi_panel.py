"""Panel for managing Points of Interest: list, edit (radius/pitch/transition/
name), delete, and request a panorama preview to choose the pitch."""

from __future__ import annotations

import os
import sys

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QPushButton, QVBoxLayout, QWidget)

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from svvideo import poi as poimod  # noqa: E402


class PoiPanel(QWidget):
    poisChanged = pyqtSignal()          # list mutated (add/edit/delete)
    selectionChanged = pyqtSignal(int)  # selected index (-1 = none)
    previewRequested = pyqtSignal(int)  # open panorama viewer for this POI

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pois = []
        self._loading = False
        self._build()

    def _build(self):
        box = QGroupBox("Points of interest")
        v = QVBoxLayout(box)

        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._on_select)
        v.addWidget(self.list, 1)

        edit = QGroupBox("Selected POI")
        f = QFormLayout(edit)
        self.name = QLineEdit(); self.name.editingFinished.connect(self._apply)
        f.addRow("Name:", self.name)
        self.radius = QDoubleSpinBox(); self.radius.setRange(1, 5000); self.radius.setSuffix(" m")
        self.radius.valueChanged.connect(self._apply)
        f.addRow("Radius:", self.radius)
        self.transition = QDoubleSpinBox(); self.transition.setRange(0, 5000)
        self.transition.setSpecialValueText("auto"); self.transition.setSuffix(" m")
        self.transition.valueChanged.connect(self._apply)
        f.addRow("Ease band:", self.transition)
        self.pitch = QDoubleSpinBox(); self.pitch.setRange(-45, 45); self.pitch.setSuffix("°")
        self.pitch.valueChanged.connect(self._apply)
        f.addRow("Pitch (− up / + down):", self.pitch)

        btns = QHBoxLayout()
        self.preview_btn = QPushButton("Preview pano / set pitch…")
        self.preview_btn.clicked.connect(self._preview)
        self.del_btn = QPushButton("Delete")
        self.del_btn.clicked.connect(self._delete)
        btns.addWidget(self.preview_btn); btns.addWidget(self.del_btn)
        v.addWidget(edit)
        v.addLayout(btns)
        self.hint = QLabel("Use the map's “+ Add POI” to drop points.")
        self.hint.setStyleSheet("color:#888;")
        self.hint.setWordWrap(True)
        v.addWidget(self.hint)

        self._edit_group = edit
        self._set_enabled(False)
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0); outer.addWidget(box)

    # -- list <-> data -----------------------------------------------------
    def _label(self, i, p):
        return f"{i+1}. {p.name or 'POI'}  ({p.lat:.5f}, {p.lon:.5f})  r={p.radius_m:.0f}m"

    def _refresh_list(self, keep=None):
        self._loading = True
        self.list.clear()
        for i, p in enumerate(self.pois):
            self.list.addItem(self._label(i, p))
        if keep is not None and 0 <= keep < len(self.pois):
            self.list.setCurrentRow(keep)
        self._loading = False

    def add_poi(self, lat, lon, radius):
        self.pois.append(poimod.POI(lat=lat, lon=lon, radius_m=round(radius, 1),
                                    name=f"POI {len(self.pois)+1}"))
        self._refresh_list(keep=len(self.pois) - 1)
        self.poisChanged.emit()

    def set_pois(self, pois):
        self.pois = list(pois)
        self._refresh_list()
        self.poisChanged.emit()

    def current_index(self):
        return self.list.currentRow()

    # -- editing -----------------------------------------------------------
    def _set_enabled(self, on):
        self._edit_group.setEnabled(on)
        self.del_btn.setEnabled(on)
        self.preview_btn.setEnabled(on)

    def _on_select(self, row):
        if row < 0 or row >= len(self.pois):
            self._set_enabled(False)
            self.selectionChanged.emit(-1)
            return
        p = self.pois[row]
        self._loading = True
        self.name.setText(p.name)
        self.radius.setValue(p.radius_m)
        self.transition.setValue(0 if p.transition_m is None else p.transition_m)
        self.pitch.setValue(p.pitch_deg)
        self._loading = False
        self._set_enabled(True)
        self.selectionChanged.emit(row)

    def _apply(self):
        if self._loading:
            return
        row = self.list.currentRow()
        if row < 0 or row >= len(self.pois):
            return
        p = self.pois[row]
        p.name = self.name.text()
        p.radius_m = self.radius.value()
        p.transition_m = None if self.transition.value() == 0 else self.transition.value()
        p.pitch_deg = self.pitch.value()
        self.list.item(row).setText(self._label(row, p))
        self.poisChanged.emit()

    def _delete(self):
        row = self.list.currentRow()
        if 0 <= row < len(self.pois):
            del self.pois[row]
            self._refresh_list(keep=min(row, len(self.pois) - 1))
            self.poisChanged.emit()

    def _preview(self):
        row = self.list.currentRow()
        if 0 <= row < len(self.pois):
            self.previewRequested.emit(row)

    def set_pitch(self, value):
        """Called back from the panorama viewer to store a chosen pitch."""
        row = self.list.currentRow()
        if 0 <= row < len(self.pois):
            self.pitch.setValue(value)  # triggers _apply
