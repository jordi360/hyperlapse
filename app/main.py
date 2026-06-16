"""Entry point: show the splash screen, then the main window."""

from __future__ import annotations

import os
import sys

# IMPORTANT (matches the proven cv_app setup): import the modules that pull in
# QtWebEngineWidgets *before* QApplication is created. We do NOT set
# AA_ShareOpenGLContexts — forcing a shared GL context is what crashed QtWebEngine
# on the NVIDIA/conda stack here; omitting it (as cv_app does) is stable.
from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QIcon

from . import config
from .splash import SplashScreen
from .main_window import MainWindow  # imports QtWebEngineWidgets at module load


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
