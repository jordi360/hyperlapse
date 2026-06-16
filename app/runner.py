"""Runs the rendering pipeline as a subprocess and turns its ``--progress-json``
output into Qt signals (overall %, phase label, render speed, ETA)."""

from __future__ import annotations

import json
import os
import time
from typing import List

from PyQt6.QtCore import QObject, QProcess, QProcessEnvironment, pyqtSignal

from . import config


class PipelineRunner(QObject):
    phaseChanged = pyqtSignal(str)              # human-readable phase/batch label
    progress = pyqtSignal(int)                   # overall percent 0..100
    renderStats = pyqtSignal(float, float)       # fps (0 if unknown), eta_seconds
    log = pyqtSignal(str)
    finished = pyqtSignal(dict)                  # done payload
    failed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proc: QProcess | None = None
        self._buf = ""
        self._t0 = None

    def build_args(self, gpx_path: str, out_path: str, opts: dict) -> List[str]:
        args = [config.make_video_script(), gpx_path, "-o", out_path, "--progress-json"]
        for k, v in opts.items():
            if v is None or v is False:
                continue
            flag = "--" + k.replace("_", "-")
            if v is True:
                args.append(flag)
            else:
                args += [flag, str(v)]
        return args

    def start(self, gpx_path: str, out_path: str, opts: dict):
        self.proc = QProcess()
        self.proc.setWorkingDirectory(config.REPO_ROOT)
        # Make the pipeline env's bin dir (python, ffmpeg, ...) take precedence on PATH.
        env = QProcessEnvironment.systemEnvironment()
        env_bin = os.path.dirname(config.ais_python())
        env.insert("PATH", env_bin + os.pathsep + env.value("PATH", ""))
        self.proc.setProcessEnvironment(env)
        self.proc.readyReadStandardOutput.connect(self._on_stdout)
        self.proc.readyReadStandardError.connect(self._on_stderr)
        self.proc.finished.connect(self._on_finished)
        self.proc.errorOccurred.connect(self._on_error)
        args = self.build_args(gpx_path, out_path, opts)
        self.log.emit("$ " + config.ais_python() + " " + " ".join(args))
        self._buf = ""
        self._t0 = time.monotonic()
        self.proc.start(config.ais_python(), args)

    def stop(self):
        if self.proc and self.proc.state() != QProcess.ProcessState.NotRunning:
            self.proc.kill()

    # -- stream handling ---------------------------------------------------
    def _on_error(self, e):
        try:
            self.failed.emit(f"Process error: {e}")
        except RuntimeError:
            pass

    def _on_stderr(self):
        try:
            data = bytes(self.proc.readAllStandardError()).decode("utf-8", "replace")
        except RuntimeError:
            return  # process object already gone (e.g. during teardown)
        for line in data.replace("\r", "\n").splitlines():
            if line.strip():
                self.log.emit(line.rstrip())

    def _on_stdout(self):
        try:
            self._buf += bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        except RuntimeError:
            return
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            self._handle_line(line.strip())

    def _handle_line(self, line: str):
        if not line.startswith("PROGRESS "):
            if line:
                self.log.emit(line)
            return
        try:
            ev = json.loads(line[len("PROGRESS "):])
        except json.JSONDecodeError:
            return
        kind = ev.get("event")
        if kind == "progress":
            pct = float(ev.get("pct", 0))
            self.progress.emit(int(pct))
            if ev.get("label"):
                self.phaseChanged.emit(ev["label"])
            elapsed = time.monotonic() - (self._t0 or time.monotonic())
            eta = elapsed * (100 - pct) / pct if pct > 0 else 0.0
            self.renderStats.emit(float(ev.get("fps", 0.0)), eta)
        elif kind == "done":
            self.progress.emit(100)
            self.finished.emit(ev)

    def _on_finished(self, code, status):
        if code != 0:
            self.failed.emit(f"Pipeline exited with code {code}.")
