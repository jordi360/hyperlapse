"""Draw a route over an OpenStreetMap map: click to add waypoints (snapped to
roads via OSRM), drag them, insert points by clicking the line, right-click a
marker to delete it. Search a place, then export GPX or send the route into the
Hyperlapse / Fly-over tabs."""

from __future__ import annotations

import json
import os
import threading

import requests

from PyQt6.QtCore import QObject, QUrl, pyqtSignal, pyqtSlot
from PyQt6.QtWebChannel import QWebChannel
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                             QMessageBox, QPushButton, QVBoxLayout, QWidget)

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
 .wp-marker{width:14px;height:14px;border-radius:50%;background:#fff;border:3px solid #c0392b;
   cursor:move;box-shadow:0 0 3px rgba(0,0,0,.6)}
 #hint{position:absolute;bottom:8px;left:8px;z-index:5;font:12px sans-serif;
   background:rgba(0,0,0,.55);color:#fff;padding:4px 8px;border-radius:4px}</style></head>
<body><div id="map"></div>
<div id="hint">Left-click: add · click the line: insert · drag a point: move · drag the map: pan (either button) · right-click a point: delete · wheel: zoom</div>
<script>
var bridge=null;
new QWebChannel(qt.webChannelTransport, function(ch){ bridge=ch.objects.bridge; });
var map=new maplibregl.Map({container:'map', attributionControl:false, center:[2.1,41.6], zoom:12,
  dragRotate:false, pitchWithRotate:false,
  style:{version:8, sources:{osm:{type:'raster',tiles:['https://tile.openstreetmap.org/{z}/{x}/{y}.png'],tileSize:256,attribution:'© OpenStreetMap'}},
  layers:[{id:'osm',type:'raster',source:'osm'}]}});
map.addControl(new maplibregl.NavigationControl({showCompass:false}));
map.touchZoomRotate.disableRotation();
// Left-drag pans with MapLibre's built-in inertia (a quick left *click* still
// adds a point). Right-drag also pans, with matching inertia (custom).
(function(){ var panning=false, lx=0, ly=0, lt=0, vx=0, vy=0, cv=map.getCanvas();
  cv.addEventListener('mousedown', function(ev){ if(ev.button===2){
    panning=true; lx=ev.clientX; ly=ev.clientY; lt=performance.now(); vx=vy=0; map.stop(); ev.preventDefault(); }});
  window.addEventListener('mousemove', function(ev){ if(!panning) return;
    var now=performance.now(), dt=Math.max(1, now-lt), dx=ev.clientX-lx, dy=ev.clientY-ly;
    map.panBy([-dx,-dy], {duration:0}); vx=dx/dt; vy=dy/dt; lx=ev.clientX; ly=ev.clientY; lt=now; });
  window.addEventListener('mouseup', function(ev){ if(ev.button!==2 || !panning) return; panning=false;
    var T=420, offx=-vx*T*0.5, offy=-vy*T*0.5;   // glide a bit on release
    if(Math.abs(offx)>3 || Math.abs(offy)>3)
      map.panBy([offx,offy], {duration:T, easing:function(t){return 1-Math.pow(1-t,2);}}); });
})();
map.getContainer().addEventListener('contextmenu', function(ev){ ev.preventDefault(); });
new ResizeObserver(function(){ map.resize(); }).observe(document.getElementById('map'));

function fc(f){return {type:'FeatureCollection',features:f};}
function line(c){return {type:'Feature',geometry:{type:'LineString',coordinates:c}};}
var markers=[], wps=[], routeCoords=[], wpRouteIdx=[];
var HOVER_PX=10;
function syncWps(){ wps = markers.map(function(m){var l=m.getLngLat(); return [l.lng,l.lat];}); }
function requestRoute(){ if(!bridge) return; if(wps.length>=2) bridge.route(JSON.stringify(wps)); else window.setRoute([]); }

function makeMarker(lngLat){
  var el=document.createElement('div'); el.className='wp-marker';
  var m=new maplibregl.Marker({element:el, draggable:true}).setLngLat(lngLat).addTo(map);
  m.on('dragend', function(){ syncWps(); requestRoute(); });
  el.addEventListener('contextmenu', function(ev){ ev.preventDefault(); ev.stopPropagation();
    var i=markers.indexOf(m); if(i>=0){ markers.splice(i,1); m.remove(); syncWps(); requestRoute(); } });
  return m;
}
function nearestVertexIndex(p){ var bi=0,bd=1e18; for(var i=0;i<routeCoords.length;i++){
  var dx=routeCoords[i][0]-p[0], dy=routeCoords[i][1]-p[1], d=dx*dx+dy*dy; if(d<bd){bd=d;bi=i;} } return bi; }
