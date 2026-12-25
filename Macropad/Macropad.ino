/*
 * =====================================================================
 *  PROYECTO: MacroPad ESP32-S3 Touch LCD 1.47" (Waveshare)
 *  GUI: LVGL v8.3.11  (SquareLine Studio) 
 *  Display: 1.47" IPS LCD (JD9853 via SPI con LovyanGFX)
 *  Touch: Capacitivo AXS5106L via I2C (Driver oficial Waveshare)
 * =====================================================================
 */

#include <Arduino.h>
#include "soc/soc.h"
#include "soc/rtc_cntl_reg.h"
#define LGFX_USE_V1
#include <LovyanGFX.hpp>
#include <lvgl.h> 
#include <Preferences.h>
#include <Wire.h>
#include "esp_lcd_touch_axs5106l.h"
#include "src/ui/ui.h"

// Librerías nativas USB HID para ESP32-S3
#include "USB.h"
#include "USBHIDKeyboard.h"
#include "USBHIDConsumerControl.h"

// Librería Bluetooth Low Energy (NimBLE)
// USBHIDKeyboard.h ya define las constantes KEY_* y el tipo KeyReport.
// Con esta macro la librería BLE no las repite y no hay choque de nombres.
#define NIMBLE_KEYBOARD_SKIP_KEY_CONSTANTS
#include <NimBleKeyboard.h>   // teclado BLE para NimBLE-Arduino 2.x (API igual a BleKeyboard)
#include <NimBLEDevice.h>

// Deep Sleep y ADC de Batería
#include "esp_sleep.h"
#include "driver/rtc_io.h"

// --- Configuración Batería LiPo ---
#define PIN_BAT_ADC      12     // GPIO 12 = BAT_ADC (divisor 200k/100k → ×3)
#define BAT_V_MAX_MV   4200     // 100% — 4.20V
#define BAT_V_MIN_MV   3500     // 10%  — 3.50V (umbral de apagado)
#define BAT_UPDATE_MS  30000    // Intervalo de actualización: 30 segundos

// --- Apagado automatico de pantalla por inactividad ---
#define BRILLO_DEFECTO        100      // 0 a 100
#define PANTALLA_TIMEOUT_MS   60000UL  // 60 s sin actividad
// El tiempo vive en 'timeoutPantallaMs' para que un slider lo pueda cambiar despues.

USBHIDKeyboard Keyboard;
USBHIDConsumerControl ConsumerControl;
BleKeyboard bleKeyboard("MacroPad32-BLE", "Waveshare", 100);
Preferences prefs;

// UUIDs del Servicio Serial BLE (Nordic UART Service)
#define UART_SERVICE_UUID           "6E400001-B5A3-F393-E0A9-E50E24DCCA9E"
#define UART_RX_CHARACTERISTIC_UUID "6E400002-B5A3-F393-E0A9-E50E24DCCA9E"
#define UART_TX_CHARACTERISTIC_UUID "6E400003-B5A3-F393-E0A9-E50E24DCCA9E"

NimBLECharacteristic* pTxCharacteristic = nullptr;
String bleRxBuffer = "";

// Variables de batería
static unsigned long ultimaLecturaBat = 0;
static int porcentajeBateria = 100;

// Variables de pantalla y brillo
static int brilloPad = BRILLO_DEFECTO;
static unsigned long timeoutPantallaMs = PANTALLA_TIMEOUT_MS;
static unsigned long ultimaActividadPantalla = 0;
static bool pantallaApagada = false;
static bool brilloGuardarPendiente = false;
static unsigned long brilloGuardarMs = 0;

void procesarTramaSerie(String trama);
extern "C" void apagarMacroPad();

// API que usan los archivos C de la UI (src/ui).
// Se declara con enlace C para que coincida con las definiciones extern "C".
extern "C" void cambiarPerfil(int delta);
extern "C" void ajustarBrilloPad(int valor);
extern "C" void enviarComandoPC(const char* comando, int valor);
extern "C" void ejecutarAccionMedia(const char* comando);
extern "C" void ejecutarAccionWeb(int index);
extern "C" void iniciarSincronizacionBLE();

class BleUartCallbacks : public NimBLECharacteristicCallbacks {
    void onWrite(NimBLECharacteristic* pCharacteristic, NimBLEConnInfo& connInfo) override {
        std::string rxData = pCharacteristic->getValue();
        if (rxData.length() > 0) {
            for (size_t i = 0; i < rxData.length(); i++) {
                char c = rxData[i];
                if (c == '\n' || c == '\r') {
                    if (bleRxBuffer.length() > 0) {
                        procesarTramaSerie(bleRxBuffer);
                        bleRxBuffer = "";
                    }
                } else {
                    bleRxBuffer += c;
                }
            }
        }
    }
};

void enviarTramaPC(const String& trama) {
    Serial.println(trama);
    if (pTxCharacteristic != nullptr && bleKeyboard.isConnected()) {
        String msg = trama.endsWith("\n") ? trama : (trama + "\n");
        pTxCharacteristic->setValue((uint8_t*)msg.c_str(), msg.length());
        pTxCharacteristic->notify();
    }
}

// ACK: el pad confirma que la trama llego y se proceso.
void enviarAck(const char* etiqueta) {
    enviarTramaPC(String("ACK:") + etiqueta);
}

// ERR: el pad avisa que la trama no se pudo aplicar.
void enviarError(const char* etiqueta, const String& detalle) {
    enviarTramaPC(String("ERR:") + etiqueta + ":" + detalle);
}

// =============================================================================
// 1. CONFIGURACIÓN DE PINES (Fácilmente modificables)
// =============================================================================
#define PIN_SW1  6
#define PIN_SW2  4
#define PIN_SW3  2
#define PIN_SW4  1
#define PIN_SW5  3  // Pin asignado al switch 5 (modificable según tu cableado)

// Pines I2C del Táctil AXS5106L
#define TOUCH_I2C_SDA  42
#define TOUCH_I2C_SCL  41
#define TOUCH_RST      47
#define TOUCH_INT      48

