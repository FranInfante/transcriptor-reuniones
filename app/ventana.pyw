"""Ventana de Reuniones: grabar/parar, comprobar el audio, escuchar y revisar cada reunión.
Se lanza con pythonw (sin consola). Al terminar una transcripción abre el explorador en su carpeta.

Interfaz estilo Windows 11: PySide6 + PySide6-Fluent-Widgets, FluentWindow con menú lateral
(Grabar · Reuniones · Audio · Ajustes), Mica, claro/oscuro y acento del sistema, Segoe UI Variable
(Display 72/28/20, Body 14, Caption 12).
- Grabar: tarjeta principal con cronómetro y botón, audio en vivo (entrada y salida), cifras de la semana y recientes
  con su forma de onda.
- Reuniones: lista agrupada por día + detalle con las dos pistas (Tú / Ellos) para escuchar y la transcripción,
  separada por persona; pulsando una voz se le pone nombre.
- Audio: medidores grandes, «Probar micro» (graba 4 s y lo reproduce) y «Probar altavoces» (tono + comprobación
  de que la grabación lo capta).
Grabar y transcribir están en reunion.py; aquí solo está cómo se ve."""
import json
import os
import re
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import plataforma as so  # noqa: E402
import reunion as r  # noqa: E402

try:  # antes de crear la ventana: app propia en la barra
    from ctypes import windll
    windll.shell32.SetCurrentProcessExplicitAppUserModelID("Transcriptor.Reuniones")
except Exception:
    pass

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, QUrl, Signal  # noqa: E402
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen  # noqa: E402
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer  # noqa: E402
from PySide6.QtWidgets import (QAbstractButton, QApplication, QFileDialog, QFrame, QGridLayout,  # noqa: E402
                               QHBoxLayout, QListWidgetItem, QVBoxLayout, QWidget)
from qfluentwidgets import (BodyLabel, CaptionLabel, CardWidget, ComboBox, FluentIcon as FI,  # noqa: E402
                            FluentWindow, IconWidget, IndeterminateProgressBar, LineEdit, ListWidget,
                            FlowLayout, MessageBox, MessageBoxBase, NavigationItemPosition, PrimaryPushButton, ProgressBar, PushButton,
                            SearchLineEdit, SimpleCardWidget, SmoothScrollArea, StrongBodyLabel, SubtitleLabel,
                            SystemThemeListener, TextBrowser, Theme, ToolTipFilter, TransparentPushButton,
                            TransparentToolButton, isDarkTheme, qconfig, setFontFamilies, setTheme, setThemeColor,
                            themeColor)

AQUI = Path(__file__).resolve().parent
ICONO = str(AQUI / "reunion.ico")
ROJO, ROJO_HOVER, ROJO_OSC = QColor("#c42b1c"), QColor("#d13b2c"), QColor("#a42515")

NOMBRES = {"teams": "Teams", "meet": "Google Meet", "zoom": "Zoom", "discord": "Discord", "slack": "Slack",
           "outlook": "Outlook", "webex": "Webex", "web": "Navegador", "jitsi": "Jitsi", "whereby": "Whereby",
           "goto": "GoTo", "hirevue": "HireVue", "skype": "Skype", "manual": "Manual"}
COLOR_PLAT = {"teams": "#6264a7", "meet": "#00897b", "zoom": "#2d8cff", "discord": "#5865f2", "slack": "#4a154b",
              "manual": "#8a8886"}
MESES = "ene feb mar abr may jun jul ago sep oct nov dic".split()
DIAS = "lunes martes miércoles jueves viernes sábado domingo".split()
RUIDO = {"calendar", "calendario", "meeting join", "chat", "microsoft teams", "teams", "google meet", "meet", "zoom"}


# ───────────────────────── utilidades ─────────────────────────
def limpio(titulo):
    """«Calendar | Meeting join | Weekly Security meeting | Microsoft Teams» → «Weekly Security meeting»."""
    partes = [p.strip() for p in (titulo or "").replace(" - ", " | ").split("|")]
    buenas = [p for p in partes if p and p.lower() not in RUIDO]
    return " · ".join(buenas) or (titulo or "")


def titulo_de(x):
    return limpio(x["titulo"]) or r.sin_etiquetas(x["carpeta"].name)


def mmss(s):
    s = int(s)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


def fecha_corta(i):
    return f"{i.day} {MESES[i.month - 1]} {i:%H:%M}"


def color(claro, oscuro):
    return oscuro if isDarkTheme() else claro


def gris():
    return color("#5f5f5f", "#c5c5c5")


def texto():
    return color("#1a1a1a", "#ffffff")


def verde():
    return color("#0f7b0f", "#6ccb5f")


def ambar():
    return color("#9d5d00", "#fce100")


def rojo_txt():
    return color("#c42b1c", "#ff99a4")


def color_ellos():
    return QColor(color("#0b7a6e", "#4cc2b0"))


def pintar(lbl, c):
    lbl.setTextColor(QColor(c), QColor(c))


def letra(px, peso=QFont.Normal, display=False, cifras=False):
    """Segoe UI Variable: «Display» para lo grande, «Text» para lo normal (como Windows 11)."""
    f = QFont("Segoe UI Variable Display" if display else "Segoe UI Variable Text")
    f.setPixelSize(px)
    f.setWeight(peso)
    if cifras:  # cifras de ancho fijo: el cronómetro no baila
        try:
            f.setFeature(QFont.Tag("tnum"), 1)
        except Exception:
            pass
    return f


def etiqueta(t, px, peso=QFont.Normal, display=False, cifras=False):
    lbl = BodyLabel(t)
    lbl.setFont(letra(px, peso, display, cifras))
    return lbl


def aviso(padre, texto_, pregunta=False, titulo="Reuniones"):
    """Mensaje dentro de la ventana (estilo Windows 11). Con pregunta=True devuelve True si dice Sí."""
    m = MessageBox(titulo, texto_, padre)
    if pregunta:
        m.yesButton.setText("Sí")
        m.cancelButton.setText("No")
    else:
        m.yesButton.setText("Vale")
        m.cancelButton.hide()
    return bool(m.exec())


def con_ayuda(w, t):
    w.setToolTip(t)
    w.installEventFilter(ToolTipFilter(w))
    return w


def abrir_reunion(x):
    tr = x["carpeta"] / "transcripcion.md"
    if tr.exists():
        so.ensenar(tr)
    else:
        so.ensenar(x["carpeta"])


