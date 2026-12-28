"""Qué apps usan el micro en Windows. Avisa Windows (sesiones de audio), no se pregunta cada X segundos."""
import sys

sys.coinit_flags = 0  # COM en MTA: los avisos de audio llegan en hilos de Windows
# soundcard (la grabadora) inicia COM en MTA por su cuenta y falla si otro ya lo hizo (S_FALSE):
# que entre el primero. Mismo modo que comtypes, así que conviven.
import soundcard  # noqa: E402,F401

import ctypes  # noqa: E402
import logging  # noqa: E402
import re  # noqa: E402
import threading  # noqa: E402
from ctypes import POINTER, cast, wintypes  # noqa: E402

import comtypes  # noqa: E402,F401
import psutil  # noqa: E402
from comtypes import CLSCTX_ALL  # noqa: E402
from pycaw.callbacks import AudioSessionEvents, AudioSessionNotification, MMNotificationClient  # noqa: E402
from pycaw.constants import DEVICE_STATE, EDataFlow  # noqa: E402
from pycaw.pycaw import IAudioSessionControl2, IAudioSessionManager2  # noqa: E402
from pycaw.utils import AudioUtilities  # noqa: E402

from apps import NAVEGADORES, NUNCA, PLATAFORMAS  # noqa: E402

# Si hay alguno de estos abiertos, Discord no cuenta (es chat de partida o directo)
JUEGOS = {"obs64.exe", "obs32.exe", "vrchat.exe", "among us.exe", "minecraft.windows.exe", "javaw.exe",
          "minecraftlauncher.exe", "robloxplayerbeta.exe", "valorant-win64-shipping.exe", "r5apex.exe",
          "cod.exe", "csgo.exe", "cs2.exe", "overwatch.exe", "rainbowsix.exe", "tslgame.exe", "phasmophobia.exe",
          "lethal company.exe", "repo.exe", "peak.exe", "fortnite.exe", "fortniteclient-win64-shipping.exe"}
RUTAS_JUEGO = ("\\steamapps\\", "\\epic games\\", "\\xboxgames\\", "\\riot games\\", "\\battle.net\\")
log = logging.getLogger("auto")
VE_TITULOS = True


def raiz_app(pid):
    """Sube por los padres hasta dar con una app conocida y da su nombre sin .exe (Teams nuevo y Outlook graban desde msedgewebview2)."""
    try:
        p = psutil.Process(pid)
        for q in [p] + p.parents():
            n = q.name().lower()
            if n.removesuffix(".exe") in NUNCA:
                return None
            n = n.removesuffix(".exe")
            if n in PLATAFORMAS or n in NAVEGADORES:
                return n
    except psutil.Error:
        pass
    return None