// =============================================================================
// 2. CONFIGURACIÓN DEL DISPLAY (LovyanGFX)
//    Placa: Waveshare ESP32-S3-Touch-LCD-1.47
// =============================================================================
class LGFX : public lgfx::LGFX_Device {
    lgfx::Panel_JD9853 _panel_instance;
    lgfx::Bus_SPI _bus_instance;
    lgfx::Light_PWM _light_instance;

public:
    LGFX() {
        // Bus SPI del Display
        {
            auto cfg = _bus_instance.config();
            cfg.spi_host = SPI2_HOST;
            cfg.spi_mode = 0;
            cfg.freq_write = 40000000; // 40 MHz SPI para máxima fluidez
            cfg.pin_sclk = 38;         // LCD_CLK
            cfg.pin_mosi = 39;         // LCD_DIN
            cfg.pin_miso = -1;
            cfg.pin_dc   = 45;         // LCD_DC
            _bus_instance.config(cfg);
            _panel_instance.setBus(&_bus_instance);
        }

        // Panel LCD JD9853 / ST7789 (172 x 320)
        {
            auto cfg = _panel_instance.config();
            cfg.pin_cs = 21;           // LCD_CS
            cfg.pin_rst = 40;          // LCD_RST
            cfg.panel_width = 172;
            cfg.panel_height = 320;
            cfg.offset_x = 34;         // Offset para 172x320 en panel de 240
            cfg.offset_y = 0;
            cfg.offset_rotation = 3;
            cfg.rgb_order = true;       // Orden de color RGB
            cfg.invert = false;          // Paneles IPS requieren inversion activa
            cfg.bus_shared = false;
            _panel_instance.config(cfg);
        }

        // Retroiluminación (Backlight con PWM)
        {
            auto cfg = _light_instance.config();
            cfg.pin_bl = 46;           // LCD_BL
            cfg.freq = 12000;
            cfg.pwm_channel = 7;
            _light_instance.config(cfg);
            _panel_instance.setLight(&_light_instance);
        }

        setPanel(&_panel_instance);
    }
};

LGFX lcd;

// =============================================================================
// 3. ESTRUCTURAS DE DATOS PARA PERFILES Y BOTONES
// =============================================================================
struct BotonConfig {
    char macro[64];   // Combinación o secuencia (ej: "CTRL+C", "SEC:CTRL+C|CTRL+V", "MUTE")
    char modo[8];     // "ONCE" o "LOOP"
};

struct Perfil {
    char nombre[20];
    BotonConfig botones[5]; // 5 switches mecánicos
};

#define MAX_PERFILES 4
Perfil listaPerfiles[MAX_PERFILES];
int totalPerfiles = MAX_PERFILES;
int perfilActualIdx = 0;

// Lista de URLs y Etiquetas de 4 caracteres para la pantalla ScreenWeb
char urlsWeb[4][64] = {
    "https://youtube.com",
    "https://github.com",
    "https://twitch.tv",
    "https://web.whatsapp.com"
};

char titulosWeb[4][8] = {
    "YOUT",
    "GITH",
    "TWIT",
    "WAPP"
};

// =============================================================================
// 4. INTÉRPRETE DINÁMICO UNIVERSAL DE MACROS
// =============================================================================
// --- Transporte HID único: USB o BLE, nunca los dos a la vez ---
#define HID_USB 0
#define HID_BLE 1

// Elige un solo destino para las teclas:
// 1) Si el PC abrió el puerto USB (DTR activo), usa USB.
// 2) Si no hay USB pero sí BLE conectado, usa BLE.
// 3) Sin ningún enlace BLE, usa USB (es la única salida posible).
int transporteHIDActivo() {
    if ((bool)Serial) return HID_USB;
    if (bleKeyboard.isConnected()) return HID_BLE;
    return HID_USB;
}

void hidEscribir(int transporte, uint8_t tecla) {
    if (transporte == HID_BLE) bleKeyboard.write(tecla);
    else Keyboard.write(tecla);
}

void hidPulsar(int transporte, uint8_t tecla) {
    if (transporte == HID_BLE) bleKeyboard.press(tecla);
    else Keyboard.press(tecla);
}

void hidSoltarTodo(int transporte) {
    if (transporte == HID_BLE) bleKeyboard.releaseAll();
    else Keyboard.releaseAll();
}

void hidMedia(int transporte, uint16_t codigoUSB, const MediaKeyReport& codigoBLE) {
    if (transporte == HID_BLE) {
        bleKeyboard.write(codigoBLE);
    } else {
        ConsumerControl.press(codigoUSB);
        ConsumerControl.release();
    }
}

// Pausa entre los pasos de una secuencia "SEC:..."
#define SEC_PAUSA_MS 120

// --- Resolucion de nombres de tecla a codigos HID USB ---
uint8_t resolverTecla(const String& nombre) {
    String t = nombre;
    t.trim();
    t.toUpperCase();
    if (t.length() == 0) return 0;

    if (t.startsWith("F") && t.length() >= 2 && isdigit(t[1])) {
        int fNum = t.substring(1).toInt();
        if (fNum >= 1 && fNum <= 12)  return KEY_F1 + (fNum - 1);
        if (fNum >= 13 && fNum <= 24) return KEY_F13 + (fNum - 13);
        return 0;
    }

    if (t == "ESC" || t == "ESCAPE")                   return KEY_ESC;
    if (t == "ENTER" || t == "RETURN")                 return KEY_RETURN;
    if (t == "TAB")                                    return KEY_TAB;
    if (t == "SPACE" || t == "ESPACIO")                return (uint8_t)' ';
    if (t == "BACKSPACE" || t == "BORRAR")             return KEY_BACKSPACE;
    if (t == "DELETE" || t == "DEL" || t == "SUPR")    return KEY_DELETE;
    if (t == "INSERT" || t == "INS")                   return KEY_INSERT;
    if (t == "HOME" || t == "INICIO")                  return KEY_HOME;
    if (t == "END" || t == "FIN")                      return KEY_END;
    if (t == "PAGEUP" || t == "PGUP" || t == "REPAG")  return KEY_PAGE_UP;
    if (t == "PAGEDOWN" || t == "PGDN" || t == "AVPAG") return KEY_PAGE_DOWN;
    if (t == "UP" || t == "ARRIBA")                    return KEY_UP_ARROW;
    if (t == "DOWN" || t == "ABAJO")                   return KEY_DOWN_ARROW;
    if (t == "LEFT" || t == "IZQUIERDA")               return KEY_LEFT_ARROW;
    if (t == "RIGHT" || t == "DERECHA")                return KEY_RIGHT_ARROW;
    if (t == "CAPSLOCK" || t == "BLOQMAYUS")           return KEY_CAPS_LOCK;
    if (t == "MENU" || t == "APP")                     return KEY_MENU;
    if (t == "WIN" || t == "GUI" || t == "SUPER" || t == "META") return KEY_LEFT_GUI;

    if (t.length() == 1) {
        char c = t[0];
        if (c >= 'A' && c <= 'Z') c = (char)tolower(c);
        return (uint8_t)c;
    }
    return 0;
}

bool esModificador(const String& t) {
    return t == "CTRL" || t == "CONTROL" || t == "SHIFT" || t == "ALT" ||
           t == "WIN" || t == "GUI" || t == "SUPER" || t == "META";
}

uint8_t codigoModificador(const String& t) {
    if (t == "CTRL" || t == "CONTROL") return KEY_LEFT_CTRL;
    if (t == "SHIFT")                   return KEY_LEFT_SHIFT;
    if (t == "ALT")                     return KEY_LEFT_ALT;
    return KEY_LEFT_GUI; // WIN / GUI / SUPER / META
}