def picos(ruta, n=400):
    """Forma de onda de un wav (16 kHz mono int16): n valores 0..1 (dB de −60 a 0) y la media en dB.
    Lee como mucho ~2 M muestras saltando (rápido también en reuniones de una hora)."""
    try:
        with open(ruta, "rb") as f:
            crudo = f.read(44)
            tam = os.fstat(f.fileno()).st_size
            total = (tam - 44) // 2
            if total < n * 4:
                return None
            paso = max(1, total // 2_000_000)
            if paso == 1:
                d = np.frombuffer(f.read(), dtype=np.int16)
            else:  # leer en bloques de 1600 muestras repartidos por todo el fichero
                bloques = min(total // 1600, 1250)
                partes = []
                for k in range(bloques):
                    f.seek(44 + int(k * (total - 1600) / max(1, bloques - 1)) * 2)
                    partes.append(np.frombuffer(f.read(3200), dtype=np.int16))
                d = np.concatenate(partes)
        del crudo
        d = d.astype(np.float32) / 32768
        m = len(d) // n * n
        b = d[:m].reshape(n, -1)
        rms = np.sqrt((b * b).mean(axis=1))
        db = 20 * np.log10(rms + 1e-6)
        media = float(20 * np.log10(np.sqrt(np.mean(d * d)) + 1e-6))
        return np.clip((db + 60) / 60, 0, 1), media
    except Exception:
        return None


class Puente(QObject):
    """Para pasar resultados de hilos a la interfaz sin colgarla."""
    listo = Signal(str, object)


# ───────────────────────── audio en vivo ─────────────────────────
class Monitor:
    """Escucha el micro y la salida predeterminados (como la grabación) para los medidores, sin guardar nada.
    Cada pocos segundos vuelve a mirar cuál es el predeterminado, por si se cambia en Windows."""

    def __init__(self):
        self.niveles = {"in": -120.0, "out": -120.0}
        self.nombres = {"in": "…", "out": "…"}
        self.error = {"in": "", "out": ""}
        self.activo = threading.Event()
        self._fin = threading.Event()
        for k in ("in", "out"):
            threading.Thread(target=self._bucle, args=(k,), daemon=True).start()

    def _bucle(self, k):
        while not self._fin.is_set():
            if not self.activo.wait(0.5):
                self.niveles[k] = -120.0
                continue
            try:
                import soundcard as sc
                if k == "in":
                    disp = sc.default_microphone()
                else:
                    disp = so.altavoz_como_micro(sc)
                self.nombres[k] = disp.name
                self.error[k] = ""
                with disp.recorder(samplerate=r.TASA, channels=1, blocksize=800) as rec:
                    t0 = time.time()
                    while self.activo.is_set() and not self._fin.is_set() and time.time() - t0 < 4:
                        d = rec.record(numframes=800)[:, 0]
                        self.niveles[k] = float(20 * np.log10(np.sqrt(np.mean(d * d)) + 1e-6))
            except Exception as e:
                self.error[k] = str(e)[:120]
                self.niveles[k] = -120.0
                time.sleep(2)

    def parar(self):
        self._fin.set()


class Medidor(QWidget):
    """Barra de nivel por segmentos (−60…0 dB, verde/ámbar/rojo) con pico retenido e historial de 8 s."""

    def __init__(self, alto=96, color_onda=None):
        super().__init__()
        self.setMinimumHeight(alto)
        self.db, self.pico, self.t_pico = -120.0, -120.0, 0
        self.hist = deque([0.0] * 160, maxlen=160)
        self.color_onda = color_onda

    def poner(self, db):
        # suavizado como un vúmetro: sube rápido, baja despacio
        self.db = db if db > self.db else self.db + (db - self.db) * 0.25
        if db > self.pico or time.time() - self.t_pico > 1.5:
            self.pico, self.t_pico = db, time.time()
        self.hist.append(max(0.0, min(1.0, (db + 60) / 60)))
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        # historial (onda que avanza)
        alto_h = h - 22
        c = QColor(self.color_onda or themeColor())
        n = len(self.hist)
        ancho = w / n
        mid = alto_h / 2
        for i, v in enumerate(self.hist):
            a = max(1.0, v * (alto_h / 2 - 2))
            cc = QColor(c)
            cc.setAlphaF(0.25 + 0.75 * i / n)
            p.setPen(Qt.NoPen)
            p.setBrush(cc)
            p.drawRoundedRect(QRectF(i * ancho + 0.5, mid - a, max(1.2, ancho - 1.2), 2 * a), 1, 1)
        # barra de segmentos
        seg, hueco = 40, 2
        y = h - 12
        sw = (w - hueco * (seg - 1)) / seg
        nivel = (self.db + 60) / 60 * seg
        apagado = QColor(255, 255, 255, 28) if isDarkTheme() else QColor(0, 0, 0, 22)
        for i in range(seg):
            if i < nivel:
                col = QColor("#c42b1c") if i >= seg * 0.9 else QColor("#e0a100") if i >= seg * 0.75 else \
                    QColor(color("#0f7b0f", "#6ccb5f"))
            else:
                col = apagado
            p.setBrush(col)
            p.drawRoundedRect(QRectF(i * (sw + hueco), y, sw, 10), 2, 2)
        if self.pico > -60:
            x = (self.pico + 60) / 60 * w
            p.setBrush(QColor(texto()))
            p.drawRoundedRect(QRectF(min(w - 3, x), y - 2, 3, 14), 1, 1)


def veredicto(hist_db):
    """Qué decir del nivel según lo más alto de los últimos segundos."""
    m = max(hist_db) if hist_db else -120
    if m < -60:
        return "Sin sonido ahora mismo", rojo_txt()
    if m < r.MUDA_DB:
        return "Llega bajo", ambar()
    return "Llega bien", verde()


class TarjetaAudio(SimpleCardWidget):
    """Medidor con título, dispositivo, dB y veredicto. tipo = in (tu micro) / out (lo que suena)."""

    def __init__(self, tipo, grande=False):
        super().__init__()
        self.tipo = tipo
        v = QVBoxLayout(self)
        v.setContentsMargins(18, 14, 18, 14)
        v.setSpacing(6)
        arriba = QHBoxLayout()
        arriba.setSpacing(10)
        ic = IconWidget(FI.MICROPHONE if tipo == "in" else FI.SPEAKERS)
        ic.setFixedSize(18, 18)
        arriba.addWidget(ic)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.titulo = StrongBodyLabel("Entrada · tu micro" if tipo == "in" else "Salida · lo que suena")
        if grande:
            self.titulo.setFont(letra(18, QFont.DemiBold, display=True))
        self.disp = CaptionLabel("…")
        col.addWidget(self.titulo)
        col.addWidget(self.disp)
        arriba.addLayout(col, 1)
        self.db = etiqueta("— dB", 26 if grande else 20, QFont.DemiBold, display=True, cifras=True)
        arriba.addWidget(self.db, 0, Qt.AlignTop)
        v.addLayout(arriba)
        self.medidor = Medidor(120 if grande else 70, None if tipo == "in" else color_ellos())
        v.addWidget(self.medidor, 1)
        self.nota = CaptionLabel("")
        v.addWidget(self.nota)
        self.ult = deque(maxlen=60)  # ~3 s a 20 por segundo

    def poner(self, nombre, db, error=""):
        self.disp.setText(self.disp.fontMetrics().elidedText(error or nombre, Qt.ElideRight, max(120, self.width() - 140)))
        self.disp.setToolTip(error or nombre)
        pintar(self.disp, rojo_txt() if error else gris())
        self.medidor.color_onda = None if self.tipo == "in" else color_ellos()
        self.medidor.poner(db)
        self.ult.append(db)
        self.db.setText(f"{db:.0f} dB" if db > -100 else "— dB")
        t, c = veredicto(list(self.ult))
        if self.tipo == "out" and t == "Sin sonido ahora mismo":
            t, c = "Sin sonido ahora mismo (normal si no suena nada)", gris()
        self.nota.setText("● " + t)
        pintar(self.nota, c)


# ───────────────────────── piezas de la pantalla Grabar ─────────────────────────
class BotonGrabar(QAbstractButton):
    """Botón redondo como el de la Grabadora de Windows: círculo rojo con punto (grabar) o cuadrado (parar),
    con un halo que late mientras graba."""

    def __init__(self, f):
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(112, 112)
        self.clicked.connect(f)
        self.estado = "grabar"
        self.fase = 0.0
        self.setAccessibleName("Grabar")
        con_ayuda(self, "Grabar (Intro)")
        self._encima = self._pulsado = False

    def modo(self, m):
        self.estado = m
        self.setEnabled(m != "parando")
        self.setAccessibleName({"grabar": "Grabar", "parar": "Parar", "parando": "Parando"}[m])
        self.setToolTip({"grabar": "Grabar (Intro)", "parar": "Parar y transcribir", "parando": "Parando…"}[m])
        self.update()

    def enterEvent(self, e):
        self._encima = True
        self.update()

    def leaveEvent(self, e):
        self._encima = self._pulsado = False
        self.update()

    def mousePressEvent(self, e):
        self._pulsado = True
        self.update()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        self._pulsado = False
        self.update()
        super().mouseReleaseEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r_ = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        if self.estado == "parar":  # halo que late
            a = 0.5 + 0.5 * np.sin(self.fase)
            halo = QColor(ROJO)
            halo.setAlphaF(0.10 + 0.18 * a)
            p.setPen(Qt.NoPen)
            p.setBrush(halo)
            p.drawEllipse(r_)
        p.setPen(QPen(QColor(255, 255, 255, 40) if isDarkTheme() else QColor(0, 0, 0, 28), 1.5))
        p.setBrush(QColor(255, 255, 255, 12) if isDarkTheme() else QColor(255, 255, 255, 200))
        p.drawEllipse(r_.adjusted(8, 8, -8, -8))
        interior = r_.adjusted(16, 16, -16, -16)
        c = QColor("#6b6b6b") if self.estado == "parando" else \
            ROJO_OSC if self._pulsado else ROJO_HOVER if self._encima else ROJO
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        p.drawEllipse(interior)
        p.setBrush(QColor("white"))
        cx, cy = interior.center().x(), interior.center().y()
        if self.estado == "grabar":
            p.drawEllipse(QRectF(cx - 11, cy - 11, 22, 22))
        else:
            p.drawRoundedRect(QRectF(cx - 12, cy - 12, 24, 24), 5, 5)


class Heroe(QFrame):
    """Tarjeta principal con un degradado suave del color de acento (rojo mientras graba)."""

    def __init__(self):
        super().__init__()
        self.grabando = False

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rc = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        camino = QPainterPath()
        camino.addRoundedRect(rc, 10, 10)
        base = QColor(255, 255, 255, 13) if isDarkTheme() else QColor(255, 255, 255, 190)
        p.fillPath(camino, base)
        c = QColor(ROJO if self.grabando else themeColor())
        g = QLinearGradient(rc.topLeft(), rc.bottomRight())
        c1 = QColor(c)
        c1.setAlphaF(0.30 if isDarkTheme() else 0.20)
        c2 = QColor(c)
        c2.setAlphaF(0.0)
        g.setColorAt(0, c1)
        g.setColorAt(0.65, c2)
        p.fillPath(camino, g)
        p.setPen(QPen(QColor(255, 255, 255, 22) if isDarkTheme() else QColor(0, 0, 0, 20), 1))
        p.drawPath(camino)


class Cifra(SimpleCardWidget):
    """Una cifra grande con su explicación (Esta semana, Horas, Sin transcribir…)."""

    def __init__(self, icono, titulo):
        super().__init__()
        self.setFixedHeight(92)
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 12, 16, 12)
        v.setSpacing(2)
        arriba = QHBoxLayout()
        arriba.setSpacing(8)
        ic = IconWidget(icono)
        ic.setFixedSize(14, 14)
        arriba.addWidget(ic)
        self.titulo = CaptionLabel(titulo)
        arriba.addWidget(self.titulo, 1)
        v.addLayout(arriba)
        self.valor = etiqueta("—", 28, QFont.DemiBold, display=True, cifras=True)
        v.addWidget(self.valor)
        self.sub = CaptionLabel("")
        v.addWidget(self.sub)


class MiniOnda(QWidget):
    """Forma de onda pequeña (tarjetas de recientes)."""

    def __init__(self, alto=34):
        super().__init__()
        self.setFixedHeight(alto)
        self.datos = None

    def poner(self, d):
        self.datos = d
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.setPen(Qt.NoPen)
        if self.datos is None:
            p.setBrush(QColor(128, 128, 128, 40))
            p.drawRoundedRect(QRectF(0, h / 2 - 1, w, 2), 1, 1)
            return
        n = len(self.datos)
        paso = w / n
        c = QColor(themeColor())
        for i, v in enumerate(self.datos):
            a = max(1.0, float(v) * (h / 2 - 1))
            p.setBrush(c)
            p.drawRoundedRect(QRectF(i * paso, h / 2 - a, max(1.5, paso - 1.5), 2 * a), 1, 1)


class TarjetaReciente(CardWidget):
    """Reunión reciente: plataforma, título, fecha y duración, y su forma de onda. Clic: la abre en Reuniones."""

    def __init__(self, x, al_abrir):
        super().__init__()
        self.x = x
        self.setFixedHeight(124)
        self.setCursor(Qt.PointingHandCursor)
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 12, 14, 12)
        v.setSpacing(4)
        arriba = QHBoxLayout()
        arriba.setSpacing(6)
        punto = QLabelColor(COLOR_PLAT.get(x["plataforma"], "#8a8886"))
        arriba.addWidget(punto, 0, Qt.AlignVCenter)
        plat = CaptionLabel(NOMBRES.get(x["plataforma"], x["plataforma"]) + (" · auto" if x["auto"] else ""))
        pintar(plat, gris())
        arriba.addWidget(plat, 1)
        dur = CaptionLabel(mmss(x["duracion_s"]))
        pintar(dur, gris())
        arriba.addWidget(dur)
        v.addLayout(arriba)
        t = StrongBodyLabel()
        t.setText(t.fontMetrics().elidedText(titulo_de(x), Qt.ElideRight, 200))
        t.setToolTip(x["titulo"])
        v.addWidget(t)
        sub = CaptionLabel(fecha_corta(x["inicio"]) + ("" if x["transcripcion"] else " · sin transcribir"))
        pintar(sub, gris() if x["transcripcion"] else ambar())
        v.addWidget(sub)
        self.onda = MiniOnda(30)
        v.addWidget(self.onda)
        self.clicked.connect(lambda: al_abrir(x))


