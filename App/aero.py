# -*- coding: utf-8 -*-
"""Dibujo Frutiger Aero para la app: degradados, vidrio, botones gel y burbujas.

Todo se renderiza con Pillow a 2x y se reduce con LANCZOS para suavizar bordes
y texto. Las funciones devuelven imagenes RGBA listas para un Canvas de Tk.
"""

import math
import os
import random

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

ESC = 2  # supersampling
DIR_FUENTES = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
PAD_SOMBRA = 14
PAD_CAMPO = 6

# Paleta Frutiger Aero
TEXTO = "#083347"
TEXTO_SUAVE = "#2F7C93"
BORDE_CELESTE = (72, 188, 238)

TONOS = {
    "azul": ("#0C94E0", "#52D0FF", "#FFFFFF"),
    "turquesa": ("#12B2A8", "#4FE7DA", "#FFFFFF"),
    "lima": ("#6FC518", "#C6F556", "#0B3A10"),
    "ambar": ("#DE9B06", "#FFD95E", "#432C02"),
    "claro": ("#DCF3FF", "#FFFFFF", TEXTO),
    "gris": ("#DCE9F1", "#F7FCFF", "#5C7A8A"),
}

_FUENTES = {}


def fuente(px, negrita=False):
    clave = (px, negrita)
    if clave in _FUENTES:
        return _FUENTES[clave]
    nombres = ["segoeuib.ttf", "seguisb.ttf"] if negrita else ["segoeui.ttf"]
    f = ImageFont.load_default()
    for nombre in nombres:
        ruta = os.path.join(DIR_FUENTES, nombre)
        if os.path.exists(ruta):
            try:
                f = ImageFont.truetype(ruta, int(px * ESC))
                break
            except Exception:
                pass
    _FUENTES[clave] = f
    return f


def _hex(color):
    if isinstance(color, tuple):
        return tuple(color[:3])
    c = color.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _mezcla(a, b, t):
    t = max(0.0, min(1.0, t))
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def _aclarar(color, k):
    return _mezcla(color, (255, 255, 255), k)


def _oscurecer(color, k):
    return _mezcla(color, (2, 32, 48), k)


def _mascara(w, h, radio):
    m = Image.new("L", (w, h), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, w - 1, h - 1], radius=radio, fill=255)
    return m


