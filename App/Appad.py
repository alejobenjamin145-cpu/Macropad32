import customtkinter as ctk
import psutil
import json
import os
import copy
import shutil
import threading
from datetime import datetime
from tkinter import messagebox
from comm import ESP32Communicator, slot_perfil

# Configuración visual global
ctk.set_appearance_mode("Dark")

CONFIG_FILE = "config.json"

OPCIONES_PRESETS = [
    "Personalizado", "CTRL+C", "CTRL+V", "CTRL+Z", "CTRL+S", "CTRL+X",
    "F13", "F14", "F15", "F16", "PLAY", "MUTE", "VOL+", "VOL-", "NEXT", "PREV"
]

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


class MacroRecorderModal(ctk.CTkToplevel):
    """Modal flotante para captura de comandos de teclado."""
    def __init__(self, parent, callback_resultado):
        super().__init__(parent)
        self.title("Grabador de Macro")
        self.geometry("400x220")
        self.configure(fg_color="#0F172A")
        self.resizable(False, False)
        
        self.callback = callback_resultado
        self.teclas_presionadas = set()
        self.teclas_fisicas = set()
        self.capturando = False
        self.macro_resultante = ""

        self.attributes("-topmost", True)
        self.grab_set()

        self.card = ctk.CTkFrame(
            self, 
            fg_color="#1E293B", 
            border_color="#334155", 
            border_width=1, 
            corner_radius=16
        )
        self.card.pack(fill="both", expand=True, padx=15, pady=15)

        self.label_instruccion = ctk.CTkLabel(
            self.card, 
            text="Presiona la combinación en tu teclado...", 
            font=("Segoe UI", 13),
            text_color="#94A3B8"
        )
        self.label_instruccion.pack(pady=(20, 5))

        self.label_macro = ctk.CTkLabel(
            self.card, 
            text="[ Esperando teclas... ]", 
            font=("Segoe UI", 16, "bold"), 
            text_color="#38BDF8"
        )
        self.label_macro.pack(pady=15)

        self.btn_confirmar = ctk.CTkButton(
            self.card, 
            text="Confirmar Macro", 
            state="disabled", 
            font=("Segoe UI", 12, "bold"),
            fg_color="#2563EB",
            hover_color="#1D4ED8",
            corner_radius=10,
            height=36,
            command=self.confirmar
        )
        self.btn_confirmar.pack(pady=10)

        self.bind("<KeyPress>", self.al_presionar)
        self.bind("<KeyRelease>", self.al_soltar)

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
                self.btn_confirmar.configure(state="normal")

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
            self.label_macro.configure(text=self.macro_resultante)

    def confirmar(self):
        self.grab_release()
        self.callback(self.macro_resultante)
        self.destroy()


class MacroPadApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.comm = ESP32Communicator(mode="USB")
        self.comm.on_status_changed = self._al_cambiar_estado_conexion
        self.comm.on_profile_changed = self._al_cambiar_perfil_desde_esp32
        self.comm.on_ack = self._al_recibir_ack

        self.title("Control Center — ESP32 Liquid MacroPad")
        self.geometry("980x780")
        self.configure(fg_color="#090D16")

        # Iniciar maximizada
        self.after(10, lambda: self.state("zoomed"))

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

        self.crear_widgets()
        if self.aviso_config:
            self.after(300, self._mostrar_aviso_config)
        threading.Thread(target=lambda: self.comm.conectar(self.modo_actual), daemon=True).start()
        self.actualizar_metricas()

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

    def crear_widgets(self):
        self.main_container = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.main_container.pack(fill="both", expand=True, padx=35, pady=20)

        # --- HEADER LIQUID GLASS ---
        self.frame_header = ctk.CTkFrame(
            self.main_container, 
            fg_color="#131B2E", 
            border_color="#1E293B", 
            border_width=1, 
            corner_radius=16
        )
        self.frame_header.pack(fill="x", pady=(0, 15))

        self.label_titulo = ctk.CTkLabel(
            self.frame_header, 
            text="✨ MacroPad Control Center", 
            font=("Segoe UI", 22, "bold"),
            text_color="#F8FAFC"
        )
        self.label_titulo.pack(side="left", padx=(25, 12), pady=16)

        # Selector de Modo de Conexión (USB / Bluetooth BLE)
        self.frame_conn = ctk.CTkFrame(self.frame_header, fg_color="transparent")
        self.frame_conn.pack(side="left", padx=10, pady=16)

        self.seg_modo = ctk.CTkSegmentedButton(
            self.frame_conn,
            values=["🔌 USB", "📡 Bluetooth"],
            command=self._cambiar_modo_conexion,
            selected_color="#2563EB",
            selected_hover_color="#1D4ED8",
            unselected_color="#1E293B",
            unselected_hover_color="#334155",
            text_color="#F8FAFC",
            font=("Segoe UI", 11, "bold"),
            corner_radius=8,
            height=34
        )
        self.seg_modo.set("📡 Bluetooth" if self.modo_actual == "BLE" else "🔌 USB")
        self.seg_modo.pack(side="left", padx=(0, 10))

        self.badge_status = ctk.CTkLabel(
            self.frame_conn,
            text="● Conectando...",
            font=("Segoe UI", 11, "bold"),
            text_color="#F59E0B",
            fg_color="#0F172A",
            corner_radius=8,
            padx=10,
            pady=4
        )
        self.badge_status.pack(side="left")

        # Zona Derecha del Header: Selector + Botón Lápiz
        self.frame_perfil_ctrl = ctk.CTkFrame(self.frame_header, fg_color="transparent")
        self.frame_perfil_ctrl.pack(side="right", padx=20, pady=14)

        lbl_prof_tag = ctk.CTkLabel(
            self.frame_perfil_ctrl, 
            text="Perfil:", 
            font=("Segoe UI", 12, "bold"), 
            text_color="#64748B"
        )
        lbl_prof_tag.pack(side="left", padx=(0, 8))

        nombres_perfiles = self.obtener_lista_nombres_perfiles()
        key_activa = self.config_data["perfil_activo"]
        nombre_activo = self.config_data["perfiles"][key_activa]["nombre"]

        self.combo_perfiles = ctk.CTkOptionMenu(
            self.frame_perfil_ctrl, 
            values=nombres_perfiles,
            command=self.cambiar_perfil,
            fg_color="#1E293B",
            button_color="#334155",
            button_hover_color="#475569",
            dropdown_fg_color="#0F172A",
            text_color="#38BDF8",
            font=("Segoe UI", 13, "bold"),
            corner_radius=10,
            width=160,
            height=38
        )
        self.combo_perfiles.set(nombre_activo)
        self.combo_perfiles.pack(side="left", padx=(0, 6))

        self.entry_edit_nombre = ctk.CTkEntry(
            self.frame_perfil_ctrl,
            fg_color="#090D16",
            border_color="#38BDF8",
            text_color="#F8FAFC",
            corner_radius=10,
            width=160,
            height=38,
            font=("Segoe UI", 12, "bold")
        )

        self.btn_editar_nombre = ctk.CTkButton(
            self.frame_perfil_ctrl,
            text="✏️",
            width=38,
            height=38,
            fg_color="#1E293B",
            hover_color="#334155",
            corner_radius=10,
            font=("Segoe UI", 14),
            command=self.toggle_edicion_nombre
        )
        self.btn_editar_nombre.pack(side="left")

        # --- DASHBOARD METRICS CARDS ---
        self.frame_metrics = ctk.CTkFrame(self.main_container, fg_color="transparent")
        self.frame_metrics.pack(fill="x", pady=(0, 15))

        self.card_cpu = self.crear_glass_card(self.frame_metrics, "USO CPU", "0%")
        self.card_ram = self.crear_glass_card(self.frame_metrics, "MEMORIA RAM", "0%")
        self.card_batt = self.crear_glass_card(self.frame_metrics, "BATERÍA PC", "0%")

        self.card_cpu.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.card_ram.pack(side="left", fill="x", expand=True, padx=4)
        self.card_batt.pack(side="left", fill="x", expand=True, padx=(8, 0))

        # --- PANEL DE TECLAS FÍSICAS ---
        self.card_botones = ctk.CTkFrame(
            self.main_container, 
            fg_color="#131B2E", 
            border_color="#1E293B", 
            border_width=1, 
            corner_radius=20
        )
        self.card_botones.pack(fill="x", pady=(0, 15))

        lbl_section = ctk.CTkLabel(
            self.card_botones, 
            text="🔘 ASIGNACIÓN DE SWITCHES FÍSICOS (B1 A B5)", 
            font=("Segoe UI", 11, "bold"),
            text_color="#64748B"
        )
        lbl_section.pack(anchor="w", padx=25, pady=(15, 10))

        for i in range(1, 6):
            clave_btn = f"B{i}"
            row = ctk.CTkFrame(
                self.card_botones, 
                fg_color="#0F172A", 
                border_color="#1E293B", 
                border_width=1, 
                corner_radius=12
            )
            row.pack(fill="x", pady=6, padx=20)

            lbl_badge = ctk.CTkLabel(
                row, 
                text=f"SW{i}", 
                width=45, 
                height=40,
                corner_radius=10,
                fg_color="#1E293B",
                text_color="#38BDF8",
                font=("Segoe UI", 13, "bold")
            )
            lbl_badge.pack(side="left", padx=10, pady=8)

            datos_guardados = self.config_data["perfiles"][key_activa]["botones"].get(clave_btn, {"macro": "", "mode": "ONCE"})
            macro_val = datos_guardados.get("macro", "")
            modo_val = datos_guardados.get("mode", "ONCE")

            entry = ctk.CTkEntry(
                row, 
                placeholder_text="Comando o combinación...",
                fg_color="#090D16",
                border_color="#334155",
                text_color="#F8FAFC",
                corner_radius=10,
                height=40,
                font=("Segoe UI", 13)
            )
            entry.insert(0, macro_val)

            preset_inicial = macro_val if macro_val in OPCIONES_PRESETS else "Personalizado"
            combo = ctk.CTkOptionMenu(
                row, 
                values=OPCIONES_PRESETS,
                width=130,
                height=40,
                fg_color="#1E293B",
                button_color="#334155",
                button_hover_color="#475569",
                dropdown_fg_color="#0F172A",
                text_color="#94A3B8",
                corner_radius=10,
                font=("Segoe UI", 12),
                command=lambda val, e=entry: self.seleccionar_preset(val, e)
            )
            combo.set(preset_inicial)

            btn_mode = ctk.CTkButton(
                row,
                width=42,
                height=40,
                font=("Segoe UI", 15, "bold"),
                corner_radius=10,
                command=lambda b_k=clave_btn: self.toggle_mode(b_k)
            )

            btn_record = ctk.CTkButton(
                row, 
                text="🎙️ Grabar", 
                width=90,
                height=40,
                fg_color="#DC2626",
                hover_color="#B91C1C",
                corner_radius=10,
                font=("Segoe UI", 12, "bold"),
                command=lambda e=entry, c=combo: self.abrir_grabadora(e, c)
            )

            btn_record.pack(side="right", padx=(4, 10))
            combo.pack(side="right", padx=4)
            btn_mode.pack(side="right", padx=4)
            entry.pack(side="right", fill="x", expand=True, padx=4)

            self.entries_botones[clave_btn] = entry
            self.combos_presets[clave_btn] = combo
            self.btns_modo[clave_btn] = {"widget": btn_mode, "current_mode": modo_val}
            self.actualizar_aspecto_boton_modo(clave_btn)

        # --- PANEL DE ACCESOS RÁPIDOS WEB (SCREEN WEB) CON ETIQUETAS DE 4 CARACTERES ---
        self.card_urls = ctk.CTkFrame(
            self.main_container, 
            fg_color="#131B2E", 
            border_color="#1E293B", 
            border_width=1, 
            corner_radius=20
        )
        self.card_urls.pack(fill="x", pady=(0, 20))

        lbl_urls_section = ctk.CTkLabel(
            self.card_urls, 
            text="🌐 ACCESOS RÁPIDOS WEB (PANTALLA TÁCTIL — ETIQUETA [MÁX 4 CHARS] + URL)", 
            font=("Segoe UI", 11, "bold"),
            text_color="#64748B"
        )
        lbl_urls_section.pack(anchor="w", padx=25, pady=(15, 10))

        web_saved = self.config_data.get("web_buttons", default_config["web_buttons"])

        grid_urls = ctk.CTkFrame(self.card_urls, fg_color="transparent")
        grid_urls.pack(fill="x", padx=20, pady=(0, 15))
        grid_urls.columnconfigure((0, 1), weight=1)

        self.web_inputs = []
        for u_idx in range(4):
            url_row = ctk.CTkFrame(
                grid_urls, 
                fg_color="#0F172A", 
                border_color="#1E293B", 
                border_width=1, 
                corner_radius=12
            )
            r = u_idx // 2
            c = u_idx % 2
            url_row.grid(row=r, column=c, padx=6, pady=6, sticky="ew")

            item_data = web_saved[u_idx] if u_idx < len(web_saved) else {"label": f"W{u_idx+1}", "url": "https://"}
            label_val = item_data.get("label", f"W{u_idx+1}")
            url_val = item_data.get("url", "https://")

            lbl_badge = ctk.CTkLabel(
                url_row, 
                text=f"BTN {u_idx + 1}", 
                width=50, 
                height=38,
                corner_radius=10,
                fg_color="#1E293B",
                text_color="#38BDF8",
                font=("Segoe UI", 11, "bold")
            )
            lbl_badge.pack(side="left", padx=(10, 5), pady=6)

            # Entrada de 4 caracteres para el texto del botón en pantalla
            entry_lbl = ctk.CTkEntry(
                url_row, 
                placeholder_text="TAG",
                fg_color="#090D16",
                border_color="#38BDF8",
                text_color="#38BDF8",
                corner_radius=8,
                width=65,
                height=38,
                font=("Segoe UI", 12, "bold")
            )
            entry_lbl.insert(0, label_val[:4].upper())
            entry_lbl.pack(side="left", padx=(0, 6))

            # Entrada de la URL completa
            entry_u = ctk.CTkEntry(
                url_row, 
                placeholder_text="https://ejemplo.com",
                fg_color="#090D16",
                border_color="#334155",
                text_color="#F8FAFC",
                corner_radius=8,
                height=38,
                font=("Segoe UI", 12)
            )
            entry_u.insert(0, url_val)
            entry_u.pack(side="left", fill="x", expand=True, padx=(0, 10))

            self.web_inputs.append({"entry_label": entry_lbl, "entry_url": entry_u})

        # --- BOTÓN DE GUARDADO ---
        self.btn_guardar = ctk.CTkButton(
            self.main_container, 
            text="💾  GUARDAR Y APLICAR CAMBIOS EN MACROPAD", 
            font=("Segoe UI", 15, "bold"), 
            fg_color="#10B981",
            hover_color="#059669",
            height=54,
            corner_radius=14,
            command=self.aplicar_cambios
        )
        self.btn_guardar.pack(fill="x", pady=(0, 15))

    def crear_glass_card(self, parent, titulo, valor_inicial):
        card = ctk.CTkFrame(
            parent, 
            fg_color="#131B2E", 
            border_color="#1E293B", 
            border_width=1, 
            corner_radius=14, 
            height=75
        )
        card.pack_propagate(False)

        lbl_title = ctk.CTkLabel(card, text=titulo, font=("Segoe UI", 10, "bold"), text_color="#64748B")
        lbl_title.pack(anchor="w", padx=16, pady=(10, 0))

        lbl_val = ctk.CTkLabel(card, text=valor_inicial, font=("Segoe UI", 18, "bold"), text_color="#38BDF8")
        lbl_val.pack(anchor="w", padx=16, pady=(0, 8))
        
        card.lbl_val = lbl_val
        return card

    def toggle_edicion_nombre(self):
        key_activa = self.config_data["perfil_activo"]
        
        if not self.editando_nombre:
            self.editando_nombre = True
            nombre_actual = self.config_data["perfiles"][key_activa]["nombre"]
            
            self.combo_perfiles.pack_forget()
            self.entry_edit_nombre.pack(side="left", padx=(0, 6), before=self.btn_editar_nombre)
            self.entry_edit_nombre.delete(0, "end")
            self.entry_edit_nombre.insert(0, nombre_actual)
            self.entry_edit_nombre.focus()
            
            self.btn_editar_nombre.configure(text="✅", fg_color="#10B981", hover_color="#059669")
        else:
            nuevo_nombre = self.entry_edit_nombre.get().strip()
            if nuevo_nombre:
                self.config_data["perfiles"][key_activa]["nombre"] = nuevo_nombre
            
            self.editando_nombre = False
            self.entry_edit_nombre.pack_forget()
            
            nombres_actualizados = self.obtener_lista_nombres_perfiles()
            self.combo_perfiles.configure(values=nombres_actualizados)
            self.combo_perfiles.set(self.config_data["perfiles"][key_activa]["nombre"])
            self.combo_perfiles.pack(side="left", padx=(0, 6), before=self.btn_editar_nombre)
            
            self.btn_editar_nombre.configure(text="✏️", fg_color="#1E293B", hover_color="#334155")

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
            widget.configure(
                text="➔", 
                fg_color="#1E293B", 
                hover_color="#334155", 
                text_color="#F8FAFC",
                border_color="#334155",
                border_width=1
            )
        else:
            widget.configure(
                text="🔁", 
                fg_color="#D97706", 
                hover_color="#B45309", 
                text_color="#FFFFFF",
                border_color="#F59E0B",
                border_width=1
            )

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

    def _cambiar_modo_conexion(self, seleccion):
        nuevo_modo = "BLE" if "Bluetooth" in seleccion else "USB"
        self.modo_actual = nuevo_modo
        self.config_data["modo_conexion"] = nuevo_modo
        self.guardar_configuracion()
        self.badge_status.configure(text=f"● Conectando a {nuevo_modo}...", text_color="#F59E0B")
        threading.Thread(target=lambda: self.comm.cambiar_modo(nuevo_modo), daemon=True).start()

    def _al_cambiar_estado_conexion(self, conectado, modo, info):
        def actualizar():
            if conectado:
                self.badge_status.configure(text=f"● Conectado ({modo})", text_color="#10B981")
                self.sincronizar_todo_con_esp32()
            else:
                self.badge_status.configure(text=f"● {info or 'Desconectado'}", text_color="#EF4444")
        self.after(0, actualizar)

    def _mostrar_aviso_config(self):
        print(f"[CONFIG] {self.aviso_config}")
        messagebox.showwarning("Configuración respaldada", self.aviso_config)

    def _al_recibir_ack(self, etiqueta, ok, detalle=""):
        def actualizar():
            if ok:
                self.badge_status.configure(text=f"● Conectado ({self.modo_actual})", text_color="#10B981")
            else:
                self.badge_status.configure(text=f"● {etiqueta}: {detalle}", text_color="#EF4444")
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
            datos_btn = self.config_data["perfiles"][key_seleccionada]["botones"].get(clave_btn, {"macro": "", "mode": "ONCE"})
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
            self.badge_status.configure(text="● Macro no válida", text_color="#EF4444")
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

        self.card_cpu.lbl_val.configure(text=f"{cpu_usage}%")
        self.card_ram.lbl_val.configure(text=f"{ram_usage}%")
        self.card_batt.lbl_val.configure(text=f"{batt_per}%")

        self.comm.enviar_metricas(cpu_usage, ram_usage, batt_per)
        
        hora_actual = datetime.now().strftime("%H:%M")
        self.comm.enviar_hora(hora_actual)

        self.after(1000, self.actualizar_metricas)


if __name__ == "__main__":
    app = MacroPadApp()
    app.mainloop()