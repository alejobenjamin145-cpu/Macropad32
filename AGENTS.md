# AGENTS.md — MacroPad ESP32-S3 (Waveshare 1.47" Touch LCD)

Este archivo proporciona todo el contexto técnico, arquitectura, lecciones aprendidas y estado actual del proyecto para cualquier agente de IA o desarrollador que continúe el desarrollo.

---

## 1. Visión General del Proyecto
Dispositivo MacroPad programable de 5 teclas mecánicas con interfaz gráfica en pantalla táctil IPS, conectividad dual (USB HID nativo y BLE HID / Serial), gestión de energía para batería Li-Po de 1200 mAh, apagado por software en Deep Sleep con reactivación por hardware, y sincronización con app de escritorio en Python.

---

## 2. Hardware y Pinout (Crítico)

### Placa Base
- **Módulo:** Waveshare ESP32-S3-Touch-LCD-1.47 (172×320 píxeles).
- **SoC:** ESP32-S3 (Xtensa dual-core LX7 @ 240 MHz, 16MB Flash, 8MB OPI PSRAM).

### Pines de Pantalla (JD9853 / LovyanGFX SPI)
- `LCD_CLK`: GPIO 38
- `LCD_DIN`: GPIO 39
- `LCD_DC`: GPIO 45
- `LCD_CS`: GPIO 21
- `LCD_RST`: GPIO 40
- `LCD_BL` (Backlight PWM): GPIO 46 (frecuencia 12 kHz)
- Rotación utilizada: `lcd.setRotation(2)`

### Pines del Táctil Capacitivo (AXS5106L I2C)
- `SDA`: GPIO 42
- `SCL`: GPIO 41
- `RST`: GPIO 47
- `INT`: GPIO 48
- **Nota técnica:** GPIO 48 **NO** pertenece al dominio RTC del ESP32-S3, por lo que **no puede usarse como fuente de wake-up de Deep Sleep** mediante `ext1`/`ext0`.

### Switches Físicos (5 botones mecánicos)
- **SW1:** GPIO 1
- **SW2:** GPIO 2
- **SW3:** GPIO 3
- **SW4:** GPIO 4
- **SW5:** GPIO 5
- **Conexión:** Pulsador entre GPIO y GND.
- Modo en setup: `INPUT_PULLUP`.
- **Importante:** Todos (GPIO 1 a 5) son pines RTC, aptos para `esp_sleep_enable_ext1_wakeup()`.

### Batería y Alimentación (ETA6098)
- Conector de batería: Conector dedicado de 2 pines (MX1.25) conectado a la línea `VBAT` (nunca a VBUS).
- Chip de carga/Power Path: ETA6098 automático.
- **Monitoreo ADC de Batería:**
  - Pin: **GPIO 12** (`PIN_BAT_ADC`).
  - Divisor de tensión integrado en el esquemático oficial de Waveshare:
    - $R_{up} = 200\text{ k}\Omega$ (R19)
    - $R_{down} = 100\text{ k}\Omega$ (R21) con capacitor C22 ($100\text{ nF}$).
  - **Factor de multiplicación real:** $\times 3$ (NO $\times 2$).
  - Fórmula: `uint32_t mv_real = analogReadMilliVolts(12) * 3;`
  - Rango de operación Li-Po:
    - 4200 mV = 100%
    - 3500 mV = 10% (umbral de corte para apagado seguro)

---

## 3. Entorno de Compilación y Configuración (Arduino IDE)

### Parámetros de Placa (ESP32S3 Dev Module)
- **USB CDC On Boot:** `"Enabled"`
- **CPU Frequency:** `"240MHz (WiFi)"`
- **Core Debug Level:** `"None"`
- **USB DFU On Boot:** `"Disabled"`
- **Flash Mode:** `"QIO 80MHz"`
- **Flash Size:** `"16MB (128Mb)"`
- **Partition Scheme:** `"16M Flash (3MB APP/9.9MB FATFS)"`
- **PSRAM:** `"OPI PSRAM"`
- **Upload Mode:** `"USB-OTG CDC (TinyUSB)"`
- **USB Mode:** `"USB-OTG (TinyUSB)"`

