"""Quién habla en cada momento, en local (sin nube ni cuentas).

  separar(audio) -> [(inicio_s, fin_s, n_voz)]   n_voz = 0, 1, 2… por orden de aparición

1. pyannote segmentation-3.0 (ONNX) mira ventanas de 10 s y marca hasta 3 voces en cada una, también si se pisan.
2. wespeaker resnet34 saca la huella de cada voz de cada ventana.
3. Las huellas parecidas se juntan (enlace medio, coseno); los grupos con poca voz se recolocan en el más parecido.
   El agrupador que trae sherpa-onnx no vale: en las pruebas sacaba 10-40 personas donde había 9 como mucho.
Las huellas solo viven en memoria, salvo que config.json diga {"recordar_voces": true} (ver reunion.recordar_voces).
"""
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from plataforma import MODELOS as _MODELOS

MODELOS = _MODELOS / "voces"
SEGMENTADOR = MODELOS / "sherpa-onnx-pyannote-segmentation-3-0" / "model.onnx"
HUELLAS = MODELOS / "wespeaker_en_voxceleb_resnet34_LM.onnx"
TASA = 16000
VENTANA, PASO = 10 * TASA, 5 * TASA
SALTO = 270          # muestras por fotograma del segmentador
PARECIDO = 0.40      # coseno medio mínimo para decir «es la misma persona»
HUELLA_BUENA_S = 1.6 # con menos voz limpia la huella es ruidosa: no crea personas, solo se asigna
MISMA = 0.60         # dos grupos ya hechos con centros así de parecidos son la misma persona
HUECO_S = 3.0        # silencio dentro de una frase de whisper que la parte en dos
PERSONA_MIN_S = 6.0  # un grupo con menos voz que esto no es una persona nueva
POWERSET = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 1, 0], [1, 0, 1], [0, 1, 1]], bool)


def _segmentar(x, hilos, avance):
    import onnxruntime as ort
    op = ort.SessionOptions()
    op.intra_op_num_threads = hilos
    op.log_severity_level = 3
    ses = ort.InferenceSession(str(SEGMENTADOR), op, providers=["CPUExecutionProvider"])
    inicios = list(range(0, max(1, len(x) - VENTANA + PASO), PASO))
    out = []
    for k in range(0, len(inicios), 16):
        lote = np.zeros((len(inicios[k:k + 16]), 1, VENTANA), np.float32)
        for j, i in enumerate(inicios[k:k + 16]):
            t = x[i:i + VENTANA]
            lote[j, 0, :len(t)] = t
        out.append(POWERSET[ses.run(None, {"x": lote})[0].argmax(-1)])
        avance(0.4 * min(1, (k + 16) / len(inicios)))
    return inicios, np.concatenate(out)  # (ventanas, fotogramas, 3)


def _huellas(x, inicios, act, hilos, avance):
    """Huella de cada voz de cada ventana. Devuelve [(ventana, voz_local, s_limpios)], matriz normalizada."""
    import sherpa_onnx
    ext = sherpa_onnx.SpeakerEmbeddingExtractor(
        sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(HUELLAS), num_threads=1))
    tareas = []
    for v, i in enumerate(inicios):
        solo = act[v].sum(1) == 1
        for q in range(3):
            limpio = act[v, :, q] & solo
            usar = limpio if limpio.sum() * SALTO >= 0.5 * TASA else act[v, :, q]
            if usar.sum() * SALTO < 0.3 * TASA:
                continue
            tareas.append((v, q, limpio.sum() * SALTO / TASA, i, usar))

    def una(t):
        *_, i, usar = t
        trozo = x[i:i + len(usar) * SALTO]
        masc = np.repeat(usar, SALTO)[:len(trozo)]
        y = trozo[masc]
        if len(y) < TASA // 2:  # el modelo necesita algo de longitud
            y = np.tile(y, int(np.ceil(TASA / 2 / max(1, len(y)))))
        s = ext.create_stream()
        s.accept_waveform(TASA, y)
        s.input_finished()
        e = np.array(ext.compute(s), np.float32)
        return e / (np.linalg.norm(e) + 1e-9)

    res = []
    with ThreadPoolExecutor(hilos) as ex:
        for n, e in enumerate(ex.map(una, tareas)):
            res.append(e)
            if n % 50 == 0:
                avance(0.4 + 0.6 * n / len(tareas))
    return [t[:3] for t in tareas], np.array(res)


