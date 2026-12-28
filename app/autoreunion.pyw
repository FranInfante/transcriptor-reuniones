"""Grabación automática de reuniones (Windows y Linux). Se lanza sola al iniciar sesión.

No pregunta nada cada X segundos: el sistema avisa de los cambios de audio (escucha_windows.py / escucha_linux.py)
y duerme hasta que llega uno.

Cuándo graba: cuando una app de REUNIONES (lista en apps.py) tiene el micro abierto. Si dura menos de ARRANQUE_S,
se descarta (audios sueltos). OBS, juegos y Claude nunca cuentan.
  · Navegadores: solo si alguna ventana suya tiene título de reunión (Meet, Teams, Zoom, entrevista…).
    En Linux con Wayland no se pueden leer los títulos: cuenta cualquier uso del micro en el navegador.
  · Discord: en Windows, solo si no hay ningún juego ni OBS abierto (si juegas, Discord es chat de partida).
Cuándo para: cuando esa app lleva PARADA_S sin micro (y sin sonar, hasta TOPE_SIN_MICRO_S).
Al parar: transcribe en segundo plano y, al acabar, abre la carpeta con la transcripción.
Mientras graba: ventanita «● Grabando · Teams» con Parar / No grabar esta (indicador.pyw).
Luz junto al reloj: verde = escuchando, roja = grabando. Clic: abre la ventana; menú: Apagar.

Registro: grabaciones/auto.log.
"""
import json
import logging
import os
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import plataforma as so  # noqa: E402

if so.WINDOWS:
    import escucha_windows as escucha  # el primero: fija el modo de COM antes que soundcard
else:
    import escucha_linux as escucha

import psutil  # noqa: E402

import reunion as r  # noqa: E402
from apps import COLAS_TITULO, NAVEGADORES, PLATAFORMAS, TITULOS_WEB  # noqa: E402

ARRANQUE_S = 15        # graba desde el primer segundo; si el micro dura menos que esto, se descarta sola
PARADA_S = 60          # sin micro este tiempo -> para (silenciar, cortes de red)
TOPE_SIN_MICRO_S = 15 * 60  # si la app sigue sonando pero sin micro, para igualmente a los 15 min
REVISION_GRABANDO_S = 10    # solo mientras graba: comprobar que la grabadora sigue viva y el título

AQUI, GRABACIONES = r.AQUI, r.GRABACIONES
APAGADA = r.DATOS / "auto-apagada"  # la pone «Apagar» de la luz; el vigilante la respeta
log = logging.getLogger("auto")


def limpiar_titulo(t):
    t = re.sub(COLAS_TITULO, "", t, flags=re.I)
    t = re.sub(COLAS_TITULO, "", t, flags=re.I)  # «Reunión | Microsoft Teams - Google Chrome»
    t = re.sub(r"^(meet|zoom)\s*[-–]\s*", "", t, flags=re.I)
    t = re.sub(r"^\(\d+\)\s*", "", t)  # «(3) Discord»
    return r.sin_etiquetas(t).strip()


def reunion_de(n):
    """(plataforma, título) si esta app cuenta como reunión ahora mismo; si no, None."""
    titulos = escucha.titulos_de(n)
    if n in NAVEGADORES:
        for t in titulos:
            for pat, plat in TITULOS_WEB:
                if re.search(pat, t, re.I):
                    return plat, limpiar_titulo(t)
        # micro abierto y ninguna pestaña con pinta de reunión; sin títulos que leer (Wayland), se graba
        return None if titulos or escucha.VE_TITULOS else ("web", "")
    plat = PLATAFORMAS[n]
    if plat == "discord":
        j = escucha.hay_juego()
        if j:
            log.info("Discord con micro, pero hay %s abierto: no es reunión", j)
            return None
    genericos = {"microsoft teams", "zoom", "zoom workplace", "discord", "slack", "outlook", "teams", ""}
    buenos = [limpiar_titulo(t) for t in titulos if limpiar_titulo(t).lower() not in genericos]
    # Teams: la ventana de la llamada suele decir «Reunión con…», «Llamada con…» o el nombre del chat
    buenos.sort(key=lambda t: not re.search(r"reuni|llamada|meeting|call|con ", t, re.I))
    return plat, (buenos[0] if buenos else "")


def matar(proc):
    """El proceso y sus hijos (el python del venv lanza otro debajo)."""
    try:
        p = psutil.Process(proc.pid)
        for q in [*p.children(recursive=True), p]:
            q.kill()
        proc.wait(10)
    except Exception:
        pass