**FQBN para CLI:**
```powershell
esp32:esp32:esp32s3:CDCOnBoot=cdc,PSRAM=opi,FlashSize=16M,PartitionScheme=app3M_fat9M_16MB
```

**Comando para compilar por CLI:**
```powershell
arduino-cli compile --fqbn "esp32:esp32:esp32s3:CDCOnBoot=cdc,PSRAM=opi,FlashSize=16M,PartitionScheme=app3M_fat9M_16MB" --build-path "<carpeta temporal vacia>" Macropad
```

### Revisar e instalar el entorno
`verificar_entorno.bat` (doble clic) revisa los paquetes de Python de la app y el entorno de Arduino: `arduino-cli`, el core `esp32:esp32` y las librerias del firmware. Si falta algo, ofrece instalarlo. Acepta `--solo-ver` para revisar sin tocar nada y `--instalar` para instalar sin preguntar. Versiones fijadas en `verificar_entorno.py`: lvgl 8.3.11, LovyanGFX 1.2.32, NimBLE-Arduino 2.6.1, ESP32 NIMBLE Keyboard 2.0.1 y core esp32 3.3.12.

### Nombres de Carpetas (Importante)
- El repositorio se llama `Macropad32`.
- El sketch está en `Macropad/Macropad.ino`, con un nombre distinto al del repositorio.
- Arduino exige que la carpeta y el `.ino` tengan el mismo nombre. Si se renombra el sketch, renombrar también la carpeta.
- La carpeta `build/`, los binarios y los temporales de compilación están en `.gitignore`. No se suben al repositorio.

---

## 4. Arquitectura de Software

### Estructura del Firmware (`Macropad/Macropad.ino`)
1. **Librerías principales:**
   - `LovyanGFX.hpp`: Driver display JD9853.
   - `lvgl.h`: Motor de interfaz (v8.3.11).
   - `esp_lcd_touch_axs5106l.h`: Driver oficial táctil Waveshare.
   - `USB.h`, `USBHIDKeyboard.h`, `USBHIDConsumerControl.h`: HID nativo.
   - `BleKeyboard.h`, `NimBLEDevice.h`: Bluetooth LE HID + Nordic UART Service.
   - `Preferences.h`: Almacenamiento no volátil (NVS) de 4 perfiles con 5 botones.
2. **UI:** Creada con SquareLine Studio (`ui_init()`).
   - Barra de batería: `uic_BarPadBat`.
   - Botón de apagado en UI: Evento `BtnApagado_clicked()` en `src/ui/ui_events.c` que invoca `apagarMacroPad()`.
3. **Protocolo Serial (USB / BLE UART NUS):**
   - UUID Servicio UART: `6E400001-B5A3-F393-E0A9-E50E24DCCA9E`
   - UUID RX: `6E400002-B5A3-F393-E0A9-E50E24DCCA9E`
   - UUID TX: `6E400003-B5A3-F393-E0A9-E50E24DCCA9E`
   - Comandos soportados: `PERFIL:<slot>:<nombre>:<b1>,<b2>,<b3>,<b4>,<b5>`, `GET_PROFILES`, `SET_PROFILE:<idx>`, `WEBLABELS:<l1>,<l2>,<l3>,<l4>`.

### 4.1 Protocolo ACK / ERR
El pad confirma las tramas criticas. Cada trama termina en `\n`.

- **ACK del pad:** `ACK:<ETIQUETA>` (por ejemplo `ACK:PERFIL`). Significa que la trama llego y se aplico.
- **ERR del pad:** `ERR:<ETIQUETA>:<detalle>` (por ejemplo `ERR:SET_PROFILE:slot invalido: 9`). Significa que la trama llego pero no se pudo aplicar.
- **Etiquetas con ACK:** `PERFIL`, `URLS`, `WEBLABELS`, `SET_PROFILE`, `GET_PROFILES`.
- **Sin ACK:** las tramas `SYS` y `TIME`. No se confirman para no cargar el enlace.
- **App (`App/comm.py`):** `enviar_trama(trama, etiqueta=...)` anota la etiqueta y la hora de envio en `acks_pendientes`. `procesar_linea()` borra la etiqueta al recibir `ACK:` o `ERR:`. Un hilo (`_vigilar_acks`) avisa por `on_ack` si pasan `ACK_TIMEOUT_S = 2.0` segundos sin respuesta.

