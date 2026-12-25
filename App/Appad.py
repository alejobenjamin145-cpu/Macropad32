# -*- coding: utf-8 -*-
import json
import os
import copy
import random
import shutil
import threading
import tkinter as tk
from collections import deque
from datetime import datetime
from tkinter import messagebox

from PIL import ImageTk
import psutil

import aero
from comm import ESP32Communicator, slot_perfil

CONFIG_FILE = "config.json"

ANCHO, ALTO = 1000, 690
MARGEN = 12
FUENTE = "Segoe UI"
TEXTO = aero.TEXTO
TEXTO_SUAVE = aero.TEXTO_SUAVE
FONDO_CAMPO = "#FAFEFF"

OPCIONES_PRESETS = [
    "Personalizado", "CTRL+C", "CTRL+V", "CTRL+Z", "CTRL+S", "CTRL+X",
    "F13", "F14", "F15", "F16", "PLAY", "MUTE", "VOL+", "VOL-", "NEXT", "PREV"
]

# Plantillas: llenan los 5 switches de una vez. Cada fila es (macro, modo).
PLANTILLAS = {
    "Gaming": [("MUTE", "ONCE"), ("F13", "ONCE"), ("F14", "ONCE"),
               ("F15", "ONCE"), ("F16", "ONCE")],
    "OBS Studio": [("F13", "ONCE"), ("F14", "ONCE"), ("F15", "ONCE"),
                   ("MUTE", "ONCE"), ("CTRL+SHIFT+S", "ONCE")],
    "VS Code": [("CTRL+SHIFT+P", "ONCE"), ("CTRL+S", "ONCE"),
                ("CTRL+SHIFT+F", "ONCE"), ("F5", "ONCE"), ("CTRL+B", "ONCE")],
    "Photoshop": [("CTRL+Z", "ONCE"), ("CTRL+ALT+Z", "ONCE"), ("F7", "ONCE"),
                  ("CTRL+J", "ONCE"), ("CTRL+T", "ONCE")],
    "Excel": [("F2", "ONCE"), ("F4", "ONCE"), ("CTRL+C", "ONCE"),
              ("CTRL+V", "ONCE"), ("CTRL+Z", "ONCE")],
    "Navegador": [("CTRL+T", "ONCE"), ("CTRL+W", "ONCE"),
                  ("CTRL+SHIFT+T", "ONCE"), ("CTRL+L", "ONCE"), ("F5", "ONCE")],
    "Media": [("PLAY", "ONCE"), ("MUTE", "ONCE"), ("VOL+", "LOOP"),
              ("VOL-", "LOOP"), ("NEXT", "ONCE")],
}
OPCIONES_PLANTILLAS = ["Personalizado"] + list(PLANTILLAS.keys())

NOMBRE_MAX = 19  # el firmware guarda el nombre en char[20]
MACRO_MAX = 63   # el firmware guarda la macro en char[64]
PREFIJO_SECUENCIA = "SEC:"  # SEC:CTRL+C|CTRL+V = pulsar una combinacion despues de otra

# Teclas que el firmware sabe ejecutar ademas de letras, numeros y F1..F24
TECLAS_VALIDAS = {
    "ESC", "ESCAPE", "ENTER", "RETURN", "TAB", "SPACE", "ESPACIO",
    "BACKSPACE", "BORRAR", "DELETE", "DEL", "SUPR", "INSERT", "INS",
    "HOME", "INICIO", "END", "FIN", "PAGEUP", "PGUP", "REPAG",
    "PAGEDOWN", "PGDN", "AVPAG", "UP", "ARRIBA", "DOWN", "ABAJO",
    "LEFT", "IZQUIERDA", "RIGHT", "DERECHA", "CAPSLOCK", "BLOQMAYUS",
    "MENU", "WIN", "GUI", "SUPER", "META",
}
MACROS_MEDIA = {"PLAY", "PLAY_PAUSE", "MUTE", "VOL+", "VOL-", "NEXT", "PREV"}
MODIFICADORES = {"CTRL", "CONTROL", "SHIFT", "ALT", "WIN", "GUI", "SUPER", "META"}


def _tecla_valida(nombre):
    if len(nombre) == 1:
        return True
    if nombre in TECLAS_VALIDAS:
        return True
    if nombre.startswith("F") and nombre[1:].isdigit():
        return 1 <= int(nombre[1:]) <= 24
    return False


def validar_macro(texto):
    """Devuelve (ok, motivo). Usa las mismas reglas que el firmware."""
    m = sanitizar_macro(texto)
    if not m:
        return True, ""
    if len(m) > MACRO_MAX:
        return False, f"macro demasiado larga (maximo {MACRO_MAX} caracteres)"
    if m.startswith(PREFIJO_SECUENCIA):
        pasos = [p for p in m[len(PREFIJO_SECUENCIA):].split("|") if p]
        if not pasos:
            return False, "secuencia vacia"
        for i, paso in enumerate(pasos, start=1):
            ok, motivo = validar_macro(paso)
            if not ok:
                return False, f"paso {i} ({paso}): {motivo}"
        return True, ""
    if m in MACROS_MEDIA:
        return True, ""
    partes = [p for p in m.split("+") if p]
    if len(partes) > 1:
        for p in partes[:-1]:
            if p not in MODIFICADORES:
                return False, "solo una tecla final despues de los modificadores"
        if _tecla_valida(partes[-1]):
            return True, ""
        return False, f"tecla desconocida: {partes[-1]}"
    if _tecla_valida(m):
        return True, ""
    return False, f"tecla desconocida: {m}"

default_config = {
    "perfil_activo": "p1",
    "perfiles": {
        "p1": {
            "nombre": "Gaming",
            "botones": {
                "B1": {"macro": "MUTE", "mode": "ONCE"},
                "B2": {"macro": "F13", "mode": "ONCE"},
                "B3": {"macro": "F14", "mode": "ONCE"},
                "B4": {"macro": "F15", "mode": "ONCE"},
                "B5": {"macro": "F16", "mode": "ONCE"}
            }
        },
        "p2": {
            "nombre": "Trabajo",
            "botones": {
                "B1": {"macro": "CTRL+C", "mode": "ONCE"},
                "B2": {"macro": "CTRL+V", "mode": "ONCE"},
                "B3": {"macro": "CTRL+S", "mode": "ONCE"},
                "B4": {"macro": "CTRL+Z", "mode": "ONCE"},
                "B5": {"macro": "CTRL+Y", "mode": "ONCE"}
            }
        },
        "p3": {
            "nombre": "Media",
            "botones": {
                "B1": {"macro": "PLAY", "mode": "ONCE"},
                "B2": {"macro": "MUTE", "mode": "ONCE"},
                "B3": {"macro": "VOL+", "mode": "LOOP"},
                "B4": {"macro": "VOL-", "mode": "LOOP"},
                "B5": {"macro": "NEXT", "mode": "ONCE"}
            }
        },
        "p4": {
            "nombre": "Streaming",
            "botones": {
                "B1": {"macro": "F13", "mode": "ONCE"},
                "B2": {"macro": "F14", "mode": "ONCE"},
                "B3": {"macro": "F15", "mode": "ONCE"},
                "B4": {"macro": "MUTE", "mode": "ONCE"},
                "B5": {"macro": "F16", "mode": "ONCE"}
            }
        }
    },
    "web_buttons": [
        {"label": "YOUT", "url": "https://youtube.com"},
        {"label": "GITH", "url": "https://github.com"},
        {"label": "TWIT", "url": "https://twitch.tv"},
        {"label": "WAPP", "url": "https://web.whatsapp.com"}
    ]
}


