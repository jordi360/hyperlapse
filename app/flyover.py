"""3D fly-over video from a GPX track using MapLibre GL (keyless): ESRI World
Imagery satellite draped over free Terrarium elevation, with a glowing track and
a chase camera. Frames are captured from the WebGL canvas and encoded with ffmpeg.

Runs in the GUI environment (QtWebEngine). ffmpeg is taken from the rendering
env's bin dir (see app/config.py).
"""

from __future__ import annotations

import base64
import os
import subprocess

from PyQt6.QtCore import Qt, QUrl, QObject, QTimer, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QPixmap
from PyQt6.QtWebChannel import QWebChannel
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QProgressBar, QPushButton, QSpinBox,
    QVBoxLayout, QWidget)

from . import config

_MAPLIBRE_DIR = os.path.join(config.ASSETS_DIR, "maplibre")


def _ffmpeg() -> str:
    cand = os.path.join(os.path.dirname(config.ais_python()), "ffmpeg")
    return cand if os.path.exists(cand) else "ffmpeg"


def _html() -> str:
    return """<!DOCTYPE html><html><head><meta charset="utf-8">
<link href="maplibre-gl.css" rel="stylesheet"/>
<script src="maplibre-gl.js"></script>
<script src="qrc:///qtwebchannel/qwebchannel.js"></script>
<style>html,body,#map{height:100%;margin:0;background:#000}
#resetbtn{position:absolute;top:10px;right:10px;z-index:5;padding:6px 10px;
  font:600 13px sans-serif;background:#fff;border:2px solid #777;border-radius:6px;cursor:pointer}
</style></head>
<body><div id="map"></div>
<button id="resetbtn" title="Flat view, looking north">⌖ Flat / North</button><script>
var bridge=null;
new QWebChannel(qt.webChannelTransport, function(ch){ bridge=ch.objects.bridge; if(bridge) bridge.ready(); });

var map=new maplibregl.Map({
  container:'map', preserveDrawingBuffer:true, attributionControl:false,
  center:[2.1,41.6], zoom:12, pitch:0,
  style:{version:8, sources:{
    sat:{type:'raster',tiles:['https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'],tileSize:256,attribution:'Esri'},
    dem:{type:'raster-dem',tiles:['https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png'],tileSize:256,encoding:'terrarium',maxzoom:14}
  }, layers:[{id:'sat',type:'raster',source:'sat'}], sky:{}}
});

document.getElementById('resetbtn').onclick=function(){ map.easeTo({pitch:0, bearing:0, duration:400}); };
new ResizeObserver(function(){ map.resize(); }).observe(document.getElementById('map'));
var coords=[], cum=[], total=0, lineColor='#ffe000', exaggeration=1.4;
var camCoords=[], camCum=[], tgtCoords=[], tgtCum=[];   // smoothed camera + look-at paths
var camBearing=[], camCx=[], camCy=[];                 // precomputed per-frame camera track
var DRONE={zoom:14.5, pitch:68, lead:120, back:220, camSmoothM:300, tgtSmoothM:80, hvar:0.12, cycles:1.0};
window.setDroneParams=function(o){ for(var k in o) DRONE[k]=o[k]; recomputePaths(); };
function destPoint(lng,lat,brgDeg,distM){
  var R=6371000,d=distM/R,b=brgDeg*Math.PI/180,la1=lat*Math.PI/180,lo1=lng*Math.PI/180;
  var la2=Math.asin(Math.sin(la1)*Math.cos(d)+Math.cos(la1)*Math.sin(d)*Math.cos(b));
  var lo2=lo1+Math.atan2(Math.sin(b)*Math.sin(d)*Math.cos(la1),Math.cos(d)-Math.sin(la1)*Math.sin(la2));
  return [lo2*180/Math.PI, la2*180/Math.PI];}
function haversine(a,b){var R=6371000,dLat=(b[1]-a[1])*Math.PI/180,dLon=(b[0]-a[0])*Math.PI/180,
  la1=a[1]*Math.PI/180,la2=b[1]*Math.PI/180;
  var h=Math.sin(dLat/2)**2+Math.cos(la1)*Math.cos(la2)*Math.sin(dLon/2)**2;
  return 2*R*Math.asin(Math.sqrt(h));}
function bearing(a,b){var y=Math.sin((b[0]-a[0])*Math.PI/180)*Math.cos(b[1]*Math.PI/180);
  var x=Math.cos(a[1]*Math.PI/180)*Math.sin(b[1]*Math.PI/180)-Math.sin(a[1]*Math.PI/180)*Math.cos(b[1]*Math.PI/180)*Math.cos((b[0]-a[0])*Math.PI/180);
  return (Math.atan2(y,x)*180/Math.PI+360)%360;}
function posAt(t){var d=t*total,i=0; while(i<cum.length-1 && cum[i+1]<d) i++;
  if(i>=coords.length-1) return coords[coords.length-1];
  var seg=cum[i+1]-cum[i], f=seg>0?(d-cum[i])/seg:0;
  return [coords[i][0]+(coords[i+1][0]-coords[i][0])*f, coords[i][1]+(coords[i+1][1]-coords[i][1])*f];}
function lineFeature(c){return {type:'Feature',geometry:{type:'LineString',coordinates:c}};}
function ptFeature(p){return {type:'Feature',geometry:{type:'Point',coordinates:p}};}
function cumOf(c){var u=[0],t=0; for(var i=1;i<c.length;i++){t+=haversine(c[i-1],c[i]);u.push(t);} return u;}
function smoothPath(c,cu,windowM){var n=c.length; if(n<3) return c.slice();
  var avg=cu[n-1]/(n-1), w=Math.max(1,Math.round((windowM/avg)/2)), out=[];
  for(var i=0;i<n;i++){var a=Math.max(0,i-w),b=Math.min(n-1,i+w),sx=0,sy=0,k=0;
    for(var j=a;j<=b;j++){sx+=c[j][0];sy+=c[j][1];k++;} out.push([sx/k,sy/k]);}
  return out;}
function posAtDist(c,cu,dist){ if(!c||c.length<2) return (c&&c[0])||[0,0];
  var L=cu[cu.length-1]; dist=Math.max(0,Math.min(L,dist)); var i=0;
  while(i<cu.length-1 && cu[i+1]<dist) i++; if(i>=c.length-1) return c[c.length-1];
  var seg=cu[i+1]-cu[i], f=seg>0?(dist-cu[i])/seg:0;
  return [c[i][0]+(c[i+1][0]-c[i][0])*f, c[i][1]+(c[i+1][1]-c[i][1])*f];}
function recomputePaths(){ if(coords.length<2) return;
  camCoords=smoothPath(coords,cum,DRONE.camSmoothM); camCum=cumOf(camCoords);
  tgtCoords=smoothPath(coords,cum,DRONE.tgtSmoothM); tgtCum=cumOf(tgtCoords); }
function smoothAngles(a,W){var n=a.length,out=[];for(var i=0;i<n;i++){var s=0,c=0;
  for(var j=Math.max(0,i-W);j<=Math.min(n-1,i+W);j++){var r=a[j]*Math.PI/180;s+=Math.sin(r);c+=Math.cos(r);}
  out.push((Math.atan2(s,c)*180/Math.PI+360)%360);} return out;}
function smoothArr(a,W){var n=a.length,out=[];for(var i=0;i<n;i++){var s=0,k=0;
  for(var j=Math.max(0,i-W);j<=Math.min(n-1,i+W);j++){s+=a[j];k++;} out.push(s/k);} return out;}
// Build the full camera track for the render, then low-pass it over frames so the
// camera turns slowly and smoothly (Relive-style), regardless of route wiggles.
window.precompute=function(n){
  recomputePaths();
  var rb=[],cx=[],cy=[];
  for(var i=0;i<n;i++){ var t=n>1?i/(n-1):0, d=t*total;
    var tg=posAtDist(tgtCoords,tgtCum,d+DRONE.lead), ca=posAtDist(camCoords,camCum,d-DRONE.back);
    rb.push(bearing(ca,tg)); cx.push(tg[0]); cy.push(tg[1]); }
  var W=Math.max(2, Math.round(n*0.06));   // temporal window ~6% of the clip
  camBearing=smoothAngles(rb,W); camCx=smoothArr(cx,W); camCy=smoothArr(cy,W);
};
function polyUpTo(t){var d=t*total,out=[],i=0;
  while(i<coords.length && cum[i]<=d){ out.push(coords[i]); i++; }
  out.push(posAt(t)); return out;}   // traveled portion + current tip

function setupTerrainAndLine(){
  try{ map.setSky({'sky-color':'#9fd0ff','horizon-color':'#dfeffe','fog-color':'#eaf3ff','sky-horizon-blend':0.6,'horizon-fog-blend':0.6,'fog-ground-blend':0.2,'atmosphere-blend':1.0}); }catch(e){}
  if(!map.getSource('dem-terrain')){ }
  map.setTerrain({source:'dem', exaggeration:exaggeration});
  if(!map.getSource('route')){
    // faint full route for context
    map.addSource('route',{type:'geojson',data:lineFeature(coords)});
    map.addLayer({id:'route-line',type:'line',source:'route',
      paint:{'line-color':lineColor,'line-width':2,'line-opacity':0.28}});
    // bright trail that grows as we fly
    map.addSource('trail',{type:'geojson',data:lineFeature([coords[0]])});
    map.addLayer({id:'trail-glow',type:'line',source:'trail',
      paint:{'line-color':lineColor,'line-width':11,'line-blur':9,'line-opacity':0.55}});
    map.addLayer({id:'trail-line',type:'line',source:'trail',
      paint:{'line-color':lineColor,'line-width':4}});
    // start flag + moving head
    map.addSource('start',{type:'geojson',data:ptFeature(coords[0])});
    map.addLayer({id:'start',type:'circle',source:'start',
      paint:{'circle-radius':5,'circle-color':'#19c37d','circle-stroke-color':'#fff','circle-stroke-width':2}});
    map.addSource('head',{type:'geojson',data:ptFeature(coords[0])});
    map.addLayer({id:'head',type:'circle',source:'head',
      paint:{'circle-radius':6,'circle-color':'#fff','circle-stroke-color':lineColor,'circle-stroke-width':3}});
  } else {
    map.getSource('route').setData(lineFeature(coords));
    map.getSource('start').setData(ptFeature(coords[0]));
  }
}

window.setRoute=function(c, color, exag){
  coords=c; lineColor=color||lineColor; exaggeration=exag||exaggeration;
  cum=[0]; total=0;
  for(var i=1;i<coords.length;i++){ total+=haversine(coords[i-1],coords[i]); cum.push(total); }
  recomputePaths();
  if(map.loaded()) setupTerrainAndLine(); else map.once('load', setupTerrainAndLine);
  var b=new maplibregl.LngLatBounds(coords[0],coords[0]);
  coords.forEach(function(p){b.extend(p);});
  map.fitBounds(b,{padding:40,duration:0});
};

var capturedFor=-1;
window.renderFrame=function(i, t){
  var rider=posAt(t);
  if(map.getSource('trail')) map.getSource('trail').setData(lineFeature(polyUpTo(t)));
  if(map.getSource('head')) map.getSource('head').setData(ptFeature(rider));
  // Use the precomputed, temporally-smoothed camera track when available; else
  // fall back to an on-the-fly estimate from the smoothed paths.
  var brg, center;
  if(camBearing.length > i){ brg=camBearing[i]; center=[camCx[i], camCy[i]]; }
  else { if(!camCoords.length) recomputePaths(); var d=t*total;
    center=posAtDist(tgtCoords,tgtCum,d+DRONE.lead);
    brg=bearing(posAtDist(camCoords,camCum,d-DRONE.back), center); }
  var pitch = Math.max(20, Math.min(82, DRONE.pitch + DRONE.hvar*4.0*Math.sin(2*Math.PI*DRONE.cycles*t)));
  var zoom = DRONE.zoom + DRONE.hvar*0.5*Math.sin(2*Math.PI*0.8*t);
  map.jumpTo({center:center, bearing:brg, pitch:pitch, zoom:zoom});
  capturedFor=-1;
  var cap=function(){ if(capturedFor===i) return; capturedFor=i;
    var url=map.getCanvas().toDataURL('image/jpeg',0.92);
    if(bridge) bridge.frame(i, url); };
  map.once('idle', cap);
  setTimeout(cap, 1600);     // fallback if idle already fired / tiles cached
};
</script></body></html>"""