### 4.2 Envio por trozos de 20 bytes (BLE)
El ESP32 junta los trozos hasta recibir el salto de linea.

- **Constante:** `TROZO_BLE_SEGURO = 20` en `App/comm.py`.
- **Motivo:** 20 bytes caben en el MTU minimo de BLE (23). Asi la trama no se trunca, aunque el MTU negociado sea chico.
- **Envio:** `enviar_trama()` corta la trama en trozos de 20 bytes y los escribe en orden con `WRITE_WITHOUT_RESPONSE`. Solo despues del ultimo trozo se procesa la trama completa.
- **Firmware:** `NimBLEDevice::setMTU(247)` se llama **despues** de `bleKeyboard.begin()` para negociar un MTU grande. Si se llama antes, el host NimBLE todavia no esta inicializado, el mutex del host no existe y el ESP reinicia en bucle. El troceo de la app no depende de este valor.
- **USB:** no se trocea. Se escribe la trama completa en el puerto serie.

---

## 5. Lecciones Aprendidas y Bugs Resueltos (¡Muy Importante!)

1. **Crash / Panic en Deep Sleep (`Reset reason: 4 PANIC`):**
   - **Causa:** Llamar a `bleKeyboard.end()` o `NimBLEDevice::deinit(true)` antes de entrar en Deep Sleep corrompe el heap/stack y genera Guru Meditation Error.
   - **Solución:** Solo detener el advertising (`NimBLEDevice::getAdvertising()->stop()`). No desinicializar BLE; Deep Sleep apaga todo el silicio por hardware.
2. **Divisor de Batería:**
   - La placa tiene $200\text{ k}\Omega / 100\text{ k}\Omega$, por lo que la lectura ADC debe multiplicarse por **3**. Usar $\times 2$ provoca que la batería mida por debajo de 3.5V y el equipo entre en apagado prematuro inmediatamente.
3. **Despertar Inmediato de Deep Sleep:**
   - Los switches deben tener los pull-ups en el dominio RTC habilitados antes de llamar a `esp_sleep_enable_ext1_wakeup()`:
     ```cpp
     rtc_gpio_init(pin);
     rtc_gpio_set_direction(pin, RTC_GPIO_MODE_INPUT_ONLY);
     rtc_gpio_pullup_en(pin);
     rtc_gpio_pulldown_dis(pin);
     ```
   - No dejar los pines flotantes (deben estar los switches soldados o con resistencias a VCC).
   - Constante de wakeup: `ESP_EXT1_WAKEUP_ANY_LOW`.
4. **Desconexión USB Serial en Boot:**
   - El USB CDC del ESP32-S3 requiere ~2 a 2.5 segundos tras el arranque para re-enumerar en el host PC. Se añadió un delay de espera para no perder logs de boot (`esp_reset_reason()`).
5. **Teclas multimedia de la pantalla duplicadas o saltadas:**
   - **Causa:** `ejecutarAccionMedia()` mandaba la tecla por HID y ademas enviaba `CMD:MEDIA:<accion>` a la app. La app repetia la tecla (play/pausa se anulaba y next/prev saltaba dos pistas).
   - **Solucion:** `ejecutarAccionMedia()` solo manda la tecla por HID y deja un log serie (`[MEDIA] ...`). La app no repite las teclas del pad; `CMD:MEDIA:` queda solo para macros que lo usen.
