"""Luz junto al reloj de Windows."""
import logging

import pystray
from PIL import Image, ImageDraw

import plataforma as so
import reunion as r

log = logging.getLogger("auto")


class Luz:
    """Puntito en la bandeja de Windows (junto al reloj). Hilo propio de pystray: no toca el bucle de audio."""
    COLORES = {"verde": (52, 199, 89), "roja": (229, 57, 53)}

    def __init__(self, auto):
        self.auto = auto
        self.icono = pystray.Icon("Transcriptor.Reuniones.Auto", self.dibujo("verde"), "Reunión automática: escuchando",
                                  menu=pystray.Menu(
                                      pystray.MenuItem("Abrir Reunión", self.abrir, default=True),
                                      pystray.MenuItem("Ver reuniones grabadas", self.carpeta),
                                      pystray.MenuItem("Apagar grabación automática", self.apagar)))

    @classmethod
    def dibujo(cls, color):
        im = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.ellipse((8, 8, 56, 56), fill=cls.COLORES[color], outline=(20, 20, 20), width=4)
        return im

    def poner(self, color, texto):
        try:
            self.icono.icon = self.dibujo(color)
            self.icono.title = texto[:127]
        except Exception:
            log.exception("no se pudo cambiar la luz")

    def quitar(self):
        self.icono.stop()

    @staticmethod
    def abrir(*_):
        so.lanzar([so.python(ventana=True), str(so.AQUI / "ventana.pyw")])

    @staticmethod
    def carpeta(*_):
        so.ensenar(r.carpeta_base())

    def apagar(self, *_):
        self.auto.orden = "apagar"
        self.auto.ev.set()


def arrancar(auto):
    auto.luz = Luz(auto)
    auto.luz.icono.run_detached()
    auto.bucle()
