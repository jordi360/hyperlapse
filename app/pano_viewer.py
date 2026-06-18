"""Three.js equirectangular panorama viewer used to preview the closest pano to
a POI and choose the pitch to look at it. Drag to look around horizontally; the
pitch slider sets the up/down look (and becomes the POI's pitch)."""

from __future__ import annotations

import os

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
                             QSlider, QVBoxLayout)

from . import config

_THREE_DIR = os.path.join(config.ASSETS_DIR, "threejs")


def _html(image_url: str, lon0: float, pitch0: float) -> str:
    return """<!DOCTYPE html><html><head><meta charset="utf-8">
<style>html,body{margin:0;height:100%;overflow:hidden;background:#111}#app{width:100%;height:100%}
#log{position:absolute;bottom:6px;left:6px;color:#f88;font:11px monospace;white-space:pre-wrap}</style>
<script src="three.min.js"></script></head>
<body><div id="app"></div><div id="log"></div>
<script>
const THREE=window.THREE; const log=(m)=>{document.getElementById('log').textContent+=m+"\\n";};
window.onerror=(m)=>log("err:"+m);
let lon=__LON0__, lat=-(__PITCH0__);   // lat is +up; POI pitch is +down
const app=document.getElementById('app');
const scene=new THREE.Scene();
const camera=new THREE.PerspectiveCamera(75,1,0.1,1000);
let renderer;
try{ renderer=new THREE.WebGLRenderer({antialias:true}); }catch(e){ log("WebGL fail:"+e); }
renderer.setPixelRatio(window.devicePixelRatio||1);
app.appendChild(renderer.domElement);
const geo=new THREE.SphereGeometry(500,60,40); geo.scale(-1,1,1);
const tex=new THREE.TextureLoader().load("__IMG__", ()=>log("texture loaded"), undefined, (e)=>log("tex err"));
const sphere=new THREE.Mesh(geo,new THREE.MeshBasicMaterial({map:tex}));
scene.add(sphere);

let dragging=false, px=0;
app.addEventListener('mousedown',(e)=>{dragging=true;px=e.clientX;});
window.addEventListener('mouseup',()=>dragging=false);
window.addEventListener('mousemove',(e)=>{ if(dragging){ lon-=(e.clientX-px)*0.2; px=e.clientX; }});
window.setPitch=(p)=>{ lat=-p; };       // called from Python on slider change
window.setYaw=(y)=>{ lon=y; };

function resize(){ const w=app.clientWidth||640,h=app.clientHeight||480;
  camera.aspect=w/h; camera.updateProjectionMatrix(); renderer.setSize(w,h,false); }
function animate(){ requestAnimationFrame(animate);
  lat=Math.max(-85,Math.min(85,lat));
  const phi=THREE.MathUtils.degToRad(90-lat), theta=THREE.MathUtils.degToRad(lon);
  const t=new THREE.Vector3(500*Math.sin(phi)*Math.cos(theta),500*Math.cos(phi),500*Math.sin(phi)*Math.sin(theta));
  camera.lookAt(t); renderer.render(scene,camera); }
window.addEventListener('resize',resize); resize(); animate();
</script></body></html>""" \
        .replace("__LON0__", f"{lon0:.2f}") \
        .replace("__PITCH0__", f"{pitch0:.2f}") \
        .replace("__IMG__", image_url)


class PanoViewerDialog(QDialog):
    def __init__(self, image_path, pano_heading_deg, bearing_deg, initial_pitch, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Panorama — set pitch to look at the POI")
        self.resize(900, 560)
        v = QVBoxLayout(self)

        self.web = QWebEngineView()
        s = self.web.settings()
        s.setAttribute(s.WebAttribute.WebGLEnabled, True)
        s.setAttribute(s.WebAttribute.Accelerated2dCanvasEnabled, True)
        s.setAttribute(s.WebAttribute.LocalContentCanAccessFileUrls, True)
        s.setAttribute(s.WebAttribute.LocalContentCanAccessRemoteUrls, True)
        v.addWidget(self.web, 1)

        row = QHBoxLayout()
        row.addWidget(QLabel("Pitch (− up / + down):"))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(-45, 45)
        self.slider.setValue(int(round(initial_pitch)))
        self.val = QLabel(f"{int(round(initial_pitch))}°")
        self.slider.valueChanged.connect(self._on_pitch)
        row.addWidget(self.slider, 1)
        row.addWidget(self.val)
        v.addLayout(row)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                              | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

        lon0 = ((bearing_deg - pano_heading_deg + 180) % 360) - 180
        img_url = QUrl.fromLocalFile(os.path.abspath(image_path)).toString()
        self.web.setHtml(_html(img_url, lon0, float(initial_pitch)),
                         QUrl.fromLocalFile(_THREE_DIR + os.sep))

    def _on_pitch(self, value):
        self.val.setText(f"{value}°")
        self.web.page().runJavaScript(f"window.setPitch && window.setPitch({value});")

    def result_pitch(self) -> float:
        return float(self.slider.value())