// Devuelve true si la macro se puede ejecutar. Si no, 'motivo' dice por que.
bool macroValida(const char* macro, String& motivo) {
    String m = String(macro == nullptr ? "" : macro);
    m.trim();
    m.toUpperCase();
    motivo = "";
    if (m.length() == 0) return true; // sin accion asignada

    // Secuencia: "SEC:CTRL+C|CTRL+V" = una accion despues de otra
    if (m.startsWith("SEC:")) {
        String resto = m.substring(4);
        if (resto.length() == 0) {
            motivo = "secuencia vacia";
            return false;
        }
        int inicio = 0;
        int paso = 0;
        while (true) {
            int barra = resto.indexOf('|', inicio);
            String parte = (barra == -1) ? resto.substring(inicio) : resto.substring(inicio, barra);
            parte.trim();
            paso++;
            if (parte.length() == 0) {
                motivo = "paso vacio";
                return false;
            }
            String motivoPaso;
            if (!macroValida(parte.c_str(), motivoPaso)) {
                motivo = "paso " + String(paso) + " (" + parte + "): " + motivoPaso;
                return false;
            }
            if (barra == -1) break;
            inicio = barra + 1;
        }
        return true;
    }

    // Multimedia
    if (m == "PLAY" || m == "PLAY_PAUSE" || m == "MUTE" || m == "VOL" ||
        m == "VOL+" || m == "VOL-" || m == "NEXT" || m == "PREV") {
        return true;
    }

    // Combinacion con '+'
    if (m.indexOf('+') != -1) {
        String partes[8];
        int n = 0;
        int start = 0;
        while (n < 8) {
            int pos = m.indexOf('+', start);
            partes[n++] = (pos == -1) ? m.substring(start) : m.substring(start, pos);
            if (pos == -1) break;
            start = pos + 1;
        }
        if (n < 2) {
            motivo = "combinacion incompleta";
            return false;
        }
        for (int i = 0; i < n - 1; i++) {
            if (!esModificador(partes[i])) {
                motivo = "solo una tecla final despues de los modificadores";
                return false;
            }
        }
        if (resolverTecla(partes[n - 1]) == 0) {
            motivo = "tecla desconocida: " + partes[n - 1];
            return false;
        }
        return true;
    }

    if (resolverTecla(m) == 0) {
        motivo = "tecla desconocida: " + m;
        return false;
    }
    return true;
}

void ejecutarMacroGenerica(const char* macro) {
    if (!macro || strlen(macro) == 0) return;

    String m = String(macro);
    m.trim();
    m.toUpperCase();

    // --- 0. SECUENCIA: "SEC:CTRL+C|CTRL+V" ---
    if (m.startsWith("SEC:")) {
        String resto = m.substring(4);
        int inicio = 0;
        while (true) {
            int barra = resto.indexOf('|', inicio);
            String parte = (barra == -1) ? resto.substring(inicio) : resto.substring(inicio, barra);
            parte.trim();
            if (parte.length() > 0) {
                ejecutarMacroGenerica(parte.c_str());
                delay(SEC_PAUSA_MS);
            }
            if (barra == -1) break;
            inicio = barra + 1;
        }
        return;
    }

    const int hid = transporteHIDActivo();

    // --- 1. COMANDOS MULTIMEDIA NATIVOS ---
    if (m == "PLAY" || m == "PLAY_PAUSE") {
        hidMedia(hid, CONSUMER_CONTROL_PLAY_PAUSE, KEY_MEDIA_PLAY_PAUSE);
        return;
    }
    if (m == "MUTE") {
        hidMedia(hid, CONSUMER_CONTROL_MUTE, KEY_MEDIA_MUTE);
        return;
    }
    if (m == "VOL+" || m == "VOL" || m == "VOLUME_UP") { // "VOL" sin signo = subir volumen
        hidMedia(hid, CONSUMER_CONTROL_VOLUME_INCREMENT, KEY_MEDIA_VOLUME_UP);
        return;
    }
    if (m == "VOL-" || m == "VOLUME_DECREMENT") {
        hidMedia(hid, CONSUMER_CONTROL_VOLUME_DECREMENT, KEY_MEDIA_VOLUME_DOWN);
        return;
    }
    if (m == "NEXT") {
        hidMedia(hid, CONSUMER_CONTROL_SCAN_NEXT, KEY_MEDIA_NEXT_TRACK);
        return;
    }
    if (m == "PREV") {
        hidMedia(hid, CONSUMER_CONTROL_SCAN_PREVIOUS, KEY_MEDIA_PREVIOUS_TRACK);
        return;
    }

    // --- 2. TECLAS VIRTUALES F1 A F24 ---
    if (m.startsWith("F") && m.length() >= 2 && isdigit(m[1])) {
        int fNum = m.substring(1).toInt();
        uint8_t k = 0;
        if (fNum >= 1 && fNum <= 12) k = KEY_F1 + (fNum - 1);
        else if (fNum >= 13 && fNum <= 24) k = KEY_F13 + (fNum - 13);
        if (k != 0) {
            hidEscribir(hid, k);
            return;
        }
    }

    // --- 3. COMBINACIONES COMPUESTAS CON MODIFICADORES (ej: CTRL+SHIFT+A, ALT+F4) ---
    if (m.indexOf('+') != -1) {
        String partes[8];
        int n = 0;
        int start = 0;
        while (n < 8) {
            int pos = m.indexOf('+', start);
            partes[n++] = (pos == -1) ? m.substring(start) : m.substring(start, pos);
            if (pos == -1) break;
            start = pos + 1;
        }

        // Pulsar los modificadores: todas las partes menos la ultima
        for (int i = 0; i < n - 1; i++) {
            if (esModificador(partes[i])) hidPulsar(hid, codigoModificador(partes[i]));
        }

        uint8_t k = resolverTecla(partes[n - 1]);
        if (k != 0) {
            hidPulsar(hid, k);
        } else {
            Serial.printf("[MACRO] Tecla final desconocida en '%s'\n", m.c_str());
        }

        delay(30);
        hidSoltarTodo(hid);
    } 
    // --- 4. TECLA SIMPLE DIRECTA (ej: "A", "ENTER", "ESC") ---
    else {
        uint8_t k = resolverTecla(m);
        if (k != 0) {
            hidEscribir(hid, k);
        } else {
            Serial.printf("[MACRO] Tecla desconocida: '%s'\n", m.c_str());
        }
    }
}