class QLabelColor(QWidget):
    """Punto de color de la plataforma."""

    def __init__(self, c, d=8):
        super().__init__()
        self.c = QColor(c)
        self.setFixedSize(d, d)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(self.c)
        p.drawEllipse(QRectF(self.rect()))


class FilaAjuste(SimpleCardWidget):
    """Tarjeta de ajuste como en Configuración de Windows 11: icono, título, explicación y controles a la derecha."""

    def __init__(self, icono, titulo, t=""):
        super().__init__()
        self.setFixedHeight(72)
        h = QHBoxLayout(self)
        h.setContentsMargins(18, 10, 14, 10)
        h.setSpacing(14)
        self.icono = IconWidget(icono)
        self.icono.setFixedSize(20, 20)
        h.addWidget(self.icono)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.titulo = BodyLabel(titulo)
        self.texto = CaptionLabel(t)
        col.addStretch()
        col.addWidget(self.titulo)
        col.addWidget(self.texto)
        col.addStretch()
        h.addLayout(col, 1)
        self.controles = QHBoxLayout()
        self.controles.setSpacing(8)
        h.addLayout(self.controles)


def pagina(nombre, titulo, sub=""):
    """Página con scroll, título grande (28) y subtítulo. Devuelve (página, layout del contenido)."""
    sc = SmoothScrollArea()
    sc.setObjectName(nombre)
    sc.setWidgetResizable(True)
    sc.setStyleSheet("QScrollArea{background:transparent;border:none}")
    w = QWidget()
    w.setObjectName(nombre + "_w")
    w.setStyleSheet(f"#{nombre}_w{{background:transparent}}")
    v = QVBoxLayout(w)
    v.setContentsMargins(36, 20, 36, 28)
    v.setSpacing(14)
    t = etiqueta(titulo, 28, QFont.DemiBold, display=True)
    v.addWidget(t)
    if sub:
        s = CaptionLabel(sub)
        s.setWordWrap(True)
        v.addWidget(s)
        sc.sub = s
    sc.setWidget(w)
    return sc, v


# ───────────────────────── pantalla Reuniones ─────────────────────────
class Onda(QWidget):
    """Forma de onda de una pista para escuchar: lo ya oído en color, clic para saltar."""
    saltar = Signal(float)

    def __init__(self, c):
        super().__init__()
        self.setMinimumHeight(64)
        self.setCursor(Qt.PointingHandCursor)
        self.datos, self.pos, self.c, self.activa = None, 0.0, c, False

    def mousePressEvent(self, e):
        if self.datos is not None:
            self.saltar.emit(max(0.0, min(1.0, e.position().x() / self.width())))

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.setPen(Qt.NoPen)
        if self.datos is None:
            p.setBrush(QColor(128, 128, 128, 40))
            p.drawRoundedRect(QRectF(0, h / 2 - 1, w, 2), 1, 1)
            return
        n = len(self.datos)
        paso = w / n
        c = QColor(self.c() if callable(self.c) else self.c)
        tenue = QColor(c)
        tenue.setAlphaF(0.35)
        for i, v in enumerate(self.datos):
            a = max(1.0, float(v) * (h / 2 - 2))
            p.setBrush(c if (self.activa and i / n <= self.pos) else tenue if self.activa else c)
            p.drawRoundedRect(QRectF(i * paso, h / 2 - a, max(1.5, paso - 1.2), 2 * a), 1, 1)
        if self.activa:
            p.setBrush(QColor(texto()))
            p.drawRect(QRectF(self.pos * w - 1, 0, 2, h))


class FilaPista(QWidget):
    """Una pista (Tú / Ellos): botón de escuchar, nombre, media en dB y su onda."""

    def __init__(self, nombre, c, al_tocar):
        super().__init__()
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        arriba = QHBoxLayout()
        arriba.setSpacing(10)
        self.boton = con_ayuda(TransparentToolButton(FI.PLAY), "Escuchar esta pista")
        self.boton.clicked.connect(al_tocar)
        arriba.addWidget(self.boton)
        self.nombre = StrongBodyLabel(nombre)
        arriba.addWidget(self.nombre)
        self.info = CaptionLabel("")
        arriba.addWidget(self.info, 1)
        self.tiempo = CaptionLabel("")
        self.tiempo.setFont(letra(12, cifras=True))
        arriba.addWidget(self.tiempo)
        v.addLayout(arriba)
        self.onda = Onda(c)
        v.addWidget(self.onda)


class DialogoVoz(MessageBoxBase):
    """Poner nombre a una voz de la transcripción."""

    def __init__(self, nombre, otras, parent):
        super().__init__(parent)
        self.viewLayout.addWidget(SubtitleLabel(f"¿Quién es «{nombre}»?"))
        nota = CaptionLabel("Cambia en toda la transcripción de esta reunión."
                            + (" Si pones el nombre de otra voz, se juntan en una." if otras else ""))
        pintar(nota, gris())
        self.viewLayout.addWidget(nota)
        self.campo = LineEdit()
        self.campo.setPlaceholderText("Nombre")
        self.campo.setClearButtonEnabled(True)
        self.campo.returnPressed.connect(lambda: self.yesButton.isEnabled() and self.yesButton.click())
        self.campo.textChanged.connect(lambda t: self.yesButton.setEnabled(bool(t.strip())))
        self.viewLayout.addWidget(self.campo)
        self.yesButton.setText("Guardar")
        self.yesButton.setEnabled(False)
        self.cancelButton.setText("Cancelar")
        self.widget.setMinimumWidth(380)
        self.campo.setFocus()


