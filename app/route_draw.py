"""Draw a route over an OpenStreetMap map: click waypoints and the path is
snapped to roads (centered on streets) via OSRM. Export it as GPX or send it
straight into the Hyperlapse / Fly-over tabs."""

from __future__ import annotations

import json
import os
import threading

import requests

from PyQt6.QtCore import QObject, QUrl, pyqtSignal, pyqtSlot
from PyQt6.QtWebChannel import QWebChannel
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QMessageBox,
                             QPushButton, QVBoxLayout, QWidget)

from . import config

_MAPLIBRE_DIR = os.path.join(config.ASSETS_DIR, "maplibre")
_UA = {"User-Agent": "streetview-hyperlapse/0.1 (route drawing)"}


class _Bridge(QObject):
    routeRequested = pyqtSignal(str)   # JSON list of [lng,lat] waypoints

    @pyqtSlot(str)
    def route(self, wp_json):
        self.routeRequested.emit(wp_json)


def _html() -> str:
    return """<!DOCTYPE html><html><head><meta charset="utf-8">
<link href="maplibre-gl.css" rel="stylesheet"/>
<script src="maplibre-gl.js"></script>
<script src="qrc:///qtwebchannel/qwebchannel.js"></script>
<style>html,body,#map{height:100%;margin:0;background:#222}
 #hint{position:absolute;bottom:8px;left:8px;z-index:5;font:12px sans-serif;
   background:rgba(0,0,0,.55);color:#fff;padding:4px 8px;border-radius:4px}</style></head>
<body><div id="map"></div>
<div id="hint">Click to add waypoints — the path snaps to roads.</div>
<script>
var bridge=null;
new QWebChannel(qt.webChannelTransport, function(ch){ bridge=ch.objects.bridge; });
var map=new maplibregl.Map({container:'map', attributionControl:false, center:[2.1,41.6], zoom:12,
  style:{version:8, sources:{osm:{type:'raster',tiles:['https://tile.openstreetmap.org/{z}/{x}/{y}.png'],tileSize:256,attribution:'© OpenStreetMap'}},
  layers:[{id:'osm',type:'raster',source:'osm'}]}});
map.addControl(new maplibregl.NavigationControl({showCompass:false}));
function fc(f){return {type:'FeatureCollection',features:f};}
function line(c){return {type:'Feature',geometry:{type:'LineString',coordinates:c}};}
var wps=[];   // [lng,lat]
function onLoad(){
  map.addSource('route',{type:'geojson',data:fc([])});
  map.addLayer({id:'route',type:'line',source:'route',paint:{'line-color':'#2d6cdf','line-width':5,'line-opacity':0.9}});
  map.addSource('wp',{type:'geojson',data:fc([])});
  map.addLayer({id:'wp',type:'circle',source:'wp',paint:{'circle-radius':6,'circle-color':'#fff','circle-stroke-color':'#c0392b','circle-stroke-width':3}});
  map.on('click', function(e){ wps.push([e.lngLat.lng,e.lngLat.lat]); refreshWp(); requestRoute(); });
}
map.on('load', onLoad);
function refreshWp(){ map.getSource('wp').setData(fc(wps.map(function(p){return {type:'Feature',geometry:{type:'Point',coordinates:p}};}))); }
function requestRoute(){ if(bridge){ if(wps.length>=2) bridge.route(JSON.stringify(wps)); else window.setRoute([]); } }
window.setRoute=function(coords){ if(map.getSource('route')) map.getSource('route').setData(coords.length?line(coords):fc([])); };
window.undo=function(){ wps.pop(); refreshWp(); requestRoute(); };
window.clearAll=function(){ wps=[]; refreshWp(); window.setRoute([]); };
window.fitTo=function(b){ map.fitBounds(b,{padding:40,duration:0}); };
</script></body></html>"""


