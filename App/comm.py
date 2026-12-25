import time
import re
import webbrowser
import threading
import ctypes
import asyncio
import uuid

try:
    import serial
    import serial.tools.list_ports
    HAS_SERIAL = True
except ImportError:
    HAS_SERIAL = False

try:
    import winrt.windows.devices.enumeration as de
    import winrt.windows.devices.bluetooth as bt
    import winrt.windows.devices.bluetooth.genericattributeprofile as gatt
    import winrt.windows.storage.streams as streams
    HAS_WINRT_BLE = True
except ImportError:
    HAS_WINRT_BLE = False

try:
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    from comtypes import CLSCTX_ALL
    HAS_PYCAW = True
except Exception:
    HAS_PYCAW = False


_com_estado = threading.local()


def _asegurar_com():
    """Inicializa COM en el hilo actual. pycaw y WMI lo necesitan."""
    if getattr(_com_estado, "iniciado", False):
        return
    try:
        import comtypes
        comtypes.CoInitialize()
    except Exception:
        try:
            ctypes.windll.ole32.CoInitialize(None)
        except Exception:
            return
    _com_estado.iniciado = True

try:
    import screen_brightness_control as sbc
    HAS_SBC = True
except Exception:
    HAS_SBC = False


# Constantes Nordic UART Service para BLE
UART_SERVICE_UUID = uuid.UUID("6e400001-b5a3-f393-e0a9-e50e24dcca9e")
UART_RX_CHAR_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"  # PC escribe al ESP32
UART_TX_CHAR_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"  # ESP32 notifica a PC
BLE_DEVICE_NAME   = "MacroPad32-BLE"

# Tamano de trozo para BLE: 20 bytes caben en cualquier MTU (23 por defecto).
# El ESP32 junta los trozos hasta recibir el salto de linea.
TROZO_BLE_SEGURO = 20


def slot_perfil(perfil_id):
    """Convierte 'p2' o 'Perfil 2' en '2'."""
    s = str(perfil_id).strip().lower().replace("perfil", "")
    s = s.replace("p", "").strip()
    return s


def set_windows_volume(percent):
    """Ajusta el volumen maestro de Windows (0 a 100)"""
    if not HAS_PYCAW:
        return
    _asegurar_com()
    try:
        scalar = max(0.0, min(1.0, float(percent) / 100.0))
        devices = AudioUtilities.GetSpeakers()
        if hasattr(devices, "EndpointVolume"):
            devices.EndpointVolume.SetMasterVolumeLevelScalar(scalar, None)
        else:
            interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            volume = interface.QueryInterface(IAudioEndpointVolume)
            volume.SetMasterVolumeLevelScalar(scalar, None)
        print(f"[PC] Volumen establecido al {percent}%")
    except Exception as e:
        print(f"[PC] Error al cambiar volumen: {e}")


def set_pc_brightness(percent):
    """Ajusta el brillo de la pantalla de Windows (0 a 100)"""
    if not HAS_SBC:
        return
    _asegurar_com()
    try:
        sbc.set_brightness(int(percent))
        print(f"[PC] Brillo establecido al {percent}%")
    except Exception as e:
        print(f"[PC] Error al cambiar brillo: {e}")


def send_media_key(cmd):
    """Emula teclas multimedia nativas de Windows sin retardos"""
    VK_MAP = {
        "PLAY": 0xB3,
        "PLAY_PAUSE": 0xB3,
        "NEXT": 0xB0,
        "SCAN_NEXT": 0xB0,
        "PREV": 0xB1,
        "SCAN_PREVIOUS": 0xB1,
        "SCAN_PREV": 0xB1,
        "MUTE": 0xAD,
        "VOL+": 0xAF,
        "VOL-": 0xAE,
    }
    vk = VK_MAP.get(cmd.upper())
    if vk:
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
        print(f"[PC] Tecla multimedia ejecutada: {cmd}")


