"""
Revisa el entorno del proyecto MacroPad32 e instala lo que falte.

Comprueba dos cosas:
  1. Paquetes de Python que usa la app de escritorio (App/).
  2. Arduino CLI, el core esp32 y las librerias del firmware (Macropad/).

Uso:
    verificar_entorno.bat              (revisa y pregunta antes de instalar)
    verificar_entorno.bat --instalar   (revisa e instala sin preguntar)
    verificar_entorno.bat --solo-ver   (revisa y no toca nada)

Codigo de salida: 0 si todo esta listo, 1 si falta algo.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys

# Sin ventanas negras al lanzar arduino-cli o pip desde la consola.
SIN_VENTANA = 0x08000000 if os.name == "nt" else 0


# ---------------------------------------------------------------------------
# Lo que necesita la app de escritorio
# ---------------------------------------------------------------------------
# (paquete de pip, modulo que se debe poder importar)
MODULOS = [
    ("pillow", "PIL.Image"),
    ("pillow", "PIL.ImageTk"),
    ("psutil", "psutil"),
    ("pyserial", "serial"),
    ("pyserial", "serial.tools.list_ports"),
    ("pycaw", "pycaw.pycaw"),
    ("comtypes", "comtypes"),
    ("screen-brightness-control", "screen_brightness_control"),
    ("winrt-runtime", "winrt.system"),
    ("winrt-Windows.Devices.Enumeration", "winrt.windows.devices.enumeration"),
    ("winrt-Windows.Devices.Bluetooth", "winrt.windows.devices.bluetooth"),
    (
        "winrt-Windows.Devices.Bluetooth.Advertisement",
        "winrt.windows.devices.bluetooth.advertisement",
    ),
    (
        "winrt-Windows.Devices.Bluetooth.GenericAttributeProfile",
        "winrt.windows.devices.bluetooth.genericattributeprofile",
    ),
    ("winrt-Windows.Foundation", "winrt.windows.foundation"),
    ("winrt-Windows.Foundation.Collections", "winrt.windows.foundation.collections"),
    ("winrt-Windows.Storage.Streams", "winrt.windows.storage.streams"),
]

# tkinter viene con Python; si falta hay que reinstalar Python con "tcl/tk".
MODULOS_INCLUIDOS = [("Python (tkinter)", "tkinter")]


# ---------------------------------------------------------------------------
# Lo que necesita el firmware
# ---------------------------------------------------------------------------
CORE_ID = "esp32:esp32"
CORE_VERSION = "3.3.12"
URL_PLACAS = "https://espressif.github.io/arduino-esp32/package_esp32_index.json"

# (nombre en arduino-cli, version). lvgl DEBE ser 8.3.11 y LovyanGFX 1.2.32.
LIBRERIAS = [
    ("lvgl", "8.3.11"),
    ("LovyanGFX", "1.2.32"),
    ("NimBLE-Arduino", "2.6.1"),
    ("ESP32 NIMBLE Keyboard", "2.0.1"),
]


def ejecutar(cmd):
    """Corre un comando y devuelve (codigo, salida)."""
    try:
        r = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=SIN_VENTANA,
        )
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except FileNotFoundError:
        return 127, "no encontrado: " + " ".join(cmd)


def modulo_ok(nombre_modulo):
    try:
        __import__(nombre_modulo)
        return True
    except Exception:
        return False


def revisar_python():
    """Devuelve la lista de paquetes de pip que faltan."""
    print("PYTHON")
    print("  interprete: " + sys.executable)
    print("  version:    " + sys.version.split()[0])

    for etiqueta, modulo in MODULOS_INCLUIDOS:
        if modulo_ok(modulo):
            print("  [OK]    " + etiqueta)
        else:
            print("  [FALTA] " + etiqueta + "  (se instala con Python, no con pip)")

    faltan = []
    revisados = set()
    for paquete, modulo in MODULOS:
        if paquete in revisados:
            continue
        revisados.add(paquete)
        if modulo_ok(modulo):
            print("  [OK]    " + paquete)
        else:
            print("  [FALTA] " + paquete)
            faltan.append(paquete)
    return faltan


RUTAS_CLI = [
    r"C:\Program Files\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe",
    r"C:\Program Files (x86)\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe",
    os.path.expandvars(
        r"%LOCALAPPDATA%\Programs\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe"
    ),
    os.path.expandvars(r"%LOCALAPPDATA%\Arduino15\staging\arduino-cli.exe"),
    r"C:\Program Files\Arduino\arduino-cli.exe",
]


def buscar_arduino_cli():
    propio = os.environ.get("ARDUINO_CLI")
    if propio and os.path.isfile(propio):
        return propio
    for ruta in RUTAS_CLI:
        if os.path.isfile(ruta):
            return ruta
    en_path = shutil.which("arduino-cli")
    if en_path:
        return en_path
    return None


def revisar_arduino():
    """Devuelve (cli, lista de comandos de instalacion que faltan)."""
    print("")
    print("ARDUINO")

    cli = buscar_arduino_cli()
    if not cli:
        print("  [FALTA] arduino-cli")
        print("          Instala Arduino IDE 2 y abrela una vez:")
        print("          https://www.arduino.cc/en/software")
        print("          Si ya la tienes, define ARDUINO_CLI con la ruta al .exe")
        return None, []

    print("  [OK]    arduino-cli: " + cli)
    codigo, salida = ejecutar([cli, "version"])
    if codigo == 0:
        print("          " + salida.strip().splitlines()[0])

    pendientes = []

    # Core esp32
    codigo, salida = ejecutar([cli, "core", "list"])
    version_core = None
    for linea in salida.splitlines():
        partes = linea.split()
        if len(partes) >= 2 and partes[0] == CORE_ID:
            version_core = partes[1]
            break
    if version_core is None:
        print("  [FALTA] core " + CORE_ID + " " + CORE_VERSION)
        pendientes.append(["core"])
    elif version_core != CORE_VERSION:
        print("  [AVISO] core " + CORE_ID + " " + version_core + ", se uso " + CORE_VERSION)
    else:
        print("  [OK]    core " + CORE_ID + " " + version_core)

    # Librerias
    codigo, salida = ejecutar([cli, "lib", "list", "--format", "json"])
    instaladas = {}
    if codigo == 0:
        try:
            datos = json.loads(salida[salida.find("{") :])
            for item in datos.get("installed_libraries", []):
                lib = item.get("library", {})
                instaladas[lib.get("name", "").lower()] = lib.get("version", "")
        except Exception:
            instaladas = {}

    for nombre, version in LIBRERIAS:
        tiene = instaladas.get(nombre.lower())
        if tiene is None:
            print("  [FALTA] " + nombre + " " + version)
            pendientes.append(["lib", nombre, version])
        elif tiene != version:
            print("  [AVISO] " + nombre + " " + tiene + ", se uso " + version)
        else:
            print("  [OK]    " + nombre + " " + tiene)

    return cli, pendientes


def instalar_python(faltan):
    print("")
    print("Instalando paquetes de Python...")
    codigo, salida = ejecutar([sys.executable, "-m", "pip", "--version"])
    if codigo != 0:
        print("  pip no responde. Probando ensurepip...")
        ejecutar([sys.executable, "-m", "ensurepip", "--upgrade"])
    cmd = [sys.executable, "-m", "pip", "install", "--upgrade"] + faltan
    print("  " + " ".join(cmd))
    codigo, salida = ejecutar(cmd)
    print(salida.strip()[-2000:])
    return codigo == 0


def instalar_arduino(cli, pendientes):
    print("")
    print("Instalando piezas de Arduino...")
    todo_ok = True
    necesita_core = any(p[0] == "core" for p in pendientes)
    if necesita_core:
        ejecutar([cli, "config", "add", "board_manager.additional_urls", URL_PLACAS])
        ejecutar([cli, "core", "update-index"])
        cmd = [cli, "core", "install", CORE_ID + "@" + CORE_VERSION]
        print("  " + " ".join(cmd))
        codigo, salida = ejecutar(cmd)
        print(salida.strip()[-1500:])
        todo_ok = todo_ok and codigo == 0
    for p in pendientes:
        if p[0] != "lib":
            continue
        cmd = [cli, "lib", "install", p[1] + "@" + p[2]]
        print("  " + " ".join(cmd))
        codigo, salida = ejecutar(cmd)
        print(salida.strip()[-1500:])
        todo_ok = todo_ok and codigo == 0
    return todo_ok


def preguntar():
    try:
        respuesta = input("\nInstalar lo que falta ahora? [S/n]: ").strip().lower()
    except EOFError:
        return False
    return respuesta in ("", "s", "si", "sí", "y", "yes")


def main():
    parser = argparse.ArgumentParser(description="Revisa e instala el entorno de MacroPad32.")
    parser.add_argument("--instalar", action="store_true", help="instala sin preguntar")
    parser.add_argument("--solo-ver", action="store_true", help="solo revisa, no instala")
    args = parser.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(errors="replace")
        except Exception:
            pass

    print("MacroPad32 - revision del entorno")
    print("=" * 46)
    faltan_py = revisar_python()
    cli, pendientes_ard = revisar_arduino()

    total = len(faltan_py) + len(pendientes_ard) + (0 if cli else 1)
    print("")
    if total == 0:
        print("Todo listo. Puedes correr la app y compilar el firmware.")
        return 0

    print("Falta(n) " + str(total) + " cosa(s).")
    if args.solo_ver:
        return 1

    if not args.instalar and not preguntar():
        print("No se instalo nada. Usa --instalar cuando quieras hacerlo.")
        return 1

    ok = True
    if faltan_py:
        ok = instalar_python(faltan_py) and ok
    if cli and pendientes_ard:
        ok = instalar_arduino(cli, pendientes_ard) and ok

    print("")
    if not ok:
        print("Algo fallo. Revisa el mensaje de arriba y vuelve a ejecutar el script.")
        return 1

    print("Instalacion terminada. Reviso otra vez...")
    print("=" * 46)
    faltan_py = revisar_python()
    cli, pendientes_ard = revisar_arduino()
    if not faltan_py and not pendientes_ard and cli:
        print("")
        print("Todo listo. Puedes correr la app y compilar el firmware.")
        return 0
    print("")
    print("Todavia falta algo. Cierra y abre la consola y vuelve a intentar.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