// =============================================================================
// 5. GESTOR DE MEMORIA NVS (Preferences.h)
// =============================================================================
void cargarPerfilesPorDefecto() {
    strncpy(listaPerfiles[0].nombre, "Gaming", sizeof(listaPerfiles[0].nombre));
    listaPerfiles[0].botones[0] = {"MUTE", "ONCE"};
    listaPerfiles[0].botones[1] = {"F13",  "ONCE"};
    listaPerfiles[0].botones[2] = {"F14",  "ONCE"};
    listaPerfiles[0].botones[3] = {"F15",  "ONCE"};
    listaPerfiles[0].botones[4] = {"F16",  "ONCE"};

    strncpy(listaPerfiles[1].nombre, "Trabajo", sizeof(listaPerfiles[1].nombre));
    listaPerfiles[1].botones[0] = {"CTRL+C", "ONCE"};
    listaPerfiles[1].botones[1] = {"CTRL+V", "ONCE"};
    listaPerfiles[1].botones[2] = {"CTRL+S", "ONCE"};
    listaPerfiles[1].botones[3] = {"CTRL+Z", "ONCE"};
    listaPerfiles[1].botones[4] = {"CTRL+Y", "ONCE"};

    strncpy(listaPerfiles[2].nombre, "Media", sizeof(listaPerfiles[2].nombre));
    listaPerfiles[2].botones[0] = {"PLAY", "ONCE"};
    listaPerfiles[2].botones[1] = {"MUTE", "ONCE"};
    listaPerfiles[2].botones[2] = {"VOL+", "LOOP"};
    listaPerfiles[2].botones[3] = {"VOL-", "LOOP"};
    listaPerfiles[2].botones[4] = {"NEXT", "ONCE"};

    strncpy(listaPerfiles[3].nombre, "Streaming", sizeof(listaPerfiles[3].nombre));
    listaPerfiles[3].botones[0] = {"F13",  "ONCE"};
    listaPerfiles[3].botones[1] = {"F14",  "ONCE"};
    listaPerfiles[3].botones[2] = {"F15",  "ONCE"};
    listaPerfiles[3].botones[3] = {"MUTE", "ONCE"};
    listaPerfiles[3].botones[4] = {"F16",  "ONCE"};
}

void guardarPerfilesNVS() {
    prefs.begin("macropad", false);
    prefs.putInt("perfil_idx", perfilActualIdx);
    prefs.putBytes("perfiles", listaPerfiles, sizeof(listaPerfiles));
    prefs.putBytes("urls_web", urlsWeb, sizeof(urlsWeb));
    prefs.putBytes("titulos_web", titulosWeb, sizeof(titulosWeb));
    prefs.end();
    Serial.println("[NVS] Perfiles, URLs y Etiquetas guardados en Flash.");
}

void cargarPerfilesNVS() {
    prefs.begin("macropad", true);

    if (prefs.isKey("perfiles")) {
        perfilActualIdx = prefs.getInt("perfil_idx", 0);
        size_t len = prefs.getBytes("perfiles", listaPerfiles, sizeof(listaPerfiles));
        if (len != sizeof(listaPerfiles)) {
            prefs.end();
            Serial.println("[NVS] Estructura actualizada (5 botones). Inicializando defaults...");
            cargarPerfilesPorDefecto();
            guardarPerfilesNVS();
            return;
        }
        if (prefs.isKey("urls_web")) {
            prefs.getBytes("urls_web", urlsWeb, sizeof(urlsWeb));
        }
        if (prefs.isKey("titulos_web")) {
            prefs.getBytes("titulos_web", titulosWeb, sizeof(titulosWeb));
        }
        prefs.end();
        Serial.println("[NVS] Datos cargados exitosamente desde Flash.");
    } else {
        prefs.end();
        Serial.println("[NVS] Memoria NVS vacía. Inicializando valores por defecto...");
        cargarPerfilesPorDefecto();
        guardarPerfilesNVS();
    }
}

// =============================================================================
// 6. BUFFERS Y DRIVERS DE LVGL
// =============================================================================
static const uint32_t screenWidth  = 320;
static const uint32_t screenHeight = 172;
static lv_disp_draw_buf_t draw_buf;
static lv_color_t buf[screenWidth * 10];

void my_disp_flush(lv_disp_drv_t *disp, const lv_area_t *area, lv_color_t *color_p) {
    uint32_t w = (area->x2 - area->x1 + 1);
    uint32_t h = (area->y2 - area->y1 + 1);
    lcd.pushImageDMA(area->x1, area->y1, w, h, (const uint16_t *)&color_p->full);
    lv_disp_flush_ready(disp);
}

void my_touchpad_read(lv_indev_drv_t *indev_driver, lv_indev_data_t *data) {
    touch_data_t touch_data;
    bsp_touch_read();
   bool touched = bsp_touch_get_coordinates(&touch_data);

    if (touched && touch_data.touch_num > 0) {
        // Tocar despierta la pantalla, pero ese primer toque no activa un boton
        if (pantallaApagada) {
            despertarPantalla();
            data->state = LV_INDEV_STATE_REL;
            return;
        }
        ultimaActividadPantalla = millis();
        data->point.x = touch_data.coords[0].x;
        data->point.y = touch_data.coords[0].y;
        data->state = LV_INDEV_STATE_PR;
    } else {
        data->state = LV_INDEV_STATE_REL;
    }
}

// =============================================================================
// 7. FUNCIONES DE CONTROL DE INTERFAZ Y PERFILES
// =============================================================================
void actualizarTextoPerfilUI() {
    if (uic_TxtPerf != NULL) {
        animacionbase_Animation(uic_TxtPerf, 0);
        lv_label_set_text(uic_TxtPerf, listaPerfiles[perfilActualIdx].nombre);
    }
}

void actualizarLabelsWebUI() {
    lv_obj_t* labels[4] = {ui_Label16, ui_Label18, ui_Label19, ui_Label20};
    for (int i = 0; i < 4; i++) {
        if (labels[i] != NULL) {
            lv_label_set_text(labels[i], titulosWeb[i]);
        }
    }
}

extern "C" void cambiarPerfil(int delta) {
    perfilActualIdx += delta;
    if (perfilActualIdx >= totalPerfiles) {
        perfilActualIdx = 0;
    } else if (perfilActualIdx < 0) {
        perfilActualIdx = totalPerfiles - 1;
    }

    actualizarTextoPerfilUI();

    prefs.begin("macropad", false);
    prefs.putInt("perfil_idx", perfilActualIdx);
    prefs.end();

    char buf[64];
    snprintf(buf, sizeof(buf), "CMD:PROFILE_CHANGED:%d:%s", perfilActualIdx + 1, listaPerfiles[perfilActualIdx].nombre);
    enviarTramaPC(String(buf));
}

// Guarda el brillo en NVS (una escritura, no en cada movimiento del slider)
void guardarBrilloNVS() {
    prefs.begin("macropad", false);
    prefs.putInt("brillo", brilloPad);
    prefs.end();
    brilloGuardarPendiente = false;
    Serial.printf("[NVS] Brillo %d%% guardado.\n", brilloPad);
}

int cargarBrilloNVS() {
    prefs.begin("macropad", true);
    int valor = prefs.getInt("brillo", BRILLO_DEFECTO);
    prefs.end();
    return constrain(valor, 0, 100);
}

// Espera 1.5 s sin cambios antes de escribir la Flash
void procesarGuardadoBrillo() {
    if (!brilloGuardarPendiente) return;
    if (millis() - brilloGuardarMs < 1500) return;
    guardarBrilloNVS();
}

