"""Qué apps cuentan como reunión. Para añadir una: su nombre de proceso, en minúsculas y sin .exe."""

PLATAFORMAS = {
    "ms-teams": "teams", "teams": "teams", "msteams": "teams",
    "zoom": "zoom", "slack": "slack", "discord": "discord",
    "olk": "outlook", "outlook": "outlook",
    "webex": "webex", "ciscocollabhost": "webex", "webexhost": "webex",
    # Linux
    "teams-for-linux": "teams", "zoom.real": "zoom", "zoomwebviewhost": "zoom", "webcord": "discord", "vesktop": "discord",
    "ciscowebex": "webex", "ciscocollabhostcef": "webex", "skypeforlinux": "skype",
    "g2mcomm": "goto", "gotomeeting": "goto", "skype": "skype",
}
NAVEGADORES = {"chrome", "msedge", "opera", "firefox", "brave", "vivaldi",
               "chromium", "chromium-browser", "google-chrome", "firefox-bin", "firefox-esr", "vivaldi-bin", "librewolf", "zen", "zen-bin",
               "microsoft-edge"}
# Título de ventana de navegador que delata una reunión -> plataforma
TITULOS_WEB = [
    (r"\bmeet\b|google meet|meet\.google", "meet"), (r"teams", "teams"), (r"zoom", "zoom"),
    (r"webex", "webex"), (r"jitsi", "jitsi"), (r"whereby", "whereby"), (r"discord", "discord"),
    (r"slack|huddle", "slack"), (r"gotomeeting|goto meeting", "goto"), (r"hirevue", "hirevue"),
    (r"livestorm|bigbluebutton|ringcentral|8x8|daily\.co|skype", "web"),
    (r"videollamada|llamada|reuni[oó]n|meeting|entrevista|interview|\bcall\b", "web"),
]
# Fuera siempre, aunque cuelguen de otra cosa
NUNCA = {"claude", "obs64", "obs32", "resolve", "adobe premiere pro", "steam",
         "steamwebhelper", "nvcontainer", "lghub_agent", "streamingcenter", "recentral 4"}
# Se quitan del título para el nombre de la carpeta
COLAS_TITULO = r"\s*[|\-–—]\s*(microsoft teams|google chrome|microsoft? edge|opera|mozilla firefox|brave|zoom( workplace)?|discord|slack|outlook)\s*$"