class Auto:
    def __init__(self):
        self.ev = threading.Event()
        self.oido = escucha.Oido(self.ev.set)
        self.g = None              # Grabadora en curso
        self.app_nombre = None     # app que se graba
        self.visto_desde = None    # desde cuándo hay reunión sin grabar aún
        self.sin_micro_desde = None
        self.indicador = None
        self.orden = None          # "parar" / "descartar" desde el indicador, "apagar" desde la luz
        self.luz = None
        self.partes = []           # (carpeta, transcripción) ya cerradas de esta misma reunión

    def reunion_ahora(self):
        """(plataforma, título, app) de la reunión con micro abierto, si la hay. Manda la que ya se está grabando."""
        for app in sorted(self.oido.con_micro(), key=lambda n: n != self.app_nombre):
            res = reunion_de(app)
            if res:
                return (*res, app)
        return None

    def app_suena(self):
        return self.app_nombre in self.oido.sonando()

    def cambio_audio(self):
        """Se cambió el micro o el altavoz predeterminado (cascos Bluetooth…): esta grabación oye los viejos."""
        try:
            return r.predeterminados() != self.g.ids
        except Exception:
            return False

    def bucle(self):
        while True:
            if self.oido.recambiar.is_set():
                self.oido.recambiar.clear()
                time.sleep(1)  # que el sistema termine de montar el dispositivo
                self.oido.suscribir()
            espera = None  # None = dormir hasta el próximo aviso del sistema
            try:
                espera = self.paso()
            except Exception:
                log.exception("fallo en el paso")
                espera = 30
            self.ev.wait(espera)
            self.ev.clear()

    def paso(self):
        ahora = time.time()
        if self.orden:
            orden, self.orden = self.orden, None
            if orden == "apagar":
                if self.g:
                    self.terminar(motivo="apagada desde la luz")
                log.info("apagada desde la luz")
                APAGADA.touch()
                if self.luz:
                    self.luz.quitar()
                os._exit(0)
            self.terminar(descartar=(orden == "descartar"), motivo=f"botón {orden}")
            self.visto_desde = None
            self.ignorar_hasta_que_suelte = True
            return None
        if self.g and r.PARAR.exists():  # «para la grabación», pedido desde Claude o la consola
            r.PARAR.unlink(missing_ok=True)
            self.orden = "parar"
            return 0
        hay = self.reunion_ahora()
        if not self.g:
            if getattr(self, "ignorar_hasta_que_suelte", False):  # tras «Parar»/«No grabar esta», no volver a empezar
                if not hay:
                    self.ignorar_hasta_que_suelte = False
                return None
            if not hay:
                self.visto_desde = None
                return None
            if r.en_curso():  # ya graba la ventana a mano
                return None
            self.empezar(*hay)
            self.ultimo_con_micro = ahora
            return REVISION_GRABANDO_S
        # grabando
        if not self.g.viva():
            if hay and hay[2] == self.app_nombre:  # cambiaron los cascos, la reunión sigue
                self.reabrir()
                return REVISION_GRABANDO_S
            self.terminar(motivo="la grabadora se cortó (¿dispositivo desconectado?)")
            return None
        if hay and hay[2] == self.app_nombre:
            self.sin_micro_desde = None
            self.ultimo_con_micro = ahora
            if self.cambio_audio():
                self.reabrir()
                return REVISION_GRABANDO_S
            if hay[1] and not self.g.meta.get("titulo"):
                self.g.meta["titulo"] = hay[1]
                self.g.guardar_meta()
            return REVISION_GRABANDO_S
        self.sin_micro_desde = self.sin_micro_desde or ahora
        sin = ahora - self.sin_micro_desde
        if self.ultimo_con_micro - self.inicio_ts < ARRANQUE_S and sin >= 5:
            self.terminar(descartar=True, motivo="micro menos de 15 s: no era una reunión")
            return None
        if self.ultimo_con_micro - self.inicio_ts < ARRANQUE_S:
            return 5 - sin
        if sin >= TOPE_SIN_MICRO_S or (sin >= PARADA_S and not self.app_suena()):
            self.terminar(motivo=f"{self.g.meta['plataforma']} soltó el micro hace {sin:.0f} s")
            return None
        return min(PARADA_S - sin if sin < PARADA_S else REVISION_GRABANDO_S, REVISION_GRABANDO_S)

    def empezar(self, plataforma, titulo, app):
        inicio = datetime.now()
        self.inicio_ts = time.time()
        slug = re.sub(r"[^a-z0-9áéíóúñü]+", "-", titulo.lower()).strip("-")[:50].strip("-")
        nombre = f"{inicio:%Y-%m-%d_%H%M}_{plataforma}" + (f"_{slug}" if slug else "")
        self.g = r.Grabadora(carpeta=nombre, meta={"plataforma": plataforma, "titulo": titulo, "auto": True,
                                                   "proceso": app})
        self.app_nombre = app
        self.partes = []
        self.sin_micro_desde = None
        log.info("EMPIEZA %s (%s, %s) -> %s", plataforma, app, titulo or "sin título", self.g.carpeta)
        self.indicador = so.lanzar([so.python(ventana=True), str(AQUI / "indicador.pyw"),
                                    plataforma, titulo, str(self.g.carpeta)])
        threading.Thread(target=self.mirar_indicador, args=(self.indicador,), daemon=True).start()
        if self.luz:
            self.luz.poner("roja", f"Reunión: grabando {plataforma}" + (f" · {titulo}" if titulo else ""))

    def reabrir(self):
        """El dispositivo de audio cambió a mitad (cascos Bluetooth, USB): cerrar esta parte y seguir en otra."""
        viejo = self.g
        cola = viejo.parar()  # esta parte se transcribe por su cuenta
        self.partes.append((viejo.carpeta, cola))
        time.sleep(2)  # que el sistema termine de montar el dispositivo nuevo
        n = int(viejo.meta.get("parte", 1)) + 1
        base = viejo.carpeta.name.split("_parte")[0]
        meta = {k: v for k, v in viejo.meta.items() if k not in ("inicio", "fin", "duracion_s")}
        self.g = r.Grabadora(carpeta=f"{base}_parte{n}", meta={**meta, "parte": n, "parte_de": base})
        self.sin_micro_desde = None
        log.info("CAMBIO DE DISPOSITIVO: %s cerrada, sigue en %s", viejo.carpeta.name, self.g.carpeta.name)
        threading.Thread(target=cola.wait, daemon=True).start()

    def mirar_indicador(self, proc):
        codigo = proc.wait()
        if proc is self.indicador and codigo in (10, 11):
            self.orden = "parar" if codigo == 10 else "descartar"
            self.ev.set()

    def terminar(self, descartar=False, motivo=""):
        g, self.g, ind, self.indicador = self.g, None, self.indicador, None
        if self.luz:
            self.luz.poner("verde", "Reunión automática: escuchando")
        if ind and ind.poll() is None:  # el python del venv lanza un hijo con la ventana: cerrar el árbol entero
            matar(ind)
        if descartar:
            g.cerrar()
            for carpeta, cola in self.partes:  # también las partes anteriores si hubo cambio de cascos
                matar(cola)
                so.a_la_papelera(carpeta)
            so.a_la_papelera(g.carpeta)
            log.info("DESCARTADA (a la papelera) %s", ", ".join(c.name for c in [*(p[0] for p in self.partes), g.carpeta]))
            return
        cola = g.parar()
        log.info("PARA (%s) %s, %d s; transcribiendo", motivo, g.carpeta.name, g.meta.get("duracion_s", 0))
        threading.Thread(target=self.al_transcribir, args=(cola, g.carpeta), daemon=True).start()

    @staticmethod
    def al_transcribir(cola, carpeta):
        cola.wait()
        try:
            listo = json.loads((carpeta / "progreso.json").read_text(encoding="utf-8")).get("fase") == "listo"
        except Exception:
            listo = False
        if listo:
            log.info("transcripción lista: %s", carpeta.name)
            so.ensenar(carpeta / "transcripcion.md")
        else:
            log.warning("la transcripción de %s no salió; mira transcribir.log", carpeta.name)
            so.ensenar(carpeta)