void marcarActividadPantalla() {
    ultimaActividadPantalla = millis();
}

void despertarPantalla() {
    if (!pantallaApagada) return;
    pantallaApagada = false;
    lcd.setBrightness(map(brilloPad, 0, 100, 0, 255));
    ultimaActividadPantalla = millis();
    Serial.println("[PWR] Pantalla encendida.");
}

// Apaga la retroiluminacion tras 'timeoutPantallaMs' sin actividad
void actualizarApagadoPantalla() {
    if (pantallaApagada || timeoutPantallaMs == 0) return;
    if (millis() - ultimaActividadPantalla < timeoutPantallaMs) return;
    pantallaApagada = true;
    lcd.setBrightness(0);
    Serial.println("[PWR] Pantalla apagada por inactividad. Tocar o pulsar SW1-SW5 para encender.");
}

extern "C" void ajustarBrilloPad(int valor) {
    valor = constrain(valor, 0, 100);
    brilloPad = valor;
    brilloGuardarPendiente = true;
    brilloGuardarMs = millis();
    pantallaApagada = false;
    ultimaActividadPantalla = millis();
    int brilloPWM = map(valor, 0, 100, 0, 255);
    lcd.setBrightness(brilloPWM);
    Serial.printf("CMD:PAD_BRIGHTNESS:%d\n", valor);
}

extern "C" void enviarComandoPC(const char* comando, int valor) {
    char buf[64];
    snprintf(buf, sizeof(buf), "%s:%d", comando, valor);
    enviarTramaPC(String(buf));
}

extern "C" void ejecutarAccionMedia(const char* comando) {
    // Un solo envio: la tecla multimedia sale por HID (USB o BLE).
    // Antes tambien se mandaba "CMD:MEDIA:<comando>" a la app, y la app
    // emulaba la misma tecla en el PC: la tecla se ejecutaba DOS veces.
    // En PLAY/MUTE (que alternan) el doble envio se anulaba y parecia que
    // no andaba; en NEXT/PREV saltaba dos pistas. La app no duplica.
    ejecutarMacroGenerica(comando);
    Serial.printf("[MEDIA] %s\n", comando);
}

extern "C" void ejecutarAccionWeb(int index) {
    if (index >= 0 && index < 4) {
        char buf[128];
        snprintf(buf, sizeof(buf), "CMD:OPEN_URL:%s", urlsWeb[index]);
        enviarTramaPC(String(buf));
    }
}

extern "C" void iniciarSincronizacionBLE() {
    Serial.println("[BLE] Sincronización Bluetooth presionada.");
    NimBLEAdvertising* pAdvertising = NimBLEDevice::getAdvertising();
    if (pAdvertising) {
        pAdvertising->stop();
        pAdvertising->start();
        Serial.println("[BLE] Publicidad reiniciada: MacroPad32-BLE visible para emparejar.");
    }
}

// =============================================================================
// 7b. BATERÍA LiPo Y GESTIÓN DE ENERGÍA (Deep Sleep)
// =============================================================================

// Lee el voltaje de la batería y lo convierte a porcentaje (10–100%)
int leerBateriaADC() {
    // GPIO 12 con divisor R19=200k / R21=100k → voltaje real = lectura ADC × 3
    uint32_t mv_raw = analogReadMilliVolts(PIN_BAT_ADC);
    uint32_t mv_real = mv_raw * 3;

    Serial.printf("[BAT] ADC raw: %lu mV  →  real: %lu mV\n", mv_raw, mv_real);

    if (mv_real >= BAT_V_MAX_MV) return 100;
    if (mv_real < BAT_V_MIN_MV) return 10;
    return (int)map((long)mv_real, BAT_V_MIN_MV, BAT_V_MAX_MV, 10, 100);
}

// Actualiza la barra de batería en la UI cada BAT_UPDATE_MS ms
void actualizarBateriaUI() {
    if ((millis() - ultimaLecturaBat) < BAT_UPDATE_MS) return;
    ultimaLecturaBat = millis();

    porcentajeBateria = leerBateriaADC();

    if (uic_BarPadBat != NULL) {
        lv_bar_set_value(uic_BarPadBat, porcentajeBateria, LV_ANIM_ON);
    }
    Serial.printf("[BAT] Nivel: %d%%\n", porcentajeBateria);

    // Apagado automático al llegar al umbral crítico (≤12% ≈ 3.5V)
    // Usamos 12 en vez de 10 para dar margen al ruido del ADC
    if (porcentajeBateria <= 12) {
        Serial.println("[BAT] Batería crítica. Iniciando apagado de seguridad...");
        delay(500);
        apagarMacroPad();
    }
}

// Apaga el MacroPad de forma segura y entra en Deep Sleep
// Se despierta al presionar cualquier switch SW1–SW5
extern "C" void apagarMacroPad() {
    Serial.println("[PWR] Iniciando Deep Sleep...");
    Serial.flush();

    // 1. Apagar retroiluminación
    lcd.setBrightness(0);
    Serial.println("[PWR] Backlight apagado.");
    Serial.flush();

    // 2. Detener advertising BLE (NO deinit — Deep Sleep mata todo)
    NimBLEDevice::getAdvertising()->stop();
    Serial.println("[PWR] BLE advertising detenido.");
    Serial.flush();

    // 3. Poner LCD en modo sleep
    lcd.sleep();
    Serial.println("[PWR] LCD en sleep.");
    Serial.flush();

    // 4. Inicializar GPIOs en dominio RTC con pullup fuerte
    const gpio_num_t pinesWakeup[] = {
        (gpio_num_t)PIN_SW1, (gpio_num_t)PIN_SW2, (gpio_num_t)PIN_SW3,
        (gpio_num_t)PIN_SW4, (gpio_num_t)PIN_SW5
    };

    uint64_t wakeupMask = 0;
    for (int i = 0; i < 5; i++) {
        rtc_gpio_init(pinesWakeup[i]);
        rtc_gpio_set_direction(pinesWakeup[i], RTC_GPIO_MODE_INPUT_ONLY);
        rtc_gpio_pullup_en(pinesWakeup[i]);
        rtc_gpio_pulldown_dis(pinesWakeup[i]);
        wakeupMask |= (1ULL << pinesWakeup[i]);
    }

    // Dar tiempo a que los pullups RTC estabilicen los pines
    delay(50);

    // 5. Verificar que ningún pin esté en LOW (evitar despertar inmediato)
    Serial.println("[PWR] Verificando niveles de GPIO antes de dormir:");
    for (int i = 0; i < 5; i++) {
        int nivel = rtc_gpio_get_level(pinesWakeup[i]);
        Serial.printf("[PWR] GPIO %d nivel: %s\n", pinesWakeup[i], nivel ? "HIGH" : "LOW");
        if (nivel == 0) {
            Serial.printf("[PWR] AVISO: GPIO %d está en LOW — causará despertar inmediato!\n", pinesWakeup[i]);
        }
    }
    Serial.flush();

    // 6. Configurar wakeup ext1: despertar cuando CUALQUIER pin baje a LOW
    esp_sleep_enable_ext1_wakeup(wakeupMask, ESP_EXT1_WAKEUP_ANY_LOW);

    delay(50);
    Serial.println("[PWR] Entrando en Deep Sleep. Presionar SW1-SW5 para despertar.");
    Serial.flush();
    delay(100); // Dar tiempo al USB para enviar el último mensaje
    esp_deep_sleep_start();
}