class FilaLista(QWidget):
    """Fila de la lista de reuniones (dentro del ListWidget de Fluent, que pinta la selección)."""

    def __init__(self, x):
        super().__init__()
        self.setAttribute(Qt.WA_TranslucentBackground)
        h = QHBoxLayout(self)
        h.setContentsMargins(14, 6, 12, 6)
        h.setSpacing(10)
        h.addWidget(QLabelColor(COLOR_PLAT.get(x["plataforma"], "#8a8886")), 0, Qt.AlignVCenter)
        col = QVBoxLayout()
        col.setSpacing(0)
        t = BodyLabel()
        t.setText(t.fontMetrics().elidedText(titulo_de(x), Qt.ElideRight, 230))
        col.addWidget(t)
        s = CaptionLabel(f"{x['inicio']:%H:%M} · {NOMBRES.get(x['plataforma'], x['plataforma'])}"
                         + ("" if x["transcripcion"] else " · sin transcribir"))
        pintar(s, gris() if x["transcripcion"] else ambar())
        col.addWidget(s)
        h.addLayout(col, 1)
        d = CaptionLabel(mmss(x["duracion_s"]))
        d.setFont(letra(12, cifras=True))
        pintar(d, gris())
        h.addWidget(d)


def nombre_dia(d):
    hoy = datetime.now().date()
    if d == hoy:
        return "Hoy"
    if d == hoy - timedelta(days=1):
        return "Ayer"
    return f"{DIAS[d.weekday()].capitalize()} {d.day} {MESES[d.month - 1]}" + (f" {d.year}" if d.year != hoy.year else "")


