#!/usr/bin/env bash
# Reunión de mentira en un Linux sin sonido real: un «zoom» abre el micro, hablan los dos lados, cuelga,
# y la automática tiene que grabarlo, pararlo y transcribirlo sola.
set -euo pipefail
D="$HOME/TranscriptorReuniones"
pulseaudio --start --exit-idle-time=-1
pactl load-module module-null-sink sink_name=altavoz >/dev/null
pactl load-module module-null-sink sink_name=cable >/dev/null
pactl load-module module-remap-source master=cable.monitor source_name=mimicro >/dev/null
pactl set-default-sink altavoz; pactl set-default-source mimicro
rm -rf "$D"/grabaciones/*zoom*  # la de la prueba anterior
mkdir -p /tmp/falso; cp "$(readlink -f "$(command -v parecord)")" /tmp/falso/zoom
"$D/auto.sh" & sleep 6
/tmp/falso/zoom --record -d mimicro /tmp/zoom.raw & zoom=$!
sleep 3; paplay -d cable a.wav; paplay -d altavoz b.wav; sleep 15
"$D/venv/bin/python" "$D/app/autoreunion.pyw" --probar
kill $zoom
for _ in $(seq 60); do sleep 5; ls "$D"/grabaciones/*zoom*/transcripcion.md 2>/dev/null && break; done
cat "$D/grabaciones/auto.log"; cat "$D/grabaciones/auto-errores.log"
cat "$D"/grabaciones/*zoom*/transcripcion.md
test ! -s "$D/grabaciones/auto-errores.log" || ! grep -q Traceback "$D/grabaciones/auto-errores.log"
grep -q "Prueba:\*\*" "$D"/grabaciones/*zoom*/transcripcion.md
grep -Eq "(Ellos|Persona 1):\*\*" "$D"/grabaciones/*zoom*/transcripcion.md