// =============================================================================
// 8. LECTURA Y EJECUCIÓN DE SWITCHES FÍSICOS
// =============================================================================
// --- Estado del modo LOOP: repetir la macro mientras el switch siga presionado ---
bool loopActivo[5] = {false, false, false, false, false};
unsigned long proximoLoop[5] = {0, 0, 0, 0, 0};
const unsigned long LOOP_RETARDO_MS   = 500; // Espera antes del primer repetido
const unsigned long LOOP_INTERVALO_MS = 120; // Tiempo entre repetidos

// Recibe el texto del modo y no la estructura: Arduino genera los prototipos
// de las funciones al inicio del archivo, donde BotonConfig aún no existe.
bool macroEnModoLoop(const char* modo) {
    return String(modo).equalsIgnoreCase("LOOP");
}

void ejecutarAccionSwitch(int switchIdx) {
    if (switchIdx < 0 || switchIdx >= 5) return;
    const BotonConfig& btn = listaPerfiles[perfilActualIdx].botones[switchIdx];

    Serial.printf("[SW%d] Perfil: %s -> Ejecutando Macro: %s (Modo: %s)\n", 
                  switchIdx + 1, listaPerfiles[perfilActualIdx].nombre, btn.macro, btn.modo);

    ejecutarMacroGenerica(btn.macro);

    // En modo LOOP se agenda el primer repetido; se detiene al soltar el switch
    if (macroEnModoLoop(btn.modo)) {
        loopActivo[switchIdx] = true;
        proximoLoop[switchIdx] = millis() + LOOP_RETARDO_MS;
    }
}

const uint8_t PINES_SWITCHES[5] = {PIN_SW1, PIN_SW2, PIN_SW3, PIN_SW4, PIN_SW5};
bool estadoBotonPrevio[5] = {HIGH, HIGH, HIGH, HIGH, HIGH};
unsigned long ultimoDebounce[5] = {0, 0, 0, 0, 0};
const unsigned long DEBOUNCE_DELAY = 50;

void verificarSwitchesFisicos() {
    for (int i = 0; i < 5; i++) {
        int lectura = digitalRead(PINES_SWITCHES[i]);

        if (lectura != estadoBotonPrevio[i]) {
            ultimoDebounce[i] = millis();
        }

        if ((millis() - ultimoDebounce[i]) > DEBOUNCE_DELAY) {
            static bool estadoConfirmado[5] = {HIGH, HIGH, HIGH, HIGH, HIGH};
            if (lectura != estadoConfirmado[i]) {
                estadoConfirmado[i] = lectura;
                if (estadoConfirmado[i] == LOW) {
                    despertarPantalla();
                    marcarActividadPantalla();
                    ejecutarAccionSwitch(i);
                }
            }
        }
        estadoBotonPrevio[i] = lectura;
    }
}

// Repite las macros en modo LOOP. Se llama en cada vuelta del loop().
// No usa delay(): la UI y el resto de tareas siguen respondiendo.
void procesarLoops() {
    for (int i = 0; i < 5; i++) {
        if (!loopActivo[i]) continue;

        if (digitalRead(PINES_SWITCHES[i]) == HIGH) { // Switch soltado
            loopActivo[i] = false;
            continue;
        }

        if ((long)(millis() - proximoLoop[i]) >= 0) {
            const BotonConfig& btn = listaPerfiles[perfilActualIdx].botones[i];
            ejecutarMacroGenerica(btn.macro);
            proximoLoop[i] = millis() + LOOP_INTERVALO_MS;
        }
    }
}