def sanitizar_macro(texto):
    """Limpia y estandariza cualquier macro ingresada."""
    t = texto.strip().upper()
    if not t:
        return ""

    # Secuencia: se limpia cada paso por separado y se vuelve a unir con '|'
    if t.startswith(PREFIJO_SECUENCIA):
        pasos = [sanitizar_macro(p) for p in t[len(PREFIJO_SECUENCIA):].split("|")]
        pasos = [p for p in pasos if p]
        if not pasos:
            return ""
        return PREFIJO_SECUENCIA + "|".join(pasos)

    mapeo_rapido = {
        "PLAY/PAUSE": "PLAY",
        "PLAY_PAUSE": "PLAY",
        "VOLUME_UP": "VOL+",
        "VOLUME_DOWN": "VOL-",
        "VOLUME+": "VOL+",
        "VOLUME-": "VOL-",
        "VOL_UP": "VOL+",
        "VOL_DOWN": "VOL-",
        "VOLUMEN": "VOL+",
        "VOLUME": "VOL+",
        "VOL": "VOL+",
        "MUTEMIC": "MUTE"
    }
    if t in mapeo_rapido:
        return mapeo_rapido[t]

    # "VOL+" no se debe partir por el '+': el signo es parte del nombre
    if t in ("VOL+", "VOL-", "VOLUMEN+", "VOLUMEN-", "VOLUME+", "VOLUME-"):
        return "VOL+" if t.endswith("+") else "VOL-"

    partes = [p.strip() for p in t.split("+") if p.strip()]
    if not partes:
        return ""

    mods_orden = ["CTRL", "SHIFT", "ALT", "WIN"]
    mods_presentes = [m for m in mods_orden if m in partes]
    teclas_base = [p for p in partes if p not in mods_orden]

    resultado = mods_presentes + teclas_base
    return "+".join(resultado)


# ---------------------------------------------------------------------------
# CONTROLES GLOSSY SOBRE CANVAS
# ---------------------------------------------------------------------------

