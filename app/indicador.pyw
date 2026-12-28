"""Ventanita de «grabando» de la grabación automática. Abajo a la derecha, siempre encima.
Uso: indicador.pyw <plataforma> <título> <carpeta>.  Sale con 10 = Parar, 11 = No grabar esta.
Si la grabación acaba sola, autoreunion.pyw la cierra."""
import sys
import time
import tkinter as tk

plat, titulo = (sys.argv[1:3] + ["", ""])[:2]
NOMBRES = {"teams": "Teams", "meet": "Google Meet", "zoom": "Zoom", "discord": "Discord", "slack": "Slack",
           "outlook": "Outlook", "webex": "Webex", "web": "Navegador", "jitsi": "Jitsi", "whereby": "Whereby",
           "goto": "GoTo", "hirevue": "HireVue", "skype": "Skype"}

try:
    from ctypes import windll
    windll.shcore.SetProcessDpiAwareness(1)
    windll.shell32.SetCurrentProcessExplicitAppUserModelID("Transcriptor.Reuniones")
except Exception:
    pass

raiz = tk.Tk()
raiz.title("Reunión grabando")
raiz.overrideredirect(True)
raiz.attributes("-topmost", True)
raiz.configure(bg="#1f1f1f")
f = tk.Frame(raiz, bg="#1f1f1f", padx=12, pady=8)
f.pack()
tk.Label(f, text="●", fg="#e53935", bg="#1f1f1f", font=("Segoe UI", 14)).grid(row=0, column=0, rowspan=2, padx=(0, 8))
reloj = tk.Label(f, text="", fg="white", bg="#1f1f1f", font=("Segoe UI", 10, "bold"))
reloj.grid(row=0, column=1, sticky="w")
tk.Label(f, text=(titulo[:42] + "…") if len(titulo) > 43 else (titulo or "reunión sin título"),
         fg="#bbbbbb", bg="#1f1f1f", font=("Segoe UI", 9)).grid(row=1, column=1, sticky="w")
b = dict(relief="flat", font=("Segoe UI", 9), padx=8, cursor="hand2")
tk.Button(f, text="Parar", bg="#3a3a3a", fg="white", activebackground="#555", activeforeground="white",
          command=lambda: (raiz.destroy(), sys.exit(10)), **b).grid(row=0, column=2, rowspan=2, padx=(14, 4))
tk.Button(f, text="No grabar esta", bg="#3a3a3a", fg="#ffb4b4", activebackground="#555", activeforeground="white",
          command=lambda: (raiz.destroy(), sys.exit(11)), **b).grid(row=0, column=3, rowspan=2)

t0 = time.time()


def tic():
    s = int(time.time() - t0)
    reloj.config(text=f"Grabando · {NOMBRES.get(plat, plat)} · {s // 60:02d}:{s % 60:02d}")
    raiz.after(1000, tic)


tic()
raiz.update_idletasks()
x = raiz.winfo_screenwidth() - raiz.winfo_width() - 16
y = raiz.winfo_screenheight() - raiz.winfo_height() - 64
raiz.geometry(f"+{x}+{y}")
raiz.mainloop()
