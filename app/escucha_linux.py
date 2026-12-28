"""Qué apps usan el micro en Linux (PulseAudio o PipeWire). `pactl subscribe` avisa de cada cambio."""
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time

import psutil

from apps import NAVEGADORES, NUNCA, PLATAFORMAS

log = logging.getLogger("auto")
ENTORNO = {**os.environ, "LC_ALL": "C.UTF-8"}
# Con Wayland una app no puede leer los títulos de las ventanas de otra
VE_TITULOS = os.environ.get("XDG_SESSION_TYPE", "") != "wayland" and bool(shutil.which("xprop"))


def _pactl(que):
    p = subprocess.run(["pactl", "-f", "json", "list", que], capture_output=True, env=ENTORNO, timeout=10)
    return json.loads(p.stdout.decode("utf-8", "replace") or "[]")


def app_de(props):
    """Nombre de app conocida a partir de lo que declara su flujo de audio, o None."""
    cand = [props.get("application.process.binary", ""), props.get("application.name", "")]
    try:  # apps Electron: el binario puede ser «electron»; lo dice la línea de órdenes de sus padres
        p = psutil.Process(int(props["application.process.id"]))
        for q in [p] + p.parents()[:4]:
            cand += [q.name()] + [os.path.basename(x) for x in q.cmdline()[:2]]
    except (KeyError, ValueError, psutil.Error):
        pass  # flatpak: el pid es de dentro de su caja
    limpios = [re.sub(r"[^a-z0-9.-]+", "-", os.path.basename(c).lower()).strip("-") for c in cand if c]
    if any(c in NUNCA for c in limpios):
        return None
    for c in limpios:
        if c in PLATAFORMAS or c in NAVEGADORES:
            return c
        if c.startswith("zoom"):  # «ZOOM VoiceEngine»
            return "zoom"
    return None


def titulos_de(nombre):
    """Títulos de las ventanas de esa app (solo X11)."""
    if not VE_TITULOS:
        return []
    try:
        lista = subprocess.run(["xprop", "-root", "_NET_CLIENT_LIST"], capture_output=True, text=True, timeout=5).stdout
        out = []
        raiz = nombre.split("-")[0]
        for v in re.findall(r"0x[0-9a-f]+", lista):
            t = subprocess.run(["xprop", "-id", v, "-notype", "_NET_WM_NAME", "WM_CLASS"], capture_output=True,
                               encoding="utf-8", errors="replace", timeout=5).stdout
            clase = re.search(r'WM_CLASS = (.*)', t)
            titulo = re.search(r'_NET_WM_NAME = "(.*)"', t)
            if titulo and clase and (raiz in clase[1].lower() or (raiz == "msedge" and "edge" in clase[1].lower())):
                out.append(titulo[1])
        return out
    except (OSError, subprocess.SubprocessError):
        return []


def hay_juego():
    for p in psutil.process_iter(["name", "exe"]):
        if (p.info["name"] or "").lower() == "obs" or "/steamapps/common/" in (p.info["exe"] or "").lower():
            return p.info["name"]
    return None


class Oido:
    def __init__(self, despertar):
        self.despertar = despertar
        self.recambiar = threading.Event()  # en Linux no hace falta volver a suscribirse: nunca se activa
        if not shutil.which("pactl"):
            raise SystemExit("Falta pactl (paquete pulseaudio-utils)")
        threading.Thread(target=self._escuchar, daemon=True).start()

    def suscribir(self):
        pass

    def _escuchar(self):
        while True:
            p = subprocess.Popen(["pactl", "subscribe"], stdout=subprocess.PIPE, text=True, env=ENTORNO)
            log.info("escuchando el audio del sistema")
            self.despertar()
            for linea in p.stdout:
                # los «change» de sink-input son sobre todo volumen; interesan altas, bajas y cambios de dispositivo
                if re.search(r"'(new|remove)' on (source-output|sink-input)|'change' on (source-output|server)", linea):
                    self.despertar()
            p.wait()
            time.sleep(5)  # se reinició el servidor de audio

    def _apps(self, que, fuera=()):
        out = []
        for x in _pactl(que):
            if x.get("corked") or x.get("source") in fuera:
                continue
            n = app_de(x.get("properties", {}))
            if n:
                out.append(n)
        return out

    def con_micro(self):
        """Nombres de las apps conocidas con el micro abierto (las que graban los altavoces no cuentan)."""
        monitores = {s["index"] for s in _pactl("sources") if s.get("name", "").endswith(".monitor")}
        return self._apps("source-outputs", monitores)

    def sonando(self):
        return self._apps("sink-inputs")