class _Bridge(QObject):
    readied = pyqtSignal()
    frameGot = pyqtSignal(int, str)

    @pyqtSlot()
    def ready(self):
        self.readied.emit()

    @pyqtSlot(int, str)
    def frame(self, i, dataurl):
        self.frameGot.emit(i, dataurl)


class FlyoverWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.track = None
        self._frames_dir = None
        self._n = 0
        self._i = 0
        self._ready = False
        self._rendering = False

        v = QVBoxLayout(self)
        self.web = QWebEngineView()
        s = self.web.settings()
        s.setAttribute(s.WebAttribute.WebGLEnabled, True)
        s.setAttribute(s.WebAttribute.Accelerated2dCanvasEnabled, True)
        s.setAttribute(s.WebAttribute.LocalContentCanAccessRemoteUrls, True)
        s.setAttribute(s.WebAttribute.LocalContentCanAccessFileUrls, True)
        v.addWidget(self.web, 1)

        self.bridge = _Bridge()
        self.bridge.readied.connect(self._on_ready)
        self.bridge.frameGot.connect(self._on_frame)
        self.channel = QWebChannel()
        self.channel.registerObject("bridge", self.bridge)
        self.web.page().setWebChannel(self.channel)

        form = QFormLayout()
        self.duration = QDoubleSpinBox(); self.duration.setRange(3, 600); self.duration.setValue(20)
        self.duration.setSuffix(" s")
        form.addRow("Duration:", self.duration)
        self.fps = QSpinBox(); self.fps.setRange(12, 60); self.fps.setValue(30)
        form.addRow("FPS:", self.fps)
        self.zoom = QDoubleSpinBox(); self.zoom.setRange(11, 18); self.zoom.setValue(15.0)
        self.zoom.setSingleStep(0.5)
        form.addRow("Closeness (zoom):", self.zoom)
        self.pitch = QSpinBox(); self.pitch.setRange(20, 82); self.pitch.setValue(70)
        form.addRow("Camera tilt:", self.pitch)
        self.lead = QSpinBox(); self.lead.setRange(0, 400); self.lead.setValue(120); self.lead.setSuffix(" m")
        form.addRow("Look-ahead:", self.lead)
        self.smooth = QSpinBox(); self.smooth.setRange(0, 100); self.smooth.setValue(60); self.smooth.setSuffix(" %")
        form.addRow("Path smoothness:", self.smooth)
        self.motion = QSpinBox(); self.motion.setRange(0, 100); self.motion.setValue(20); self.motion.setSuffix(" %")
        form.addRow("Cinematic motion:", self.motion)
        self.exag = QDoubleSpinBox(); self.exag.setRange(1.0, 3.0); self.exag.setValue(1.4); self.exag.setSingleStep(0.1)
        form.addRow("Terrain exaggeration:", self.exag)
        self.color = QComboBox(); self.color.addItems(["#ffe000", "#ff3b30", "#00e0ff", "#ffffff"])
        form.addRow("Track color:", self.color)
        self.res = QComboBox(); self.res.addItems(["1280x720", "1920x1080", "854x480"])
        form.addRow("Resolution:", self.res)
        out_row = QHBoxLayout()
        self.out_edit = QLineEdit("")
        browse = QPushButton("Browse…"); browse.clicked.connect(self._browse)
        out_row.addWidget(self.out_edit); out_row.addWidget(browse)
        ow = QWidget(); ow.setLayout(out_row)
        form.addRow("Output:", ow)
        v.addLayout(form)

        bar = QHBoxLayout()
        self.render_btn = QPushButton("● Render fly-over"); self.render_btn.clicked.connect(self._start)
        self.render_btn.setEnabled(False)
        self.cancel_btn = QPushButton("Cancel"); self.cancel_btn.clicked.connect(self._cancel)
        bar.addWidget(self.render_btn); bar.addWidget(self.cancel_btn)
        v.addLayout(bar)
        self.progress = QProgressBar(); v.addWidget(self.progress)
        self.status = QLabel("Loading map…"); v.addWidget(self.status)

        # Progress overlay shown during render. The capture view is resized to the
        # output resolution (and would otherwise overflow/garble the panels), so we
        # cover it with this — and use the latest rendered frame as a live backdrop.
        self._overlay = QWidget(self)
        self._overlay.setStyleSheet("background:#11151c;")
        self._ov_bg = QLabel(self._overlay)                # latest frame, fills overlay
        self._ov_bg.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._ov_bg.setStyleSheet("background:#11151c;")
        self._ov_frame = None                              # QPixmap of the latest frame
        self._ov_panel = QWidget(self._overlay)            # translucent progress card
        self._ov_panel.setStyleSheet(
            "background: rgba(10,14,20,0.66); border-radius:14px;")
        pl = QVBoxLayout(self._ov_panel)
        pl.setContentsMargins(28, 22, 28, 22)
        pl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._ov_title = QLabel("Rendering fly-over…")
        self._ov_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._ov_title.setStyleSheet("color:#fff;font:700 20px sans-serif;background:transparent;")
        self._ov_bar = QProgressBar(); self._ov_bar.setFixedWidth(360)
        self._ov_detail = QLabel("")
        self._ov_detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._ov_detail.setStyleSheet("color:#dfe6ee;background:transparent;")
        ov_cancel = QPushButton("Cancel"); ov_cancel.clicked.connect(self._cancel)
        pl.addWidget(self._ov_title); pl.addSpacing(10)
        pl.addWidget(self._ov_bar, alignment=Qt.AlignmentFlag.AlignCenter)
        pl.addSpacing(6); pl.addWidget(self._ov_detail); pl.addSpacing(14)
        pl.addWidget(ov_cancel, alignment=Qt.AlignmentFlag.AlignCenter)
        self._overlay.hide()

        self.web.setHtml(_html(), QUrl.fromLocalFile(_MAPLIBRE_DIR + os.sep))

    def _layout_overlay(self):
        r = self.rect()
        self._overlay.setGeometry(r)
        self._ov_bg.setGeometry(0, 0, r.width(), r.height())
        if self._ov_frame:
            self._ov_bg.setPixmap(self._ov_frame.scaled(
                r.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation))
        self._ov_panel.adjustSize()
        self._ov_panel.move((r.width() - self._ov_panel.width()) // 2,
                            (r.height() - self._ov_panel.height()) // 2)

    def _set_overlay_frame(self, jpeg_bytes):
        pm = QPixmap()
        if pm.loadFromData(jpeg_bytes):
            self._ov_frame = pm
            self._layout_overlay()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if getattr(self, "_overlay", None) and self._overlay.isVisible():
            self._layout_overlay()

    # -- setup -------------------------------------------------------------
    def set_track(self, track, default_out=None):
        self.track = track
        if default_out:
            self.out_edit.setText(default_out)
        if self._ready and track:
            self._push_route()
            self.render_btn.setEnabled(True)
            self.status.setText("Map ready. Set options and press Render.")

    def _push_route(self):
        step = max(1, len(self.track) // 4000)
        coords = [[lo, la] for la, lo in self.track[::step]]
        if coords[-1] != [self.track[-1][1], self.track[-1][0]]:
            coords.append([self.track[-1][1], self.track[-1][0]])
        import json
        self.web.page().runJavaScript(
            f"setRoute({json.dumps(coords)}, {self.color.currentText()!r}, {self.exag.value()});")

    def _on_ready(self):
        self._ready = True
        if self.track:
            self._push_route()
            self.render_btn.setEnabled(True)
            self.status.setText("Map ready. Set options and press Render.")
        else:
            self.status.setText("Load a GPX route to preview it here.")
        self.render_btn.setEnabled(True)

    def _browse(self):
        p, _ = QFileDialog.getSaveFileName(self, "Save fly-over", self.out_edit.text(), "MP4 (*.mp4)")
        if p:
            self.out_edit.setText(p)

    # -- render loop -------------------------------------------------------
    def _start(self):
        if not self._ready or self._rendering:
            return
        import tempfile
        self._frames_dir = tempfile.mkdtemp(prefix="flyover_")
        self._n = int(self.duration.value() * self.fps.value())
        self._i = 0
        self._rendering = True
        self.render_btn.setEnabled(False)
        self.progress.setRange(0, self._n)
        self._ov_frame = None; self._ov_bg.clear()
        self._ov_bar.setRange(0, self._n); self._ov_bar.setValue(0)
        self._ov_title.setText("Rendering fly-over…"); self._ov_detail.setText("Preparing…")
        self._overlay.show(); self._overlay.raise_(); self._layout_overlay()
        # Render at the chosen resolution regardless of the window size: pin the
        # web view to that pixel size (frames are normalised to it on capture).
        self._w, self._h = (int(x) for x in self.res.currentText().split("x"))
        self.web.setMinimumSize(self._w, self._h)
        self.web.setMaximumSize(self._w, self._h)
        hvar = self.motion.value() / 100.0
        sm = self.smooth.value() / 100.0
        cam_smooth = 60 + sm * 440          # camera path smoothing window (m)
        tgt_smooth = 20 + sm * 120          # look-at path smoothing window (m)
        back = 150 + sm * 150               # bearing baseline behind the target (m)
        self.web.page().runJavaScript(
            f"setDroneParams({{zoom:{self.zoom.value()}, pitch:{self.pitch.value()}, "
            f"lead:{self.lead.value()}, back:{back:.0f}, camSmoothM:{cam_smooth:.0f}, "
            f"tgtSmoothM:{tgt_smooth:.0f}, hvar:{hvar:.3f}, cycles:1.0}});")
        self.web.page().runJavaScript(f"precompute({self._n});")  # smooth camera track
        QApplication.processEvents()
        QTimer.singleShot(600, self._capture_next)  # let MapLibre resize/settle

    def _capture_next(self):
        if not self._rendering:
            return
        if self._i >= self._n:
            self._finish()
            return
        t = self._i / max(1, self._n - 1)
        self.status.setText(f"Rendering frame {self._i+1}/{self._n}…")
        self._ov_detail.setText(f"Frame {self._i+1} / {self._n}")
        self.web.page().runJavaScript(f"renderFrame({self._i}, {t:.6f});")
        # safety: if no frame callback arrives, retry
        self._watchdog = QTimer(self); self._watchdog.setSingleShot(True)
        self._watchdog.timeout.connect(self._capture_next)
        self._watchdog.start(4000)

    def _on_frame(self, i, dataurl):
        if not self._rendering or i != self._i:
            return
        if hasattr(self, "_watchdog"):
            self._watchdog.stop()
        try:
            import io
            from PIL import Image
            raw = base64.b64decode(dataurl.split(",", 1)[1])
            img = Image.open(io.BytesIO(raw)).convert("RGB")
            if img.size != (self._w, self._h):     # normalise (devicePixelRatio etc.)
                img = img.resize((self._w, self._h), Image.LANCZOS)
            img.save(os.path.join(self._frames_dir, f"frame_{i:06d}.jpg"), quality=92)
            self._set_overlay_frame(raw)           # live preview backdrop
        except Exception as e:
            self.status.setText(f"Frame {i} capture error: {e}")
        self._i += 1
        self.progress.setValue(self._i)
        self._ov_bar.setValue(self._i)
        QTimer.singleShot(0, self._capture_next)

    def _restore_view(self):
        self.web.setMinimumSize(0, 0)
        self.web.setMaximumSize(16777215, 16777215)

    def _finish(self):
        self._rendering = False
        self._restore_view()
        self.status.setText("Encoding video…")
        self._ov_title.setText("Encoding video…"); self._ov_detail.setText("")
        QApplication.processEvents()                 # let the overlay repaint
        out = self.out_edit.text().strip()
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        cmd = [_ffmpeg(), "-y", "-framerate", str(self.fps.value()),
               "-i", os.path.join(self._frames_dir, "frame_%06d.jpg"),
               "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
               "-c:v", "libx264", "-preset", "medium", "-crf", "19",
               "-pix_fmt", "yuv420p", "-movflags", "+faststart", out]
        try:
            subprocess.run(cmd, check=True, capture_output=True, text=True)
            self.status.setText(f"Done: {out}")
            self.render_btn.setEnabled(True)
        except subprocess.CalledProcessError as e:
            self.status.setText(f"ffmpeg failed: {e.stderr[-300:] if e.stderr else e}")
            self.render_btn.setEnabled(True)
        finally:
            import shutil
            shutil.rmtree(self._frames_dir, ignore_errors=True)
            self._overlay.hide()

    def _cancel(self):
        self._rendering = False
        self._restore_view()
        self._overlay.hide()
        self.status.setText("Cancelled.")
        self.render_btn.setEnabled(bool(self.track))
