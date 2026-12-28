"""Luz en la barra de Linux (Qt). Qt necesita el hilo principal, así que el bucle de audio va en otro.
Si el escritorio no tiene bandeja, la grabación automática funciona igual, solo que sin luz."""
import os
import signal
import sys
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

import plataforma as so
import reunion as r

COLORES = {"verde": "#34c759", "roja": "#e53935"}


class Luz(QObject):
    cambia = Signal(str, str)  # se emite desde el hilo del audio y se pinta en el de Qt

    def __init__(self, auto):
        super().__init__()
        self.auto = auto
        self.icono = QSystemTrayIcon(self.dibujo("verde"))
        self.icono.setToolTip("Reunión automática: escuchando")
        self.menu = QMenu()
        self.menu.addAction("Abrir Reunión", self.abrir)
        self.menu.addAction("Ver reuniones grabadas", lambda: so.ensenar(r.carpeta_base()))
        self.menu.addAction("Apagar grabación automática", self.apagar)
        self.icono.setContextMenu(self.menu)
        self.icono.activated.connect(lambda m: self.abrir() if m == QSystemTrayIcon.Trigger else None)
        self.cambia.connect(self._poner)
        self.icono.show()

    @staticmethod
    def dibujo(color):
        p = QPixmap(64, 64)
        p.fill(Qt.transparent)
        q = QPainter(p)
        q.setRenderHint(QPainter.Antialiasing)
        q.setBrush(QColor(COLORES[color]))
        q.drawEllipse(8, 8, 48, 48)
        q.end()
        return QIcon(p)

    def poner(self, color, texto):
        self.cambia.emit(color, texto)

    def _poner(self, color, texto):
        self.icono.setIcon(self.dibujo(color))
        self.icono.setToolTip(texto)

    def quitar(self):
        pass  # se va con el proceso

    @staticmethod
    def abrir():
        so.lanzar([so.python(), str(so.AQUI / "ventana.pyw")])

    def apagar(self):
        self.auto.orden = "apagar"
        self.auto.ev.set()


def arrancar(auto):
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return auto.bucle()
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    auto.luz = Luz(auto)
    threading.Thread(target=auto.bucle, daemon=True).start()
    app.exec()
