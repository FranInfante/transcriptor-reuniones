"""Crea una reunión de mentira a partir de dos WAV de voz y la comprueba de punta a punta (transcribir + MCP).
Uso: reunion_falsa.py <carpeta app> <yo.wav> <ellos.wav>"""
import asyncio
import json
import os
import re
import sys
import wave
from datetime import datetime
from pathlib import Path

app, yo, ellos = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
sys.path.insert(0, str(app))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import numpy as np  # noqa: E402

import plataforma as so  # noqa: E402
import reunion as r  # noqa: E402


def a_16k(origen, destino, antes=0, despues=0):
    from faster_whisper.audio import decode_audio
    a = np.concatenate([np.zeros(16000 * antes), decode_audio(origen), np.zeros(16000 * despues)])
    with wave.open(str(destino), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes((a * 32767).astype("<i2").tobytes())
    return len(a) / 16000


d = r.GRABACIONES / f"{datetime.now():%Y-%m-%d_%H%M}_zoom_prueba"
d.mkdir(parents=True)
s = a_16k(yo, d / "yo.wav", 0, 8)
a_16k(ellos, d / "ellos.wav", 8, 0)
(d / "reunion.json").write_text(json.dumps({"plataforma": "zoom", "titulo": "Prueba", "duracion_s": s,
                                            "inicio": datetime.now().isoformat(timespec="seconds")}), encoding="utf-8")
assert r.encolar_transcripcion(d).wait() == 0, (d / "transcribir.log").read_text(encoding="utf-8")
t = (d / "transcripcion.md").read_text(encoding="utf-8")
print(t)
assert f"{r.mi_nombre()}:**" in t


async def por_mcp():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    p = StdioServerParameters(command=so.python(), args=[str(app / "servidor_mcp.py")], env=dict(os.environ))
    async with stdio_client(p) as (rd, wr), ClientSession(rd, wr) as c:
        await c.initialize()
        print("herramientas:", [x.name for x in (await c.list_tools()).tools])

        async def llama(n, **kw):
            x = await c.call_tool(n, kw)
            txt = " ".join(getattr(b, "text", "") for b in x.content)
            print(f"--- {n}: {txt[:300]}")
            return txt
        assert d.name in await llama("listar_reuniones")
        assert "Prueba" in await llama("leer_reunion", id=d.name)
        # una palabra que sí salió: la voz sintética del equipo de pruebas puede ser inglesa
        dicho = max(re.findall(r"\w+", t.split(":** ", 1)[1].splitlines()[0]), key=len)
        assert d.name in await llama("buscar_en_reuniones", texto=dicho)
        voz = next(v for v, _ in r.voces_de(d) if v != r.mi_nombre())
        await llama("nombrar_voz", id=d.name, voz=voz, nombre="Ana")
        assert "Ana:**" in (d / "transcripcion.md").read_text(encoding="utf-8")
        assert "ning" in (await llama("leer_reunion", id="no-existe")).lower()
        await llama("estado")

asyncio.run(por_mcp())
print("TODO BIEN")
