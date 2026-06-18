"""Interactive map for placing Points of Interest, built on MapLibre GL (same
engine/look as the fly-over): ESRI World Imagery + place labels, top-down 2D.

Interaction (when "Add POI" is toggled on):
  * press      -> POI centre
  * drag       -> circle radius grows to the cursor
  * release    -> POI is created (a click with no drag uses a default radius)

Circles are drawn as GeoJSON polygons (MapLibre has no metric-radius circle
primitive). JS talks back to Python via a QWebChannel bridge; Python pushes the
route and POI list with runJavaScript. Public API matches the old Leaflet view.
"""

from __future__ import annotations

import json
import os

from PyQt6.QtCore import QObject, QUrl, pyqtSignal, pyqtSlot
from PyQt6.QtWebChannel import QWebChannel
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QVBoxLayout, QWidget

from . import config

_MAPLIBRE_DIR = os.path.join(config.ASSETS_DIR, "maplibre")
_DEFAULT_RADIUS = 40.0


class _Bridge(QObject):
    poiCreated = pyqtSignal(float, float, float)   # lat, lon, radius_m
    poiSelected = pyqtSignal(int)

    @pyqtSlot(float, float, float)
    def createPoi(self, lat, lon, radius):
        self.poiCreated.emit(lat, lon, radius)

    @pyqtSlot(int)
    def selectPoi(self, idx):
        self.poiSelected.emit(idx)


