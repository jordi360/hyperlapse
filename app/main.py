"""Entry point: show the splash screen, then the main window."""

from __future__ import annotations

import os
import sys

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

# The interactive Leaflet map uses QtWebEngine (Chromium), which segfaults on
# some GPU/driver setups. It is opt-in (SV_GUI_WEBMAP=1); only then do we set up
# the GL context sharing it requires and harden its Chromium process.
if os.environ.get("SV_GUI_WEBMAP", "0") == "1":
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu --no-sandbox")
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)

from PyQt6.QtGui import QIcon

from . import config
from .splash import SplashScreen
from .main_window import MainWindow


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(config.APP_NAME)
    app.setApplicationVersion(config.VERSION)
    icon_path = os.path.join(config.ASSETS_DIR, "icon.png")
    if os.path.exists(icon_path):
        app.setWindowIcon(QIcon(icon_path))

    window = MainWindow()

    def show_main():
        window.show()

    splash = SplashScreen()
    splash.start(show_main)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
