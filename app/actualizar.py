"""Actualización automática: una vez al día mira si hay versión nueva en GitHub y la instala.
Solo lo lanza la grabación automática, y nunca mientras se graba, se transcribe o está abierta la ventana.
Se apaga con "actualizar": false en config.json."""
import hashlib
import json
import logging
import shutil
import subprocess
import time
import urllib.request
import zipfile

import psutil

import plataforma as so
import reunion as r

URL = "https://api.github.com/repos/FranInfante/transcriptor-reuniones/releases/latest"
FICHERO = "transcriptor-reuniones.zip"
log = logging.getLogger("auto")


def numero(v):
    return tuple(int(x) for x in v.strip().lstrip("v").split("."))


def version():
    return (so.AQUI / "VERSION").read_text().strip()


def abrir(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "transcriptor"}), timeout=60)


def ocupado():
    if r.en_curso() or so.Cerrojo("transcribir").ocupado():
        return True
    return any(str(x).endswith("ventana.pyw") for p in psutil.process_iter(["cmdline"]) for x in p.info["cmdline"] or [])


def bajar_nueva():
    """Carpeta con la versión nueva ya comprobada, o None si no hay."""
    with abrir(URL) as f:
        ultima = json.load(f)
    if numero(ultima["tag_name"]) <= numero(version()):
        return None
    a = next(x for x in ultima["assets"] if x["name"] == FICHERO)
    with abrir(a["browser_download_url"]) as f:
        datos = f.read()
    if a.get("digest") != "sha256:" + hashlib.sha256(datos).hexdigest():
        raise ValueError("la descarga no coincide con su huella")
    d = so.DATOS / "actualizacion"
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    (d / FICHERO).write_bytes(datos)
    with zipfile.ZipFile(d / FICHERO) as z:
        z.extractall(d)
    log.info("versión nueva %s (ahora %s)", ultima["tag_name"], version())
    return d / "transcriptor-reuniones"


def instalar(d):
    if so.WINDOWS:
        orden = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(d / "instalar.ps1"), "-Actualizar"]
    else:
        orden = ["bash", str(d / "instalar.sh"), "--actualizar"]
    with open(so.DATOS / "actualizacion.log", "w", encoding="utf-8") as f:
        so.lanzar(orden, stdout=f, stderr=subprocess.STDOUT)


def vigilar():
    time.sleep(300)
    while True:
        espera = 24 * 3600
        try:
            if so.config().get("actualizar") is not False:
                d = bajar_nueva()
                while d and ocupado():
                    time.sleep(600)
                if d:
                    instalar(d)  # el instalador cierra este proceso y arranca el nuevo
        except Exception as e:
            log.info("no se ha podido mirar si hay versión nueva: %s", e)
            espera = 6 * 3600
        time.sleep(espera)
