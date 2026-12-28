"""Lo que cambia entre Windows y Linux, y dónde vive cada cosa.

Todo cuelga de una carpeta (por defecto ~/TranscriptorReuniones, o la variable REUNIONES_DIR):
  app/  venv/  modelos/  grabaciones/  config.json
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

WINDOWS = sys.platform == "win32"
AQUI = Path(__file__).resolve().parent
DATOS = Path(os.environ.get("REUNIONES_DIR") or Path.home() / "TranscriptorReuniones")
MODELOS = DATOS / "modelos"
CONFIG = DATOS / "config.json"
NOMBRE_APP = "TranscriptorReuniones"


def config():
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def guardar_config(**cambios):
    """Cambia solo esas claves; None borra la clave."""
    c = {**config(), **cambios}
    c = {k: v for k, v in c.items() if v is not None}
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG.with_name(CONFIG.name + ".tmp")
    tmp.write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, CONFIG)


def python(ventana=False):
    """El python de este entorno; con ventana=True, el que no abre consola."""
    p = Path(sys.executable)
    return str(p.with_name("pythonw.exe" if ventana else "python.exe")) if WINDOWS else str(p)


def lanzar(orden, **kw):
    """Proceso suelto: sin consola en Windows y en su propia sesión en Linux."""
    if WINDOWS:
        kw.setdefault("creationflags", subprocess.CREATE_NO_WINDOW)
    else:
        kw.setdefault("start_new_session", True)
    kw.setdefault("stdin", subprocess.DEVNULL)
    kw.setdefault("cwd", DATOS)  # no retener la carpeta app: el actualizador la sustituye
    return subprocess.Popen(orden, **kw)


def ensenar(ruta):
    """Abre el explorador con el fichero marcado (Windows) o su carpeta (Linux)."""
    ruta = Path(ruta)
    if WINDOWS:
        subprocess.Popen(["explorer", "/select,", str(ruta)] if ruta.is_file() else ["explorer", str(ruta)])
    elif shutil.which("xdg-open"):
        lanzar(["xdg-open", str(ruta.parent if ruta.is_file() else ruta)],
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def ajustes_sonido():
    if WINDOWS:
        os.startfile("ms-settings:sound")
        return
    for orden in (["gnome-control-center", "sound"], ["systemsettings", "kcm_pulseaudio"], ["pavucontrol"]):
        if shutil.which(orden[0]):
            lanzar(orden, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return


def a_la_papelera(carpeta):
    """A la papelera del sistema; si no se puede, a grabaciones/.descartadas. Nunca borra del todo."""
    carpeta = Path(carpeta)
    if WINDOWS:
        ruta = str(carpeta).replace("'", "''")
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        "Add-Type -AssemblyName Microsoft.VisualBasic; [Microsoft.VisualBasic.FileIO.FileSystem]::"
                        f"DeleteDirectory('{ruta}', 'OnlyErrorDialogs', 'SendToRecycleBin')"],
                       creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL)
    elif shutil.which("gio"):
        subprocess.run(["gio", "trash", str(carpeta)], stderr=subprocess.DEVNULL)
    if carpeta.exists():
        destino = carpeta.parent / ".descartadas"
        destino.mkdir(exist_ok=True)
        shutil.move(str(carpeta), str(destino / f"{carpeta.name}-{int(time.time())}"))


def altavoz_como_micro(sc):
    """El «micro» que oye lo que suena por el altavoz predeterminado."""
    alt = sc.default_speaker()
    if not WINDOWS:  # en Pulse/PipeWire es la fuente <altavoz>.monitor; por nombre se confundiría con el micro
        for m in sc.all_microphones(include_loopback=True):
            if m.id == f"{alt.id}.monitor":
                return m
    return sc.get_microphone(alt.id if WINDOWS else alt.name, include_loopback=True)


class Cerrojo:
    """Cerrojo entre procesos. Lo suelta el sistema si el proceso muere, así que nunca se queda pillado."""

    def __init__(self, nombre):
        self.ruta = DATOS / f".{nombre}.lock"
        self.f = None

    def coger(self, esperar=False):
        self.ruta.parent.mkdir(parents=True, exist_ok=True)
        f = open(self.ruta, "a+b")
        while True:
            try:
                if WINDOWS:
                    import msvcrt
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.f = f
                return True
            except OSError:
                if not esperar:
                    f.close()
                    return False
                time.sleep(2)

    def soltar(self):
        if self.f:
            self.f.close()
            self.f = None

    def ocupado(self):
        if self.coger():
            self.soltar()
            return False
        return True