function nearestOnRoute(pt){   // pt = screen {x,y}; returns nearest point ON the line
  if(routeCoords.length<2) return null;
  var P=routeCoords.map(function(c){return map.project(c);});
  var bd=1e18, bseg=0, bx=0, by=0;
  for(var i=0;i<P.length-1;i++){
    var a=P[i], b=P[i+1], vx=b.x-a.x, vy=b.y-a.y, c2=vx*vx+vy*vy;
    var t=c2>0?Math.max(0,Math.min(1,((pt.x-a.x)*vx+(pt.y-a.y)*vy)/c2)):0;
    var px=a.x+t*vx, py=a.y+t*vy, dx=pt.x-px, dy=pt.y-py, d=dx*dx+dy*dy;
    if(d<bd){bd=d; bseg=i; bx=px; by=py;}
  }
  return {distPx:Math.sqrt(bd), seg:bseg, ll:map.unproject([bx,by]).toArray()};
}
function showGhost(ll){ if(map.getSource('ghost')) map.getSource('ghost').setData(
  {type:'Feature',geometry:{type:'Point',coordinates:ll}}); }
function hideGhost(){ if(map.getSource('ghost')) map.getSource('ghost').setData(fc([])); }

function onLoad(){
  map.addSource('route',{type:'geojson',data:fc([])});
  map.addLayer({id:'route',type:'line',source:'route',paint:{'line-color':'#2d6cdf','line-width':5,'line-opacity':0.9}});
  map.addSource('ghost',{type:'geojson',data:fc([])});
  map.addLayer({id:'ghost',type:'circle',source:'ghost',paint:{'circle-radius':6,'circle-color':'#2d6cdf',
    'circle-opacity':0.55,'circle-stroke-color':'#fff','circle-stroke-width':2}});

  map.on('mousemove', function(e){
    if(markers.length<2){ hideGhost(); return; }
    var n=nearestOnRoute(e.point);
    if(n && n.distPx<HOVER_PX){ showGhost(n.ll); map.getCanvas().style.cursor='copy'; }
    else { hideGhost(); map.getCanvas().style.cursor=''; }
  });
  map.getCanvas().addEventListener('mouseout', hideGhost);

  map.on('click', function(e){
    var t=e.originalEvent.target;
    if(t && t.closest && t.closest('.wp-marker')) return;            // clicked a marker
    var n = (markers.length>=2) ? nearestOnRoute(e.point) : null;
    if(n && n.distPx<HOVER_PX){                                      // insert ON the line
      var idx=1; for(var k=0;k<wpRouteIdx.length;k++){ if(wpRouteIdx[k] <= n.seg) idx=k+1; }
      markers.splice(idx, 0, makeMarker(n.ll));
      hideGhost();
    } else {
      markers.push(makeMarker([e.lngLat.lng, e.lngLat.lat]));        // append at the end
    }
    syncWps(); requestRoute();
  });
}
map.on('load', onLoad);
window.setRoute=function(coords){
  routeCoords = coords || [];
  if(map.getSource('route')) map.getSource('route').setData(coords.length?line(coords):fc([]));
  wpRouteIdx = markers.map(function(m){var l=m.getLngLat(); return nearestVertexIndex([l.lng,l.lat]);});
};
// move each anchor onto its snapped position on the road (so points sit on the track)
window.snapWaypoints=function(locs){
  for(var i=0;i<locs.length && i<markers.length;i++){ markers[i].setLngLat(locs[i]); }
  syncWps();
  wpRouteIdx = markers.map(function(m){var l=m.getLngLat(); return nearestVertexIndex([l.lng,l.lat]);});
};
// load an imported route: show the full track + editable waypoints (no re-snap until edited)
window.loadTrack=function(full, wp){
  markers.forEach(function(m){m.remove();}); markers=[];
  wp.forEach(function(p){ markers.push(makeMarker(p)); });
  routeCoords = full || [];
  if(map.getSource('route')) map.getSource('route').setData(full.length?line(full):fc([]));
  syncWps();
  wpRouteIdx = markers.map(function(m){var l=m.getLngLat(); return nearestVertexIndex([l.lng,l.lat]);});
  if(full.length){ var b=new maplibregl.LngLatBounds(full[0],full[0]); full.forEach(function(p){b.extend(p);});
    map.fitBounds(b,{padding:40,duration:0}); }
};
window.undo=function(){ var m=markers.pop(); if(m) m.remove(); syncWps(); requestRoute(); };
window.clearAll=function(){ markers.forEach(function(m){m.remove();}); markers=[]; wps=[]; window.setRoute([]); };
window.gotoBounds=function(w,s,e,n){ map.fitBounds([[w,s],[e,n]],{duration:600,maxZoom:15}); };
window.flyTo=function(lng,lat){ map.flyTo({center:[lng,lat],zoom:13,duration:600}); };
</script></body></html>"""


class RouteDrawWidget(QWidget):
    useRoute = pyqtSignal(object, str)        # (latlon list, target tab)
    _routed = pyqtSignal(object, float, object)  # (coords, distance_m, snapped waypoints)
    _located = pyqtSignal(object)             # search result (dict | None | False)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.route_coords = []                # [(lat, lon)]
        v = QVBoxLayout(self)

        search_row = QHBoxLayout()
        self.search = QLineEdit(); self.search.setPlaceholderText("Search a city or address…")
        self.search.returnPressed.connect(self._do_search_clicked)
        go = QPushButton("Go"); go.clicked.connect(self._do_search_clicked)
        search_row.addWidget(self.search, 1); search_row.addWidget(go)
        v.addLayout(search_row)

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
        self._located.connect(self._on_located)
        self._ready = False
        self._pending_track = None
        self.web.loadFinished.connect(self._on_loaded)

        row = QHBoxLayout()
        self.status = QLabel("Search a place, then click the map to draw a route.")
        row.addWidget(self.status, 1)
        for text, slot in (("Undo", lambda: self._js("undo()")), ("Clear", self._clear)):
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

    def _on_loaded(self, ok):
        self._ready = True
        if self._pending_track:
            track, self._pending_track = self._pending_track, None
            self.load_track(track)

    def _clear(self):
        self._js("clearAll()")
        self.route_coords = []
        self._enable(False)
        self.status.setText("Cleared. Click the map to start a new route.")

    def _enable(self, on):
        for b in (self.export_btn, self.hyper_btn, self.fly_btn):
            b.setEnabled(on)

    # -- routing -----------------------------------------------------------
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
                self._routed.emit([], -1.0, [])
                return
            snapped = [[wp["location"][0], wp["location"][1]]
                       for wp in data.get("waypoints", []) if wp.get("location")]
            self._routed.emit(data["routes"][0]["geometry"]["coordinates"],
                              float(data["routes"][0].get("distance", 0.0)), snapped)
        except Exception:
            self._routed.emit([], -2.0, [])

    def _on_routed(self, coords, dist, snapped):
        if dist == -1.0:
            self.status.setText("No road route between those points — try moving a waypoint.")
            return
        if dist == -2.0:
            self.status.setText("Routing failed (OSRM unreachable). Check your connection.")
            return
        self.route_coords = [(la, lo) for lo, la in coords]
        self._js(f"setRoute({json.dumps(coords)});")
        if snapped:                       # relocate anchors onto the road (track)
            self._js(f"snapWaypoints({json.dumps(snapped)});")
        self._enable(True)
        self.status.setText(f"Route: {len(self.route_coords)} points · {dist/1000:.2f} km "
                            f"(snapped to roads).")

    # -- search ------------------------------------------------------------
    def _do_search_clicked(self):
        q = self.search.text().strip()
        if not q:
            return
        self.status.setText(f"Searching “{q}”…")
        threading.Thread(target=self._do_search, args=(q,), daemon=True).start()

    def _do_search(self, q):
        try:
            r = requests.get("https://nominatim.openstreetmap.org/search",
                             params={"q": q, "format": "jsonv2", "limit": 1},
                             timeout=15, headers=_UA)
            r.raise_for_status()
            d = r.json()
            if not d:
                self._located.emit(None)
                return
            it = d[0]
            res = {"lat": float(it["lat"]), "lon": float(it["lon"]),
                   "name": it.get("display_name", q)}
            bb = it.get("boundingbox")
            if bb and len(bb) == 4:   # [south, north, west, east]
                res["bbox"] = [float(bb[2]), float(bb[0]), float(bb[3]), float(bb[1])]  # w,s,e,n
            self._located.emit(res)
        except Exception:
            self._located.emit(False)

    def _on_located(self, res):
        if res is None:
            self.status.setText("Place not found.")
            return
        if res is False:
            self.status.setText("Search failed (no connection?).")
            return
        if "bbox" in res:
            w, s, e, n = res["bbox"]
            self._js(f"gotoBounds({w},{s},{e},{n});")
        else:
            self._js(f"flyTo({res['lon']},{res['lat']});")
        self.status.setText(res["name"][:90])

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

    def load_track(self, track):
        """Show an imported route (GPX/KML) here as the line + a handful of
        editable waypoints; editing one re-snaps the route to roads."""
        if not track or len(track) < 2:
            return
        if not self._ready:                  # page still loading — apply when ready
            self._pending_track = track
            return
        full = [[lo, la] for la, lo in track]
        n = len(track)
        k = min(15, n)                                   # sample ~15 editable anchors
        step = max(1, (n - 1) // max(1, k - 1))
        idx = list(range(0, n, step))
        if idx[-1] != n - 1:
            idx.append(n - 1)
        wp = [[track[i][1], track[i][0]] for i in idx]
        self.route_coords = list(track)
        self._js(f"loadTrack({json.dumps(full)}, {json.dumps(wp)});")
        self._enable(True)
        self.status.setText(f"Imported {n} points · drag/insert/delete waypoints to edit "
                            f"(re-snaps to roads on edit).")