def _agrupar(E, parecido):
    """Aglomerativo con enlace medio (Lance-Williams) hasta que ningún par de grupos llega a `parecido`."""
    n = len(E)
    S = (E @ E.T).astype(np.float32)
    np.fill_diagonal(S, -2)
    tam = np.ones(n)
    grupo = np.arange(n)
    mejor = S.argmax(1)
    val = S[np.arange(n), mejor]
    while n > 1:
        a = int(val.argmax())
        if val[a] < parecido:
            break
        b = int(mejor[a])
        fila = (tam[a] * S[a] + tam[b] * S[b]) / (tam[a] + tam[b])
        fila[S[a] <= -2] = -2
        fila[[a, b]] = -2
        S[a], S[:, a] = fila, fila
        S[b], S[:, b] = -2, -2
        tam[a] += tam[b]
        grupo[grupo == b] = a
        val[b] = -2
        mejor[a], val[a] = int(S[a].argmax()), S[a].max()
        for c in np.flatnonzero(((mejor == a) | (mejor == b)) & (val > -2)):
            if c != a:
                mejor[c], val[c] = int(S[c].argmax()), S[c].max()
        sube = S[a] > val
        sube[a] = False
        mejor[sube], val[sube] = a, S[a][sube]
    return grupo


def _personas(info, E, parecido):
    s = np.array([i[2] for i in info])
    buenas = np.flatnonzero(s >= HUELLA_BUENA_S)
    if not len(buenas):
        buenas = np.arange(len(E))
    g = _agrupar(E[buenas], parecido)
    # cada segundo se mira en dos ventanas (PASO = media VENTANA): la voz real es la mitad
    peso = {k: s[buenas][g == k].sum() / 2 for k in set(g)}
    quedan = [k for k in peso if peso[k] >= PERSONA_MIN_S] or [max(peso, key=peso.get)]
    C = np.array([E[buenas][g == k].mean(0) for k in quedan])
    for _ in range(3):  # afinar los centros con todas las huellas buenas
        C /= np.linalg.norm(C, axis=1, keepdims=True)
        et = (E[buenas] @ C.T).argmax(1)
        C = np.array([E[buenas][et == k].mean(0) if (et == k).any() else C[k] for k in range(len(C))])
    C /= np.linalg.norm(C, axis=1, keepdims=True)
    while len(C) > 1:
        P = C @ C.T - 2 * np.eye(len(C))
        a, b = sorted(np.unravel_index(P.argmax(), P.shape))
        if P[a, b] < MISMA:
            break
        C[a] += C[b]
        C[a] /= np.linalg.norm(C[a])
        C = np.delete(C, b, 0)
    sim = E @ C.T
    et = sim.argmax(1)
    # dos voces de la misma ventana son dos personas: la que menos se parece coge su segunda opción
    por_ventana = {}
    for n, (v, _q, _s) in enumerate(info):
        por_ventana.setdefault(v, []).append(n)
    for ns in por_ventana.values():
        if len(ns) < 2 or len(C) < 2:
            continue
        libres, usados = sorted(ns, key=lambda n: -sim[n].max()), set()
        for n in libres:
            orden = [k for k in np.argsort(-sim[n]) if k not in usados]
            if orden and sim[n, orden[0]] > sim[n].max() - 0.15:  # si no se parece nada, es la misma partida en dos
                et[n] = orden[0]
            usados.add(int(et[n]))
    return et, C