// =============================================================================
// 9. PROCESAMIENTO DE TRAMAS SERIALES DESDE PYTHON (app_restyled.py)
// =============================================================================
void procesarTramaSerie(String trama) {
    trama.trim();
    if (trama.length() == 0) return;

    // 1. Telemetría: "SYS:cpu,ram,bat"
    if (trama.startsWith("SYS:")) {
        String datos = trama.substring(4);
        int comma1 = datos.indexOf(',');
        if (comma1 != -1) {
            int cpu = datos.substring(0, comma1).toInt();
            String resto = datos.substring(comma1 + 1);
            int comma2 = resto.indexOf(',');
            int ram = (comma2 != -1) ? resto.substring(0, comma2).toInt() : resto.toInt();

            if (uic_BarCpu != NULL) lv_bar_set_value(uic_BarCpu, cpu, LV_ANIM_ON);
            if (uic_BarRam != NULL) lv_bar_set_value(uic_BarRam, ram, LV_ANIM_ON);

            if (comma2 != -1 && uic_BarPcBat != NULL) {
                int batPC = resto.substring(comma2 + 1).toInt();
                lv_bar_set_value(uic_BarPcBat, batPC, LV_ANIM_ON);
            }
        }
    }
    // 2. Reloj: "TIME:14:30"
    else if (trama.startsWith("TIME:")) {
        String hora = trama.substring(5);
        if (ui_Label6 != NULL) {
            lv_label_set_text(ui_Label6, hora.c_str());
        }
    }
    // 3. URLs Web: "URLS:https://url1,https://url2,https://url3,https://url4"
    else if (trama.startsWith("URLS:")) {
        String urlsStr = trama.substring(5);
        int start = 0;
        for (int u = 0; u < 4; u++) {
            int comma = urlsStr.indexOf(',', start);
            String urlItem = (comma != -1) ? urlsStr.substring(start, comma) : urlsStr.substring(start);
            urlItem.trim();
            strncpy(urlsWeb[u], urlItem.c_str(), sizeof(urlsWeb[u]));
            if (comma == -1) break;
            start = comma + 1;
        }
        guardarPerfilesNVS();
        Serial.println("[ESP32] 4 URLs Web actualizadas y guardadas en Flash.");
        enviarAck("URLS");
    }
    // 4. Etiquetas de Botones Web: "WEBLABELS:YOUT,GITH,TWIT,WAPP"
    else if (trama.startsWith("WEBLABELS:")) {
        String lblsStr = trama.substring(10);
        int start = 0;
        for (int u = 0; u < 4; u++) {
            int comma = lblsStr.indexOf(',', start);
            String lblItem = (comma != -1) ? lblsStr.substring(start, comma) : lblsStr.substring(start);
            lblItem.trim();
            strncpy(titulosWeb[u], lblItem.c_str(), sizeof(titulosWeb[u]));
            if (comma == -1) break;
            start = comma + 1;
        }
        guardarPerfilesNVS();
        actualizarLabelsWebUI();
        Serial.println("[ESP32] 4 Etiquetas Web actualizadas en pantalla y Flash.");
        enviarAck("WEBLABELS");
    }
    // 5. Sincronización de Perfiles desde Python:
    else if (trama.startsWith("PERFIL:")) {
        String datos = trama.substring(7);
        int firstColon = datos.indexOf(':');
        if (firstColon != -1) {
            String pId = datos.substring(0, firstColon);
            String resto = datos.substring(firstColon + 1);

            int targetIdx = -1;
            if (pId == "p1" || pId == "1" || pId.equalsIgnoreCase("Perfil 1")) targetIdx = 0;
            else if (pId == "p2" || pId == "2" || pId.equalsIgnoreCase("Perfil 2")) targetIdx = 1;
            else if (pId == "p3" || pId == "3" || pId.equalsIgnoreCase("Perfil 3")) targetIdx = 2;
            else if (pId == "p4" || pId == "4" || pId.equalsIgnoreCase("Perfil 4")) targetIdx = 3;
            else {
                for (int i = 0; i < totalPerfiles; i++) {
                    if (pId.equalsIgnoreCase(listaPerfiles[i].nombre)) {
                        targetIdx = i;
                        break;
                    }
                }
            }

            if (targetIdx >= 0 && targetIdx < totalPerfiles) {
                // Verificar si viene con nombre: PERFIL:<slot>:<nombre>:<botones>
                int secondColon = resto.indexOf(':');
                String botonesStr = resto;
                if (secondColon != -1) {
                    String nuevoNombre = resto.substring(0, secondColon);
                    nuevoNombre.trim();
                    if (nuevoNombre.length() > 0) {
                        strncpy(listaPerfiles[targetIdx].nombre, nuevoNombre.c_str(), sizeof(listaPerfiles[targetIdx].nombre));
                    }
                    botonesStr = resto.substring(secondColon + 1);
                }

                String macrosInvalidas = "";
                int start = 0;
                for (int b = 0; b < 5; b++) {
                    int comma = botonesStr.indexOf(',', start);
                    String btnItem = (comma != -1) ? botonesStr.substring(start, comma) : botonesStr.substring(start);
                    
                    int colon = btnItem.indexOf(':');
                    String macro = (colon != -1) ? btnItem.substring(0, colon) : btnItem;
                    String modo  = (colon != -1) ? btnItem.substring(colon + 1) : String("ONCE");
                    macro.trim();
                    modo.trim();
                    modo.toUpperCase();
                    if (modo != "LOOP") modo = "ONCE";

                    String motivo;
                    if (macroValida(macro.c_str(), motivo)) {
                        strncpy(listaPerfiles[targetIdx].botones[b].macro, macro.c_str(), sizeof(listaPerfiles[targetIdx].botones[b].macro));
                    } else {
                        // No se pisa la macro anterior con un valor que no se puede ejecutar
                        macrosInvalidas += String(" B") + String(b + 1) + "='" + macro + "' (" + motivo + ")";
                        Serial.printf("[ESP32] Macro rechazada B%d: '%s' -> %s\n", b + 1, macro.c_str(), motivo.c_str());
                    }
                    strncpy(listaPerfiles[targetIdx].botones[b].modo, modo.c_str(), sizeof(listaPerfiles[targetIdx].botones[b].modo));

                    if (comma == -1) break;
                    start = comma + 1;
                }

                guardarPerfilesNVS();
                if (targetIdx == perfilActualIdx) {
                    actualizarTextoPerfilUI();
                }
                Serial.printf("[ESP32] Perfil %d (%s) actualizado y guardado en Flash.\n", targetIdx + 1, listaPerfiles[targetIdx].nombre);
                if (macrosInvalidas.length() > 0) {
                    enviarError("PERFIL", "macro no valida:" + macrosInvalidas);
                } else {
                    enviarAck("PERFIL");
                }
            }
        }
    }
    // 6. Cambio de Perfil Activo desde Python:
    else if (trama.startsWith("SET_PROFILE:") || trama.startsWith("PERFIL_ACTIVO:")) {
        int colon = trama.indexOf(':');
        String val = trama.substring(colon + 1);
        val.trim();
        int targetIdx = -1;
        if (val == "p1" || val == "1" || val.equalsIgnoreCase("Perfil 1")) targetIdx = 0;
        else if (val == "p2" || val == "2" || val.equalsIgnoreCase("Perfil 2")) targetIdx = 1;
        else if (val == "p3" || val == "3" || val.equalsIgnoreCase("Perfil 3")) targetIdx = 2;
        else if (val == "p4" || val == "4" || val.equalsIgnoreCase("Perfil 4")) targetIdx = 3;
        else {
            int num = val.toInt();
            if (num >= 1 && num <= totalPerfiles) targetIdx = num - 1;
        }
        if (targetIdx >= 0 && targetIdx < totalPerfiles) {
            perfilActualIdx = targetIdx;
            guardarPerfilesNVS();
            actualizarTextoPerfilUI();
            Serial.printf("[ESP32] Perfil activo cambiado a %d: %s\n", perfilActualIdx + 1, listaPerfiles[perfilActualIdx].nombre);
            enviarAck("SET_PROFILE");
        } else {
            enviarError("SET_PROFILE", "slot invalido: " + val);
        }
    }
    // 7. Petición de Perfiles guardados en Flash hacia la PC:
    else if (trama == "GET_PROFILES" || trama == "CMD:GET_PROFILES") {
        for (int i = 0; i < totalPerfiles; i++) {
            char pBuf[512];
            snprintf(pBuf, sizeof(pBuf), "PROFILE_DATA:%d:%s:%s:%s,%s:%s,%s:%s,%s:%s,%s:%s",
                i + 1,
                listaPerfiles[i].nombre,
                listaPerfiles[i].botones[0].macro, listaPerfiles[i].botones[0].modo,
                listaPerfiles[i].botones[1].macro, listaPerfiles[i].botones[1].modo,
                listaPerfiles[i].botones[2].macro, listaPerfiles[i].botones[2].modo,
                listaPerfiles[i].botones[3].macro, listaPerfiles[i].botones[3].modo,
                listaPerfiles[i].botones[4].macro, listaPerfiles[i].botones[4].modo
            );
            enviarTramaPC(String(pBuf));
        }
        enviarTramaPC("ACTIVE_PROFILE:" + String(perfilActualIdx + 1));
        enviarAck("GET_PROFILES");
    }
}

// Lectura serie sin bloquear: guarda bytes y procesa al llegar '\n' o '\r'
static String bufferSerial = "";
const unsigned int MAX_TRAMA_SERIAL = 512;

void escucharSerialPC() {
    while (Serial.available() > 0) {
        char c = (char)Serial.read();
        if (c == '\n' || c == '\r') {
            if (bufferSerial.length() > 0) {
                procesarTramaSerie(bufferSerial);
                bufferSerial = "";
            }
        } else if (bufferSerial.length() < MAX_TRAMA_SERIAL) {
            bufferSerial += c;
        } else {
            bufferSerial = ""; // Trama demasiado larga: se descarta
        }
    }
}