def _html() -> str:
    return """<!DOCTYPE html><html><head><meta charset="utf-8">
<link href="maplibre-gl.css" rel="stylesheet"/>
<script src="maplibre-gl.js"></script>
<script src="qrc:///qtwebchannel/qwebchannel.js"></script>
<style>
  html,body,#map{height:100%;margin:0;background:#222}
  .btn{position:absolute;right:10px;z-index:5;padding:6px 10px;
    font:600 13px sans-serif;background:#fff;border:2px solid #777;border-radius:6px;cursor:pointer}
  #addbtn{top:10px}
  #resetbtn{top:50px}
  #addbtn.on{background:#27ae60;color:#fff;border-color:#1e8449}
  #hint{position:absolute;bottom:8px;left:8px;z-index:5;font:12px sans-serif;
    background:rgba(0,0,0,.55);color:#fff;padding:4px 8px;border-radius:4px}
</style></head>
<body>
<div id="map"></div>
<button id="addbtn" class="btn">+ Add POI</button>
<button id="resetbtn" class="btn" title="Flat view, looking north">⌖ Flat / North</button>
<div id="hint">Toggle "Add POI", click (default radius) or click-drag (set radius). Right-drag to tilt.</div>
<script>
var bridge=null;
new QWebChannel(qt.webChannelTransport, function(ch){ bridge=ch.objects.bridge; });
var DEFAULT_RADIUS = """ + str(_DEFAULT_RADIUS) + """;

var map=new maplibregl.Map({container:'map', attributionControl:false,
  center:[2.1,41.6], zoom:11, pitch:0,
  style:{version:8, sources:{
    sat:{type:'raster',tiles:['https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'],tileSize:256,attribution:'Esri'},
    lbl:{type:'raster',tiles:['https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}'],tileSize:256},
    dem:{type:'raster-dem',tiles:['https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png'],tileSize:256,encoding:'terrarium',maxzoom:14}
  }, layers:[{id:'sat',type:'raster',source:'sat'},{id:'lbl',type:'raster',source:'lbl'}], sky:{}}});
map.addControl(new maplibregl.NavigationControl({showCompass:false}));
new ResizeObserver(function(){ map.resize(); }).observe(document.getElementById('map'));

function destPoint(lng,lat,brgDeg,distM){
  var R=6371000,d=distM/R,b=brgDeg*Math.PI/180,la1=lat*Math.PI/180,lo1=lng*Math.PI/180;
  var la2=Math.asin(Math.sin(la1)*Math.cos(d)+Math.cos(la1)*Math.sin(d)*Math.cos(b));
  var lo2=lo1+Math.atan2(Math.sin(b)*Math.sin(d)*Math.cos(la1),Math.cos(d)-Math.sin(la1)*Math.sin(la2));
  return [lo2*180/Math.PI, la2*180/Math.PI];}
function haversine(a,b){var R=6371000,dLat=(b[1]-a[1])*Math.PI/180,dLon=(b[0]-a[0])*Math.PI/180,
  la1=a[1]*Math.PI/180,la2=b[1]*Math.PI/180;
  var h=Math.sin(dLat/2)**2+Math.cos(la1)*Math.cos(la2)*Math.sin(dLon/2)**2;
  return 2*R*Math.asin(Math.sqrt(h));}
function circlePoly(center,radiusM,n){n=n||64;var c=[];for(var i=0;i<=n;i++)c.push(destPoint(center[0],center[1],i/n*360,radiusM));
  return {type:'Feature',geometry:{type:'Polygon',coordinates:[c]}};}
function fc(feats){return {type:'FeatureCollection',features:feats};}
function empty(){return fc([]);}

var pendingRoute=null, pendingPois=null, ready=false;
function onLoad(){
  ready=true;
  try{ map.setSky({'sky-color':'#9fd0ff','horizon-color':'#dfeffe','fog-color':'#eaf3ff',
    'sky-horizon-blend':0.6,'horizon-fog-blend':0.6,'fog-ground-blend':0.2,'atmosphere-blend':1.0}); }catch(e){}
  map.setTerrain({source:'dem', exaggeration:1.3});   // 3D relief (visible when tilted)
  map.addSource('route',{type:'geojson',data:empty()});
  map.addLayer({id:'route',type:'line',source:'route',paint:{'line-color':'#2d6cdf','line-width':4}});
  map.addSource('ends',{type:'geojson',data:empty()});
  map.addLayer({id:'ends',type:'circle',source:'ends',paint:{'circle-radius':6,'circle-color':['get','c'],'circle-stroke-color':'#fff','circle-stroke-width':2}});
  map.addSource('poiFill',{type:'geojson',data:empty()});
  map.addLayer({id:'poiFill',type:'fill',source:'poiFill',paint:{'fill-color':'#e74c3c','fill-opacity':0.15}});
  map.addLayer({id:'poiLine',type:'line',source:'poiFill',paint:{'line-color':'#e74c3c','line-width':2}});
  map.addSource('poiTrans',{type:'geojson',data:empty()});
  map.addLayer({id:'poiTrans',type:'line',source:'poiTrans',paint:{'line-color':'#e74c3c','line-width':1,'line-dasharray':[3,3],'line-opacity':0.8}});
  map.addSource('poiPts',{type:'geojson',data:empty()});
  map.addLayer({id:'poiPts',type:'circle',source:'poiPts',paint:{'circle-radius':6,'circle-color':'#c0392b','circle-stroke-color':'#fff','circle-stroke-width':2}});
  map.addSource('temp',{type:'geojson',data:empty()});
  map.addLayer({id:'temp',type:'line',source:'temp',paint:{'line-color':'#e67e22','line-width':2}});
  map.on('click','poiPts',function(e){ if(bridge && e.features.length) bridge.selectPoi(e.features[0].properties.idx); });
  map.on('mouseenter','poiPts',function(){map.getCanvas().style.cursor='pointer';});
  map.on('mouseleave','poiPts',function(){map.getCanvas().style.cursor='';});
  if(pendingRoute) setRoute(pendingRoute,true);
  if(pendingPois) setPois(pendingPois);
}
map.on('load', onLoad);

window.setRoute=function(coords, fit){
  if(!ready){ pendingRoute=coords; return; }
  map.getSource('route').setData({type:'Feature',geometry:{type:'LineString',coordinates:coords}});
  map.getSource('ends').setData(fc([
    {type:'Feature',properties:{c:'#27ae60'},geometry:{type:'Point',coordinates:coords[0]}},
    {type:'Feature',properties:{c:'#c0392b'},geometry:{type:'Point',coordinates:coords[coords.length-1]}}]));
  if(fit){var b=new maplibregl.LngLatBounds(coords[0],coords[0]);coords.forEach(function(p){b.extend(p);});
    map.fitBounds(b,{padding:35,duration:0});}
};
window.setPois=function(pois){
  if(!ready){ pendingPois=pois; return; }
  var fills=[],trans=[],pts=[];
  pois.forEach(function(p,i){
    fills.push(circlePoly([p.lon,p.lat],p.radius_m));
    if(p.transition_m>0) trans.push(circlePoly([p.lon,p.lat],p.radius_m+p.transition_m));
    pts.push({type:'Feature',properties:{idx:i},geometry:{type:'Point',coordinates:[p.lon,p.lat]}});
  });
  map.getSource('poiFill').setData(fc(fills));
  map.getSource('poiTrans').setData(fc(trans));
  map.getSource('poiPts').setData(fc(pts));
};

var addMode=false, drawing=false, center=null;
var btn=document.getElementById('addbtn');
btn.onclick=function(){ addMode=!addMode; btn.classList.toggle('on',addMode);
  if(addMode){ map.dragPan.disable(); } else { map.dragPan.enable(); } };
document.getElementById('resetbtn').onclick=function(){ map.easeTo({pitch:0, bearing:0, duration:400}); };
function setTemp(c,r){ map.getSource('temp').setData(circlePoly(c,r)); }
map.on('mousedown',function(e){ if(!addMode) return; drawing=true; center=[e.lngLat.lng,e.lngLat.lat]; setTemp(center,DEFAULT_RADIUS); });
map.on('mousemove',function(e){ if(!drawing) return; setTemp(center, Math.max(1,haversine(center,[e.lngLat.lng,e.lngLat.lat]))); });
map.on('mouseup',function(e){ if(!drawing) return; drawing=false;
  var r=haversine(center,[e.lngLat.lng,e.lngLat.lat]); if(r<3) r=DEFAULT_RADIUS;
  map.getSource('temp').setData(empty());
  if(bridge) bridge.createPoi(center[1],center[0],r); });
</script></body></html>"""