# ───────────────────────── ventana ─────────────────────────
class App(FluentWindow):
    def __init__(self):
        super().__init__()
        self.g, self.cola, self.carpeta, self.t_parada = None, None, None, 0
        self.setWindowTitle("Reuniones")
        self.setWindowIcon(QIcon(ICONO))
        zona = QApplication.primaryScreen().availableGeometry()  # que quepa encima de la barra de tareas
        self.setMinimumSize(min(1080, zona.width() - 40), min(680, zona.height() - 40))
        self.resize(min(1240, zona.width() - 40), min(820, zona.height() - 20))
        self.move(zona.center() - self.rect().center())
        self.puente = Puente()
        self.puente.listo.connect(self._resultado)
        self.hilos = ThreadPoolExecutor(2)
        self.cache_ondas = {}
        self.base = str(r.carpeta_base())
        self.auto_intentos = 0
        self.datos = []
        self.sel = None
        self.monitor = Monitor()

        self.p_grabar = self._pagina_grabar()
        self.p_reuniones = self._pagina_reuniones()
        self.p_audio = self._pagina_audio()
        self.p_ajustes = self._pagina_ajustes()
        self.addSubInterface(self.p_grabar, FI.MICROPHONE, "Grabar")
        self.addSubInterface(self.p_reuniones, FI.HISTORY, "Reuniones")
        self.addSubInterface(self.p_audio, FI.SPEAKERS, "Comprobar audio")
        self.addSubInterface(self.p_ajustes, FI.SETTING, "Ajustes", NavigationItemPosition.BOTTOM)
        self.navigationInterface.setExpandWidth(220)
        self.navigationInterface.setMinimumExpandWidth(1000)
        self.navigationInterface.setReturnButtonVisible(False)
        self.navigationInterface.expand(useAni=False)
        self.stackedWidget.currentChanged.connect(lambda _: self._al_cambiar_pagina())

        self.player = QMediaPlayer(self)
        self.salida_audio = QAudioOutput(self)
        self.player.setAudioOutput(self.salida_audio)
        self.player.positionChanged.connect(self._pos_audio)
        self.player.playbackStateChanged.connect(lambda _: self._iconos_play())
        self.sonando = None  # "yo.wav" / "ellos.wav"
        self._salto = None
        self.player.mediaStatusChanged.connect(self._aplicar_salto)

        self.bloquear = (self.nombre, self.b_cambiar, self.b_defecto)
        self.vista("listo")
        self.cargar_recientes()
        self.mirar_auto()
        if r.en_curso():
            self.estado.setText("Ojo: ya hay otra grabación en curso")
            self.ruta.setText("(desde la línea de órdenes o la automática)")
        self.reloj = QTimer(self)
        self.reloj.timeout.connect(self.tic)
        self.reloj.start(500)
        self.vumetro = QTimer(self)
        self.vumetro.timeout.connect(self.medir)
        self.vumetro.start(50)

        self.tema = SystemThemeListener(self)  # sigue el claro/oscuro de Windows en vivo
        self.tema.start()
        qconfig.themeChanged.connect(lambda _: self.colores())
        self.colores()

    # ── construcción de páginas ──
    def _pagina_grabar(self):
        sc, v = pagina("grabar", self._saludo())
        self.saludo = v.itemAt(0).widget()
        fila = QHBoxLayout()
        fila.setSpacing(14)

        self.heroe = Heroe()
        self.heroe.setMinimumHeight(400)
        hl = QVBoxLayout(self.heroe)
        hl.setContentsMargins(32, 26, 32, 24)
        hl.setSpacing(0)
        self.estado = SubtitleLabel("Listo para grabar")
        self.estado.setAlignment(Qt.AlignCenter)
        self.estado.setWordWrap(True)
        hl.addWidget(self.estado)
        self.crono = etiqueta("00:00", 72, QFont.DemiBold, display=True, cifras=True)
        self.crono.setAlignment(Qt.AlignCenter)
        hl.addWidget(self.crono)
        self.ruta = CaptionLabel("")
        self.ruta.setAlignment(Qt.AlignCenter)
        self.ruta.setWordWrap(True)
        hl.addWidget(self.ruta)
        hl.addSpacing(14)
        self.boton = BotonGrabar(self.alternar)
        hl.addWidget(self.boton, 0, Qt.AlignHCenter)
        hl.addSpacing(14)
        centro = QWidget()
        centro.setMaximumWidth(440)
        cl = QVBoxLayout(centro)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(10)
        self.nombre = LineEdit()
        self.nombre.setPlaceholderText("Nombre de la reunión (opcional)")
        self.nombre.setClearButtonEnabled(True)
        self.nombre.setFixedHeight(38)
        self.nombre.returnPressed.connect(lambda: None if self.g else self.alternar())
        cl.addWidget(self.nombre)
        self.pista_nota = CaptionLabel("Vacío = reunion-HHMM · Graba dos pistas: tu micro y lo que suena")
        self.pista_nota.setAlignment(Qt.AlignCenter)
        cl.addWidget(self.pista_nota)
        self.barra = ProgressBar()
        self.barra.setRange(0, 100)
        cl.addWidget(self.barra)
        self.espera = IndeterminateProgressBar()  # en cola / cargando el modelo: aún no hay %
        cl.addWidget(self.espera)
        self.progreso = CaptionLabel("")
        self.progreso.setAlignment(Qt.AlignCenter)
        self.progreso.setWordWrap(True)
        cl.addWidget(self.progreso)
        hl.addWidget(centro, 0, Qt.AlignHCenter)
        hl.addStretch()
        fila.addWidget(self.heroe, 3)

        derecha = QVBoxLayout()
        derecha.setSpacing(10)
        cab = QHBoxLayout()
        cab.addWidget(StrongBodyLabel("Audio en vivo"))
        cab.addStretch()
        b = TransparentPushButton(FI.SPEAKERS, "Comprobar")
        b.clicked.connect(lambda: self.switchTo(self.p_audio))
        cab.addWidget(b)
        derecha.addLayout(cab)
        self.a_in, self.a_out = TarjetaAudio("in"), TarjetaAudio("out")
        derecha.addWidget(self.a_in, 1)
        derecha.addWidget(self.a_out, 1)
        cont = QWidget()
        cont.setLayout(derecha)
        cont.setFixedWidth(380)
        fila.addWidget(cont)
        v.addLayout(fila)

        cifras = QHBoxLayout()
        cifras.setSpacing(14)
        self.c_semana = Cifra(FI.CALENDAR, "Esta semana")
        self.c_horas = Cifra(FI.STOP_WATCH, "Tiempo grabado (semana)")
        self.c_pend = Cifra(FI.DOCUMENT, "Transcripciones")
        self.c_auto = Cifra(FI.ROBOT, "Grabación automática")
        for c in (self.c_semana, self.c_horas, self.c_pend, self.c_auto):
            cifras.addWidget(c)
        v.addLayout(cifras)

        cab = QHBoxLayout()
        cab.addWidget(etiqueta("Recientes", 20, QFont.DemiBold, display=True))
        cab.addStretch()
        b = con_ayuda(TransparentToolButton(FI.SYNC), "Actualizar")
        b.clicked.connect(self.cargar_recientes)
        cab.addWidget(b)
        b = TransparentPushButton(FI.RIGHT_ARROW, "Ver todas")
        b.clicked.connect(self.ver)
        cab.addWidget(b)
        v.addSpacing(4)
        v.addLayout(cab)
        self.rec_grid = QGridLayout()
        self.rec_grid.setSpacing(12)
        v.addLayout(self.rec_grid)
        v.addStretch()
        return sc

    def _pagina_reuniones(self):
        w = QWidget()
        w.setObjectName("reuniones")
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)

        izq = QFrame()
        izq.setObjectName("listaizq")
        izq.setFixedWidth(340)
        il = QVBoxLayout(izq)
        il.setContentsMargins(20, 20, 12, 16)
        il.setSpacing(10)
        il.addWidget(etiqueta("Reuniones", 28, QFont.DemiBold, display=True))
        self.cuenta = CaptionLabel("")
        il.addWidget(self.cuenta)
        self.buscar = SearchLineEdit()
        self.buscar.setPlaceholderText("Buscar por título")
        self.buscar.textChanged.connect(lambda _: self.pintar_lista())
        il.addWidget(self.buscar)
        self.combo = ComboBox()
        self.combo.currentIndexChanged.connect(lambda _: self.pintar_lista())
        il.addWidget(self.combo)
        self.lista = ListWidget()
        self.lista.setStyleSheet("ListWidget{background:transparent;border:none}")
        self.lista.currentItemChanged.connect(lambda it, _: self._elegido(it))
        il.addWidget(self.lista, 1)
        h.addWidget(izq)
        self.listaizq = izq

        sc, v = pagina("detalle", "Elige una reunión")
        self.d_titulo = v.itemAt(0).widget()
        self.d_titulo.setWordWrap(True)
        chips = QHBoxLayout()
        chips.setSpacing(8)
        self.d_chips = []
        for _ in range(4):
            c = CaptionLabel("")
            self.d_chips.append(c)
            chips.addWidget(c)
        chips.addStretch()
        v.addLayout(chips)

        audio = SimpleCardWidget()
        al = QVBoxLayout(audio)
        al.setContentsMargins(20, 16, 20, 18)
        al.setSpacing(14)
        cab = QHBoxLayout()
        cab.addWidget(etiqueta("Audio", 20, QFont.DemiBold, display=True))
        cab.addStretch()
        self.d_nota_audio = CaptionLabel("Toca ▶ para escuchar una pista; toca la onda para saltar")
        pintar(self.d_nota_audio, gris())
        cab.addWidget(self.d_nota_audio)
        al.addLayout(cab)
        self.f_yo = FilaPista("Tú · micro", lambda: themeColor(), lambda: self.tocar("yo.wav"))
        self.f_ellos = FilaPista("Ellos · lo que sonó", color_ellos, lambda: self.tocar("ellos.wav"))
        self.f_yo.onda.saltar.connect(lambda f: self.saltar("yo.wav", f))
        self.f_ellos.onda.saltar.connect(lambda f: self.saltar("ellos.wav", f))
        al.addWidget(self.f_yo)
        al.addWidget(self.f_ellos)
        v.addWidget(audio)

        tr = SimpleCardWidget()
        tl = QVBoxLayout(tr)
        tl.setContentsMargins(20, 16, 20, 18)
        tl.setSpacing(10)
        cab = QHBoxLayout()
        cab.addWidget(etiqueta("Transcripción", 20, QFont.DemiBold, display=True))
        self.d_interv = CaptionLabel("")
        cab.addWidget(self.d_interv, 0, Qt.AlignBottom)
        cab.addStretch()
        self.b_abrir_tr = PrimaryPushButton(FI.DOCUMENT, "Abrir")
        self.b_abrir_tr.clicked.connect(lambda: self.sel and abrir_reunion(self.sel))
        cab.addWidget(self.b_abrir_tr)
        b = PushButton(FI.FOLDER, "Carpeta")
        b.clicked.connect(lambda: self.sel and so.ensenar(self.sel["carpeta"]))
        cab.addWidget(b)
        tl.addLayout(cab)
        self.d_voces = QWidget()  # un botón por persona: al pulsarlo se le pone nombre
        self.d_voces_l = FlowLayout(self.d_voces)
        self.d_voces_l.setContentsMargins(0, 0, 0, 0)
        self.d_voces_l.setHorizontalSpacing(8)
        self.d_voces_l.setVerticalSpacing(8)
        tl.addWidget(self.d_voces)
        self.d_texto = TextBrowser()
        self.d_texto.setMinimumHeight(320)
        self.d_texto.setOpenExternalLinks(False)
        tl.addWidget(self.d_texto, 1)
        v.addWidget(tr, 1)
        h.addWidget(sc, 1)
        return w

    def _pagina_audio(self):
        sc, v = pagina("audio", "Comprobar audio",
                       "La grabación usa siempre el micro y los altavoces predeterminados del sistema: estos de aquí. "
                       "Habla y mira la barra de entrada; pon algo a sonar y mira la de salida.")
        fila = QHBoxLayout()
        fila.setSpacing(14)
        self.g_in, self.g_out = TarjetaAudio("in", grande=True), TarjetaAudio("out", grande=True)
        self.g_in.setMinimumHeight(250)
        self.g_out.setMinimumHeight(250)
        fila.addWidget(self.g_in)
        fila.addWidget(self.g_out)
        v.addLayout(fila)

        pruebas = QHBoxLayout()
        pruebas.setSpacing(14)
        self.t_mic = FilaAjuste(FI.MICROPHONE, "Probar micro", "Graba 4 segundos y te lo reproduce, ya subido como en la transcripción")
        self.b_mic = PrimaryPushButton(FI.PLAY, "Probar")
        self.b_mic.clicked.connect(self.probar_micro)
        self.t_mic.controles.addWidget(self.b_mic)
        self.t_alt = FilaAjuste(FI.SPEAKERS, "Probar altavoces", "Suena un tono y comprueba que la grabación lo capta")
        self.b_alt = PrimaryPushButton(FI.PLAY, "Probar")
        self.b_alt.clicked.connect(self.probar_altavoz)
        self.t_alt.controles.addWidget(self.b_alt)
        for t in (self.t_mic, self.t_alt):
            t.setFixedHeight(84)
            t.texto.setWordWrap(True)
            pruebas.addWidget(t)
        v.addLayout(pruebas)
        self.resultado = CaptionLabel("")
        self.resultado.setWordWrap(True)
        self.resultado.setFont(letra(14))
        v.addWidget(self.resultado)
        f = FilaAjuste(FI.SETTING, "Cambiar micro o altavoces", "Se elige en los ajustes de sonido del sistema (el predeterminado es el que se graba)")
        b = PushButton(FI.LINK, "Abrir Sonido")
        b.clicked.connect(lambda: so.ajustes_sonido())
        f.controles.addWidget(b)
        v.addWidget(f)
        v.addStretch()
        return sc

    def _pagina_ajustes(self):
        sc, v = pagina("ajustes", "Ajustes")
        self.f_carpeta = FilaAjuste(FI.FOLDER, "Guardar en", str(r.carpeta_base()))
        self.b_cambiar = PushButton("Cambiar…")
        self.b_cambiar.clicked.connect(self.elegir)
        self.b_defecto = con_ayuda(TransparentPushButton("Por defecto"), "Volver a la carpeta grabaciones de la app")
        self.b_defecto.clicked.connect(lambda: self.fijar(r.GRABACIONES))
        b = con_ayuda(TransparentToolButton(FI.FOLDER), "Abrir la carpeta (la de la última reunión, o la de Guardar en)")
        b.clicked.connect(self.abrir)
        for w in (self.b_defecto, self.b_cambiar, b):
            self.f_carpeta.controles.addWidget(w)
        v.addWidget(self.f_carpeta)
        self.f_auto = FilaAjuste(FI.ROBOT, "Grabación automática", "")
        self.pildora = CaptionLabel("")
        self.f_auto.controles.addWidget(self.pildora)
        self.btn_auto = PushButton(FI.POWER_BUTTON, "Encender")
        self.btn_auto.clicked.connect(self.encender_auto)
        self.btn_auto.hide()
        self.f_auto.controles.addWidget(self.btn_auto)
        v.addWidget(self.f_auto)
        v.addStretch()
        return sc

    def _saludo(self):
        h = datetime.now().hour
        return "Buenos días" if 6 <= h < 14 else "Buenas tardes" if h < 21 else "Buenas noches"

    def colores(self):
        borde = "rgba(255,255,255,0.07)" if isDarkTheme() else "rgba(0,0,0,0.07)"
        self.listaizq.setStyleSheet(f"#listaizq{{background:transparent;border-right:1px solid {borde};}}")
        for w in (self.ruta, self.pista_nota, self.progreso, self.f_carpeta.texto, self.f_auto.texto,
                  self.cuenta, self.t_mic.texto, self.t_alt.texto, self.p_audio.sub,
                  *[c.titulo for c in (self.c_semana, self.c_horas, self.c_pend, self.c_auto)],
                  *[c.sub for c in (self.c_semana, self.c_horas, self.c_pend, self.c_auto)],
                  self.f_yo.info, self.f_ellos.info, self.f_yo.tiempo, self.f_ellos.tiempo, self.d_interv,
                  *self.d_chips):
            pintar(w, gris())
        if not self.g:
            pintar(self.crono, texto())
        self.boton.update()
        self.heroe.update()

    def _al_cambiar_pagina(self):
        if self.stackedWidget.currentWidget() is self.p_reuniones and self.sel is None:
            self.pintar_lista()

    # ── hilos → interfaz ──
    def _resultado(self, clave, valor):
        if clave.startswith("onda:"):
            ruta = clave[5:]
            self.cache_ondas[ruta] = valor
            self._poner_ondas()
        elif clave == "prueba":
            self.resultado.setText(valor[0])
            pintar(self.resultado, valor[1])
        elif clave == "prueba_fin":
            self.b_mic.setEnabled(True)
            self.b_alt.setEnabled(True)

    def onda(self, ruta, n=400):
        """Forma de onda en caché o se calcula en segundo plano (llega por _resultado)."""
        try:
            clave = f"{ruta}|{n}|{Path(ruta).stat().st_mtime}"
        except OSError:
            return None
        if clave in self.cache_ondas:
            return self.cache_ondas[clave]
        if clave + "…" not in self.cache_ondas:
            self.cache_ondas[clave + "…"] = True
            self.hilos.submit(lambda: self.puente.listo.emit("onda:" + clave, picos(ruta, n)))
        return None

    def _poner_ondas(self):
        for i in range(self.rec_grid.count()):
            t = self.rec_grid.itemAt(i).widget()
            if isinstance(t, TarjetaReciente) and t.onda.datos is None:
                d = self._onda_mezcla(t.x, 90)
                if d is not None:
                    t.onda.poner(d)
        if self.sel:
            self._poner_detalle_ondas()

    def _onda_mezcla(self, x, n):
        a = self.onda(x["carpeta"] / "yo.wav", n)
        b = self.onda(x["carpeta"] / "ellos.wav", n)
        if a is None and b is None:
            return None
        partes = [p[0] for p in (a, b) if p]
        return np.maximum.reduce(partes) if partes else None

    # ── recientes y cifras ──
    def cargar_recientes(self):
        try:
            self.datos = r.listar_reuniones()
        except Exception:
            self.datos = []
        en_curso = r.EN_CURSO.read_text(encoding="utf-8").strip() if r.EN_CURSO.exists() else ""
        self.datos_ok = [x for x in self.datos if str(x["carpeta"]) != en_curso]
        while self.rec_grid.count():
            it = self.rec_grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        if not self.datos:
            vacio = CaptionLabel("Aún no hay reuniones grabadas. Pulsa el botón rojo para empezar.")
            pintar(vacio, gris())
            self.rec_grid.addWidget(vacio, 0, 0)
        for i, x in enumerate(self.datos_ok[:4]):
            t = TarjetaReciente(x, self.abrir_en_lista)
            self.rec_grid.addWidget(t, 0, i)
        for i in range(4):
            self.rec_grid.setColumnStretch(i, 1)
        self._poner_ondas()
        lunes = (datetime.now() - timedelta(days=datetime.now().weekday())).replace(hour=0, minute=0, second=0)
        semana = [x for x in self.datos if x["inicio"] >= lunes]
        self.c_semana.valor.setText(str(len(semana)))
        self.c_semana.sub.setText("reuniones desde el lunes")
        seg = sum(x["duracion_s"] for x in semana)
        self.c_horas.valor.setText(f"{int(seg // 3600)} h {int(seg // 60 % 60):02d} min" if seg >= 3600 else f"{int(seg // 60)} min")
        self.c_horas.sub.setText(f"en total: {sum(x['duracion_s'] for x in self.datos) / 3600:.0f} h")
        sin = [x for x in self.datos_ok if not x["transcripcion"]]
        self.c_pend.valor.setText("Al día" if not sin else str(len(sin)))
        self.c_pend.sub.setText(f"{len(self.datos_ok) - len(sin)} hechas" if not sin else "sin transcribir")
        pintar(self.c_pend.valor, texto() if not sin else ambar())
        # lista de Reuniones
        plats = sorted({NOMBRES.get(x["plataforma"], x["plataforma"]) for x in self.datos})
        actual = self.combo.currentText()
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItems(["Todas las plataformas"] + plats)
        self.combo.setCurrentIndex(max(0, self.combo.findText(actual)))
        self.combo.blockSignals(False)
        self.pintar_lista()

    def abrir_en_lista(self, x):
        self.switchTo(self.p_reuniones)
        self.pintar_lista(elegir=x["carpeta"])

    def pintar_lista(self, elegir=None):
        elegir = elegir or (self.sel["carpeta"] if self.sel else None)
        f = self.combo.currentText() or "Todas las plataformas"
        q = self.buscar.text().strip().lower()
        datos = [x for x in self.datos_ok
                 if (f.startswith("Todas") or NOMBRES.get(x["plataforma"], x["plataforma"]) == f)
                 and (not q or q in (x["titulo"] or "").lower() or q in x["carpeta"].name.lower())]
        self.lista.blockSignals(True)
        self.lista.clear()
        dia, primero, marcar = None, None, None
        for x in datos:
            d = x["inicio"].date()
            if d != dia:
                dia = d
                cab = QListWidgetItem(self.lista)
                cab.setFlags(Qt.NoItemFlags)
                lbl = CaptionLabel(nombre_dia(d).upper())
                lbl.setFont(letra(11, QFont.DemiBold))
                pintar(lbl, gris())
                lbl.setContentsMargins(14, 10, 0, 2)
                cab.setSizeHint(lbl.sizeHint().expandedTo(lbl.minimumSizeHint()))
                self.lista.setItemWidget(cab, lbl)
            it = QListWidgetItem(self.lista)
            it.setData(Qt.UserRole, x)
            fila = FilaLista(x)
            it.setSizeHint(fila.sizeHint())
            self.lista.setItemWidget(it, fila)
            primero = primero or it
            if elegir and x["carpeta"] == elegir:
                marcar = it
        self.lista.blockSignals(False)
        self.cuenta.setText(f"{len(datos)} reuniones" if datos else "Ninguna reunión con ese filtro")
        it = marcar or primero
        if it:
            self.lista.setCurrentItem(it)
            self._elegido(it)

    def _elegido(self, it):
        x = it.data(Qt.UserRole) if it else None
        if not x:
            return
        if self.sel and self.sel["carpeta"] == x["carpeta"]:
            self.sel = x
            return
        self.player.stop()
        self.sonando = None
        self.sel = x
        self.d_titulo.setText(titulo_de(x))
        i = x["inicio"]
        textos = [NOMBRES.get(x["plataforma"], x["plataforma"]),
                  f"{DIAS[i.weekday()]} {i.day} {MESES[i.month - 1]} {i.year} · {i:%H:%M}",
                  f"dura {mmss(x['duracion_s'])}",
                  "grabada sola" if x["auto"] else "grabada a mano"]
        for c, t in zip(self.d_chips, textos):
            c.setText(t)
        for c in self.d_chips[1:]:
            c.setText("·  " + c.text())
        self._detalle_texto(x)
        for f in (self.f_yo, self.f_ellos):
            f.onda.datos, f.onda.activa, f.onda.pos = None, False, 0.0
            f.info.setText("calculando…")
            f.tiempo.setText(mmss(x["duracion_s"]))
            f.onda.update()
        self._iconos_play()
        self._poner_detalle_ondas()

    def _detalle_texto(self, x):
        md = x["carpeta"] / "transcripcion.md"
        self.subida = ""
        if md.exists():
            t = md.read_text(encoding="utf-8", errors="replace")
            self.subida = (re.search(r"subida \+\d+ dB", t) or [""])[0]
            n = len(re.findall(r"^\*\*\[\d", t, re.M))
            voces = r.voces_de(x["carpeta"])
            self.d_interv.setText(f"{n} intervenciones" + (f" · {len(voces)} voces" if len(voces) > 1 else "")
                                  + ("" if f"{r.mi_nombre()}:**" in t else " · tu voz no aparece"))
            self._pintar_voces(voces)
            cuerpo = "\n".join(t.splitlines()[:400])
            self.d_texto.setMarkdown(cuerpo)
            self.b_abrir_tr.setEnabled(True)
        else:
            self.d_interv.setText("aún no hay")
            self._pintar_voces([])
            self.d_texto.setMarkdown("*Aún no está transcrita. Si acaba de grabarse, está en cola.*")
            self.b_abrir_tr.setEnabled(False)

    def _pintar_voces(self, voces):
        self.d_voces_l.takeAllWidgets()
        for nombre, n in voces:
            b = con_ayuda(PushButton(FI.PEOPLE, f"{nombre}  ·  {n}"), f"{n} intervenciones. Pulsa para ponerle nombre")
            b.clicked.connect(lambda _=False, q=nombre: self.nombrar_voz(q))
            self.d_voces_l.addWidget(b)
            b.show()
        self.d_voces.setVisible(bool(voces))

    def nombrar_voz(self, nombre):
        x = self.sel
        d = DialogoVoz(nombre, len(r.voces_de(x["carpeta"])) > 1, self)
        if not d.exec():
            return
        try:
            r.nombrar(x["carpeta"], nombre, d.campo.text())
        except Exception as e:
            MessageBox("No se ha podido cambiar el nombre", str(e), self).exec()
        barra = self.d_texto.verticalScrollBar().value()
        self._detalle_texto(x)
        self.d_texto.verticalScrollBar().setValue(barra)

    def _poner_detalle_ondas(self):
        x = self.sel
        for f, nombre in ((self.f_yo, "yo.wav"), (self.f_ellos, "ellos.wav")):
            ruta = x["carpeta"] / nombre
            if not ruta.exists():
                f.info.setText("no hay pista")
                f.boton.setEnabled(False)
                continue
            f.boton.setEnabled(True)
            d = self.onda(ruta, 400)
            if d is None:
                continue
            datos, media = d
            if f.onda.datos is None:
                f.onda.datos = datos
                f.onda.update()
            t, c = (("sin sonido", rojo_txt()) if media < -70 else
                    ("grabó bajo", ambar()) if media < r.MUDA_DB else ("nivel bien", verde()))
            extra = f" · {self.subida} al transcribir" if nombre == "yo.wav" and self.subida else ""
            f.info.setText(f"media {media:.0f} dB · {t}{extra}")
            pintar(f.info, c)

    # ── escuchar ──
    def tocar(self, nombre):
        if not self.sel:
            return
        ruta = self.sel["carpeta"] / nombre
        if self.sonando == nombre and self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
            return
        if self.sonando != nombre:
            if self.sonando and self.player.duration() > 0:  # al cambiar de pista se sigue por el mismo sitio
                self._salto = self.player.position() / self.player.duration()
            self.player.setSource(QUrl.fromLocalFile(str(ruta)))
            self.sonando = nombre
        self.player.play()
        for f, n in ((self.f_yo, "yo.wav"), (self.f_ellos, "ellos.wav")):
            f.onda.activa = n == nombre
            f.onda.update()

    def saltar(self, nombre, fr):
        if self.sonando != nombre:
            self.tocar(nombre)
        if self.player.duration() > 0:
            self.player.setPosition(int(self.player.duration() * fr))
        else:  # aún cargando: se salta en cuanto se sepa la duración
            self._salto = fr
        if self.player.playbackState() != QMediaPlayer.PlayingState:
            self.player.play()

    def _aplicar_salto(self, estado):
        d = self.player.duration()
        if self._salto is not None and d > 0 and estado == QMediaPlayer.BufferedMedia:  # antes se ignora
            self.player.setPosition(int(d * self._salto))
            self._salto = None

    def _pos_audio(self, ms):
        d = self.player.duration() or 1
        for f, n in ((self.f_yo, "yo.wav"), (self.f_ellos, "ellos.wav")):
            if n == self.sonando:
                f.onda.pos = ms / d
                f.tiempo.setText(f"{mmss(ms / 1000)} / {mmss(d / 1000)}")
                f.onda.update()

    def _iconos_play(self):
        suena = self.player.playbackState() == QMediaPlayer.PlayingState
        for f, n in ((self.f_yo, "yo.wav"), (self.f_ellos, "ellos.wav")):
            f.boton.setIcon(FI.PAUSE if suena and self.sonando == n else FI.PLAY)

    # ── comprobar audio ──
    def probar_micro(self):
        self.b_mic.setEnabled(False)
        self.b_alt.setEnabled(False)

        def hilo():
            emitir = self.puente.listo.emit
            try:
                import soundcard as sc
                mic = sc.default_microphone()
                for s in (3, 2, 1):
                    emitir("prueba", (f"Prepárate para hablar… {s}", texto()))
                    time.sleep(0.6)
                emitir("prueba", (f"● Grabando 4 s con «{mic.name}»: di algo normal, como en una reunión", rojo_txt()))
                d = mic.record(samplerate=r.TASA, numframes=r.TASA * 4, channels=1)[:, 0]
                media = float(20 * np.log10(np.sqrt(np.mean(d * d)) + 1e-6))
                pico = float(np.abs(d).max())
                gan = 0.0
                if pico > 0.001:  # subir como se hace antes de transcribir (−20 dB, como mucho +36)
                    gan = min(r.GANANCIA_MAX_DB, max(0.0, r.OBJETIVO_DB - media))
                    d = np.tanh(d * 10 ** (gan / 20))
                emitir("prueba", ("▶ Reproduciendo lo que se grabó…", texto()))
                sc.default_speaker().play(d.reshape(-1, 1), samplerate=r.TASA)
                if pico < r.PICO_MUDO:
                    msg = (f"✗ No llega tu voz (media {media:.0f} dB). Mira que «{mic.name}» es tu micro y no está silenciado.",
                           rojo_txt())
                elif media < r.MUDA_DB:
                    msg = (f"⚠ Llega bajo (media {media:.0f} dB). Se transcribe igual (se sube +{gan:.0f} dB), "
                           "pero sube la ganancia del micro o acércate.", ambar())
                else:
                    msg = (f"✓ Tu micro llega bien (media {media:.0f} dB).", verde())
                emitir("prueba", msg)
            except Exception as e:
                emitir("prueba", (f"✗ No he podido probar el micro: {e}", rojo_txt()))
            emitir("prueba_fin", None)
        threading.Thread(target=hilo, daemon=True).start()

    def probar_altavoz(self):
        self.b_mic.setEnabled(False)
        self.b_alt.setEnabled(False)

        def hilo():
            emitir = self.puente.listo.emit
            try:
                import soundcard as sc
                alt = sc.default_speaker()
                tasa = 48000
                t = np.arange(int(tasa * 0.45)) / tasa
                env = np.minimum(1, t / 0.01) * np.exp(-t * 5)
                nota = lambda f: 0.25 * env * (np.sin(2 * np.pi * f * t) + 0.3 * np.sin(4 * np.pi * f * t))  # noqa: E731
                tono = np.concatenate([nota(659.25), nota(880.0), nota(1318.5)])
                lb = so.altavoz_como_micro(sc)
                capt = {}

                def escuchar():
                    with lb.recorder(samplerate=r.TASA, channels=1, blocksize=800) as rec:
                        d = rec.record(numframes=int(r.TASA * 1.8))[:, 0]
                    capt["db"] = float(20 * np.log10(np.abs(d).max() + 1e-6))
                h = threading.Thread(target=escuchar, daemon=True)
                h.start()
                time.sleep(0.15)
                emitir("prueba", (f"▶ Sonando por «{alt.name}»…", texto()))
                alt.play(tono.reshape(-1, 1), samplerate=tasa)
                h.join(4)
                db = capt.get("db", -120)
                if db > -50:
                    emitir("prueba", (f"✓ Altavoces bien: sonó por «{alt.name}» y la grabación lo capta ({db:.0f} dB de pico). "
                                      "Si no lo oíste, mira el volumen o los cascos.", verde()))
                else:
                    emitir("prueba", (f"✗ La grabación no captó el tono ({db:.0f} dB). ¿Está silenciado o es otro dispositivo?",
                                      rojo_txt()))
            except Exception as e:
                emitir("prueba", (f"✗ No he podido probar los altavoces: {e}", rojo_txt()))
            emitir("prueba_fin", None)
        threading.Thread(target=hilo, daemon=True).start()

    def medir(self):
        """Medidores a 20 por segundo: los de la grabación si se graba aquí; si no, el monitor."""
        visible = not self.isMinimized() and self.isVisible()
        if self.g:
            self.monitor.activo.clear()
            n = self.g.niveles
            datos = {"in": (self.g.mic.name, n["yo.wav"], ""), "out": (self.g.salida.name, n["ellos.wav"], "")}
        else:
            if visible:
                self.monitor.activo.set()
            else:
                self.monitor.activo.clear()
                return
            m = self.monitor
            datos = {k: (m.nombres[k], m.niveles[k], m.error[k]) for k in ("in", "out")}
        actual = self.stackedWidget.currentWidget()
        if actual is self.p_grabar:
            self.a_in.poner(*datos["in"])
            self.a_out.poner(*datos["out"])
        elif actual is self.p_audio:
            self.g_in.poner(*datos["in"])
            self.g_out.poner(*datos["out"])
        if self.g:
            self.boton.fase += 0.25
            self.boton.update()

    # ── carpeta ──
    def elegir(self):
        d = QFileDialog.getExistingDirectory(self, "Carpeta para las reuniones", self.base)
        if d:
            self.fijar(Path(d))

    def fijar(self, d):
        self.base = str(d)
        self.f_carpeta.texto.setText(str(d))
        if Path(d) == r.GRABACIONES:
            so.guardar_config(carpeta=None)
        else:
            so.guardar_config(carpeta=str(d))
        self.sel = None
        self.cargar_recientes()

    def abrir(self):
        so.ensenar(self.carpeta or self.base)

    def ver(self):
        self.switchTo(self.p_reuniones)

    def mirar_auto(self):
        """¿Está encendida la grabación automática (autoreunion.pyw)? Lo sabe por su cerrojo."""
        h = so.Cerrojo("auto").ocupado()
        self.f_auto.texto.setText("Graba sola Teams, Meet, Zoom, Discord… en cuanto abren el micro" if h
                                  else "Apagada: las reuniones no se graban solas")
        self.pildora.setText("● Encendida" if h else "● Apagada")
        pintar(self.pildora, verde() if h else rojo_txt())
        self.c_auto.valor.setText("Encendida" if h else "Apagada")
        pintar(self.c_auto.valor, verde() if h else rojo_txt())
        self.c_auto.sub.setText("Teams, Meet, Zoom, Discord…" if h else "las reuniones no se graban solas")
        if h:
            self.btn_auto.hide()
            self.auto_intentos = 0
        else:
            self.btn_auto.show()
            if self.auto_intentos == 0 and not (r.DATOS / "auto-apagada").exists():
                self.encender_auto()  # al abrir Reunión, si está caída, se enciende sola
        QTimer.singleShot(3000 if not h else 10000, self.mirar_auto)

    def encender_auto(self):
        self.auto_intentos += 1
        so.lanzar([so.python(ventana=True), str(r.AQUI / "autoreunion.pyw")])
        self.pildora.setText("Encendiendo…")
        pintar(self.pildora, gris())

    # ── grabar / parar ──
    def vista(self, modo):
        """Qué se ve en la tarjeta principal: listo / grabando / transcribiendo / fin."""
        grab = modo == "grabando"
        self.nombre.setVisible(not grab)
        self.pista_nota.setVisible(modo == "listo")
        self.barra.setVisible(modo in ("transcribiendo", "fin"))
        self.espera.setVisible(False)
        self.progreso.setVisible(modo in ("transcribiendo", "fin"))
        self.heroe.grabando = grab
        self.heroe.update()
        for w in self.bloquear:  # no se cambia carpeta ni nombre a mitad de grabación
            w.setEnabled(not grab)
        if modo == "listo":
            self.crono.setText("00:00")
            pintar(self.crono, texto())
        if modo != "grabando":
            pintar(self.estado, texto())

    def alternar(self):
        if self.g:
            return self.parar()
        if self.cola and self.cola.poll() is None and not aviso(
                self, "Aún se está transcribiendo la anterior. ¿Grabar otra igualmente?", pregunta=True):
            return
        if r.en_curso():
            return aviso(self, "Ya se está grabando esta reunión (automática o desde la línea de órdenes):\n"
                         + (r.en_curso() or ""))
        self.monitor.activo.clear()
        try:
            self.g = r.Grabadora(self.nombre.text().strip(), self.base)
        except Exception as e:
            return aviso(self, f"No he podido empezar a grabar:\n{e}")
        self.carpeta, self.cola = self.g.carpeta, None
        self.boton.modo("parar")
        self.barra.setValue(0)
        self.barra.setError(False)
        self.progreso.setText("")
        self.ruta.setText(self.g.carpeta.name)
        self.ruta.setToolTip(str(self.g.carpeta))
        self.vista("grabando")
        self.switchTo(self.p_grabar)
        self.tic()

    def parar(self):
        g, self.g = self.g, None
        self.boton.modo("parando")
        QApplication.processEvents()
        self.cola, self.t_parada = g.parar(), time.time()
        self.boton.modo("grabar")
        self.estado.setText("Transcribiendo…")
        self.crono.setText(mmss(self.t_parada - g.inicio))
        pintar(self.crono, texto())
        self.ruta.setText(f"Grabado {mmss(self.t_parada - g.inicio)} en {g.carpeta.name}")
        self.vista("transcribiendo")
        self.espera.setVisible(True)
        self.cargar_recientes()

    def closeEvent(self, e):
        if self.g:
            if not aviso(self, "Se está grabando. ¿Parar y cerrar? (la transcripción sigue sola)", pregunta=True):
                return e.ignore()
            self.parar()
        self.player.stop()
        self.monitor.parar()
        QApplication.quit()
        e.accept()

    # ── bucle de refresco ──
    def tic(self):
        if self.g:
            n = self.g.niveles
            seg = time.time() - self.g.inicio
            self.estado.setText("● Grabando" if int(seg * 2) % 2 == 0 else "○ Grabando")  # punto que late
            pintar(self.estado, rojo_txt())
            self.crono.setText(mmss(seg))
            pintar(self.crono, texto())
            # micro muy bajo (poca ganancia): se avisa, aunque se transcribe igual (se normaliza)
            bajo = -60 <= n["yo.wav"] < r.MUDA_DB and seg > 5
            self.progreso.setVisible(bajo)
            if bajo:
                self.progreso.setText("Nivel bajo: acércate o sube el micro (se transcribe igual)")
                pintar(self.progreso, ambar())
            if not self.g.viva():
                self.parar()
                aviso(self, "La grabación se cortó (¿se desconectó un dispositivo?). "
                            "Lo grabado hasta ahora se transcribe igual.")
        elif self.cola:
            self.mirar_transcripcion()

    def mirar_transcripcion(self):
        try:
            p = json.loads((self.carpeta / "progreso.json").read_text(encoding="utf-8"))
        except Exception:
            p = {}
        fase, pct = p.get("fase", ""), p.get("pct", 0)
        self.barra.setValue(int(pct))
        self.barra.setVisible("pct" in p)
        self.espera.setVisible("pct" not in p and fase != "listo")
        txt = f"{fase}  {pct:.0f} %" if "pct" in p else fase
        if fase == "en cola":
            txt = f"en cola   ·   esperando {mmss(time.time() - self.t_parada)}"
        if p.get("desde") and pct > 2:
            hecho = time.time() - p["desde"]
            txt += f"   ·   lleva {mmss(hecho)}, quedan ~{mmss(hecho * (100 - pct) / pct)}"
        self.progreso.setText(txt[:1].upper() + txt[1:])
        pintar(self.progreso, gris())
        if fase == "listo":
            self.cola = None
            self.vista("fin")
            self.estado.setText("✓ Transcripción lista")
            pintar(self.estado, verde())
            self.ruta.setText(str(self.carpeta / "transcripcion.md"))
            self.progreso.setText(f"{p.get('intervenciones', 0)} intervenciones.")
            self.sel = None
            self.cargar_recientes()
            so.ensenar(self.carpeta / "transcripcion.md")
        elif self.cola.poll() is not None:  # terminó sin «listo»: falló
            self.cola = None
            self.vista("fin")
            self.barra.setVisible(True)
            self.barra.setError(True)
            self.estado.setText("✗ La transcripción no salió")
            pintar(self.estado, rojo_txt())
            self.progreso.setText("Mira transcribir.log en la carpeta (el audio está guardado).")


def main():
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setWindowIcon(QIcon(ICONO))
    setFontFamilies(["Segoe UI Variable Text", "Segoe UI", "Ubuntu", "Noto Sans"])
    setTheme(Theme.AUTO)  # claro u oscuro según Windows
    try:  # color de acento de Windows
        from qframelesswindow.utils.win32_utils import getSystemAccentColor
        c = getSystemAccentColor()
        if c.isValid():
            setThemeColor(c)
    except Exception:
        pass
    w = App()
    app.aboutToQuit.connect(lambda: (w.tema.terminate(), w.tema.wait(500), w.monitor.parar()))  # si no, no se cierra
    w.show()
    if "--lista" in sys.argv:  # para probar o capturar la lista directamente
        w.ver()
    if "--audio" in sys.argv:
        w.switchTo(w.p_audio)
    return app, w


if __name__ == "__main__":
    app, _w = main()
    sys.exit(app.exec())