6. **Error `No se ha llamado a CoInitialize` al cambiar el volumen:**
   - **Causa:** `pycaw` usa COM. El hilo que lee el puerto serie no inicializa COM.
   - **Solucion:** `App/comm.py` llama a `_asegurar_com()` (que ejecuta `comtypes.CoInitialize()` una vez por hilo) dentro de `set_windows_volume()` y `set_pc_brightness()`.
   - **Dependencias (Python 3.12 y 3.14):** `pyserial`, `pycaw`, `comtypes`, `screen-brightness-control`, y los paquetes `winrt-*` para BLE.

---

## 6. App de Escritorio (Python)
- **Archivos:** `App/Appad.py` (aplicación principal), `App/aero.py` (dibujo Frutiger Aero con Pillow), `App/comm.py` (capa de enlace serie/BLE) y `App/config.json`.
- **Interfaz:** Tkinter con un Canvas de 1000x690. Los paneles de vidrio, botones gel, campos y burbujas se dibujan con Pillow a 2x y se reducen con LANCZOS. Depende de `pillow`, `psutil` y `pyserial`.
- **Ventana:** tamano fijo de 1026x746 centrado (la pantalla de desarrollo es de 1366x768).
- Configuración guardada en `config.json`.
- Maneja 4 perfiles con soporte completo de 5 botones (`B1` a `B5`).
- **Al conectar** la app pide `GET_PROFILES`. Si el pad y `config.json` no coinciden, pregunta si se usan los perfiles del pad (se respalda `config.json` antes de pisarlo) o si se envian los de la app. Si el pad no contesta en 3 s, se envian los de la app.
- **Bateria del pad:** la app lee las lineas `[BAT] Nivel: N%` y muestra `PAD N%` arriba a la derecha de la tarjeta de bateria del PC.
- **Plantillas:** el selector `PLANTILLA` del panel de switches llena los 5 botones de una vez (Gaming, OBS Studio, VS Code, Photoshop, Excel, Navegador, Media). No guarda sola; falta pulsar Guardar.
- **Monitor:** el boton `VER ACTIVIDAD DEL PAD` abre una ventana con las lineas que manda el pad (teclas, bateria, ACK/ERR).
- **Reloj:** `TIME` se envia solo cuando cambia el minuto.
- **Nombre de perfil:** maximo 19 caracteres (el firmware usa `char nombre[20]`). La app lo valida y `enviar_perfil()` lo corta igual.
- **Macro:** maximo 63 caracteres (el firmware usa `char macro[64]`). `enviar_perfil()` corta igual.
- **Secuencias:** una macro puede ser `SEC:CTRL+C|CTRL+V`. El pad ejecuta cada paso con una pausa de `SEC_PAUSA_MS = 120` ms. Cada paso se valida como una macro normal, en la app (`validar_macro`) y en el firmware (`macroValida`). La app limpia cada paso con `sanitizar_macro` (prefijo `SEC:`).

### 6.0 Ideas anotadas para despues (no implementadas)
- **Toque corto / doble toque / mantener en cada switch:** daria 3 macros por switch (15 en total). Cuesta temporizadores y campos nuevos en `BotonConfig`, y cambiar el protocolo `PERFIL:`.
- **Soporte de teclado en Windows para el grabador:** el grabador actual captura combinaciones simultaneas (CTRL+C) pero no secuencias. Las secuencias (`SEC:`) se escriben a mano por ahora.

### 6.1 Pantalla del pad: brillo y apagado automatico
- **Brillo en NVS:** `ajustarBrilloPad()` guarda el valor en la clave `brillo` de NVS 1.5 s despues del ultimo cambio (para no gastar Flash con cada movimiento del slider). `setup()` lo lee con `cargarBrilloNVS()`, lo aplica y mueve `uic_SliderBrilloPad`.
- **Apagado por inactividad:** `PANTALLA_TIMEOUT_MS = 60000` (60 s) en `Macropad.ino`. El valor real vive en `timeoutPantallaMs`, para que un slider lo pueda cambiar despues.
- **Despertar:** tocar la pantalla (el primer toque no activa ningun boton) o pulsar SW1-SW5 (`despertarPantalla()`).
- **No confundir** con el apagado total: `apagarMacroPad()` sigue siendo Deep Sleep por boton o bateria critica.
