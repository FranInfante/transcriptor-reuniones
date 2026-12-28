"""Publica una versión: python publicar.py 1.0.1 ["qué cambia"]   (con --solo-zip no sube nada)
Hace el zip del último commit, lo firma con la clave que solo está en este equipo y crea la versión en GitHub.
Las aplicaciones instaladas solo aceptan zips con esa firma."""
import base64
import subprocess
import sys
from pathlib import Path

from cryptography.hazmat.primitives.serialization import load_pem_private_key

AQUI = Path(__file__).parent
CLAVE = Path.home() / ".secretos" / "transcriptor-firma.pem"


def git(*a):
    return subprocess.run(["git", *a], cwd=AQUI, check=True, capture_output=True, text=True).stdout.strip()


arg = [a for a in sys.argv[1:] if a != "--solo-zip"]
solo = "--solo-zip" in sys.argv
v = arg[0]
if not solo and git("status", "--porcelain"):
    sys.exit("Hay cambios sin guardar: haz commit antes.")
if (AQUI / "app" / "VERSION").read_text().strip() != v:
    (AQUI / "app" / "VERSION").write_text(v + "\n", newline="\n")
    git("commit", "-qam", f"Versión {v}")
sale = AQUI / "publicado"
sale.mkdir(exist_ok=True)
z = sale / "transcriptor-reuniones.zip"
git("archive", "--prefix=transcriptor-reuniones/", "-o", str(z), "HEAD")
firma = sale / (z.name + ".firma")
firma.write_text(base64.b64encode(load_pem_private_key(CLAVE.read_bytes(), None).sign(z.read_bytes())).decode())
print(z)
if not solo:
    git("push")
    subprocess.run(["gh", "release", "create", f"v{v}", str(z), str(firma), "--target", git("rev-parse", "HEAD"),
                    "--title", f"v{v}", "--notes", arg[1] if len(arg) > 1 else ""], cwd=AQUI, check=True)