class RouteDrawWidget(QWidget):
    useRoute = pyqtSignal(object, str)        # (latlon list, target tab)
    _routed = pyqtSignal(object, float)       # (lng,lat coords, distance_m) — cross-thread

    def __init__(self, parent=None):
        super().__init__(parent)
        self.route_coords = []                # [(lat, lon)]
        v = QVBoxLayout(self)
        self.web = QWebEngineView()
        s = self.web.settings()
        s.setAttribute(s.WebAttribute.WebGLEnabled, True)
        s.setAttribute(s.WebAttribute.LocalContentCanAccessRemoteUrls, True)
        s.setAttribute(s.WebAttribute.LocalContentCanAccessFileUrls, True)
        v.addWidget(self.web, 1)

        self.bridge = _Bridge()
        self.bridge.routeRequested.connect(self._route_async)
        self.channel = QWebChannel()
        self.channel.registerObject("bridge", self.bridge)
        self.web.page().setWebChannel(self.channel)
        self._routed.connect(self._on_routed)

        row = QHBoxLayout()
        self.status = QLabel("Click on the map to start drawing a route.")
        row.addWidget(self.status, 1)
        for text, slot in (("Undo", lambda: self._js("undo()")),
                           ("Clear", self._clear)):
            b = QPushButton(text); b.clicked.connect(slot); row.addWidget(b)
        self.export_btn = QPushButton("Export GPX…"); self.export_btn.clicked.connect(self._export)
        self.hyper_btn = QPushButton("→ Hyperlapse"); self.hyper_btn.clicked.connect(lambda: self._use("hyperlapse"))
        self.fly_btn = QPushButton("→ Fly-over"); self.fly_btn.clicked.connect(lambda: self._use("flyover"))
        for b in (self.export_btn, self.hyper_btn, self.fly_btn):
            b.setEnabled(False); row.addWidget(b)
        v.addLayout(row)

        self.web.setHtml(_html(), QUrl.fromLocalFile(_MAPLIBRE_DIR + os.sep))

    def _js(self, code):
        self.web.page().runJavaScript(code)

    def _clear(self):
        self._js("clearAll()")
        self.route_coords = []
        self._enable(False)
        self.status.setText("Cleared. Click on the map to start a new route.")

    def _enable(self, on):
        for b in (self.export_btn, self.hyper_btn, self.fly_btn):
            b.setEnabled(on)

    # -- routing (off the GUI thread) --------------------------------------
    def _route_async(self, wp_json):
        try:
            wps = json.loads(wp_json)
        except json.JSONDecodeError:
            return
        if len(wps) < 2:
            self.route_coords = []
            self._enable(False)
            self.status.setText("Add at least two waypoints.")
            return
        self.status.setText("Snapping to roads…")
        threading.Thread(target=self._do_route, args=(wps,), daemon=True).start()

    def _do_route(self, wps):
        coords_param = ";".join(f"{lng:.6f},{lat:.6f}" for lng, lat in wps)
        url = (f"{config.osrm_url()}/route/v1/driving/{coords_param}"
               f"?overview=full&geometries=geojson")
        try:
            r = requests.get(url, timeout=15, headers=_UA)
            r.raise_for_status()
            data = r.json()
            if data.get("code") != "Ok" or not data.get("routes"):
                self._routed.emit([], -1.0)
                return
            geom = data["routes"][0]["geometry"]["coordinates"]
            dist = float(data["routes"][0].get("distance", 0.0))
            self._routed.emit(geom, dist)
        except Exception:
            self._routed.emit([], -2.0)

    def _on_routed(self, coords, dist):
        if dist == -1.0:
            self.status.setText("No road route between those points — try moving a waypoint.")
            return
        if dist == -2.0:
            self.status.setText("Routing failed (OSRM unreachable). Check your connection.")
            return
        self.route_coords = [(la, lo) for lo, la in coords]   # store as (lat, lon)
        self._js(f"setRoute({json.dumps(coords)});")
        self._enable(True)
        self.status.setText(f"Route: {len(self.route_coords)} points · {dist/1000:.2f} km "
                            f"(snapped to roads).")

    # -- outputs -----------------------------------------------------------
    def _export(self):
        if not self.route_coords:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export route GPX",
                                              os.path.join(os.path.expanduser("~"), "route.gpx"),
                                              "GPX (*.gpx)")
        if not path:
            return
        import sys
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        from svvideo import gpx as gpxmod
        gpxmod.write_gpx(self.route_coords, path, name="drawn route")
        QMessageBox.information(self, "Exported", f"Saved {len(self.route_coords)} points to:\n{path}")

    def _use(self, target):
        if self.route_coords:
            self.useRoute.emit(list(self.route_coords), target)

    def set_route_latlon(self, track):
        """Show an existing route on this map (e.g. when one is loaded elsewhere)."""
        coords = [[lo, la] for la, lo in track]
        self._js(f"window.setRoute({json.dumps(coords)});")