// =============================================================================
// 10. SETUP & LOOP PRINCIPAL
// =============================================================================

void setup() {
    //WRITE_PERI_REG(RTC_CNTL_BROWN_OUT_REG, 0); // Desactivar detector de brownout para fuentes USB inestables
    delay(2500); // Esperar a que USB CDC se enumere en el PC (importante para ver boot messages)
    Serial.begin(115200);
    while (!Serial && millis() < 4000) { delay(10); } // Esperar que Serial esté listo

    // Diagnóstico de reinicio / wakeup
    esp_reset_reason_t resetReason = esp_reset_reason();
    esp_sleep_wakeup_cause_t wakeupCause = esp_sleep_get_wakeup_cause();
    Serial.printf("[BOOT] Reset reason: %d (%s)\n", resetReason,
        resetReason == ESP_RST_POWERON ? "POWER_ON" :
        resetReason == ESP_RST_BROWNOUT ? "BROWNOUT!" :
        resetReason == ESP_RST_DEEPSLEEP ? "DEEP_SLEEP" :
        resetReason == ESP_RST_PANIC ? "PANIC/CRASH!" :
        resetReason == ESP_RST_SW ? "SOFTWARE" : "OTRO");
    Serial.printf("[BOOT] Wakeup causa: %d (%s)\n", wakeupCause,
        wakeupCause == ESP_SLEEP_WAKEUP_UNDEFINED ? "NO_SLEEP/POWER_ON" :
        wakeupCause == ESP_SLEEP_WAKEUP_EXT1 ? "EXT1_GPIO" :
        wakeupCause == ESP_SLEEP_WAKEUP_TIMER ? "TIMER" : "OTRO");
    if (wakeupCause == ESP_SLEEP_WAKEUP_EXT1) {
        uint64_t wakeupBits = esp_sleep_get_ext1_wakeup_status();
        Serial.printf("[BOOT] EXT1 GPIO(s) que despertaron: 0x%llX\n", wakeupBits);
        for (int i = 0; i < 6; i++) {
            if (wakeupBits & (1ULL << i)) {
                Serial.printf("[BOOT]   -> GPIO %d despertó el ESP\n", i);
            }
        }
    }
    Serial.flush();
    // 1. Inicializar Display LovyanGFX y Encender Backlight INMEDIATAMENTE
    lcd.init();
    lcd.setRotation(2); // Orientación horizontal derecha (180° no-espejada)
    lcd.setBrightness(255);

    // 2. Inicializar Touch AXS5106L (Driver Oficial Waveshare vía Wire)
    Wire.begin(TOUCH_I2C_SDA, TOUCH_I2C_SCL);
    bsp_touch_init(&Wire, TOUCH_RST, TOUCH_INT, 1 /* rotacion 3 para coincidir con LCD 7 */, screenWidth, screenHeight);

    // 3. Inicializar motor LVGL y Pantalla UI
    lv_init();
    lcd.setColorDepth(16);
    lv_disp_draw_buf_init(&draw_buf, buf, NULL, screenWidth * 10);

    static lv_disp_drv_t disp_drv;
    lv_disp_drv_init(&disp_drv);
    disp_drv.hor_res = screenWidth;
    disp_drv.ver_res = screenHeight;
    disp_drv.flush_cb = my_disp_flush;
    disp_drv.draw_buf = &draw_buf;
    lv_disp_drv_register(&disp_drv);

    static lv_indev_drv_t indev_drv;
    lv_indev_drv_init(&indev_drv);
    indev_drv.type = LV_INDEV_TYPE_POINTER;
    indev_drv.read_cb = my_touchpad_read;
    lv_indev_drv_register(&indev_drv);

    // Cargar NVS y GUI
    cargarPerfilesNVS();
    ui_init();
    actualizarTextoPerfilUI();
    actualizarLabelsWebUI();

    // Brillo guardado en NVS: se aplica al arrancar y se refleja en el slider
    brilloPad = cargarBrilloNVS();
    lcd.setBrightness(map(brilloPad, 0, 100, 0, 255));
    if (uic_SliderBrilloPad != NULL) {
        lv_slider_set_value(uic_SliderBrilloPad, brilloPad, LV_ANIM_OFF);
    }
    Serial.printf("[PWR] Brillo inicial: %d%%\n", brilloPad);
    ultimaActividadPantalla = millis();

    // 4. Configurar Switches Físicos
    for (int i = 0; i < 5; i++) {
        pinMode(PINES_SWITCHES[i], INPUT_PULLUP);
    }

    // 4b. Inicializar ADC de Batería
    analogSetPinAttenuation(PIN_BAT_ADC, ADC_11db);
    ultimaLecturaBat = 0; // Forzar primera lectura en el loop
 
    // 5. Inicializar USB HID
    Keyboard.begin();
    ConsumerControl.begin();
    USB.begin();

    // 6. Inicializar Bluetooth Low Energy (HID Keyboard/Consumer + Serial UART)
    bleKeyboard.begin();
    // MTU grande: una trama larga (URLS con 4 URLs) entra en un solo paquete BLE.
    // Importante: va DESPUES de begin(). Antes, el host NimBLE no esta inicializado
    // y setMTU() falla en el mutex del host (assert) y reinicia el ESP.
    NimBLEDevice::setMTU(247);

    NimBLEServer* pServer = NimBLEDevice::getServer();
    if (pServer) {
        NimBLEService* pUartService = pServer->createService(UART_SERVICE_UUID);
        pTxCharacteristic = pUartService->createCharacteristic(
            UART_TX_CHARACTERISTIC_UUID,
            NIMBLE_PROPERTY::NOTIFY
        );

        NimBLECharacteristic* pRxCharacteristic = pUartService->createCharacteristic(
            UART_RX_CHARACTERISTIC_UUID,
            NIMBLE_PROPERTY::WRITE | NIMBLE_PROPERTY::WRITE_NR
        );
        pRxCharacteristic->setCallbacks(new BleUartCallbacks());
        pUartService->start();

        NimBLEAdvertising* pAdvertising = pServer->getAdvertising();
        pAdvertising->addServiceUUID(UART_SERVICE_UUID);
    }
    Serial.println("[BLE] Bluetooth HID y UART inicializados.");
    Serial.println(">> MacroPad ESP32-S3 Listo (Display + UI + USB + BLE) <<");
    esp_sleep_wakeup_cause_t causa = esp_sleep_get_wakeup_cause();
    Serial.printf("[BOOT] Wakeup causa: %d\n", causa); 
}

void loop() {
    lv_timer_handler();
    verificarSwitchesFisicos();
    procesarLoops();
    actualizarBateriaUI();
    escucharSerialPC();
    actualizarApagadoPantalla();
    procesarGuardadoBrillo();
    delay(5);
}