if __name__ == "__main__":
    GRABACIONES.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=GRABACIONES / "auto.log", level=logging.INFO, encoding="utf-8",
                        format="%(asctime)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    if "--probar" in sys.argv:  # dice qué vería ahora mismo, sin grabar
        logging.getLogger().addHandler(logging.StreamHandler(sys.stdout))
        a = Auto()
        print("apps con micro:", a.oido.con_micro())
        print("reunión ahora:", a.reunion_ahora())
        sys.stdout.flush()
        os._exit(0)
    if "--vigilante" in sys.argv and APAGADA.exists():
        sys.exit()
    cerrojo = so.Cerrojo("auto")
    if not cerrojo.coger():
        sys.exit()
    APAGADA.unlink(missing_ok=True)  # arranque normal (inicio de sesión, botón Encender): encendida
    import faulthandler  # sin consola: si se cae, que quede el porqué
    errores = open(GRABACIONES / "auto-errores.log", "a", encoding="utf-8", buffering=1)
    sys.stderr = errores
    faulthandler.enable(errores)
    threading.excepthook = lambda e: log.error("hilo caído", exc_info=(e.exc_type, e.exc_value, e.exc_traceback))
    log.info("arranca la grabación automática (pid %d)", psutil.Process().pid)
    so.lanzar([so.python(), str(AQUI / "reunion.py"), "pendientes"], stdout=errores, stderr=errores)
    a = Auto()
    import actualizar
    threading.Thread(target=actualizar.vigilar, daemon=True).start()
    if so.WINDOWS:
        import bandeja_windows as bandeja
    else:
        import bandeja_linux as bandeja
    bandeja.arrancar(a)
