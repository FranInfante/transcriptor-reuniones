#!/usr/bin/env bash
# Instala o actualiza el transcriptor. Volver a lanzarlo no toca las grabaciones ni la configuración.
# Opciones: --nombre X  --sin-auto  --sin-modelos  --sin-claude  --quitar
set -euo pipefail
aqui="$(cd "$(dirname "$0")" && pwd)"
dir="${REUNIONES_DIR:-$HOME/TranscriptorReuniones}"
py="$dir/venv/bin/python"

for o in "$@"; do [ "$o" = --quitar ] && exec "$py" "$dir/app/configurar.py" --quitar; done

echo "1/4 Preparando…"
mkdir -p "$dir"
export UV_PYTHON_INSTALL_DIR="$dir/python"  # todo dentro de la misma carpeta
faltan=()
command -v pactl >/dev/null || faltan+=(pulseaudio-utils)
command -v curl >/dev/null || faltan+=(curl)
command -v xprop >/dev/null || faltan+=(x11-utils)
librerias="$(ldconfig -p)"
while read -r lib paquete; do
  grep -q "$lib" <<<"$librerias" || faltan+=("$paquete")
done <<'LISTA'
libpulse.so.0 libpulse0
libEGL.so.1 libegl1
libGL.so.1 libgl1
libxkbcommon.so.0 libxkbcommon0
libxkbcommon-x11.so.0 libxkbcommon-x11-0
libdbus-1.so.3 libdbus-1-3
libfontconfig.so.1 libfontconfig1
libxcb-cursor.so.0 libxcb-cursor0
libxcb-icccm.so.4 libxcb-icccm4
libxcb-image.so.0 libxcb-image0
libxcb-keysyms.so.1 libxcb-keysyms1
libxcb-render-util.so.0 libxcb-render-util0
libxcb-shape.so.0 libxcb-shape0
libxcb-xinerama.so.0 libxcb-xinerama0
LISTA
if [ ${#faltan[@]} -gt 0 ]; then
  if command -v apt-get >/dev/null; then
    echo "    Faltan paquetes del sistema (pide tu contraseña): ${faltan[*]}"
    sudo apt-get update -q; sudo apt-get install -y "${faltan[@]}"
  else
    echo "Instala con tu gestor de paquetes el equivalente a: ${faltan[*]} y vuelve a lanzarlo." >&2; exit 1
  fi
fi
uv="$(command -v uv || true)"
if [ -z "$uv" ] && [ -x "$dir/uv/uv" ]; then uv="$dir/uv/uv"; fi
if [ -z "$uv" ]; then
  [ "${1:-}" != --actualizar ] || { echo "ERROR: falta uv: vuelve a pasar ./instalar.sh"; exit 1; }
  curl -LsSf https://astral.sh/uv/install.sh | env UV_UNMANAGED_INSTALL="$dir/uv" sh
  uv="$dir/uv/uv"
fi
trap '[ $? = 0 ] || { [ -x "$dir/auto.sh" ] && [ ! -e "$dir/auto-apagada" ] && setsid "$dir/auto.sh" >/dev/null 2>&1 & }' EXIT
pkill -f "$dir/auto.sh" || true
pkill -f "$dir/app/autoreunion.pyw" || true

echo "2/4 Instalando Python y las librerías (unos minutos)…"
[ -x "$py" ] || "$uv" venv --python 3.12 --managed-python "$dir/venv"
"$uv" pip install --python "$py" -r "$aqui/requirements.txt"
if command -v nvidia-smi >/dev/null && nvidia-smi >/dev/null 2>&1; then
  echo "    Tarjeta NVIDIA encontrada: transcribirá mucho más rápido."
  "$uv" pip install --python "$py" -r "$aqui/requirements-nvidia.txt"
fi

echo "3/4 Copiando la aplicación…"
rm -rf "$dir/app"
cp -r "$aqui/app" "$dir/app"

echo "4/4 Configurando…"
if [ "${1:-}" = --actualizar ]; then
  set -- --sin-modelos --sin-claude
  [ ! -e "$dir/auto-apagada" ] || set -- "$@" --sin-auto
fi
"$py" "$dir/app/configurar.py" "$@"