def _reducir(img):
    return img.resize((max(1, img.width // ESC), max(1, img.height // ESC)), Image.LANCZOS)


def gradiente(w, h, paradas):
    """Degradado vertical multi-parada. paradas = [(pos, '#RRGGBB'), ...]"""
    paradas = [(p, _hex(c)) for p, c in paradas]
    img = Image.new("RGB", (max(1, w), max(1, h)))
    d = ImageDraw.Draw(img)
    for y in range(h):
        t = y / max(1, h - 1)
        if t <= paradas[0][0]:
            color = paradas[0][1]
        elif t >= paradas[-1][0]:
            color = paradas[-1][1]
        else:
            color = paradas[-1][1]
            for i in range(len(paradas) - 1):
                p0, c0 = paradas[i]
                p1, c1 = paradas[i + 1]
                if p0 <= t <= p1:
                    color = _mezcla(c0, c1, (t - p0) / max(1e-6, p1 - p0))
                    break
        d.line([(0, y), (w, y)], fill=color)
    return img


def _halo(diametro, color, alfa):
    """Circulo radial: opaco al centro, transparente en el borde."""
    g = Image.radial_gradient("L").resize((diametro, diametro), Image.BICUBIC)
    a = g.point(lambda v: int(alfa * (1 - v / 255.0)))
    capa = Image.new("RGBA", (diametro, diametro), tuple(color) + (0,))
    capa.putalpha(a)
    return capa


def _burbuja(diametro, alfa=150):
    """Gota translucida con anillo y reflejo especular blanco."""
    d = diametro * ESC
    capa = Image.new("RGBA", (d, d), (255, 255, 255, 0))
    dr = ImageDraw.Draw(capa)
    dr.ellipse([1, 1, d - 2, d - 2], fill=(255, 255, 255, int(alfa * 0.18)))
    dr.ellipse([1, 1, d - 2, d - 2], outline=(255, 255, 255, alfa), width=max(1, ESC))
    # reflejo especular arriba a la izquierda
    r = d * 0.22
    dr.ellipse([d * 0.20, d * 0.16, d * 0.20 + r, d * 0.16 + r * 0.75],
               fill=(255, 255, 255, min(255, alfa + 80)))
    # rebote de luz abajo
    dr.arc([d * 0.22, d * 0.34, d * 0.78, d * 0.92], start=40, end=140,
           fill=(255, 255, 255, int(alfa * 0.55)), width=max(1, ESC))
    return _reducir(capa)


def fondo_atmosfera(w, h):
    """Cielo, luz solar, ondas de agua, bokeh y gotas."""
    base = gradiente(w, h, [
        (0.00, "#7FD3F7"),
        (0.28, "#9CE8FF"),
        (0.55, "#5FD6F2"),
        (0.78, "#84EED4"),
        (1.00, "#AFF5E6"),
    ]).convert("RGBA")

    # luz solar calida en la esquina superior izquierda
    sol = _halo(int(w * 0.92), (255, 255, 255), 150)
    base.alpha_composite(sol, (-int(w * 0.38), -int(w * 0.50)))
    calido = _halo(int(w * 0.58), (255, 246, 214), 85)
    base.alpha_composite(calido, (-int(w * 0.22), -int(w * 0.32)))

    # ondas de agua / aurora
    rnd = random.Random(11)
    ondas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    dw = ImageDraw.Draw(ondas)
    for i, color in enumerate([(255, 255, 255), (140, 255, 240), (255, 255, 255), (110, 220, 255)]):
        amp = 26 + i * 12
        fase = rnd.uniform(0, 6)
        base_y = h * (0.30 + 0.16 * i)
        puntos = []
        for x in range(0, w + 12, 12):
            y = base_y + amp * math.sin(x / (170 + 40 * i) + fase)
            puntos.append((x, y))
        poligono = puntos + [(w, h), (0, h)]
        dw.polygon(poligono, fill=color + (46,))
    ondas = ondas.filter(ImageFilter.GaussianBlur(18))
    base.alpha_composite(ondas)

    # bokeh luminoso
    bokeh = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    for _ in range(16):
        r = rnd.randint(26, 92)
        x = rnd.randint(-r, w)
        y = rnd.randint(-r, int(h * 0.85))
        bokeh.alpha_composite(_halo(r * 2, (255, 255, 255), rnd.randint(26, 68)), (x - r, y - r))
    base.alpha_composite(bokeh)

    # gotas y burbujas con reflejo especular
    for _ in range(11):
        d = rnd.randint(16, 54)
        img = _burbuja(d, rnd.randint(70, 130))
        x = rnd.randint(10, w - d - 10)
        y = rnd.randint(10, h - d - 10)
        base.alpha_composite(img, (x, y))

    # destello diagonal de luz
    brillo = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    db = ImageDraw.Draw(brillo)
    db.polygon([(0, 0), (int(w * 0.34), 0), (0, int(h * 0.52))], fill=(255, 255, 255, 60))
    base.alpha_composite(brillo.filter(ImageFilter.GaussianBlur(26)))
    return base


def panel_glass(fondo, x, y, w, h, radio=16, alfa=0.74):
    """Panel de vidrio con desenfoque real del fondo.

    Devuelve (imagen, pad). La imagen se dibuja en (x - pad, y - pad).
    """
    A = ESC
    pad = PAD_SOMBRA
    W, H = (w + 2 * pad) * A, (h + 2 * pad) * A
    lienzo = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    # sombra exterior (nunca dentro del panel)
    sombra = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(sombra).rounded_rectangle(
        [pad * A, pad * A + 4 * A, (pad + w) * A, (pad + h) * A + 4 * A],
        radius=radio * A, fill=(5, 46, 70, 80))
    sombra = sombra.filter(ImageFilter.GaussianBlur(6 * A))
    recorte = Image.new("L", (W, H), 255)
    ImageDraw.Draw(recorte).rounded_rectangle(
        [pad * A, pad * A, (pad + w) * A, (pad + h) * A], radius=radio * A, fill=0)
    sombra.putalpha(Image.composite(sombra.getchannel("A"), Image.new("L", (W, H), 0), recorte))
    lienzo.alpha_composite(sombra)

    # fondo desenfocado + velo blanco
    caja = (max(0, x), max(0, y), min(fondo.width, x + w), min(fondo.height, y + h))
    zona = fondo.crop(caja).convert("RGBA").resize((w * A, h * A), Image.BICUBIC)
    zona = zona.filter(ImageFilter.GaussianBlur(9 * A))
    velo = Image.new("RGBA", (w * A, h * A), (245, 252, 255, int(255 * alfa)))
    vidrio = Image.alpha_composite(zona, velo)
    vidrio.putalpha(_mascara(w * A, h * A, radio * A))
    lienzo.alpha_composite(vidrio, (pad * A, pad * A))

    # brillo superior (gel)
    alto_brillo = max(2, int(h * A * 0.48))
    canal = Image.new("L", (w * A, alto_brillo), 0)
    dc = ImageDraw.Draw(canal)
    for yy in range(alto_brillo):
        valor = int(150 * (1 - yy / max(1, alto_brillo - 1)) ** 1.4)
        dc.line([(0, yy), (w * A, yy)], fill=valor)
    canal = Image.composite(canal, Image.new("L", canal.size, 0),
                            _mascara(w * A, alto_brillo, radio * A))
    gel = Image.new("RGBA", (w * A, alto_brillo), (255, 255, 255, 255))
    gel.putalpha(canal)
    lienzo.alpha_composite(gel, (pad * A, pad * A))

    # borde biselado de dos capas
    d = ImageDraw.Draw(lienzo)
    d.rounded_rectangle([pad * A, pad * A, (pad + w) * A, (pad + h) * A],
                        radius=radio * A, outline=BORDE_CELESTE + (205,), width=max(1, A))
    d.rounded_rectangle([pad * A + A, pad * A + A, (pad + w) * A - A, (pad + h) * A - A],
                        radius=max(2, radio * A - A), outline=(255, 255, 255, 225), width=max(1, A // 2))
    return _reducir(lienzo), pad


def campo(w, h, radio=9, enfocado=False):
    """Campo de texto casi blanco con borde cristalino. Devuelve (img, pad)."""
    A = ESC
    pad = PAD_CAMPO
    W, H = (w + 2 * pad) * A, (h + 2 * pad) * A
    lienzo = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    if enfocado:
        halo = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(halo).rounded_rectangle(
            [pad * A - A, pad * A - A, (pad + w) * A + A, (pad + h) * A + A],
            radius=radio * A, outline=(0, 168, 232, 190), width=3 * A)
        lienzo.alpha_composite(halo.filter(ImageFilter.GaussianBlur(3 * A)))

    cuerpo = gradiente(w * A, h * A, [(0.0, "#FFFFFF"), (1.0, "#F2FBFF")]).convert("RGBA")
    cuerpo.alpha_composite(Image.new("RGBA", (w * A, h * A), (250, 254, 255, 240)))
    cuerpo.putalpha(_mascara(w * A, h * A, radio * A))
    lienzo.alpha_composite(cuerpo, (pad * A, pad * A))

    d = ImageDraw.Draw(lienzo)
    color = (0, 168, 232, 255) if enfocado else (140, 214, 240, 235)
    d.rounded_rectangle([pad * A, pad * A, (pad + w) * A, (pad + h) * A],
                        radius=radio * A, outline=color, width=max(1, A))
    d.rounded_rectangle([pad * A + A, pad * A + A, (pad + w) * A - A, (pad + h) * A - A],
                        radius=max(2, radio * A - A), outline=(255, 255, 255, 170),
                        width=max(1, A // 2))
    return _reducir(lienzo), pad


def boton(w, h, tono="azul", estado="normal", radio=None):
    """Placa tipo pildora con degradado, gel superior y borde."""
    A = ESC
    radio = h // 2 if radio is None else radio
    arriba, abajo, _ = TONOS.get(tono, TONOS["azul"])
    a, b = _hex(arriba), _hex(abajo)
    if estado == "hover":
        a, b = _aclarar(a, 0.16), _aclarar(b, 0.12)
    elif estado == "activo":
        a, b = _oscurecer(a, 0.18), _oscurecer(b, 0.12)
    elif estado == "disabled":
        a, b = (200, 224, 238), (236, 248, 255)

    W, H = w * A, h * A
    lienzo = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    sombra = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(sombra).rounded_rectangle([A, 2 * A, W - A, H - 1],
                                             radius=radio * A, fill=(7, 56, 82, 105))
    lienzo.alpha_composite(sombra.filter(ImageFilter.GaussianBlur(2.4 * A)))

    placa = gradiente(W, H, [(0.0, a), (0.50, _mezcla(a, b, 0.5)), (1.0, b)]).convert("RGBA")
    if estado == "disabled":
        placa = gradiente(W, H, [(0.0, a), (1.0, b)]).convert("RGBA")
    placa.putalpha(_mascara(W, H, radio * A))
    lienzo.alpha_composite(placa)

    # gel: reflejo curvo en la mitad superior
    alto = max(2, int(H * 0.52))
    canal = Image.new("L", (W, alto), 0)
    dg = ImageDraw.Draw(canal)
    for yy in range(alto):
        valor = int(210 * (1 - yy / max(1, alto - 1)) ** 1.8)
        dg.line([(0, yy), (W, yy)], fill=valor)
    canal = Image.composite(canal, Image.new("L", canal.size, 0), _mascara(W, alto, radio * A))
    gel = Image.new("RGBA", (W, alto), (255, 255, 255, 255))
    gel.putalpha(canal)
    if estado != "disabled":
        lienzo.alpha_composite(gel)

    d = ImageDraw.Draw(lienzo)
    borde = _oscurecer(a, 0.35) + (235,) if estado != "disabled" else (150, 185, 205, 200)
    d.rounded_rectangle([0, 0, W - 1, H - 1], radius=radio * A, outline=borde, width=max(1, A))
    d.rounded_rectangle([A, A, W - A - 1, H - A - 1], radius=max(2, radio * A - A),
                        outline=(255, 255, 255, 120 if estado == "disabled" else 175),
                        width=max(1, A // 2))
    # rebote de luz inferior
    d.arc([2 * A, H - int(H * 0.42), W - 2 * A, H - A], start=20, end=160,
          fill=(255, 255, 255, 110), width=max(1, A))
    return _reducir(lienzo)


def burbuja(diametro, alfa=150):
    return _burbuja(diametro, alfa)


def punto(color, diametro=10):
    """Punto luminoso con halo, para el estado de conexion."""
    A = ESC
    d = diametro * A
    lienzo = Image.new("RGBA", (d * 2, d * 2), (0, 0, 0, 0))
    lienzo.alpha_composite(_halo(d * 2, _hex(color), 150))
    ImageDraw.Draw(lienzo).ellipse([d // 2, d // 2, d // 2 + d, d // 2 + d], fill=_hex(color) + (255,))
    return _reducir(lienzo)