def titulos_de(nombre):
    """Títulos de las ventanas visibles de esa app."""
    nombre_exe = nombre + ".exe"
    pids = {p.pid for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == nombre_exe}
    out = []
    user32 = ctypes.windll.user32

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cada(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in pids:
                n = user32.GetWindowTextLengthW(hwnd)
                if n:
                    b = ctypes.create_unicode_buffer(n + 1)
                    user32.GetWindowTextW(hwnd, b, n + 1)
                    out.append(b.value)
        return True

    user32.EnumWindows(cada, 0)
    return out


AUXILIARES = re.compile(r"overlay|launcher|helper|service|crash|update|bootstrap|webhelper|^eos|anticheat|easyanticheat", re.I)


def pids_con_ventana():
    user32, out = ctypes.windll.user32, set()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cada(hwnd, _):
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            out.add(pid.value)
        return True

    user32.EnumWindows(cada, 0)
    return out


def hay_juego():
    """Un juego u OBS abierto. Los de la lista siempre; los de carpetas de juegos, solo si tienen ventana
    (el overlay de Epic, los lanzadores y demás auxiliares están siempre en segundo plano y no cuentan)."""
    ventanas = None
    for p in psutil.process_iter(["name", "exe"]):
        n = (p.info["name"] or "").lower()
        if n in JUEGOS:
            return n
        if any(x in (p.info["exe"] or "").lower() for x in RUTAS_JUEGO) and not AUXILIARES.search(n):
            ventanas = pids_con_ventana() if ventanas is None else ventanas
            if p.pid in ventanas:
                return n
    return None


# ---------- avisos de Windows ----------
class Oido:
    """Se suscribe a las sesiones de audio de todos los micros y altavoces; cada aviso despierta al bucle."""

    def __init__(self, despertar):
        self.despertar = despertar
        self._vivos = []  # referencias para que el recolector no se coma los callbacks
        self.enum = AudioUtilities.GetDeviceEnumerator()
        oido = self

        class Disp(MMNotificationClient):
            def on_device_added(self, *_): oido.cambio_dispositivos()
            def on_device_removed(self, *_): oido.cambio_dispositivos()
            def on_device_state_changed(self, *_): oido.cambio_dispositivos()
            def on_default_device_changed(self, *_): oido.cambio_dispositivos()
            def on_property_value_changed(self, *_): pass

        self._disp = Disp()
        self.enum.RegisterEndpointNotificationCallback(self._disp)
        self.recambiar = threading.Event()
        self.suscribir()

    def cambio_dispositivos(self):
        self.recambiar.set()
        self.despertar()

    def suscribir(self):
        oido = self

        class Estado(AudioSessionEvents):
            def on_state_changed(self, *_): oido.despertar()
            def on_session_disconnected(self, *_): oido.despertar()

        class Nueva(AudioSessionNotification):
            def on_session_created(self, s):
                cb = Estado()
                s._ctl.RegisterAudioSessionNotification(cb)
                oido._vivos.append((s._ctl, cb))
                oido.despertar()

        self.desuscribir()
        self.gestores = []  # (flujo, gestor)
        for flujo in (EDataFlow.eCapture.value, EDataFlow.eRender.value):
            col = self.enum.EnumAudioEndpoints(flujo, DEVICE_STATE.ACTIVE.value)
            for i in range(col.GetCount()):
                mgr = cast(col.Item(i).Activate(IAudioSessionManager2._iid_, CLSCTX_ALL, None),
                           POINTER(IAudioSessionManager2))
                nueva = Nueva()
                mgr.RegisterSessionNotification(nueva)
                se = mgr.GetSessionEnumerator()  # sin esto Windows no manda avisos
                for j in range(se.GetCount()):
                    ctl = se.GetSession(j).QueryInterface(IAudioSessionControl2)
                    cb = Estado()
                    ctl.RegisterAudioSessionNotification(cb)
                    self._vivos.append((ctl, cb))
                self.gestores.append((flujo, mgr, nueva))
        log.info("escuchando %d dispositivos de audio", len(self.gestores))

    def desuscribir(self):
        for ctl, cb in getattr(self, "_vivos", []):
            try:
                ctl.UnregisterAudioSessionNotification(cb)
            except Exception:
                pass
        for _, mgr, nueva in getattr(self, "gestores", []):
            try:
                mgr.UnregisterSessionNotification(nueva)
            except Exception:
                pass
        # No soltar nunca los objetos COM viejos: si el dispositivo ya no existe, liberarlos
        # (al recogerlos el recolector de basura) tumba el proceso con «access violation».
        self._cementerio = getattr(self, "_cementerio", []) + getattr(self, "_vivos", []) + getattr(self, "gestores", [])
        self._vivos = []
        self.gestores = []

    def activas(self, flujo):
        """pids con sesión ACTIVA en ese flujo (micro o altavoz)."""
        pids = set()
        for f, mgr, _ in self.gestores:
            if f != flujo:
                continue
            se = mgr.GetSessionEnumerator()
            for j in range(se.GetCount()):
                ctl = se.GetSession(j).QueryInterface(IAudioSessionControl2)
                if ctl.GetState() == 1:
                    pids.add(ctl.GetProcessId())
        return pids

    def _apps(self, flujo):
        yo = psutil.Process()
        mios = {yo.pid} | {c.pid for c in yo.children(recursive=True)}
        return [n for n in map(raiz_app, self.activas(flujo) - mios) if n]

    def con_micro(self):
        """Nombres de las apps conocidas con el micro abierto."""
        return self._apps(EDataFlow.eCapture.value)

    def sonando(self):
        return self._apps(EDataFlow.eRender.value)
