"""Graba una reunión en dos pistas y la transcribe en este ordenador (Windows y Linux).

  ventana.pyw                    la app con ventana (lo normal)
  reunion.py grabar [nombre]     graba yo.wav (micro) + ellos.wav (lo que suena) hasta `parar`
  reunion.py parar               para la grabación en curso; la transcripción sale sola
  reunion.py transcribir <dir>   (re)transcribe una carpeta -> transcripcion.md, separada por persona (voces.py)
  reunion.py nombrar <dir> "Persona 1" "Luis"   pone nombre a una voz
  reunion.py pendientes          transcribe lo que se quedó a medias (ordenador apagado antes de acabar)
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
import wave
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import plataforma as so  # noqa: E402

AQUI, DATOS, CONFIG = so.AQUI, so.DATOS, so.CONFIG
GRABACIONES = DATOS / "grabaciones"         # carpeta por defecto; "carpeta" en config.json la cambia
PARAR = GRABACIONES / ".parar"
EN_CURSO = GRABACIONES / ".grabando"
TASA = 16000
MUDA_DB = -45  # media por debajo = nivel bajo (solo aviso al grabar; no descarta la pista: ver preparar_pista)
PICO_MUDO = 0.02   # pico por debajo = de verdad no hay nada
VOZ_MIN_S = 2.0    # menos voz que esto (VAD, tras normalizar) = pista muda. El pico solo no basta: hay clics sueltos
OBJETIVO_DB = -20  # nivel al que se sube la voz antes de transcribir
GANANCIA_MAX_DB = 36
YO = "@yo"  # clave interna de la voz de quien usa la app; en pantalla sale su nombre


def mi_nombre():
    return so.config().get("nombre") or "Yo"


def carpeta_base():
    c = so.config().get("carpeta")
    return Path(c) if c else GRABACIONES


def en_curso():
    """Carpeta que se está grabando ahora, o None. Si quien grababa murió, limpia la marca."""
    try:
        carpeta, pid = EN_CURSO.read_text(encoding="utf-8").splitlines()[:2]
    except (OSError, ValueError):
        return None
    import psutil
    if psutil.pid_exists(int(pid)):
        return carpeta
    EN_CURSO.unlink(missing_ok=True)
    return None


def nivel_db(ruta):
    import numpy as np
    with wave.open(str(ruta)) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    if not len(x):
        return -120.0, 0.0
    return float(20 * np.log10(np.sqrt(np.mean(x * x)) + 1e-6)), len(x) / TASA


def preparar_pista(ruta):
    """Lee la pista y la deja lista para whisper: sube la ganancia hasta que la voz ronde OBJETIVO_DB
    (medido en el 1 % de trozos de 0,1 s más fuertes, no en la media con los silencios) con un limitador suave
    para que no sature. Devuelve (audio float32 o None si está muda de verdad, nota para la cabecera)."""
    import numpy as np
    with wave.open(str(ruta)) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    if not len(x):
        return None, "vacía"
    media = float(20 * np.log10(np.sqrt(np.mean(x * x)) + 1e-6))
    pico = float(np.abs(x).max())
    if pico < PICO_MUDO:
        return None, f"salió en silencio (media {media:.0f} dB, pico {pico:.3f})"
    n = len(x) // 1600 * 1600
    rms = np.sqrt(np.mean(x[:n].reshape(-1, 1600) ** 2, axis=1)) if n else np.array([np.sqrt(np.mean(x * x))])
    voz_db = float(20 * np.log10(np.quantile(rms, 0.99) + 1e-6))  # nivel de cuando se habla
    g_db = max(0.0, min(GANANCIA_MAX_DB, OBJETIVO_DB - voz_db))
    y = x * (10 ** (g_db / 20))
    a = np.abs(y)
    k = 0.6  # limitador suave: por encima de 0,6 se comprime hacia 1 sin cortar
    y = np.where(a > k, np.sign(y) * (k + (1 - k) * np.tanh((a - k) / (1 - k))), y).astype(np.float32)
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    voz = sum(t["end"] - t["start"] for t in get_speech_timestamps(y, VadOptions())) / TASA
    if voz < VOZ_MIN_S:
        return None, f"no tiene voz (VAD {voz:.0f} s; media {media:.0f} dB, pico {pico:.2f})"
    nota = f"grabó bajo (media {media:.0f} dB): subida +{g_db:.0f} dB antes de transcribir" if g_db >= 6 else ""
    return y, nota


def quitar_eco(trozos, ventana_s=4.0, parecido=0.75):
    """Si el micro recoge los altavoces, una frase de ellos.wav sale también en yo.wav al subir la ganancia.
    Quita la del micro cuando casi coincide en texto y tiempo con una de los altavoces.
    trozos = [(segundo, pista, quién, texto)]"""
    from difflib import SequenceMatcher
    ellos = [(t, x.lower()) for t, f, _q, x in trozos if f == "ellos.wav"]
    out = []
    for t, f, q, x in trozos:
        if f == "yo.wav" and len(x) > 12 and any(abs(t - te) < ventana_s and SequenceMatcher(None, x.lower(), xe).ratio() >= parecido
                                                 for te, xe in ellos):
            continue
        out.append((t, f, q, x))
    return out, len(trozos) - len(out)


OTRO_MICRO_S = 40  # una segunda voz del micro cuenta como persona si suma al menos esto y el 10 % de la principal


def separar_voces(pistas, avance=lambda f: None):
    """{pista: audio} -> {pista: (turnos, {n_voz: clave})}. clave = YO o ("yo.wav"/"ellos.wav", n).
    En el micro, el usuario es la voz que más habla; las demás son gente que está a su lado. Si una voz del micro es la misma
    que una de los altavoces (sin cascos), se queda con la de los altavoces."""
    import voces
    res = {}
    for n, (f, audio) in enumerate(pistas.items()):
        res[f] = voces.separar(audio, avance=lambda p, n=n: avance((n + p) / len(pistas)))
    quien = {f: (turnos, {k: (f, k) for k in range(len(C))}) for f, (turnos, C) in res.items()}
    if "yo.wav" in res and len(res["yo.wav"][1]):
        turnos, C = res["yo.wav"]
        dur = voces.duraciones(turnos)
        yo = max(dur, key=dur.get)
        for k in range(len(C)):
            # ruido de fondo e interjecciones sueltas no son otra persona (medido: 13-32 s frente a 428)
            if k == yo or dur.get(k, 0) < max(OTRO_MICRO_S, 0.1 * dur[yo]):
                quien["yo.wav"][1][k] = YO
            elif "ellos.wav" in res and len(res["ellos.wav"][1]):
                sim = res["ellos.wav"][1] @ C[k]
                if sim.max() >= voces.MISMA:
                    quien["yo.wav"][1][k] = ("ellos.wav", int(sim.argmax()))
    centros = {(f, k): (C[k], voces.duraciones(t).get(k, 0)) for f, (t, C) in res.items() for k in range(len(C))}
    return quien, centros


CONOCIDA = 0.62  # parecido para decir «esta voz ya la conozco» (medido en 7 reuniones: misma persona 0,72-0,97; distinta, hasta 0,53)
ENSENA_S = 15    # con menos voz que esto la huella no sirve para reconocer a nadie después


def recordar_voces():
    """Solo si config.json dice {"recordar_voces": true}: guarda en cada reunión la huella de sus voces (voces.npz)."""
    return so.config().get("recordar_voces") is True


def conocidas(menos=None):
    """{nombre: huella} con los nombres puestos a mano (no los automáticos, para no arrastrar un error)."""
    import numpy as np
    suma = {}
    for base in {GRABACIONES, carpeta_base()}:
        for npz in Path(base).glob("*/voces.npz"):
            if menos and npz.parent.resolve() == Path(menos).resolve():
                continue
            try:
                nombres = json.loads((npz.parent / "reunion.json").read_text(encoding="utf-8")).get("nombres", {})
                with np.load(npz) as z:
                    for k in z.files:
                        n = nombres.get(k)
                        if n and not re.fullmatch(r"Persona \d+", n):
                            suma[n] = suma.get(n, 0) + z[k]
            except Exception as e:
                print(f"  · no se pueden leer las voces de {npz.parent.name}: {e}", flush=True)
    return {n: v / np.linalg.norm(v) for n, v in suma.items()}


def reconocer(centros, quienes):
    """{clave: huella} -> {clave: nombre}, solo las que se parecen de sobra a una conocida."""
    out = {}
    for clave, e in centros.items():
        sim = sorted(((float(v @ e), n) for n, v in quienes.items()), reverse=True)
        if sim and sim[0][0] >= CONOCIDA and (len(sim) < 2 or sim[0][0] - sim[1][0] >= 0.1):
            out[clave] = sim[0][1]
    return out


LINEA = re.compile(r"^(\*\*\[\d+:\d\d\] )(.+?)(:\*\* )", re.M)


def voces_de(carpeta):
    """[(nombre, nº de intervenciones)] de una transcripción, por orden de aparición."""
    n = {}
    for _a, q, _b in LINEA.findall((Path(carpeta) / "transcripcion.md").read_text(encoding="utf-8")):
        n[q] = n.get(q, 0) + 1
    return list(n.items())


def nombrar(carpeta, viejo, nuevo):
    """Cambia el nombre de una voz en transcripcion.md y lo apunta en reunion.json, para que siga al retranscribir.
    Si `nuevo` ya existe, las dos voces pasan a ser la misma persona."""
    carpeta, nuevo = Path(carpeta), re.sub(r"[\s*:\[\]]+", " ", nuevo).strip()
    if not nuevo or nuevo == viejo:
        return
    md, rj = carpeta / "transcripcion.md", carpeta / "reunion.json"
    if viejo not in dict(voces_de(carpeta)):
        raise ValueError(f"no hay ninguna voz «{viejo}» en {md}")
    try:
        meta = json.loads(rj.read_text(encoding="utf-8"))
    except FileNotFoundError:
        meta = None  # reunión antigua: sin ficha, el nombre queda solo en la transcripción
    if meta is not None:
        nombres = meta.setdefault("nombres", {})
        for k, v in nombres.items():
            if v == viejo:
                nombres[k] = nuevo
        for k, v in meta.get("auto", {}).items():  # nombre puesto solo: si se corrige a mano, manda la corrección
            if v == viejo:
                nombres.setdefault(k, nuevo)
        clave = YO if viejo == mi_nombre() else viejo
        if clave == YO or re.fullmatch(r"Persona \d+", viejo):
            nombres.setdefault(clave, nuevo)
        escribir(rj, json.dumps(meta, ensure_ascii=False, indent=1))
    t = md.read_text(encoding="utf-8")
    escribir(md, LINEA.sub(lambda m: m[1] + (nuevo if m[2] == viejo else m[2]) + m[3], t))


def escribir(ruta, texto):
    tmp = ruta.with_name(ruta.name + ".tmp")
    tmp.write_text(texto, encoding="utf-8")
    os.replace(tmp, ruta)


def predeterminados():
    """(id del micro, id del altavoz) predeterminados ahora mismo."""
    import soundcard as sc
    return sc.default_microphone().id, sc.default_speaker().id


class Grabadora:
    """Graba micro + loopback de la salida por defecto en hilos. `niveles` = dB del último 0,1 s."""

    def __init__(self, nombre="", base=None, carpeta=None, meta=None):
        """`carpeta` (nombre completo, lo usa la grabación automática) manda sobre `nombre`.
        `meta` va a reunion.json (plataforma, título, proceso…), que lee la lista de reuniones."""
        import soundcard as sc
        if carpeta:
            self.carpeta = Path(base or carpeta_base()) / carpeta
        else:
            slug = re.sub(r"[^a-z0-9áéíóúñü]+", "-", (nombre or datetime.now().strftime("reunion-%H%M")).lower()).strip("-")
            self.carpeta = Path(base or carpeta_base()) / f"{datetime.now():%Y-%m-%d}-{slug}"
        self.carpeta.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.meta = {"plataforma": "manual", "titulo": nombre or "", "auto": False, **(meta or {}),
                     "inicio": datetime.now().isoformat(timespec="seconds")}
        self.guardar_meta()
        self.mic = sc.default_microphone()
        self.salida = so.altavoz_como_micro(sc)
        self.ids = predeterminados()
        self.niveles = {"yo.wav": -120.0, "ellos.wav": -120.0}
        self.inicio = time.time()
        self._parar = threading.Event()
        self._hilos = [threading.Thread(target=self._pista, args=(d, f), daemon=True)
                       for d, f in ((self.mic, "yo.wav"), (self.salida, "ellos.wav"))]
        GRABACIONES.mkdir(parents=True, exist_ok=True)
        if not so.WINDOWS:
            os.chmod(DATOS, 0o700)  # las reuniones, solo para su dueño
        EN_CURSO.write_text(f"{self.carpeta}\n{os.getpid()}", encoding="utf-8")
        for h in self._hilos:
            h.start()

    def _pista(self, disp, f):
        import numpy as np
        with wave.open(str(self.carpeta / f), "wb") as w, disp.recorder(samplerate=TASA, channels=1, blocksize=1600) as r:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(TASA)
            while not self._parar.is_set():
                d = np.clip(r.record(numframes=1600)[:, 0], -1, 1)  # 0,1 s
                self.niveles[f] = float(20 * np.log10(np.sqrt(np.mean(d * d)) + 1e-6))
                w.writeframes((d * 32767).astype(np.int16).tobytes())

    def viva(self):
        return all(h.is_alive() for h in self._hilos)

    def guardar_meta(self):
        (self.carpeta / "reunion.json").write_text(json.dumps(self.meta, ensure_ascii=False, indent=1), encoding="utf-8")

    def cerrar(self):
        """Para y cierra los wav, sin transcribir."""
        self._parar.set()
        for h in self._hilos:
            h.join()
        EN_CURSO.unlink(missing_ok=True)
        self.meta.update(fin=datetime.now().isoformat(timespec="seconds"), duracion_s=round(time.time() - self.inicio))
        self.guardar_meta()

    def parar(self):
        """Para, cierra los wav y lanza la transcripción. Devuelve su proceso."""
        self.cerrar()
        return encolar_transcripcion(self.carpeta)


def encolar_transcripcion(carpeta):
    """Proceso aparte. Solo se transcribe una reunión a la vez: las demás esperan (cerrojo «transcribir»)."""
    carpeta = Path(carpeta)
    (carpeta / "progreso.json").write_text(json.dumps({"fase": "en cola"}), encoding="utf-8")
    with open(carpeta / "transcribir.log", "a", encoding="utf-8") as log:
        return so.lanzar([so.python(), str(AQUI / "reunion.py"), "transcribir", str(carpeta)],
                         stdout=log, stderr=subprocess.STDOUT)


def pendientes(dias=14):
    """Reuniones recientes con audio y sin transcripción (se apagó el ordenador, se cerró el portátil…).
    Tras 3 intentos fallidos se dejan: hay algo que mirar en transcribir.log."""
    ahora, out = en_curso(), []
    for x in listar_reuniones():
        d = x["carpeta"]
        if x["transcripcion"] or str(d) == ahora or not (d / "yo.wav").exists() or \
                (datetime.now() - x["inicio"]).days > dias:
            continue
        try:
            intentos = int((d / ".intentos").read_text())
        except Exception:
            intentos = 0
        if intentos < 3:
            out.append(d)
    return out


def grabar(nombre):
    if en_curso():
        sys.exit(f"Ya hay una grabación en curso: {en_curso()}")
    PARAR.unlink(missing_ok=True)
    g = Grabadora(nombre)
    print(f"{datetime.now():%H:%M:%S} grabando en {g.carpeta}\n  yo    = {g.mic.name}\n  ellos = {g.salida.name}", flush=True)
    while not PARAR.exists() and g.viva():
        time.sleep(0.5)
    PARAR.unlink(missing_ok=True)
    g.parar()
    for f in ("yo.wav", "ellos.wav"):
        db, s = nivel_db(g.carpeta / f)
        print(f"  {f}: {s:.0f} s, media {db:.0f} dB{'  <-- MUDA' if db < MUDA_DB else ''}", flush=True)
    print(f"{datetime.now():%H:%M:%S} parado; transcribiendo en segundo plano", flush=True)


def hay_nvidia():
    """Hay tarjeta NVIDIA y están instaladas sus librerías (requirements-nvidia.txt)."""
    import importlib.util
    try:
        if not importlib.util.find_spec("nvidia.cublas"):
            return False
    except ModuleNotFoundError:
        return False
    import ctranslate2
    return ctranslate2.get_cuda_device_count() > 0


def elegir_modelo(gpu):
    """El de config.json ("modelo") o el mejor que el equipo mueve con soltura."""
    fijo = so.config().get("modelo")
    if fijo:
        return fijo
    if gpu:
        return "large-v3"
    import psutil
    gb = psutil.virtual_memory().total / 2**30
    return "large-v3-turbo" if gb >= 14 else "small"


def cargar_librerias_nvidia():
    """Las de pip no están en la ruta del sistema: hay que enseñárselas a ctranslate2."""
    import importlib.util
    for paquete in ("nvidia.cublas", "nvidia.cudnn"):
        base = Path(list(importlib.util.find_spec(paquete).submodule_search_locations)[0])
        if so.WINDOWS:
            b = str(base / "bin")
            os.environ["PATH"] = b + os.pathsep + os.environ["PATH"]
            os.add_dll_directory(b)
        else:
            import ctypes
            faltan = sorted((base / "lib").glob("*.so.*"))
            for _ in range(4):  # dependen unas de otras: varias vueltas hasta que entren todas
                resto = []
                for f in faltan:
                    try:
                        ctypes.CDLL(str(f), mode=ctypes.RTLD_GLOBAL)
                    except OSError:
                        resto.append(f)
                faltan = resto


def cargar_modelo():
    os.environ.setdefault("HF_HOME", str(so.MODELOS / "huggingface"))
    gpu = False
    try:
        gpu = hay_nvidia()
        if gpu:
            cargar_librerias_nvidia()
    except Exception as e:
        print(f"  no se puede usar la tarjeta gráfica ({e})", flush=True)
    from faster_whisper import WhisperModel
    if gpu:
        nombre = elegir_modelo(True)
        try:
            return WhisperModel(nombre, device="cuda", compute_type="int8_float16"), f"{nombre}, tarjeta gráfica"
        except Exception as e:  # sin memoria libre en la gráfica: procesador, más lento pero sale
            print(f"  GPU no disponible ({e}); uso el procesador", flush=True)
    nombre = elegir_modelo(False)
    return WhisperModel(nombre, device="cpu", compute_type="int8"), f"{nombre}, procesador"


def transcribir(carpeta):
    carpeta = Path(carpeta)
    prog = carpeta / "progreso.json"
    turno = so.Cerrojo("transcribir")
    turno.coger(esperar=True)
    try:
        intentos = int((carpeta / ".intentos").read_text())
    except Exception:
        intentos = 0
    (carpeta / ".intentos").write_text(str(intentos + 1))

    def avance(**d):
        tmp = prog.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        try:
            os.replace(tmp, prog)
        except PermissionError:  # la ventana lo está leyendo justo ahora; la barra se pone al día en el siguiente trozo
            pass

    try:  # que no se note mientras se usa el ordenador
        import psutil
        psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS if so.WINDOWS else 10)
    except Exception:
        pass
    pistas = [(f, q, *preparar_pista(carpeta / f)) for f, q in (("yo.wav", YO), ("ellos.wav", "Ellos"))]
    yo = mi_nombre()
    ver = lambda q: yo if q == YO else q  # noqa: E731
    total = sum(len(a) / TASA for *_, a, _n in pistas if a is not None) or 1
    trozos, avisos = [], []
    con_voz = {f: a for f, _q, a, _n in pistas if a is not None}
    avance(fase="separando las voces", pct=0)
    try:
        quien, centros = separar_voces(con_voz, lambda p: avance(fase="separando las voces", pct=round(100 * p, 1)))
    except Exception as e:  # la transcripción sale igual, por pista: yo / Ellos
        import traceback
        traceback.print_exc()
        quien, centros = {}, {}
        avisos.append(f"no se han podido separar las voces ({type(e).__name__}); salen por pista, «{yo}» y «Ellos»")
    avance(fase="cargando el modelo", pct=0)
    modelo, dispositivo = cargar_modelo()
    hecho, t0 = 0.0, time.time()
    for f, q, audio, nota in pistas:
        if audio is None:
            avisos.append(f"la pista «{ver(q)}» ({f}) {nota}")
            continue  # whisper se inventa frases en el silencio
        if nota:
            avisos.append(f"la pista «{ver(q)}» ({f}) {nota}")
            print(f"  · {ver(q)}: {nota}", flush=True)
        s = len(audio) / TASA
        turnos, claves = quien.get(f, ([], {}))
        ultima = claves[turnos[0][2]] if turnos else q
        segs, info = modelo.transcribe(audio, vad_filter=True, beam_size=5, word_timestamps=bool(turnos))
        print(f"  · {ver(q)}: idioma={info.language} ({info.language_probability:.2f}), voces={len(claves) or '?'}", flush=True)
        for seg in segs:
            if seg.text.strip():
                if turnos and seg.words:
                    import voces
                    for t, k, x in voces.repartir([(w.start, w.end, w.word) for w in seg.words], turnos):
                        ultima = claves.get(k, ultima)  # sin voz cerca (k=None): sigue el que hablaba
                        trozos.append((t, f, ultima, x))
                else:
                    trozos.append((seg.start, f, ultima, seg.text.strip()))
            avance(fase=f"transcribiendo «{ver(q)}»", pct=round(100 * (hecho + seg.end) / total, 1), desde=t0)
        hecho += s
    trozos.sort(key=lambda x: x[0])
    trozos, ecos = quitar_eco(trozos)
    if ecos:
        avisos.append(f"quitadas {ecos} frases del micro que eran eco de los altavoces (mejor con cascos)")
    # Persona 1, 2… por orden de aparición; si ya tienen nombre puesto, se respeta
    etiqueta = {}
    for _t, _f, q, _x in trozos:
        if isinstance(q, tuple) and q not in etiqueta:
            etiqueta[q] = f"Persona {len(etiqueta) + 1}"
    if any(isinstance(q, tuple) and q[0] == "yo.wav" for q in etiqueta):
        avisos.append(f"en el micro hay más de una voz: «{yo}» es la que más habla; si no eres tú, cámbiale el nombre")
    try:
        meta = json.loads((carpeta / "reunion.json").read_text(encoding="utf-8"))
    except Exception:
        meta = {}
    nombres = meta.get("nombres", {})
    if recordar_voces() and etiqueta:
        try:
            import numpy as np
            huellas = {n: centros[k][0] for k, n in etiqueta.items() if centros[k][1] >= ENSENA_S}
            np.savez(carpeta / "voces.npz", **huellas)
            meta["auto"] = reconocer({n: centros[k][0] for k, n in etiqueta.items()}, conocidas(menos=carpeta))
            escribir(carpeta / "reunion.json", json.dumps(meta, ensure_ascii=False, indent=1))
            nombres = {**meta["auto"], **nombres}
        except Exception as e:  # sin nombres automáticos, pero la transcripción sale
            avisos.append(f"no se han podido reconocer las voces ({type(e).__name__})")
    final = [(t, nombres.get(etiqueta.get(q, q), ver(etiqueta.get(q, q))), x) for t, _f, q, x in trozos]
    cab = [f"# {carpeta.name}", "", f"> Transcripción automática en este ordenador (whisper {dispositivo})"
           + ("; voces separadas por persona." if quien else ".")]
    cab += [f"> **Ojo: {a}.**" for a in avisos]
    cuerpo = [f"**[{int(t // 60):02d}:{int(t % 60):02d}] {q}:** {x}" for t, q, x in final]
    (carpeta / "transcripcion.md").write_text("\n\n".join(["\n".join(cab)] + cuerpo) + "\n", encoding="utf-8")
    (carpeta / ".intentos").unlink(missing_ok=True)
    turno.soltar()
    avance(fase="listo", pct=100, intervenciones=len(final), voces=len({q for _t, q, _x in final}))
    print(f"✓ {carpeta / 'transcripcion.md'}  ({len(final)} intervenciones, {len({q for _t, q, _x in final})} voces)", flush=True)


def sin_etiquetas(t):
    """El título lo pone quien convoca (o la página web): que la ventana nunca lo lea como HTML."""
    return re.sub(r"[\x00-\x1f]", " ", t).replace("<", "‹").replace(">", "›")


def listar_reuniones(base=None):
    """Una entrada por carpeta de reunión: fecha, hora, plataforma, título, duración, transcripción.
    Las antiguas (sin reunion.json) salen como «manual», con la hora y duración sacadas de yo.wav."""
    base = Path(base or carpeta_base())
    out = []
    for d in base.iterdir() if base.exists() else []:
        if not d.is_dir() or not re.match(r"\d{4}-\d{2}-\d{2}", d.name):
            continue
        try:
            m = json.loads((d / "reunion.json").read_text(encoding="utf-8"))
        except Exception:
            m = {"plataforma": "manual", "titulo": d.name[11:]}
        wav = d / "yo.wav"
        if "inicio" in m:
            ini = datetime.fromisoformat(m["inicio"])
        else:
            ini = datetime.fromtimestamp((wav if wav.exists() else d).stat().st_ctime)
            ini = ini.replace(year=int(d.name[:4]), month=int(d.name[5:7]), day=int(d.name[8:10]))
        dur = m.get("duracion_s")
        if dur is None and wav.exists():
            dur = max(0, wav.stat().st_size - 44) / (TASA * 2)
        out.append({"carpeta": d, "inicio": ini, "plataforma": m.get("plataforma", "manual"),
                    "titulo": sin_etiquetas(m.get("titulo") or d.name[11:]), "duracion_s": dur or 0,
                    "transcripcion": (d / "transcripcion.md").exists(), "auto": m.get("auto", False)})
    return sorted(out, key=lambda x: x["inicio"], reverse=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    orden = sys.argv[1] if len(sys.argv) > 1 else ""
    if orden == "grabar":
        grabar(" ".join(sys.argv[2:]))
    elif orden == "parar":
        GRABACIONES.mkdir(parents=True, exist_ok=True)
        PARAR.touch()
        print("parando…" if en_curso() else "no había ninguna grabación en curso")
    elif orden == "transcribir" and len(sys.argv) > 2:
        transcribir(sys.argv[2])
    elif orden == "pendientes":
        for d in pendientes():
            encolar_transcripcion(d).wait()
    elif orden == "nombrar" and len(sys.argv) == 5:
        nombrar(*sys.argv[2:])
    else:
        sys.exit(__doc__)