def separar(audio, hilos=4, parecido=PARECIDO, avance=lambda f: None, _cache=None):
    """Devuelve los turnos [(inicio_s, fin_s, n_voz)] y la huella media de cada voz (matriz n_voces × dim)."""
    x = np.asarray(audio, np.float32)
    if _cache:
        inicios, act, info, E = _cache
    else:
        inicios, act = _segmentar(x, hilos, avance)
        info, E = _huellas(x, inicios, act, hilos, avance)
    if not len(E):
        return [], np.zeros((0, 0), np.float32)
    et, C = _personas(info, E, parecido)
    F = act.shape[1]
    total = (inicios[-1] + VENTANA) // SALTO + 2
    votos, cuenta, vistas = np.zeros((total, len(C)), np.float32), np.zeros(total, np.float32), np.zeros(total, np.float32)
    for (v, q, _), k in zip(info, et):
        a = inicios[v] // SALTO
        votos[a:a + F, k] += act[v, :, q]
    for v, i in enumerate(inicios):
        a = i // SALTO
        cuenta[a:a + F] += act[v].sum(1)
        vistas[a:a + F] += 1
    n_hablan = np.rint(cuenta / np.maximum(vistas, 1)).astype(int)
    rango = (-votos).argsort(1, kind="stable").argsort(1, kind="stable")
    habla = (rango < n_hablan[:, None]) & (votos > 0)
    turnos = []
    for k in range(len(C)):
        d = np.diff(np.concatenate([[0], habla[:, k].astype(np.int8), [0]]))
        tr = []
        for a, b in zip(np.flatnonzero(d == 1) * SALTO / TASA, np.flatnonzero(d == -1) * SALTO / TASA):
            if tr and a - tr[-1][1] < 0.4:
                tr[-1][1] = b
            else:
                tr.append([a, b])
        turnos += [(float(a), float(b), k) for a, b in tr if b - a >= 0.15]
    turnos.sort()
    orden = {}
    for *_, k in turnos:  # 0 = la primera voz que se oye
        orden.setdefault(k, len(orden))
    return [(a, b, orden[k]) for a, b, k in turnos], C[sorted(orden, key=orden.get)]


def duraciones(turnos):
    d = {}
    for a, b, k in turnos:
        d[k] = d.get(k, 0.0) + b - a
    return d


def repartir(palabras, turnos, margen=1.0):
    """Asigna cada palabra (inicio, fin, texto) a la voz que más suena mientras se dice y junta las seguidas.
    Devuelve [(inicio_s, n_voz, texto)]. Una palabra suelta entre dos trozos de la misma voz se queda con ellos:
    los tiempos de whisper bailan unas décimas."""
    if not palabras:
        return []
    for i in range(1, len(palabras)):  # whisper pega en una frase lo dicho antes y después de un silencio largo
        if palabras[i][0] - palabras[i - 1][1] > HUECO_S:
            return repartir(palabras[:i], turnos, margen) + repartir(palabras[i:], turnos, margen)
    quien = []
    for a, b, _ in palabras:
        suma, cerca = {}, (margen, None)
        for ta, tb, k in turnos:
            if ta > b + margen:
                break
            s = min(b, tb) - max(a, ta)
            if s > 0:
                suma[k] = suma.get(k, 0) + s
            elif -s < cerca[0]:
                cerca = (-s, k)
        quien.append(max(suma, key=suma.get) if suma else cerca[1])
    previo = next((q for q in quien if q is not None), None)
    for i, q in enumerate(quien):  # sin voz cerca: sigue el que hablaba
        previo = quien[i] = previo if q is None else q
    tramos = []
    for i, q in enumerate(quien):
        if tramos and tramos[-1][0] == q:
            tramos[-1][2] = i + 1
        else:
            tramos.append([q, i, i + 1])
    for n, (q, i, j) in enumerate(tramos):
        corto = j - i == 1 and palabras[j - 1][1] - palabras[i][0] < 0.5
        if corto and 0 < n < len(tramos) - 1 and tramos[n - 1][0] == tramos[n + 1][0]:
            tramos[n][0] = tramos[n - 1][0]
    out = []
    for q, i, j in tramos:
        t = "".join(p[2] for p in palabras[i:j])
        if out and out[-1][1] == q:
            out[-1][2] += t
        else:
            out.append([palabras[i][0], q, t])
    return [(a, q, t.strip()) for a, q, t in out if t.strip()]
