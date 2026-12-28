"""Segunda mitad del instalador (la primera, instalar.ps1 / instalar.sh, pone Python y las librerías).

  configurar.py [--nombre X] [--sin-auto] [--sin-modelos] [--sin-claude]
  configurar.py --quitar        quita arranque, accesos y conexión con Claude; las grabaciones se quedan
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import plataforma as so  # noqa: E402

APAGADA = so.DATOS / "auto-apagada"  # mientras exista, nada enciende la automática por su cuenta
VOCES = so.MODELOS / "voces"
BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
SEGMENTADOR = (f"{BASE}/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2",
               "220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079")
HUELLAS = (f"{BASE}/speaker-recongition-models/wespeaker_en_voxceleb_resnet34_LM.onnx",  # así se escribe allí
           "ce2c5db3fb2c438f1d58de35577c951bc27ea0d41ef74968de4a480a1a59e39b")
SERVIDOR = {"command": so.python(), "args": [str(so.AQUI / "servidor_mcp.py")]}
if os.environ.get("REUNIONES_DIR"):
    SERVIDOR["env"] = {"REUNIONES_DIR": str(so.DATOS)}


def bien(f, sha):
    return f.exists() and hashlib.sha256(f.read_bytes()).hexdigest() == sha


def bajar(url, destino):
    destino.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url, timeout=60) as e, open(destino, "wb") as s:
        shutil.copyfileobj(e, s)


def modelos():
    import voces
    if not bien(voces.HUELLAS, HUELLAS[1]):
        print("  · reconocimiento de voces (27 MB)", flush=True)
        bajar(HUELLAS[0], voces.HUELLAS)
    if not bien(voces.SEGMENTADOR, SEGMENTADOR[1]):
        print("  · separación de voces (7 MB)", flush=True)
        t = VOCES / "seg.tar.bz2"
        bajar(SEGMENTADOR[0], t)
        with tarfile.open(t) as z:
            z.extractall(VOCES, filter="data")
        t.unlink()
    if not (bien(voces.HUELLAS, HUELLAS[1]) and bien(voces.SEGMENTADOR, SEGMENTADOR[1])):
        sys.exit("La descarga de los modelos de voz ha llegado mal. Vuelve a lanzar el instalador.")
    import reunion as r
    print("  · transcripción (entre 0,5 y 3 GB, solo la primera vez)", flush=True)
    _, cual = r.cargar_modelo()
    print(f"    usará: {cual}")


# ---------- conexión con Claude

def configs_claude():
    """claude_desktop_config.json de cada Claude de escritorio instalado (solo si la app existe)."""
    if so.WINDOWS:
        dirs = [Path(os.environ["APPDATA"]) / "Claude"]
        dirs += Path(os.environ["LOCALAPPDATA"]).glob("Packages/Claude_*/LocalCache/Roaming/Claude")
    else:
        dirs = [Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "Claude"]
    return [d / "claude_desktop_config.json" for d in dirs if d.is_dir()]


def claude(quitar=False):
    hechos = []
    for f in configs_claude():
        try:
            c = json.loads(f.read_text(encoding="utf-8-sig")) if f.exists() and f.stat().st_size else {}
        except ValueError:
            print(f"  ! {f} no se entiende; no lo toco")
            continue
        servidores = c.setdefault("mcpServers", {})
        if quitar:
            if servidores.pop("reuniones", None) is None:
                continue
        elif servidores.get("reuniones") == SERVIDOR:
            hechos.append("Claude de escritorio")
            continue
        else:
            servidores["reuniones"] = SERVIDOR
        if f.exists():
            shutil.copy2(f, f.with_name(f"{f.name}.antes-reuniones-{datetime.now():%Y%m%d-%H%M%S}"))
        tmp = f.with_name(f.name + ".tmp")
        tmp.unlink(missing_ok=True)
        # puede llevar claves de otros servidores: solo para su dueño desde el primer byte
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as s:
            json.dump(c, s, ensure_ascii=False, indent=2)
        os.replace(tmp, f)
        hechos.append("Claude de escritorio")
    cli = shutil.which("claude")
    if cli:
        subprocess.run([cli, "mcp", "remove", "-s", "user", "reuniones"], capture_output=True)
        if not quitar:
            env = [x for k, v in SERVIDOR.get("env", {}).items() for x in ("-e", f"{k}={v}")]
            p = subprocess.run([cli, "mcp", "add", "-s", "user", "reuniones", *env, "--",
                                SERVIDOR["command"], *SERVIDOR["args"]], capture_output=True, text=True)
            if p.returncode == 0:
                hechos.append("Claude Code")
            else:
                print("  ! Claude Code:", (p.stderr or p.stdout).strip()[:300])
    return sorted(set(hechos))


# ---------- arranque automático y accesos

def _ps(guion, **env):
    return subprocess.run(["powershell", "-NoProfile", "-Command", guion], capture_output=True, text=True,
                          env={**os.environ, **env}, creationflags=subprocess.CREATE_NO_WINDOW)


CARPETAS = "$ini=[Environment]::GetFolderPath('Startup'); $men=[Environment]::GetFolderPath('Programs'); " \
           "$esc=[Environment]::GetFolderPath('Desktop'); "


def accesos_windows(auto, quitar=False):
    _ps(CARPETAS + "Remove-Item -ErrorAction SilentlyContinue \"$ini\\Reunion automatica.lnk\","
                   "\"$men\\Reuniones.lnk\",\"$esc\\Reuniones.lnk\"")
    if quitar:
        return
    crear = "$w=New-Object -ComObject WScript.Shell; function Crear($d,$g){$a=$w.CreateShortcut($d);" \
            "$a.TargetPath=$env:R_PY;$a.Arguments='\"'+$env:R_APP+'\\'+$g+'\"';$a.WorkingDirectory=$env:R_APP;" \
            "$a.IconLocation=$env:R_APP+'\\reunion.ico';$a.Save()}; "
    p = _ps(CARPETAS + crear + "Crear \"$men\\Reuniones.lnk\" 'ventana.pyw'; Crear \"$esc\\Reuniones.lnk\" 'ventana.pyw'; "
            + ("Crear \"$ini\\Reunion automatica.lnk\" 'autoreunion.pyw'" if auto else ""),
            R_PY=so.python(ventana=True), R_APP=str(so.AQUI))
    if p.stderr:
        print("  ! accesos:", p.stderr.strip()[:300])


def accesos_linux(auto, quitar=False):
    cfg = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart"
    apps = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "applications"
    a, v, lanzador = cfg / "reuniones-auto.desktop", apps / "reuniones.desktop", so.DATOS / "auto.sh"
    for f in (a, v, lanzador):
        f.unlink(missing_ok=True)
    if quitar:
        return
    ficha = '[Desktop Entry]\nType=Application\nName={}\nExec={}\nIcon={}\nTerminal=false\nCategories=Office;\n'
    icono = so.AQUI / "icono-256.png"
    apps.mkdir(parents=True, exist_ok=True)
    v.write_text(ficha.format("Reuniones", f'"{so.python()}" "{so.AQUI / "ventana.pyw"}"', icono), encoding="utf-8")
    if auto:
        dato = f'export REUNIONES_DIR="{so.DATOS}"\n' if os.environ.get("REUNIONES_DIR") else ""
        lanzador.write_text(f'#!/bin/sh\n# Si se cae, vuelve a arrancar; «Apagar» sale con 0 y se queda apagada\n{dato}'
                            f'until "{so.python()}" "{so.AQUI / "autoreunion.pyw"}"; do sleep 30; done\n', encoding="utf-8")
        lanzador.chmod(0o755)
        cfg.mkdir(parents=True, exist_ok=True)
        a.write_text(ficha.format("Reunión automática", f'"{lanzador}"', icono), encoding="utf-8")


def parar_auto():
    """Cierra la automática. En Linux, primero auto.sh: si no, la volvería a levantar."""
    import psutil
    for guion in (str(so.DATOS / "auto.sh"), str(so.AQUI / "autoreunion.pyw")):
        ps = [p for p in psutil.process_iter(["cmdline"]) if guion in (p.info["cmdline"] or [])]
        for p in ps:
            try:
                p.terminate()
            except psutil.Error:
                pass
        for p in psutil.wait_procs(ps, timeout=5)[1]:
            try:
                p.kill()
            except psutil.Error:
                pass


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--nombre")
    for o in ("sin-auto", "sin-modelos", "sin-claude", "quitar"):
        ap.add_argument("--" + o, action="store_true")
    a = ap.parse_args()
    accesos = accesos_windows if so.WINDOWS else accesos_linux
    if a.quitar:
        APAGADA.touch()
        parar_auto()
        accesos(False, quitar=True)
        claude(quitar=True)
        print(f"Quitado. Tus grabaciones siguen en {so.DATOS / 'grabaciones'}")
        return
    nombre = a.nombre or so.config().get("nombre")
    if not nombre and sys.stdin and sys.stdin.isatty():
        nombre = input("¿Cómo te llamas? (así saldrás en las transcripciones): ").strip()
    so.guardar_config(nombre=nombre or "Yo")
    if not a.sin_modelos:
        print("Descargando los modelos…")
        modelos()
    if a.sin_auto:
        parar_auto()
        APAGADA.touch()
    else:
        APAGADA.unlink(missing_ok=True)
    accesos(not a.sin_auto)
    hechos = [] if a.sin_claude else claude()
    if not a.sin_auto:
        if so.WINDOWS:
            so.lanzar([so.python(ventana=True), str(so.AQUI / "autoreunion.pyw")])
        else:
            so.lanzar([str(so.DATOS / "auto.sh")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print("\nListo.")
    print("  Grabación automática:", "no instalada" if a.sin_auto else "encendida (punto verde junto al reloj)")
    if not a.sin_claude:
        print("  Conectado con:", " y ".join(hechos) + ". Cierra Claude del todo y vuelve a abrirlo." if hechos else
              "ningún Claude encontrado. Instálalo y vuelve a lanzar este instalador.")
    print("  Reuniones guardadas en:", so.DATOS / "grabaciones")


if __name__ == "__main__":
    main()
