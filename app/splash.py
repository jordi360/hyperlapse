"""Splash screen shown at launch: logo, app name, version, author, quote, donate."""

from __future__ import annotations

import os

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (QApplication, QFrame, QLabel, QVBoxLayout, QWidget)

from . import config


class SplashScreen(QWidget):
    def __init__(self, duration_ms: int = 2400):
        super().__init__()
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.SplashScreen)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._duration = duration_ms
        self._on_done = None

        card = QFrame(self)
        card.setObjectName("card")
        card.setStyleSheet("""
            #card { background: #14181f; border-radius: 18px; }
            QLabel { color: #e8edf2; }
            #title { font-size: 34px; font-weight: 800; letter-spacing: 2px; }
            #ver   { color: #7f8c9b; font-size: 13px; }
            #quote { color: #aeb8c4; font-style: italic; font-size: 15px; }
            #author{ color: #cfd6de; font-size: 14px; }
            #donate a { color: #5fb0ff; text-decoration: none; }
        """)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(48, 40, 48, 34)
        lay.setSpacing(10)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        logo = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        if os.path.exists(config.LOGO_PATH):
            logo.setPixmap(QPixmap(config.LOGO_PATH).scaled(
                160, 160, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))
        lay.addWidget(logo)

        title = QLabel(config.APP_NAME.upper(), objectName="title",
                       alignment=Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(title)

        ver = QLabel(f"v{config.VERSION}", objectName="ver",
                     alignment=Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(ver)

        quote = QLabel(f"“{config.QUOTE}”", objectName="quote",
                       alignment=Qt.AlignmentFlag.AlignCenter)
        quote.setWordWrap(True)
        lay.addWidget(quote)

        author = QLabel(f"by {config.AUTHOR}", objectName="author",
                        alignment=Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(author)

        donate = QLabel(f'<a href="{config.DONATE_URL}">♥ Support this project</a>',
                        objectName="donate", alignment=Qt.AlignmentFlag.AlignCenter)
        donate.setOpenExternalLinks(True)
        lay.addWidget(donate)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(card)
        self.resize(420, 470)

    def start(self, on_done):
        """Show the splash, then call ``on_done`` after the duration elapses."""
        self._on_done = on_done
        self._center()
        self.show()
        QTimer.singleShot(self._duration, self._finish)

    def _finish(self):
        self.close()
        if self._on_done:
            self._on_done()

    def _center(self):
        screen = QApplication.primaryScreen()
        if screen:
            geo = screen.availableGeometry()
            self.move(geo.center().x() - self.width() // 2,
                      geo.center().y() - self.height() // 2)