class PoiMapView(QWidget):
    poiCreated = pyqtSignal(float, float, float)
    poiSelected = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.web = QWebEngineView()
        s = self.web.settings()
        s.setAttribute(s.WebAttribute.WebGLEnabled, True)
        s.setAttribute(s.WebAttribute.Accelerated2dCanvasEnabled, True)
        s.setAttribute(s.WebAttribute.LocalContentCanAccessRemoteUrls, True)
        s.setAttribute(s.WebAttribute.LocalContentCanAccessFileUrls, True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.web)

        self.bridge = _Bridge()
        self.bridge.poiCreated.connect(self.poiCreated)
        self.bridge.poiSelected.connect(self.poiSelected)
        self.channel = QWebChannel()
        self.channel.registerObject("bridge", self.bridge)
        self.web.page().setWebChannel(self.channel)

        self._route = None
        self._pois_json = "[]"
        self._ready = False
        self.web.loadFinished.connect(self._on_loaded)
        self.web.setHtml(_html(), QUrl.fromLocalFile(_MAPLIBRE_DIR + os.sep))

    def _on_loaded(self, ok):
        self._ready = True
        if self._route:
            self._js(f"setRoute({json.dumps(self._route)}, true);")
        self._js(f"setPois({self._pois_json});")

    def _js(self, code):
        self.web.page().runJavaScript(code)

    def set_route(self, track):
        step = max(1, len(track) // 2000)
        coords = [[lo, la] for la, lo in track[::step]]
        last = [track[-1][1], track[-1][0]]
        if coords[-1] != last:
            coords.append(last)
        self._route = coords
        if self._ready:
            self._js(f"setRoute({json.dumps(coords)}, true);")

    def set_pois(self, pois):
        self._pois_json = json.dumps([
            {"lat": p.lat, "lon": p.lon, "radius_m": p.radius_m,
             "transition_m": p.transition(), "name": p.name} for p in pois])
        if self._ready:
            self._js(f"setPois({self._pois_json});")