class ESP32Communicator:
    def __init__(self, port=None, baudrate=115200, mode="USB"):
        self.port = port
        self.baudrate = baudrate
        self.mode = mode.upper()  # "USB" o "BLE"
        self.ser = None
        self.serial_connected = False
        self.serial_thread = None

        # BLE WinRT
        self.ble_connected = False
        self.ble_loop = None
        self.ble_thread = None
        self.ble_running = False
        self.ble_rx_char = None
        self.ble_tx_char = None
        self.ble_device = None
        self.ble_rx_buffer = ""

        # Callbacks
        self.on_profile_changed = None
        self.on_status_changed = None
        self.on_ack = None
        self.on_perfiles_recibidos = None   # (perfiles, perfil_activo)
        self.on_battery = None              # (porcentaje, milivoltios o None)
        self.on_log = None                  # (linea, origen) de todo lo que llega

        # Respuesta a GET_PROFILES
        self.pad_perfiles = []
        self.pad_perfil_activo = None

        # ACK: etiqueta de trama -> momento del envio
        self.acks_pendientes = {}
        self.ACK_TIMEOUT_S = 2.0
        threading.Thread(target=self._vigilar_acks, daemon=True).start()

    def _notificar_ack(self, etiqueta, ok, detalle=""):
        print(f"[COMM] ACK {etiqueta}: {'OK' if ok else 'FALLO ' + detalle}")
        if self.on_ack:
            try:
                self.on_ack(etiqueta, ok, detalle)
            except Exception as e:
                print(f"[COMM] Error callback ACK: {e}")

    def _vigilar_acks(self):
        """Avisa cuando el pad no confirma una trama en ACK_TIMEOUT_S segundos."""
        while True:
            time.sleep(0.5)
            ahora = time.time()
            for etiqueta, marca in list(self.acks_pendientes.items()):
                if ahora - marca > self.ACK_TIMEOUT_S:
                    self.acks_pendientes.pop(etiqueta, None)
                    self._notificar_ack(etiqueta, False, "sin respuesta del pad")

    @property
    def connected(self):
        if self.mode == "BLE":
            return self.ble_connected
        return self.serial_connected and self.ser is not None and self.ser.is_open

    def pedir_perfiles(self):
        """Pide al pad sus perfiles y URLs para compararlos con config.json."""
        self.pad_perfiles = []
        self.pad_perfil_activo = None
        self.enviar_trama("GET_PROFILES", etiqueta="GET_PROFILES")

    def notificar_estado(self, info=""):
        if self.on_status_changed:
            try:
                self.on_status_changed(self.connected, self.mode, info)
            except Exception as e:
                print(f"[COMM] Error callback estado: {e}")

    def auto_detect_port(self):
        if not HAS_SERIAL:
            return None
        ports = list(serial.tools.list_ports.comports())
        # 1. Prioridad: ESP32 USB CDC / JTAG nativo (VID 0x303A) o adaptadores USB-Serie conocidos
        for p in ports:
            hwid = (p.hwid or "").upper()
            desc = (p.description or "").lower()
            # Descartar puertos virtuales Bluetooth
            if "bth" in hwid.lower() or "bluetooth" in desc:
                continue
            if p.vid == 0x303A or "303A:" in hwid:
                return p.device
            if p.vid in [0x1A86, 0x10C4, 0x0403] or "ch340" in desc or "cp210" in desc:
                return p.device
            if "esp32" in desc or "usb jtag" in desc:
                return p.device

        # 2. Si no hubo match específico, buscar cualquier puerto USB que NO sea Bluetooth
        for p in ports:
            hwid = (p.hwid or "").upper()
            desc = (p.description or "").lower()
            if "bth" in hwid.lower() or "bluetooth" in desc:
                continue
            if "usb" in desc or "usb" in hwid.lower():
                return p.device

        return None

    def desconectar(self):
        # Desconectar Serial
        if self.ser and self.ser.is_open:
            try:
                self.ser.close()
            except Exception:
                pass
        self.ser = None
        self.serial_connected = False

        # Desconectar BLE
        self.ble_running = False
        self.ble_connected = False
        self.ble_rx_char = None
        self.ble_tx_char = None
        self.ble_device = None
        self.notificar_estado("Desconectado")

    def conectar(self, modo=None):
        if modo:
            self.mode = modo.upper()

        self.desconectar()

        if self.mode == "USB":
            return self._conectar_serial()
        elif self.mode == "BLE":
            return self._conectar_ble()
        return False

    def cambiar_modo(self, nuevo_modo):
        nuevo_modo = nuevo_modo.upper()
        if nuevo_modo != self.mode or not self.connected:
            print(f"[COMM] Cambiando modo a {nuevo_modo}...")
            return self.conectar(nuevo_modo)
        return True

    # --------------------------------------------------------------------------
    # MODO 1: USB SERIE
    # --------------------------------------------------------------------------
    def _conectar_serial(self):
        detected = self.auto_detect_port()
        self.port = detected or self.port
        if not self.port:
            print("[COMM] No se detectó ningún puerto USB COM para ESP32.")
            self.serial_connected = False
            self.notificar_estado("USB no conectado")
            return False

        if HAS_SERIAL:
            try:
                self.ser = serial.Serial(self.port, self.baudrate, timeout=0.1)
                self.serial_connected = True
                print(f"[COMM] Conectado exitosamente al ESP32 por USB en {self.port}")
                self.notificar_estado(f"Conectado a {self.port}")
                self.serial_thread = threading.Thread(target=self._escuchar_serie, daemon=True)
                self.serial_thread.start()
                return True
            except Exception as e:
                print(f"[COMM] No se pudo abrir {self.port} ({e}).")
                self.serial_connected = False
                self.notificar_estado("USB no conectado")
        else:
            print("[COMM] pyserial no instalado.")
            self.serial_connected = False
            self.notificar_estado("pyserial no disponible")
        return False

    def _escuchar_serie(self):
        while self.serial_connected and self.ser and self.ser.is_open:
            try:
                linea = self.ser.readline().decode("utf-8", errors="ignore").strip()
                if not linea:
                    continue
                self.procesar_linea(linea, origen="USB")
            except Exception:
                time.sleep(0.05)

    # --------------------------------------------------------------------------
    # MODO 2: BLUETOOTH LOW ENERGY (BLE WINRT)
    # --------------------------------------------------------------------------
    def _conectar_ble(self):
        if not HAS_WINRT_BLE:
            print("[COMM] APIs de WinRT Bluetooth no disponibles.")
            self.notificar_estado("Bluetooth no disponible")
            return False

        self.ble_running = True
        self.ble_thread = threading.Thread(target=self._ble_worker_loop, daemon=True)
        self.ble_thread.start()
        self.notificar_estado("Buscando MacroPad32-BLE...")
        return True

    def _ble_worker_loop(self):
        self.ble_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.ble_loop)
        try:
            self.ble_loop.run_until_complete(self._run_ble())
        except Exception as e:
            print(f"[BLE Worker] Finalizado: {e}")
        finally:
            self.ble_connected = False

    async def _run_ble(self):
        print(f"[BLE] Iniciando conexión WinRT hacia {BLE_DEVICE_NAME}...")
        while self.ble_running:
            try:
                self.notificar_estado("Buscando pad...")
                selector = bt.BluetoothLEDevice.get_device_selector()
                devices = await de.DeviceInformation.find_all_async_aqs_filter(selector)
                target = None
                for d in devices:
                    if BLE_DEVICE_NAME.lower() in d.name.lower():
                        target = d
                        break

                if not target:
                    print(f"[BLE] {BLE_DEVICE_NAME} no encontrado en emparejados. Reintentando...")
                    await asyncio.sleep(2.0)
                    continue

                print(f"[BLE] Dispositivo detectado: {target.name} ({target.id})")
                self.notificar_estado("Conectando a pad...")

                le_device = await bt.BluetoothLEDevice.from_id_async(target.id)
                if not le_device:
                    await asyncio.sleep(2.0)
                    continue

                self.ble_device = le_device
                gatt_res = await le_device.get_gatt_services_for_uuid_async(UART_SERVICE_UUID)
                if not gatt_res.services:
                    gatt_res = await le_device.get_gatt_services_for_uuid_async(UART_SERVICE_UUID, bt.BluetoothCacheMode.UNCACHED)

                if not gatt_res.services:
                    print("[BLE] Servicio UART no disponible aún. Reintentando...")
                    await asyncio.sleep(2.0)
                    continue

                uart_service = gatt_res.services[0]
                chars_res = await uart_service.get_characteristics_async()
                if not chars_res.characteristics:
                    chars_res = await uart_service.get_characteristics_async(bt.BluetoothCacheMode.UNCACHED)
                for c in chars_res.characteristics:
                    uuid_str = str(c.uuid).lower()
                    if UART_RX_CHAR_UUID.lower() in uuid_str:
                        self.ble_rx_char = c
                    elif UART_TX_CHAR_UUID.lower() in uuid_str:
                        self.ble_tx_char = c

                if not self.ble_rx_char or not self.ble_tx_char:
                    print("[BLE] No se encontraron características RX/TX.")
                    await asyncio.sleep(2.0)
                    continue

                # Suscribirse a notificaciones TX
                try:
                    await self.ble_tx_char.write_client_characteristic_configuration_descriptor_async(
                        gatt.GattClientCharacteristicConfigurationDescriptorValue.NOTIFY
                    )
                except Exception:
                    pass

                def on_tx_notify(sender, args):
                    reader = streams.DataReader.from_buffer(args.characteristic_value)
                    data = reader.read_string(reader.unconsumed_buffer_length)
                    self._ble_notify_handler(data)

                self.ble_tx_char.add_value_changed(on_tx_notify)

                self.ble_connected = True
                print(f"[BLE] Conexión GATT y UART establecida con éxito.")
                self.notificar_estado("Conectado (BLE)")

                # Mantener conexión activa
                while self.ble_running and self.ble_device and self.ble_device.connection_status == bt.BluetoothConnectionStatus.CONNECTED:
                    await asyncio.sleep(0.5)

            except Exception as e:
                print(f"[BLE] Ciclo BLE error: {e}")
                self.ble_connected = False
                self.notificar_estado("Reintentando BLE...")
                await asyncio.sleep(2.5)

        self.ble_connected = False

    def _ble_notify_handler(self, text):
        try:
            self.ble_rx_buffer += text
            while "\n" in self.ble_rx_buffer:
                linea, self.ble_rx_buffer = self.ble_rx_buffer.split("\n", 1)
                linea = linea.strip()
                if linea:
                    self.procesar_linea(linea, origen="BLE")
        except Exception as e:
            print(f"[BLE] Error procesando notificación: {e}")

    async def _async_ble_write(self, text):
        if self.ble_rx_char and self.ble_connected:
            try:
                writer = streams.DataWriter()
                writer.write_string(text)
                buf = writer.detach_buffer()
                await self.ble_rx_char.write_value_async(buf, gatt.GattWriteOption.WRITE_WITHOUT_RESPONSE)
            except Exception as e:
                print(f"[BLE] Error al escribir characteristic: {e}")

    # --------------------------------------------------------------------------
    # PROCESAMIENTO CENTRALIZADO DE COMANDOS
    # --------------------------------------------------------------------------
    def procesar_linea(self, linea, origen="COMM"):
        print(f"[{origen} -> PC] {linea}")
        if self.on_log:
            try:
                self.on_log(linea, origen)
            except Exception as e:
                print(f"[COMM] Error callback log: {e}")

        # 0. Confirmaciones y errores del pad
        if linea.startswith("ACK:"):
            etiqueta = linea[4:].strip()
            self.acks_pendientes.pop(etiqueta, None)
            self._notificar_ack(etiqueta, True, "")
            return
        if linea.startswith("ERR:"):
            partes = linea.split(":", 2)
            etiqueta = partes[1].strip() if len(partes) > 1 else "?"
            detalle = partes[2].strip() if len(partes) > 2 else "error"
            self.acks_pendientes.pop(etiqueta, None)
            self._notificar_ack(etiqueta, False, detalle)
            return

        # 1. Abrir URL web
        if linea.startswith("CMD:OPEN_URL:"):
            url = linea[13:].strip()
            if url:
                webbrowser.open(url)

        # 2. Control de Volumen de Windows
        elif linea.startswith("CMD:SET_VOL:"):
            try:
                val = int(linea.split(":")[2])
                set_windows_volume(val)
            except Exception:
                pass

        # 3. Control de Brillo de pantalla de Windows
        elif linea.startswith("CMD:PC_BRIGHTNESS:"):
            try:
                val = int(linea.split(":")[2])
                set_pc_brightness(val)
            except Exception:
                pass

        # 4. Comandos Multimedia nativos de Windows
        elif linea.startswith("CMD:MEDIA:"):
            cmd = linea[10:].strip()
            send_media_key(cmd)

        # 5a. Perfiles guardados en el pad (respuesta a GET_PROFILES)
        elif linea.startswith("PROFILE_DATA:"):
            partes = linea.split(":", 3)
            if len(partes) == 4:
                try:
                    slot = int(partes[1])
                except ValueError:
                    return
                botones = {}
                for i, item in enumerate(partes[3].split(",")[:5], start=1):
                    macro, _, modo = item.partition(":")
                    botones[f"B{i}"] = {"macro": macro.strip(),
                                        "mode": (modo.strip() or "ONCE").upper()}
                for i in range(len(botones) + 1, 6):
                    botones[f"B{i}"] = {"macro": "", "mode": "ONCE"}
                self.pad_perfiles.append({"slot": slot,
                                          "nombre": partes[2].strip(),
                                          "botones": botones})

        elif linea.startswith("ACTIVE_PROFILE:"):
            try:
                self.pad_perfil_activo = int(linea.split(":", 1)[1])
            except ValueError:
                self.pad_perfil_activo = None
            if self.on_perfiles_recibidos:
                try:
                    self.on_perfiles_recibidos(list(self.pad_perfiles), self.pad_perfil_activo)
                except Exception as e:
                    print(f"[COMM] Error callback perfiles: {e}")

        # 5b. Batería del pad: "[BAT] Nivel: 82%" y "[BAT] ADC raw: 1200 mV -> real: 3600 mV"
        elif linea.startswith("[BAT]"):
            pct = re.search(r"Nivel:\s*(\d+)\s*%", linea)
            mv = re.search(r"real:\s*(\d+)\s*mV", linea)
            if (pct or mv) and self.on_battery:
                try:
                    self.on_battery(int(pct.group(1)) if pct else None,
                                    int(mv.group(1)) if mv else None)
                except Exception as e:
                    print(f"[COMM] Error callback bateria: {e}")

        # 6. Cambio de perfil desde la pantalla física
        elif linea.startswith("CMD:PROFILE_CHANGED:"):
            parts = linea.split(":")
            if len(parts) >= 3 and self.on_profile_changed:
                self.on_profile_changed(parts[2], parts[3] if len(parts) > 3 else "")

    # --------------------------------------------------------------------------
    # TRANSMISIÓN HACIA ESP32 (UNIFICADA USB / BLE)
    # --------------------------------------------------------------------------
    def enviar_trama(self, trama, etiqueta=None):
        if not trama.endswith("\n"):
            trama += "\n"

        # Se apunta la etiqueta para avisar si no llega el ACK
        if etiqueta and self.connected:
            self.acks_pendientes[etiqueta] = time.time()

        if self.mode == "BLE":
            if self.ble_connected and self.ble_loop and self.ble_rx_char:
                try:
                    # Se envia por trozos para no pasar el MTU ni truncar la trama
                    for i in range(0, len(trama), TROZO_BLE_SEGURO):
                        trozo = trama[i:i + TROZO_BLE_SEGURO]
                        asyncio.run_coroutine_threadsafe(
                            self._async_ble_write(trozo),
                            self.ble_loop
                        )
                    print(f"[BLE -> ESP32] {repr(trama)}")
                except Exception as e:
                    print(f"[BLE] Error al enviar trama: {e}")
            else:
                print(f"[BLE (Desconectado) -> ESP32] {repr(trama)}")
        else:
            if self.serial_connected and self.ser and self.ser.is_open:
                try:
                    self.ser.write(trama.encode("utf-8"))
                    print(f"[USB -> ESP32] {repr(trama)}")
                except Exception as e:
                    print(f"[USB] Error al enviar: {e}")
            else:
                print(f"[USB (Simulado) -> ESP32] {repr(trama)}")

    def enviar_perfil(self, perfil_id, mapeo_botones, nombre_perfil=""):
        """
        Envia la trama estandarizada:
        PERFIL:<id_slot>:<nombre>:<B1_macro>:<B1_modo>,<B2_macro>:<B2_modo>,...
        """
        def format_btn(btn_key):
            btn_data = mapeo_botones.get(btn_key, {"macro": "", "mode": "ONCE"})
            # El firmware guarda la macro en char[64]: se corta a 63 caracteres
            macro = btn_data.get("macro", "").strip().upper()[:63]
            mode = btn_data.get("mode", "ONCE").strip().upper()
            return f"{macro}:{mode}"

        b1 = format_btn("B1")
        b2 = format_btn("B2")
        b3 = format_btn("B3")
        b4 = format_btn("B4")
        b5 = format_btn("B5")

        slot = slot_perfil(perfil_id)
        # El firmware guarda el nombre en char[20]: 19 caracteres + fin de cadena
        nombre = (nombre_perfil.strip() if nombre_perfil else f"Perfil {slot}")[:19]
        trama = f"PERFIL:{slot}:{nombre}:{b1},{b2},{b3},{b4},{b5}"
        self.enviar_trama(trama, etiqueta="PERFIL")

    def enviar_todos_los_perfiles(self, perfiles_dict, perfil_activo=None):
        """Sincroniza todos los perfiles de la app con la memoria Flash del ESP32"""
        for p_key, p_val in perfiles_dict.items():
            self.enviar_perfil(p_key, p_val.get("botones", {}), p_val.get("nombre", ""))
            time.sleep(0.05)
        if perfil_activo:
            self.enviar_trama(f"SET_PROFILE:{slot_perfil(perfil_activo)}", etiqueta="SET_PROFILE")

    def enviar_web_buttons(self, lista_web):
        urls = []
        labels = []
        for i in range(4):
            if i < len(lista_web):
                lbl = (lista_web[i].get("label") or f"W{i+1}").strip().upper()[:4]
                url = (lista_web[i].get("url") or "https://google.com").strip()
            else:
                lbl = f"W{i+1}"
                url = "https://google.com"
            labels.append(lbl)
            urls.append(url)

        self.enviar_trama(f"URLS:{','.join(urls)}", etiqueta="URLS")
        self.enviar_trama(f"WEBLABELS:{','.join(labels)}", etiqueta="WEBLABELS")

    def enviar_metricas(self, cpu_percent, ram_percent, batt_per):
        trama = f"SYS:{int(cpu_percent)},{int(ram_percent)},{int(batt_per)}"
        self.enviar_trama(trama)

    def enviar_hora(self, hora_str):
        trama = f"TIME:{hora_str}"
        self.enviar_trama(trama)