class BotonLiquido:
    """Boton pildora con imagenes Pillow (normal, hover, activo, gris)."""

    def __init__(self, canvas, x, y, w, h, texto, comando=None, tono="azul",
                 tam_fuente=11, radio=None, estado="normal"):
        self.canvas = canvas
        self.x, self.y, self.w, self.h = x, y, w, h
        self.comando = comando
        self.tono = tono
        self.tam_fuente = tam_fuente
        self.radio = radio if radio is not None else (h // 2 if h <= 36 else 14)
        self._estado = estado
        self._visible = True
        self._imgs = {}
        self._tag = f"btn{id(self)}"
        self.item_img = canvas.create_image(x, y, anchor="nw", tags=(self._tag,))
        self.item_txt = canvas.create_text(
            x + w / 2, y + h / 2, text=texto,
            font=(FUENTE, tam_fuente, "bold"), fill=self._color_texto(), tags=(self._tag,))
        self._pintar(self._estado)
        canvas.tag_bind(self._tag, "<Enter>", self._hover)
        canvas.tag_bind(self._tag, "<Leave>", self._salir)
        canvas.tag_bind(self._tag, "<ButtonPress-1>", self._presionar)
        canvas.tag_bind(self._tag, "<ButtonRelease-1>", self._soltar)

    def _color_texto(self):
        return aero.TONOS.get(self.tono, aero.TONOS["azul"])[2]

    def _imagen(self, estado):
        clave = (self.tono, estado)
        if clave not in self._imgs:
            self._imgs[clave] = ImageTk.PhotoImage(
                aero.boton(self.w, self.h, self.tono, estado, radio=self.radio))
        return self._imgs[clave]

    def _pintar(self, estado):
        self._estado = estado
        self.canvas.itemconfigure(self.item_img, image=self._imagen(estado))
        self.canvas.itemconfigure(self.item_txt, fill=self._color_texto())
        self.canvas.config(cursor="hand2" if estado != "disabled" and self._visible else "")

    def _hover(self, _e=None):
        if self._visible and self._estado == "normal":
            self._pintar("hover")

    def _salir(self, _e=None):
        if self._visible and self._estado in ("hover", "activo"):
            self._pintar("normal")

    def _presionar(self, _e=None):
        if self._visible and self._estado in ("normal", "hover"):
            self._pintar("activo")
            self.canvas.move(self.item_txt, 0, 1)

    def _soltar(self, _e=None):
        if not self._visible or self._estado not in ("normal", "hover", "activo"):
            return
        self.canvas.move(self.item_txt, 0, -1)
        self._pintar("hover")
        if self.comando:
            try:
                self.comando()
            except Exception as e:
                print(f"[UI] Error en boton: {e}")

    def configurar(self, texto=None, tono=None, estado=None):
        if tono is not None:
            self.tono = tono
        if estado is not None:
            self._estado = estado
        if texto is not None:
            self.canvas.itemconfigure(self.item_txt, text=texto)
        self._pintar(self._estado)

    configure = configurar

    def mostrar(self, visible):
        self._visible = visible
        est = "normal" if visible else "hidden"
        self.canvas.itemconfigure(self.item_img, state=est)
        self.canvas.itemconfigure(self.item_txt, state=est)
        self.canvas.config(cursor="" if not visible else "hand2")


class EtiquetaEstado:
    """Pastilla clara con punto luminoso y texto de estado."""

    def __init__(self, canvas, x, y, w, h, texto, color="#B45309"):
        self.canvas = canvas
        self.img, pad = aero.campo(w, h)
        self.img = ImageTk.PhotoImage(self.img)
        self.item_img = canvas.create_image(x - pad, y - pad, anchor="nw", image=self.img)
        self._puntos = {}
        self.item_punto = canvas.create_image(x + 17, y + h / 2, anchor="center",
                                              image=self._punto(color))
        self.item_txt = canvas.create_text(x + 30, y + h / 2, anchor="w", text=texto,
                                           font=(FUENTE, 10, "bold"), fill=color)
        self._eje = (x, y, w, h)

    def _punto(self, color):
        if color not in self._puntos:
            self._puntos[color] = ImageTk.PhotoImage(aero.punto(color, 9))
        return self._puntos[color]

    def configure(self, text=None, text_color=None):
        if text is not None:
            self.canvas.itemconfigure(self.item_txt, text=text)
        if text_color is not None:
            self.canvas.itemconfigure(self.item_txt, fill=text_color)
            self.canvas.itemconfigure(self.item_punto, image=self._punto(text_color))


class Desplegable:
    """Selector con aspecto de boton claro y lista desplegable."""

    def __init__(self, canvas, x, y, w, h, valores, comando=None, valor=None, tam_fuente=10):
        self.canvas = canvas
        self.valores = list(valores)
        self.comando = comando
        self.valor = valor if valor is not None else (self.valores[0] if self.valores else "")
        self._popup = None
        self.boton = BotonLiquido(canvas, x, y, w, h, self._etiqueta(), comando=self.abrir,
                                  tono="claro", tam_fuente=tam_fuente)

    def _etiqueta(self):
        return f"{self.valor}  ▾"

    def set(self, valor):
        self.valor = valor
        if valor not in self.valores:
            self.valores.append(valor)
        self.boton.configurar(texto=self._etiqueta())

    def get(self):
        return self.valor

    def configure(self, values=None, text=None):
        if values is not None:
            self.valores = list(values)
            if self.valor not in self.valores and self.valores:
                self.valor = self.valores[0]
            self.boton.configurar(texto=self._etiqueta())

    def mostrar(self, visible):
        if not visible and self._popup is not None:
            self._cerrar()
        self.boton.mostrar(visible)

    def opciones(self):
        return self.valores

    def abrir(self):
        if self._popup is not None:
            self._cerrar()
            return
        c = self.canvas
        px = c.winfo_rootx() + self.boton.x
        py = c.winfo_rooty() + self.boton.y + self.boton.h + 2
        top = tk.Toplevel(c)
        top.overrideredirect(True)
        top.attributes("-topmost", True)
        top.configure(bg="#48BCEE", padx=2, pady=2)
        alto = min(10, max(1, len(self.valores))) * 24 + 6
        top.geometry(f"{self.boton.w + 4}x{alto}+{px}+{py}")
        lista = tk.Listbox(top, bg="#F7FDFF", fg=TEXTO, selectbackground="#0C94E0",
                           selectforeground="#FFFFFF", font=(FUENTE, 10), relief="flat",
                           highlightthickness=0, activestyle="none", bd=0)
        for v in self.valores:
            lista.insert("end", v)
        lista.pack(fill="both", expand=True)
        if self.valor in self.valores:
            i = self.valores.index(self.valor)
            lista.selection_set(i)
            lista.see(i)

        def elegir(_e=None):
            sel = lista.curselection()
            if sel:
                self.set(self.valores[sel[0]])
                cb, valor = self.comando, self.valor
                self._cerrar()
                if cb:
                    cb(valor)

        lista.bind("<ButtonRelease-1>", elegir)
        lista.bind("<Return>", elegir)
        lista.bind("<Escape>", lambda e: self._cerrar())
        top.after(120, lambda: lista.bind("<FocusOut>", lambda e: self._cerrar()))
        top.after(40, lista.focus_set)
        self._popup = top

    def _cerrar(self):
        if self._popup is not None:
            try:
                self._popup.destroy()
            except Exception:
                pass
            self._popup = None


# ---------------------------------------------------------------------------
# GRABADOR DE MACROS
# ---------------------------------------------------------------------------

class MacroRecorderModal(tk.Toplevel):
    """Modal flotante para captura de comandos de teclado."""
    MAPA_TECLAS = {
        "CONTROL_L": "CTRL", "CONTROL_R": "CTRL",
        "SHIFT_L": "SHIFT", "SHIFT_R": "SHIFT",
        "ALT_L": "ALT", "ALT_R": "ALT",
        "SUPER_L": "WIN", "SUPER_R": "WIN",
        "RETURN": "ENTER", "KP_ENTER": "ENTER",
        "ESCAPE": "ESC", "TAB": "TAB", "SPACE": "SPACE",
        "BACKSPACE": "BACKSPACE", "DELETE": "DELETE",
        "INSERT": "INSERT", "HOME": "HOME", "END": "END",
        "PRIOR": "PAGEUP", "NEXT": "PAGEDOWN",
        "UP": "UP", "DOWN": "DOWN", "LEFT": "LEFT", "RIGHT": "RIGHT",
        "CAPS_LOCK": "CAPSLOCK", "MENU": "MENU",
    }

    def __init__(self, parent, callback_resultado):
        super().__init__(parent)
        self.title("Grabador de Macro")
        self.resizable(False, False)
        self.configure(bg="#8FDDF6")

        self.callback = callback_resultado
        self.teclas_presionadas = set()
        self.teclas_fisicas = set()
        self.capturando = False
        self.macro_resultante = ""
        self._refs = []

        ancho, alto = 400, 230
        self.update_idletasks()
        px = parent.winfo_rootx() + (parent.winfo_width() - ancho) // 2
        py = parent.winfo_rooty() + (parent.winfo_height() - alto) // 3
        self.geometry(f"{ancho}x{alto}+{max(0, px)}+{max(0, py)}")
        self.attributes("-topmost", True)
        self.grab_set()

        self.canvas = tk.Canvas(self, width=ancho, height=alto, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        fondo = aero.fondo_atmosfera(ancho, alto)
        self._img_fondo = ImageTk.PhotoImage(fondo)
        self._refs.append(self._img_fondo)
        self.canvas.create_image(0, 0, anchor="nw", image=self._img_fondo)

        panel, pad = aero.panel_glass(fondo, 12, 12, ancho - 24, alto - 24, radio=16)
        self._panel_ref = ImageTk.PhotoImage(panel)
        self._refs.append(self._panel_ref)
        self.canvas.create_image(12 - pad, 12 - pad, anchor="nw", image=self._panel_ref)

        self.canvas.create_text(ancho / 2, 52, text="Presiona la combinación en tu teclado...",
                                font=(FUENTE, 11), fill=TEXTO_SUAVE)
        self.item_macro = self.canvas.create_text(ancho / 2, 100, text="[ Esperando teclas... ]",
                                                  font=(FUENTE, 16, "bold"), fill=TEXTO)
        self.btn_confirmar = BotonLiquido(self.canvas, 110, 150, 180, 44,
                                          "Confirmar macro", comando=self.confirmar,
                                          tono="lima", estado="disabled", tam_fuente=12)

        self.bind("<KeyPress>", self.al_presionar)
        self.bind("<KeyRelease>", self.al_soltar)

    def al_presionar(self, event):
        nombre_tecla = self.normalizar_tecla(event)
        if not nombre_tecla:
            return
        if not self.capturando:
            # Empezar de cero: no se arrastran teclas de la grabacion anterior
            self.teclas_presionadas = set()
            self.teclas_fisicas = set()
            self.macro_resultante = ""
            self.capturando = True
        self.teclas_fisicas.add(nombre_tecla)
        self.teclas_presionadas.add(nombre_tecla)
        self.actualizar_vista()

    def al_soltar(self, event):
        nombre_tecla = self.normalizar_tecla(event)
        if nombre_tecla:
            self.teclas_fisicas.discard(nombre_tecla)
        if not self.teclas_fisicas:
            # Se soltaron todas las teclas: la captura termino
            self.capturando = False
            if self.macro_resultante:
                self.btn_confirmar.configurar(estado="normal")

    def normalizar_tecla(self, event):
        keysym = event.keysym.upper()
        if keysym in self.MAPA_TECLAS:
            return self.MAPA_TECLAS[keysym]
        if len(keysym) == 1 or (keysym.startswith("F") and keysym[1:].isdigit()):
            return keysym
        return None

    def actualizar_vista(self):
        orden_modificadores = ["CTRL", "SHIFT", "ALT", "WIN"]
        mods = [m for m in orden_modificadores if m in self.teclas_presionadas]
        resto = [t for t in self.teclas_presionadas if t not in orden_modificadores]
        combinacion = mods + resto
        if combinacion:
            self.macro_resultante = "+".join(combinacion)
            self.canvas.itemconfigure(self.item_macro, text=self.macro_resultante)

    def confirmar(self):
        self.grab_release()
        self.callback(self.macro_resultante)
        self.destroy()


# ---------------------------------------------------------------------------
# VENTANA PRINCIPAL
# ---------------------------------------------------------------------------

class MonitorPad(tk.Toplevel):
    """Ventana de actividad: muestra lo que el pad manda por serie o BLE."""

    def __init__(self, parent, lineas=()):
        super().__init__(parent)
        self.title("Actividad del MacroPad")
        self.configure(bg="#DDF5FE")
        ancho, alto = 640, 380
        self.geometry(f"{ancho}x{alto}+{parent.winfo_rootx() + 80}+{parent.winfo_rooty() + 60}")

        self.texto = tk.Text(self, bg="#FAFEFF", fg=TEXTO, font=("Consolas", 9),
                             relief="flat", bd=0, wrap="word", state="disabled",
                             padx=8, pady=6)
        self.texto.pack(fill="both", expand=True, padx=12, pady=(10, 6))

        barra = tk.Frame(self, bg="#DDF5FE")
        barra.pack(fill="x", padx=12, pady=(0, 10))
        self.contador = tk.Label(barra, text="0 líneas", bg="#DDF5FE", fg=TEXTO_SUAVE,
                                 font=(FUENTE, 9))
        self.contador.pack(side="left")
        tk.Button(barra, text="Limpiar", command=self.limpiar, relief="flat",
                  bg="#0C94E0", fg="#FFFFFF", activebackground="#52D0FF",
                  activeforeground="#FFFFFF", font=(FUENTE, 9, "bold"),
                  cursor="hand2", padx=12).pack(side="right")

        self._n = 0
        for linea in lineas:
            self.agregar(linea)

    def agregar(self, texto):
        self._n += 1
        self.texto.configure(state="normal")
        self.texto.insert("end", f"{datetime.now().strftime('%H:%M:%S')}  {texto}\n")
        self.texto.see("end")
        self.texto.configure(state="disabled")
        self.contador.configure(text=f"{self._n} líneas")

    def limpiar(self):
        self.texto.configure(state="normal")
        self.texto.delete("1.0", "end")
        self.texto.configure(state="disabled")
        self._n = 0
        self.contador.configure(text="0 líneas")


class MacroPadApp(tk.Tk):
    def __init__(self):
        super().__init__()

        self.comm = ESP32Communicator(mode="USB")
        self.comm.on_status_changed = self._al_cambiar_estado_conexion
        self.comm.on_profile_changed = self._al_cambiar_perfil_desde_esp32
        self.comm.on_ack = self._al_recibir_ack
        self.comm.on_perfiles_recibidos = self._al_recibir_perfiles_del_pad
        self.comm.on_battery = self._al_recibir_bateria_pad
        self.comm.on_log = self._al_recibir_linea

        self.title("Control Center — ESP32 Liquid MacroPad")
        self.resizable(False, False)
        self.configure(bg="#8FDDF6")

        self.config_data = self.cargar_configuracion()
        self.aviso_config = getattr(self, "aviso_config", "")
        modo_guardado = self.config_data.get("modo_conexion")
        if modo_guardado in ["USB", "BLE"]:
            self.modo_actual = modo_guardado
        else:
            self.modo_actual = "USB" if self.comm.auto_detect_port() else "BLE"

        self.comm.mode = self.modo_actual
        self.entries_botones = {}
        self.combos_presets = {}
        self.btns_modo = {}
        self.web_inputs = []  # Lista de dicts: {'entry_label': ..., 'entry_url': ...}
        self.editando_nombre = False
        self._refs = []
        self._burbujas = []
        self._tn = {}
        self._comparando_pad = False
        self._monitor = None
        self._log_pad = deque(maxlen=200)
        self._ultima_hora_enviada = None

        self.crear_widgets()
        self._centrar()
        if self.aviso_config:
            self.after(300, self._mostrar_aviso_config)
        threading.Thread(target=lambda: self.comm.conectar(self.modo_actual), daemon=True).start()
        self.actualizar_metricas()

    def _centrar(self):
        self.update_idletasks()
        ancho, alto = ANCHO + 2 * MARGEN, ALTO + 2 * MARGEN
        x = (self.winfo_screenwidth() - ancho) // 2
        y = max(0, (self.winfo_screenheight() - alto) // 2 - 20)
        self.geometry(f"{ancho}x{alto}+{x}+{y}")

    # ------------------------------------------------------------------
    # CONFIGURACION (logica sin cambios)
    # ------------------------------------------------------------------
    def respaldar_configuracion(self, motivo=""):
        """Copia config.json antes de sobrescribirlo, para no perder datos."""
        if not os.path.exists(CONFIG_FILE):
            return None
        destino = f"config.json.bak-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        try:
            shutil.copy2(CONFIG_FILE, destino)
            print(f"[CONFIG] Respaldo creado: {destino} ({motivo})")
            return destino
        except Exception as e:
            print(f"[CONFIG] No se pudo crear el respaldo: {e}")
            return None

    def _normalizar_claves_perfiles(self, data):
        """Renombra las claves 'Perfil 1'... a p1...p4. Devuelve (data, cambio)."""
        perfiles = data.get("perfiles")
        if not isinstance(perfiles, dict) or not perfiles:
            return data, False

        cambio = False
        nuevos = {}
        for i, (clave, valor) in enumerate(perfiles.items(), start=1):
            clave_nueva = f"p{i}"
            if clave != clave_nueva:
                cambio = True
            nuevos[clave_nueva] = valor
        data["perfiles"] = nuevos

        slot = slot_perfil(data.get("perfil_activo", "p1"))
        clave_activa = f"p{slot}" if slot.isdigit() else "p1"
        if clave_activa not in nuevos:
            clave_activa = "p1"
        if data.get("perfil_activo") != clave_activa:
            cambio = True
        data["perfil_activo"] = clave_activa
        return data, cambio

    def _escribir_config(self, data):
        with open(CONFIG_FILE, "w") as f:
            json.dump(data, f, indent=4)

    def cargar_configuracion(self):
        self.aviso_config = ""
        if not os.path.exists(CONFIG_FILE):
            self._escribir_config(default_config)
            return copy.deepcopy(default_config)

        try:
            with open(CONFIG_FILE, "r") as f:
                data = json.load(f)
        except Exception as e:
            respaldo = self.respaldar_configuracion("config.json no se pudo leer")
            self._escribir_config(default_config)
            self.aviso_config = (
                f"No se pudo leer config.json ({e}).\n"
                "Se usaron los valores por defecto.\n"
                f"Respaldo guardado en: {respaldo}"
            )
            return copy.deepcopy(default_config)

        data, migrado = self._normalizar_claves_perfiles(data)
        p_id = data.get("perfil_activo", "p1")
        botones = data.get("perfiles", {}).get(p_id, {}).get("botones")
        if not isinstance(botones, dict):
            respaldo = self.respaldar_configuracion("estructura de perfiles invalida")
            self._escribir_config(default_config)
            self.aviso_config = (
                "config.json no tiene el perfil activo ni sus botones.\n"
                "Se usaron los valores por defecto.\n"
                f"Respaldo guardado en: {respaldo}"
            )
            return copy.deepcopy(default_config)

        # Migración/compatibilidad con web_buttons
        if "web_buttons" not in data:
            if isinstance(data.get("urls"), list):
                data["web_buttons"] = [
                    {"label": f"W{i+1}", "url": data["urls"][i]} for i in range(min(4, len(data["urls"])))
                ]
            else:
                data["web_buttons"] = list(default_config["web_buttons"])

        if migrado:
            self._escribir_config(data)
            print("[CONFIG] Claves de perfil normalizadas a p1..p4.")

        return data

    def guardar_configuracion(self):
        with open(CONFIG_FILE, "w") as f:
            json.dump(self.config_data, f, indent=4)
        print("[CONFIG] Datos guardados exitosamente en config.json")

    def obtener_lista_nombres_perfiles(self):
        return [self.config_data["perfiles"][k]["nombre"] for k in self.config_data["perfiles"]]

    def obtener_key_por_nombre(self, nombre):
        for key, pdata in self.config_data["perfiles"].items():
            if pdata["nombre"] == nombre:
                return key
        return self.config_data["perfil_activo"]

    # ------------------------------------------------------------------
    # AYUDAS DE DIBUJO
    # ------------------------------------------------------------------
    def _tk(self, img):
        foto = ImageTk.PhotoImage(img)
        self._refs.append(foto)
        return foto

    def _panel(self, x, y, w, h, radio=16):
        img, pad = aero.panel_glass(self._fondo, x, y, w, h, radio=radio)
        return self.canvas.create_image(x - pad, y - pad, anchor="nw", image=self._tk(img))

    def _pildora_clara(self, x, y, w, h, texto, tam_fuente=9, color_texto=None, negrita=True):
        img, pad = aero.campo(w, h, radio=8)
        self.canvas.create_image(x - pad, y - pad, anchor="nw", image=self._tk(img))
        fuente = (FUENTE, tam_fuente, "bold") if negrita else (FUENTE, tam_fuente)
        return self.canvas.create_text(x + w / 2, y + h / 2, text=texto, font=fuente,
                                       fill=color_texto or TEXTO)

    def _campo(self, x, y, w, h, valor="", tam_fuente=10, negrita=False,
               alinear="left", color_texto=None):
        img_n, pad = aero.campo(w, h, radio=8)
        img_f, _ = aero.campo(w, h, radio=8, enfocado=True)
        img_n, img_f = self._tk(img_n), self._tk(img_f)
        item_img = self.canvas.create_image(x - pad, y - pad, anchor="nw", image=img_n)
        entry = tk.Entry(
            self.canvas, bg=FONDO_CAMPO, fg=color_texto or TEXTO, relief="flat", bd=0,
            highlightthickness=0, insertbackground="#0C94E0",
            font=(FUENTE, tam_fuente, "bold") if negrita else (FUENTE, tam_fuente),
            justify=alinear)
        if valor:
            entry.insert(0, valor)
        item_win = self.canvas.create_window(x + 9, y + (h - 22) / 2, anchor="nw",
                                             window=entry, width=w - 18, height=22)
        entry.bind("<FocusIn>", lambda ev, it=item_img, f=img_f: self.canvas.itemconfigure(it, image=f))
        entry.bind("<FocusOut>", lambda ev, it=item_img, n=img_n: self.canvas.itemconfigure(it, image=n))
        entry._aero = (item_img, item_win, img_n, img_f)
        return entry

    def _mostrar_campo(self, entry, visible):
        item_img, item_win, _, _ = entry._aero
        estado = "normal" if visible else "hidden"
        self.canvas.itemconfigure(item_img, state=estado)
        self.canvas.itemconfigure(item_win, state=estado)

    def _crear_burbujas(self):
        rnd = random.Random(5)
        for _ in range(10):
            d = rnd.choice([12, 16, 20, 24, 28, 34])
            img = self._tk(aero.burbuja(d, rnd.randint(120, 190)))
            x = rnd.uniform(30, 960)
            y = rnd.uniform(20, 92)
            item = self.canvas.create_image(x, y, anchor="center", image=img)
            self._burbujas.append({"item": item, "x": x, "y": y,
                                   "vx": rnd.uniform(-0.12, 0.12),
                                   "vy": rnd.uniform(0.18, 0.45)})
        self._animar_burbujas()

    def _animar_burbujas(self):
        try:
            for b in self._burbujas:
                b["y"] -= b["vy"]
                b["x"] += b["vx"]
                if b["y"] < 14 or b["x"] < 24 or b["x"] > 976:
                    b["y"] = 94
                    b["x"] = random.uniform(30, 960)
                self.canvas.coords(b["item"], b["x"], b["y"])
            self.after(60, self._animar_burbujas)
        except tk.TclError:
            pass

    # ------------------------------------------------------------------
    # CONSTRUCCION DE LA INTERFAZ
    # ------------------------------------------------------------------
    def crear_widgets(self):
        ancho_win, alto_win = ANCHO + 2 * MARGEN, ALTO + 2 * MARGEN
        self.canvas = tk.Canvas(self, width=ANCHO, height=ALTO, highlightthickness=0, bd=0, bg="#9CE8FF")
        self.canvas.place(x=MARGEN, y=MARGEN)

        self._fondo = aero.fondo_atmosfera(ANCHO, ALTO)
        self._img_fondo = ImageTk.PhotoImage(self._fondo)
        self.canvas.create_image(0, 0, anchor="nw", image=self._img_fondo)

        # --- HEADER ---
        self._panel(20, 14, 960, 84, radio=16)
        self._crear_burbujas()
        self.canvas.create_text(48, 38, anchor="nw", text="MacroPad Control Center",
                                font=(FUENTE, 15, "bold"), fill=TEXTO)
        self.canvas.create_text(48, 68, anchor="nw", text="ESP32-S3  ·  Liquid Glass  ·  Control Center",
                                font=(FUENTE, 9), fill=TEXTO_SUAVE)

        self.btn_usb = BotonLiquido(self.canvas, 330, 40, 88, 30, "USB",
                                    comando=lambda: self._cambiar_modo_conexion("USB"),
                                    tono="azul" if self.modo_actual == "USB" else "claro",
                                    tam_fuente=10)
        self.btn_ble = BotonLiquido(self.canvas, 426, 40, 110, 30, "Bluetooth",
                                    comando=lambda: self._cambiar_modo_conexion("BLE"),
                                    tono="azul" if self.modo_actual == "BLE" else "claro",
                                    tam_fuente=10)

        self.badge_status = EtiquetaEstado(self.canvas, 544, 40, 158, 30,
                                           "Conectando...", "#B45309")

        self.canvas.create_text(742, 55, anchor="e", text="Perfil:", font=(FUENTE, 10, "bold"),
                                fill=TEXTO_SUAVE)
        nombres_perfiles = self.obtener_lista_nombres_perfiles()
        key_activa = self.config_data["perfil_activo"]
        nombre_activo = self.config_data["perfiles"][key_activa]["nombre"]
        self.combo_perfiles = Desplegable(self.canvas, 750, 40, 140, 30, nombres_perfiles,
                                          comando=self.cambiar_perfil, valor=nombre_activo)
        self.btn_editar_nombre = BotonLiquido(self.canvas, 898, 40, 34, 30, "✎",
                                              comando=self.toggle_edicion_nombre, tono="claro",
                                              tam_fuente=12)
        self.entry_edit_nombre = self._campo(750, 40, 140, 30, tam_fuente=11, negrita=True)
        self.entry_edit_nombre.configure(validate="key",
                                         validatecommand=(self.register(self._limitar_nombre), "%P"))
        self._mostrar_campo(self.entry_edit_nombre, False)

        # --- TARJETAS DE METRICAS ---
        for x, clave, titulo in [(20, "cpu", "USO CPU"),
                                 (352, "ram", "MEMORIA RAM"),
                                 (684, "batt", "BATERÍA PC")]:
            self._panel(x, 110, 296, 68, radio=14)
            self.canvas.create_text(x + 18, 124, anchor="nw", text=titulo,
                                    font=(FUENTE, 9, "bold"), fill=TEXTO_SUAVE)
            item = self.canvas.create_text(x + 18, 166, anchor="sw", text="0%",
                                           font=(FUENTE, 19, "bold"), fill=TEXTO)
            self._tn[clave] = item
            if clave == "batt":
                self._tn_bat_pad = self.canvas.create_text(
                    x + 278, 124, anchor="ne", text="PAD —",
                    font=(FUENTE, 9, "bold"), fill=TEXTO_SUAVE)

        # --- PANEL DE TECLAS FISICAS ---
        self._panel(20, 190, 960, 262, radio=18)
        self.canvas.create_text(44, 202, anchor="nw",
                                text="ASIGNACIÓN DE SWITCHES FÍSICOS  (B1 A B5)",
                                font=(FUENTE, 10, "bold"), fill="#1C6C86")
        self.canvas.create_text(692, 207, anchor="e", text="PLANTILLA:",
                                font=(FUENTE, 9, "bold"), fill="#1C6C86")
        self.combo_plantillas = Desplegable(self.canvas, 706, 194, 254, 26,
                                            OPCIONES_PLANTILLAS,
                                            comando=self.aplicar_plantilla,
                                            valor="Personalizado", tam_fuente=9)

        for i in range(1, 6):
            clave_btn = f"B{i}"
            ry = 222 + (i - 1) * 44
            rx, rw, rh = 36, 928, 38
            self._pildora_clara(rx, ry, rw, rh, "", negrita=False)
            self._pildora_clara(rx + 12, ry + 6, 46, 26, f"SW{i}", tam_fuente=9,
                                color_texto="#0C6FA8")

            datos_guardados = self.config_data["perfiles"][key_activa]["botones"].get(
                clave_btn, {"macro": "", "mode": "ONCE"})
            macro_val = datos_guardados.get("macro", "")
            modo_val = datos_guardados.get("mode", "ONCE")

            entry = self._campo(rx + 68, ry + 5, 430, 28, valor=macro_val, tam_fuente=10)
            preset_inicial = macro_val if macro_val in OPCIONES_PRESETS else "Personalizado"
            combo = Desplegable(self.canvas, rx + 510, ry + 5, 170, 28, OPCIONES_PRESETS,
                                comando=lambda val, e=entry: self.seleccionar_preset(val, e),
                                valor=preset_inicial, tam_fuente=10)

            btn_mode = BotonLiquido(self.canvas, rx + 692, ry + 5, 40, 28, "→",
                                    comando=lambda b_k=clave_btn: self.toggle_mode(b_k),
                                    tono="claro", tam_fuente=13)
            btn_record = BotonLiquido(self.canvas, rx + 786, ry + 5, 128, 28, "Grabar",
                                      comando=lambda e=entry, c=combo: self.abrir_grabadora(e, c),
                                      tono="turquesa", tam_fuente=10)

            self.entries_botones[clave_btn] = entry
            self.combos_presets[clave_btn] = combo
            self.btns_modo[clave_btn] = {"widget": btn_mode, "current_mode": modo_val}
            self.actualizar_aspecto_boton_modo(clave_btn)

        # --- PANEL DE ACCESOS WEB ---
        self._panel(20, 462, 960, 134, radio=18)
        self.canvas.create_text(44, 475, anchor="nw",
                                text="ACCESOS RÁPIDOS WEB  (PANTALLA TÁCTIL · ETIQUETA MÁX. 4 CARACTERES + URL)",
                                font=(FUENTE, 10, "bold"), fill="#1C6C86")
        self.btn_monitor = BotonLiquido(self.canvas, 790, 470, 167, 26,
                                        "VER ACTIVIDAD DEL PAD",
                                        comando=self.abrir_monitor, tono="claro",
                                        tam_fuente=9)

        web_saved = self.config_data.get("web_buttons", default_config["web_buttons"])
        self.web_inputs = []
        for u_idx in range(4):
            col = u_idx % 2
            fila = u_idx // 2
            ux = 36 + col * 472
            uy = 498 + fila * 46
            self._pildora_clara(ux, uy, 456, 40, "", negrita=False)

            item_data = web_saved[u_idx] if u_idx < len(web_saved) else {"label": f"W{u_idx+1}", "url": "https://"}
            label_val = item_data.get("label", f"W{u_idx+1}")
            url_val = item_data.get("url", "https://")

            self._pildora_clara(ux + 10, uy + 7, 50, 26, f"BTN {u_idx + 1}", tam_fuente=8,
                                color_texto="#0C6FA8")
            entry_lbl = self._campo(ux + 68, uy + 7, 60, 26, valor=label_val[:4].upper(),
                                    tam_fuente=10, negrita=True, alinear="center",
                                    color_texto="#0C6FA8")
            entry_u = self._campo(ux + 136, uy + 7, 310, 26, valor=url_val, tam_fuente=10)
            self.web_inputs.append({"entry_label": entry_lbl, "entry_url": entry_u})

        # --- BOTON DE GUARDADO ---
        self.btn_guardar = BotonLiquido(self.canvas, 20, 608, 960, 44,
                                        "GUARDAR Y APLICAR CAMBIOS EN MACROPAD",
                                        comando=self.aplicar_cambios, tono="lima",
                                        tam_fuente=12, radio=22)
        self.canvas.create_text(500, 672, anchor="center",
                                text="MacroPad32  ·  Frutiger Aero  ·  Segoe UI",
                                font=(FUENTE, 8), fill=TEXTO_SUAVE)

    # ------------------------------------------------------------------
    # ACCIONES DE LA INTERFAZ
    # ------------------------------------------------------------------
    def _limitar_nombre(self, texto):
        return len(texto) <= NOMBRE_MAX

    def toggle_edicion_nombre(self):
        key_activa = self.config_data["perfil_activo"]

        if not self.editando_nombre:
            self.editando_nombre = True
            nombre_actual = self.config_data["perfiles"][key_activa]["nombre"]

            self.combo_perfiles.mostrar(False)
            self._mostrar_campo(self.entry_edit_nombre, True)
            self.entry_edit_nombre.delete(0, "end")
            self.entry_edit_nombre.insert(0, nombre_actual)
            self.entry_edit_nombre.focus_set()

            self.btn_editar_nombre.configurar(texto="✓", tono="lima")
        else:
            nuevo_nombre = self.entry_edit_nombre.get().strip()[:NOMBRE_MAX]
            if nuevo_nombre:
                self.config_data["perfiles"][key_activa]["nombre"] = nuevo_nombre

            self.editando_nombre = False
            self._mostrar_campo(self.entry_edit_nombre, False)

            nombres_actualizados = self.obtener_lista_nombres_perfiles()
            self.combo_perfiles.configure(values=nombres_actualizados)
            self.combo_perfiles.set(self.config_data["perfiles"][key_activa]["nombre"])
            self.combo_perfiles.mostrar(True)

            self.btn_editar_nombre.configurar(texto="✎", tono="claro")

    def toggle_mode(self, clave_btn):
        estado_actual = self.btns_modo[clave_btn]["current_mode"]
        nuevo_estado = "LOOP" if estado_actual == "ONCE" else "ONCE"
        self.btns_modo[clave_btn]["current_mode"] = nuevo_estado
        self.actualizar_aspecto_boton_modo(clave_btn)

    def actualizar_aspecto_boton_modo(self, clave_btn):
        btn_data = self.btns_modo[clave_btn]
        modo = btn_data["current_mode"]
        widget = btn_data["widget"]

        if modo == "ONCE":
            widget.configurar(texto="→", tono="claro")
        else:
            widget.configurar(texto="↻", tono="ambar")

    def aplicar_plantilla(self, nombre_plantilla):
        """Llena los 5 switches con la plantilla elegida. No guarda sola."""
        filas = PLANTILLAS.get(nombre_plantilla)
        if not filas:
            return
        for i, (macro, modo) in enumerate(filas, start=1):
            clave_btn = f"B{i}"
            entry = self.entries_botones[clave_btn]
            entry.delete(0, "end")
            entry.insert(0, macro)
            self.combos_presets[clave_btn].set(
                macro if macro in OPCIONES_PRESETS else "Personalizado")
            self.btns_modo[clave_btn]["current_mode"] = modo
            self.actualizar_aspecto_boton_modo(clave_btn)
        self.badge_status.configure(text=f"Plantilla {nombre_plantilla}",
                                    text_color="#0B7A5A")

    def abrir_monitor(self):
        if self._monitor is not None and self._monitor.winfo_exists():
            self._monitor.lift()
            self._monitor.focus_set()
            return
        self._monitor = MonitorPad(self, list(self._log_pad))

    def seleccionar_preset(self, valor_seleccionado, entry_asociado):
        if valor_seleccionado != "Personalizado":
            entry_asociado.delete(0, "end")
            entry_asociado.insert(0, valor_seleccionado)

    def abrir_grabadora(self, entry_destino, combo_asociado):
        def al_capturar(macro_resultante):
            if macro_resultante:
                macro_limpia = sanitizar_macro(macro_resultante)
                entry_destino.delete(0, "end")
                entry_destino.insert(0, macro_limpia)
                if macro_limpia in OPCIONES_PRESETS:
                    combo_asociado.set(macro_limpia)
                else:
                    combo_asociado.set("Personalizado")

        MacroRecorderModal(self, al_capturar)

    def sincronizar_todo_con_esp32(self):
        if self.comm.connected:
            print("[APP] Sincronizando todos los perfiles con el ESP32...")
            self.comm.enviar_todos_los_perfiles(
                self.config_data.get("perfiles", {}),
                self.config_data.get("perfil_activo", "p1")
            )
            self.comm.enviar_web_buttons(self.config_data.get("web_buttons", []))

    def _cambiar_modo_conexion(self, nuevo_modo):
        if nuevo_modo == self.modo_actual and self.comm.connected:
            return
        self.modo_actual = nuevo_modo
        self.config_data["modo_conexion"] = nuevo_modo
        self.guardar_configuracion()
        self._pintar_selectores_modo()
        self.badge_status.configure(text=f"Conectando a {nuevo_modo}...", text_color="#B45309")
        threading.Thread(target=lambda: self.comm.cambiar_modo(nuevo_modo), daemon=True).start()

    def _pintar_selectores_modo(self):
        self.btn_usb.configurar(tono="azul" if self.modo_actual == "USB" else "claro")
        self.btn_ble.configurar(tono="azul" if self.modo_actual == "BLE" else "claro")

    def _al_cambiar_estado_conexion(self, conectado, modo, info):
        def actualizar():
            if conectado:
                self.badge_status.configure(text=f"Conectado ({modo})", text_color="#0B7A5A")
                # Primero se lee el pad. Si no contesta en 3 s, se envia lo de la app.
                self._comparando_pad = False
                self.comm.pedir_perfiles()
                self.after(3000, self._sincronizar_si_no_hubo_respuesta)
            else:
                self.badge_status.configure(text=f"{info or 'Desconectado'}", text_color="#C0392B")
        self.after(0, actualizar)

    def _sincronizar_si_no_hubo_respuesta(self):
        if self._comparando_pad or not self.comm.connected:
            return
        print("[APP] El pad no envió sus perfiles. Se envian los de la app.")
        self.sincronizar_todo_con_esp32()

    def _al_recibir_perfiles_del_pad(self, perfiles, perfil_activo):
        """Compara lo que tiene el pad con config.json y deja elegir."""
        def revisar():
            if self._comparando_pad or not perfiles:
                return
            self._comparando_pad = True
            if not self._perfiles_distintos(perfiles):
                print("[APP] El pad y config.json tienen los mismos perfiles.")
                return
            usar_pad = messagebox.askyesno(
                "El pad tiene otros perfiles",
                "Los perfiles guardados en el MacroPad no son iguales a los de esta app.\n\n"
                "Sí = cargar los perfiles del pad en la app.\n"
                "No = enviar los perfiles de la app al pad."
            )
            if usar_pad:
                self._adoptar_perfiles_del_pad(perfiles, perfil_activo)
            else:
                self.sincronizar_todo_con_esp32()
        self.after(0, revisar)

    def _perfiles_distintos(self, perfiles):
        actuales = self.config_data.get("perfiles", {})
        for p in perfiles:
            referencia = actuales.get(f"p{p['slot']}")
            if not referencia:
                return True
            if referencia.get("nombre", "") != p["nombre"]:
                return True
            for i in range(1, 6):
                clave = f"B{i}"
                mio = referencia.get("botones", {}).get(clave, {})
                suyo = p["botones"][clave]
                if sanitizar_macro(mio.get("macro", "")) != sanitizar_macro(suyo["macro"]):
                    return True
                if mio.get("mode", "ONCE").upper() != suyo["mode"]:
                    return True
        return False

    def _adoptar_perfiles_del_pad(self, perfiles, perfil_activo):
        """Copia los perfiles del pad en config.json (con respaldo previo)."""
        nuevos = {f"p{p['slot']}": {"nombre": p["nombre"], "botones": p["botones"]}
                  for p in perfiles}
        if not nuevos:
            return
        self.respaldar_configuracion("perfiles traidos del pad")
        self.config_data["perfiles"] = nuevos
        key = f"p{perfil_activo}" if f"p{perfil_activo}" in nuevos else "p1"
        self.config_data["perfil_activo"] = key
        self.guardar_configuracion()

        if self.editando_nombre:
            self.editando_nombre = False
            self._mostrar_campo(self.entry_edit_nombre, False)
            self.combo_perfiles.mostrar(True)
            self.btn_editar_nombre.configurar(texto="✎", tono="claro")
        self.combo_perfiles.configure(values=self.obtener_lista_nombres_perfiles())
        self.cambiar_perfil_por_key(key, sync_esp=False)
        self.badge_status.configure(text="Perfiles del pad cargados", text_color="#0B7A5A")
        print("[APP] Perfiles del pad copiados a config.json.")

    def _al_recibir_bateria_pad(self, porcentaje, milivoltios=None):
        if porcentaje is None or not hasattr(self, "_tn_bat_pad"):
            return

        def actualizar():
            color = "#0B7A5A" if porcentaje > 30 else "#C0392B"
            self.canvas.itemconfigure(self._tn_bat_pad, text=f"PAD {porcentaje}%", fill=color)
        self.after(0, actualizar)

    def _al_recibir_linea(self, linea, origen="PAD"):
        self._log_pad.append(linea)
        monitor = self._monitor
        if monitor is not None:
            try:
                if monitor.winfo_exists():
                    self.after(0, lambda t=linea: monitor.agregar(t))
            except tk.TclError:
                self._monitor = None

    def _mostrar_aviso_config(self):
        print(f"[CONFIG] {self.aviso_config}")
        messagebox.showwarning("Configuración respaldada", self.aviso_config)

    def _al_recibir_ack(self, etiqueta, ok, detalle=""):
        def actualizar():
            if ok:
                self.badge_status.configure(text=f"Conectado ({self.modo_actual})", text_color="#0B7A5A")
            else:
                self.badge_status.configure(text=f"{etiqueta}: {detalle}", text_color="#C0392B")
                messagebox.showwarning(
                    "El pad no aplicó el cambio",
                    f"Trama: {etiqueta}\nDetalle: {detalle}"
                )
        self.after(0, actualizar)

    def _al_cambiar_perfil_desde_esp32(self, idx_str, nombre_perfil=""):
        target_key = f"p{idx_str}"
        if target_key in self.config_data.get("perfiles", {}):
            self.after(0, lambda k=target_key: self.cambiar_perfil_por_key(k, sync_esp=False))

    def cambiar_perfil_por_key(self, key_seleccionada, sync_esp=True):
        if self.editando_nombre:
            self.toggle_edicion_nombre()

        self.config_data["perfil_activo"] = key_seleccionada
        nombre_display = self.config_data["perfiles"][key_seleccionada]["nombre"]
        if hasattr(self, "combo_perfiles"):
            self.combo_perfiles.set(nombre_display)
        if hasattr(self, "entry_edit_nombre"):
            self.entry_edit_nombre.delete(0, "end")
            self.entry_edit_nombre.insert(0, nombre_display)

        for clave_btn, entry in self.entries_botones.items():
            datos_btn = self.config_data["perfiles"][key_seleccionada]["botones"].get(
                clave_btn, {"macro": "", "mode": "ONCE"})
            valor = datos_btn.get("macro", "")
            modo = datos_btn.get("mode", "ONCE")

            entry.delete(0, "end")
            entry.insert(0, valor)

            combo = self.combos_presets[clave_btn]
            combo.set(valor if valor in OPCIONES_PRESETS else "Personalizado")

            self.btns_modo[clave_btn]["current_mode"] = modo
            self.actualizar_aspecto_boton_modo(clave_btn)

        if sync_esp and self.comm.connected:
            self.comm.enviar_trama(f"SET_PROFILE:{slot_perfil(key_seleccionada)}", etiqueta="SET_PROFILE")

    def cambiar_perfil(self, nombre_perfil_seleccionado):
        key_seleccionada = self.obtener_key_por_nombre(nombre_perfil_seleccionado)
        self.cambiar_perfil_por_key(key_seleccionada, sync_esp=True)

    def aplicar_cambios(self):
        if self.editando_nombre:
            self.toggle_edicion_nombre()

        key_activa = self.config_data["perfil_activo"]
        nombre_perfil = self.config_data["perfiles"][key_activa]["nombre"]

        # 1. Actualizar datos de los 5 botones físicos (con validación)
        problemas = []
        for clave_btn, entry in self.entries_botones.items():
            comando_final = sanitizar_macro(entry.get())
            entry.delete(0, "end")
            entry.insert(0, comando_final)
            modo_final = self.btns_modo[clave_btn]["current_mode"]

            ok, motivo = validar_macro(comando_final)
            if not ok:
                problemas.append(f"{clave_btn}: '{comando_final}' -> {motivo}")
                continue

            self.config_data["perfiles"][key_activa]["botones"][clave_btn] = {
                "macro": comando_final,
                "mode": modo_final
            }

        if problemas:
            mensaje = "Estas macros no se pueden ejecutar:\n\n" + "\n".join(problemas)
            mensaje += "\n\nNo se envió nada al MacroPad. Corregí esas teclas y volvé a guardar."
            print(f"[APP] {mensaje}")
            self.badge_status.configure(text="Macro no válida", text_color="#C0392B")
            messagebox.showwarning("Macro no válida", mensaje)
            return

        # 2. Actualizar las 4 URLs y etiquetas de 4 caracteres
        lista_web = []
        for item in self.web_inputs:
            lbl_text = item["entry_label"].get().strip().upper()[:4]
            if not lbl_text:
                lbl_text = "WEB"
            item["entry_label"].delete(0, "end")
            item["entry_label"].insert(0, lbl_text)

            url_text = item["entry_url"].get().strip()
            lista_web.append({"label": lbl_text, "url": url_text})

        self.config_data["web_buttons"] = lista_web

        # 3. Guardar en JSON
        self.guardar_configuracion()

        # 4. Transmitir Perfil, URLs y Etiquetas al ESP32
        self.comm.enviar_perfil(key_activa, self.config_data["perfiles"][key_activa]["botones"], nombre_perfil)
        self.comm.enviar_web_buttons(lista_web)

    def actualizar_metricas(self):
        cpu_usage = psutil.cpu_percent()
        ram_usage = psutil.virtual_memory().percent
        batt = psutil.sensors_battery()
        batt_per = batt.percent if batt else 0

        self.canvas.itemconfigure(self._tn["cpu"], text=f"{cpu_usage}%")
        self.canvas.itemconfigure(self._tn["ram"], text=f"{ram_usage}%")
        self.canvas.itemconfigure(self._tn["batt"], text=f"{batt_per}%")

        self.comm.enviar_metricas(cpu_usage, ram_usage, batt_per)

        # La hora se manda sola cuando cambia el minuto (sin botón)
        hora_actual = datetime.now().strftime("%H:%M")
        if hora_actual != self._ultima_hora_enviada:
            self._ultima_hora_enviada = hora_actual
            self.comm.enviar_hora(hora_actual)

        self.after(1000, self.actualizar_metricas)


if __name__ == "__main__":
    app = MacroPadApp()
    app.mainloop()
