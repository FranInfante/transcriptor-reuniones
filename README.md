# Transcriptor de reuniones

Graba y transcribe solo tus reuniones de Teams, Zoom, Google Meet, Discord, Slack, Webex y similares, y te deja preguntar por ellas a Claude. Todo se queda en tu ordenador: ni el audio ni el texto se suben a ningún sitio. Lo único que sale es lo que Claude lea cuando le preguntes.

## Instalar en Windows

1. Descarga `transcriptor-reuniones.zip` y descomprímelo (clic derecho → **Extraer todo**).
2. Doble clic en **INSTALAR.bat**. Si Windows avisa, **Más información → Ejecutar de todas formas**.
3. Escribe tu nombre cuando lo pida y espera. La primera vez descarga entre 2 y 6 GB.
4. Cierra Claude del todo (también junto al reloj) y vuelve a abrirlo.

## Instalar en Linux (Ubuntu y derivados)

```bash
unzip transcriptor-reuniones.zip && cd transcriptor-reuniones && ./instalar.sh
```

En GNOME, el punto verde solo se ve si está activa la extensión de iconos de bandeja (Ubuntu la trae).

## Usarlo

- **No hay que hacer nada.** Al entrar en una reunión sale una ventanita «● Grabando» con **Parar** y **No grabar esta**. Al terminar, se transcribe y se abre la carpeta.
- El punto junto al reloj: verde, escuchando; rojo, grabando. Desde ahí se apaga.
- El icono **Reuniones** abre la ventana: ver reuniones, poner nombre a las voces, grabar a mano.
- En Claude: «resume mi última reunión», «¿qué dijimos del presupuesto?», «la Persona 1 es Ana».

Avisa a los demás de que grabas.

## Bueno saber

- **Velocidad:** con tarjeta NVIDIA usa el modelo más preciso y va rápido. Sin ella usa el procesador, con un modelo más ligero y más lento. Para elegirlo: `"modelo": "small"` (o `medium`, `large-v3-turbo`, `large-v3`) en `config.json`.
- **Navegador:** en Windows graba solo si la pestaña parece una reunión. En Linux con Wayland no se pueden leer los títulos, así que graba siempre que el navegador use el micro más de 15 segundos.
- **Discord** con un juego abierto no cuenta como reunión.
- **Dónde está todo:** en `TranscriptorReuniones`, dentro de tu carpeta de usuario (`grabaciones`, `config.json`).
- **Actualizar:** se actualiza sola; mira una vez al día si hay versión nueva y nunca lo hace durante una reunión. Para que no lo haga: `"actualizar": false` en `config.json`.
- **Quitar:** `DESINSTALAR.bat` o `./instalar.sh --quitar`. Las grabaciones se quedan.
- **Mac:** no funciona.
