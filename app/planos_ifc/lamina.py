# -*- coding: utf-8 -*-
"""Lámina A1 (841 × 594 mm) al estilo de las láminas de Revit de la oficina: marco, columna de rótulo a la derecha (logo,
consultor, propietario, firma, autorizador, tabla de revisiones, proyecto, contenido, número de proyecto, fecha, dibujado
y comprobado por, código de lámina grande y escala), cuadros de notas generales junto al rótulo y títulos de vista con
burbuja numerada. Salida SVG; PDF y PNG con cairosvg (el PDF de varias láminas se une con pypdf)."""

from __future__ import annotations

import base64
import io
import re
from datetime import datetime
from xml.dom.minidom import parseString
from xml.sax.saxutils import escape

from .titulos import MARCA_NUMERO

W, H = 841.0, 594.0
MX0, MY0, MX1, MY1 = 21.0, 21.0, 819.0, 573.0          # marco
RX0, RX1 = 720.0, 816.0                                 # columna del rótulo
NOTAS_W = 108.0                                         # ancho de los cuadros de notas
GAP = 10.0
FACTORES = (1.0, 0.8, 2 / 3, 0.5, 0.4, 1 / 3, 0.25, 0.2)

NOTAS_ACERO = [
    "# 1. GENERAL",
    "1.1 LOS PERFILES SE DENOMINAN DE ACUERDO AL MANUAL DE DISEÑO PARA ESTRUCTURAS DE ACERO ICHA. EN CASO CONTRARIO SE DETALLA EL PERFIL EN LOS PLANOS.",
    "1.2 EL SUMINISTRO Y COLOCACIÓN DE GROUT O MORTEROS DE NIVELACIÓN SE REALIZARÁ CONFORME A LAS ESPECIFICACIONES TÉCNICAS DEL PROYECTO.",
    "# 2. MATERIALES",
    "2.1 ESTRUCTURAS: ACERO A270ES (NCh203) O ASTM A36; PERFILES TUBULARES ASTM A500 GR.B.",
    "2.2 PERNOS DE CONEXIÓN DE ALTA RESISTENCIA ASTM A325; ANCLAJES ASTM F1554 GR.36.",
    "2.3 SOLDADURAS: ELECTRODO E70XX SEGÚN AWS A5.1.",
    "# 3. CONEXIONES",
    "3.1 SALVO INDICACIÓN CONTRARIA, LAS CONEXIONES SERÁN SOLDADAS EN TALLER Y APERNADAS EN TERRENO.",
    "3.2 LAS SOLDADURAS SE EJECUTARÁN E INSPECCIONARÁN SEGÚN AWS D1.1, POR SOLDADORES CALIFICADOS.",
    "# 4. FABRICACIÓN Y MONTAJE",
    "4.1 LA FABRICACIÓN Y MONTAJE SE HARÁ DE ACUERDO A LA NORMA NCh428.",
    "# 5. TRATAMIENTO DE SUPERFICIE",
    "5.1 DOS MANOS DE ANTICORROSIVO DE DISTINTO COLOR Y ESMALTE DE TERMINACIÓN; RETOQUE EN TERRENO DE SOLDADURAS Y DAÑOS.",
    "5.2 DISEÑO SEGÚN AISC 360-16 Y NCh427.",
]
NOTAS_HORMIGON = [
    "# 1. MATERIALES",
    "1.1 ACERO A630-420H CON RESALTES, EXCEPTO φ6.",
    "1.2 HORMIGÓN G10: EMPLANTILLADO DE ESPESOR MÍNIMO 0,05 m.",
    "1.3 HORMIGÓN G25 (NCh170) EN FUNDACIONES.",
    "# 2. RECUBRIMIENTOS",
    "2.1 FUNDACIONES Y MUROS EN CONTACTO CON EL SUELO: 0,05 m.",
    "# 3. EXCAVACIONES Y SELLO DE FUNDACIÓN",
    "3.1 EL SELLO DE FUNDACIÓN DEBE SER RECIBIDO POR LA ITO O EL MECÁNICO DE SUELOS DEL PROYECTO.",
    "3.2 LAS DIMENSIONES MÍNIMAS DE EXCAVACIÓN SON LAS INDICADAS EN LOS PLANOS.",
    "# 4. ANCLAJES Y EMPALMES",
    "4.1 ANCLAJES Y EMPALMES DE ENFIERRADURA DE 50 VECES SU DIÁMETRO.",
    "# 5. OTROS",
    "5.1 CURADO HÚMEDO MÍNIMO DE 7 DÍAS.",
    "5.2 DISEÑO SEGÚN ACI 318-19 Y NCh430.",
]

ESTILO = """
.marco{fill:none;stroke:#000;stroke-width:0.5}
.rot{fill:none;stroke:#000;stroke-width:0.25}
.fina{stroke:#000;stroke-width:0.18}
.barra-nota{fill:#000;stroke:none}
text{font-family:Arial,Helvetica,sans-serif;fill:#000}
"""


def _t(x, y, s, tam=3.0, ancla="start", negrita=False, subr=False, rot=None):
    st = f"font-size:{tam:.2f}px" + (";font-weight:bold" if negrita else "") + (";text-decoration:underline" if subr else "")
    tr = f' transform="rotate({rot} {x:.2f} {y:.2f})"' if rot else ""
    return f'<text x="{x:.2f}" y="{y:.2f}" text-anchor="{ancla}" style="{st}"{tr}>{escape(str(s))}</text>'


def _l(x0, y0, x1, y1, clase="fina"):
    return f'<line x1="{x0:.2f}" y1="{y0:.2f}" x2="{x1:.2f}" y2="{y1:.2f}" class="{clase}"/>'


def _caja(x0, y0, x1, y1, clase="rot"):
    return f'<rect x="{x0:.2f}" y="{y0:.2f}" width="{x1 - x0:.2f}" height="{y1 - y0:.2f}" class="{clase}"/>'


def _cortar(s: str, n: int) -> list[str]:
    out, linea = [], ""
    for p in str(s).split():
        if len(linea) + len(p) + 1 > n and linea:
            out.append(linea)
            linea = p
        else:
            linea = (linea + " " + p).strip()
    return out + ([linea] if linea else [])


def _imagen(img: bytes | None, x, y, w, h) -> str:
    if not img:
        return ""
    tipo = "png" if img[:4] == b"\x89PNG" else "jpeg"
    try:
        from PIL import Image
        iw, ih = Image.open(io.BytesIO(img)).size
        k = min(w / iw, h / ih)
        x, y, w, h = x + (w - iw * k) / 2, y + (h - ih * k) / 2, iw * k, ih * k
    except Exception:                                     # noqa: BLE001
        pass
    return (f'<image x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" preserveAspectRatio="xMidYMid meet" '
            f'xlink:href="data:image/{tipo};base64,{base64.b64encode(img).decode()}"/>')


def _lista(v) -> list[str]:
    if v is None:
        return []
    return [x.strip() for x in (v.splitlines() if isinstance(v, str) else v) if str(x).strip()]


# ------------------------------------------------------------------------------------------- rótulo
def rotulo(d: dict, empresa: dict, escala_txt: str) -> str:
    """Columna del rótulo. d: proyecto, cliente, titulo, numero, numero_proyecto, fecha, dibujo, reviso, propietario,
    autoriza, revisiones [{n, descripcion, fecha}], con_logo, con_firma."""
    x0, x1 = RX0, RX1
    xi0, xi1 = x0 + 3, x1 - 3                              # cajas interiores
    cx = (xi0 + xi1) / 2
    t = [_caja(x0, MY0, x1 + 3, MY1, "rot")]
    # --- logo y nombre de la empresa
    y = MY0 + 3
    t.append(_caja(xi0, y, xi1, y + 106))
    logo = empresa.get("logo") if d.get("con_logo", True) else None
    if logo:
        t.append(_imagen(logo, xi0 + 3, y + 3, xi1 - xi0 - 6, 84))
        t.append(_l(xi0, y + 90, xi1, y + 90))
        t.append(_t(cx, y + 100, (empresa.get("nombre") or "").upper(), 3.6, "middle"))
    else:
        for i, ln in enumerate(_cortar((empresa.get("nombre") or "").upper(), 18)[:3]):
            t.append(_t(cx, y + 50 + i * 9, ln, 7, "middle", True))
    # --- consultor / propietario / firma / autorizador
    y = MY0 + 112
    t.append(_caja(xi0, y, xi1, y + 137))
    datos = [("Consultor", empresa.get("nombre")), ("Dirección", empresa.get("direccion")), ("Teléfono", empresa.get("telefono")),
             ("Correo electrónico", empresa.get("correo"))]
    k = 0
    for et, val in datos:
        if val:
            t.append(_t(xi0 + 3, y + 5.5 + k * 4.2, f"{et}: {val}", 3.1))
            k += 1
    y2 = y + 26
    t.append(_l(xi0, y2, xi1, y2))
    t.append(_t(cx, y2 + 4, "Propietario", 2.3, "middle"))
    for i, ln in enumerate(_cortar(d.get("propietario") or "", 34)[:5]):
        t.append(_t(cx, y2 + 12 + i * 4.6, ln, 3.6, "middle"))
    y3 = y2 + 37
    t.append(_l(xi0, y3, xi1, y3))
    t.append(_t(cx, y3 + 4, "Ingeniero calculista", 2.3, "middle"))
    firma = empresa.get("firma") if d.get("con_firma", True) else None
    if firma:
        t.append(_imagen(firma, xi0 + 6, y3 + 5.5, xi1 - xi0 - 12, 24))
    else:
        nombre = " ".join(x for x in (empresa.get("calculista"), ("RUT " + empresa["rut"]) if empresa.get("rut") else "") if x)
        t.append(_t(cx, y3 + 20, nombre, 3.2, "middle"))
    y4 = y3 + 37
    t.append(_l(xi0, y4, xi1, y4))
    t.append(_t(cx, y4 + 4, "Autorizador", 2.3, "middle"))
    for i, ln in enumerate(_cortar(d.get("autoriza") or "", 34)[:5]):
        t.append(_t(cx, y4 + 12 + i * 4.6, ln, 3.6, "middle"))
    # --- revisiones
    y = MY0 + 252.5
    yr1 = MY0 + 383
    c1, c2 = xi0 + 18, xi1 - 24
    t.append(_caja(xi0, y, xi1, yr1))
    t.append(_t((xi0 + c1) / 2, y + 7, "N.º", 5, "middle"))
    t.append(_t((c1 + c2) / 2, y + 7, "Descripción", 5, "middle"))
    t.append(_t((c2 + xi1) / 2, y + 7, "Fecha", 5, "middle"))
    t.append(_l(c1, y, c1, yr1))
    t.append(_l(c2, y, c2, yr1))
    yy = y + 9.5
    revs = d.get("revisiones") or []
    i = 0
    while yy + 5.8 <= yr1 + 0.01:
        t.append(_l(xi0, yy, xi1, yy))
        if i < len(revs):
            r = revs[i]
            t.append(_t(xi0 + 1.2, yy + 4.3, r.get("n", ""), 3.0))
            t.append(_t(c1 + 1.2, yy + 4.3, str(r.get("descripcion", ""))[:27], 3.0))
            t.append(_t(c2 + 1.2, yy + 4.3, r.get("fecha", ""), 3.0))
        yy += 5.8
        i += 1
    # --- proyecto, contenido y datos
    y = MY0 + 387
    t.append(_caja(xi0, y, xi1, MY1 - 3))
    yp1 = y + 45
    lineas = ([d["cliente"]] if d.get("cliente") else []) + _cortar((d.get("proyecto") or "").upper(), 22)[:4]
    y0l = y + (45 - len(lineas) * 7) / 2 + 6
    for i, ln in enumerate(lineas):
        t.append(_t(cx, y0l + i * 7, ln, 5.2, "middle"))
    t.append(_l(xi0, yp1, xi1, yp1))
    yt1 = yp1 + 31
    lt = _cortar((d.get("titulo") or "").upper(), 22)[:3]
    y0l = yp1 + (31 - len(lt) * 7) / 2 + 6
    for i, ln in enumerate(lt):
        t.append(_t(cx, y0l + i * 7, ln, 5.2, "middle"))
    t.append(_l(xi0, yt1, xi1, yt1))
    yy = yt1
    for et, val in (("Número de proyecto", d.get("numero_proyecto")), ("Fecha", d.get("fecha")), ("Dibujado por", d.get("dibujo")),
                    ("Comprobado por", d.get("reviso"))):
        t.append(_t(xi0 + 4, yy + 8.6, et, 3.0))
        t.append(_t(xi1 - 4, yy + 9, val or "", 4.6, "end"))
        yy += 13
        t.append(_l(xi0, yy, xi1, yy))
    t.append(_t(cx, yy + 15, d.get("numero") or "", 10, "middle"))
    yy += 21
    t.append(_l(xi0, yy, xi1, yy))
    t.append(_t(xi0 + 4, yy + 8.6, "Escala", 3.0))
    t.append(_t(xi1 - 4, yy + 9, escala_txt, 4.6, "end"))
    # --- fecha de impresión (vertical, fuera del marco)
    t.append(_t(W - 9, MY1 - 2, datetime.now().strftime("%d-%m-%Y %H:%M:%S"), 2.6, "start", rot=-90))
    return "\n".join(x for x in t if x)


# ------------------------------------------------------------------------------------------- notas generales
def _cuadro_notas(x0, y0, titulo: str, lineas: list[str]) -> tuple[str, float]:
    """Cuadro de notas al estilo de los planos: título con barra, encabezados con barra y puntos numerados."""
    w = NOTAS_W
    tam, paso = 1.75, 2.35
    nmax = int((w - 6) / (tam * 0.68))
    t = []
    y = y0 + 5.5
    t.append(_t(x0 + 2.5, y, titulo, 2.0))
    t.append(f'<rect x="{x0 + 2.5:.2f}" y="{y + 1.2:.2f}" width="{w - 5:.2f}" height="0.9" class="barra-nota"/>')
    y += 6
    for ln in lineas:
        if ln.startswith("#"):
            enc = ln.lstrip("#").strip()
            y += 1.6
            t.append(_t(x0 + 2.5, y, enc, 1.9))
            t.append(f'<rect x="{x0 + 2.5:.2f}" y="{y + 0.8:.2f}" width="{len(enc) * 1.9 * 0.6 + 4:.2f}" height="0.8" class="barra-nota"/>')
            y += 4.2
            continue
        m = re.match(r"^(\d+(?:\.\d+)*\.?)\s+(.*)$", ln)
        num, txt = (m.group(1), m.group(2)) if m else ("", ln)
        sang = 6 if num else 0
        for j, parte in enumerate(_cortar(txt, nmax - int(sang / (tam * 0.68)))):
            if j == 0 and num:
                t.append(_t(x0 + 2.5, y, num, tam))
            t.append(_t(x0 + 2.5 + sang, y, parte, tam))
            y += paso
        y += 0.8
    h = y - y0 + 2
    return _caja(x0, y0, x0 + w, y0 + h, "rot") + "\n" + "\n".join(t), h


def notas(d: dict) -> tuple[str, float]:
    """Cuadros de notas generales junto al rótulo; devuelve (svg, ancho ocupado)."""
    s, w, _ = notas_y_cajas(d)
    return s, w


def notas_y_cajas(d: dict) -> tuple[str, float, list]:
    """Como notas(), más los rectángulos [x0, y0, x1, y1] de cada cuadro (para los avisos del editor)."""
    if d.get("sin_notas"):
        return "", 0.0, []
    acero = NOTAS_ACERO if d.get("notas_acero") is None else _lista(d.get("notas_acero"))
    horm = NOTAS_HORMIGON if d.get("notas_hormigon") is None else _lista(d.get("notas_hormigon"))
    extra = _lista(d.get("notas_extra"))
    if not (acero or horm or extra):
        return "", 0.0, []
    x0 = RX0 - 8 - NOTAS_W
    y = MY0 + 6
    out, cajas = [], []
    for tit, lin in (("NOTAS GENERALES PARA ESTRUCTURAS METÁLICAS", acero), ("NOTAS GENERALES PARA HORMIGÓN", horm)):
        if lin:
            s, h = _cuadro_notas(x0, y, tit, lin)
            out.append(s)
            cajas.append([x0, y, x0 + NOTAS_W, y + h])
            y += h + 6
    for k, n in enumerate(extra, 1):
        n = re.sub(r"^NOTA\s*\d+\s*:?\s*", "", n, flags=re.I)
        lineas = _cortar(n, 52)
        h = 4 + 4.2 * len(lineas)
        out.append(_caja(x0, y, x0 + NOTAS_W, y + h))
        cajas.append([x0, y, x0 + NOTAS_W, y + h])
        out.append(_t(x0 + 2.5, y + 5, f"NOTA {k}:", 3.2, negrita=True, subr=True))
        for i, ln in enumerate(lineas):
            out.append(_t(x0 + (19 if i == 0 else 2.5), y + 5 + i * 4.2, ln, 3.2))
        y += h + 5
    return "\n".join(out), NOTAS_W + 8, cajas


# ------------------------------------------------------------------------------------------- vistas
def _empaquetar(items, ancho):
    filas = []
    for it in items:                                      # en el orden pedido, llenando filas
        if filas and filas[-1]["w"] + GAP + it["w"] <= ancho:
            fl = filas[-1]
            fl["items"].append(it); fl["w"] += GAP + it["w"]; fl["h"] = max(fl["h"], it["h"])
        else:
            filas.append({"items": [it], "w": it["w"], "h": it["h"]})
    return filas


def _reescalar(svg: str, fac: float) -> str:
    """Cambia la escala escrita («1 : N» o «ESC. 1:N») cuando la vista se reduce para caber en la lámina."""
    if fac == 1:
        return svg
    svg = re.sub(r"ESC\. 1:(\d+)", lambda m: f"ESC. 1:{round(int(m.group(1)) / fac)}", svg)
    return re.sub(r"(>)1 : (\d+)(<)", lambda m: f"{m.group(1)}1 : {round(int(m.group(2)) / fac)}{m.group(3)}", svg)


def area_util(w_notas: float) -> list[float]:
    """Zona donde van las vistas: dentro del marco, a la izquierda de las notas y del rótulo."""
    return [MX0 + 8, MY0 + 8, RX0 - 6 - w_notas, MY1 - 8]


def area_hoja() -> list[float]:
    """Toda la hoja disponible para las vistas: dentro del marco hasta el rótulo. Los cuadros de notas quedan como
    obstáculos (el espacio bajo ellos también se usa)."""
    return [MX0 + 8, MY0 + 8, RX0 - 6, MY1 - 8]


def geometria(d: dict) -> dict:
    """Lo fijo de la hoja para el editor: tamaño, zona útil (toda la hoja hasta el rótulo), rótulo y cuadros de notas
    (mm de papel)."""
    _, w_notas, cajas = notas_y_cajas(d)
    return {"W": W, "H": H, "marco": [MX0, MY0, MX1, MY1], "util": area_hoja(), "rotulo": [RX0, MY0, MX1, MY1],
            "notas": cajas, "w_notas": w_notas}


def disponer(tamanos: list[tuple[float, float]], w_notas: float) -> tuple[list[tuple[float, float]], float]:
    """Acomodo automático: filas centradas, reduciendo todo si no cabe. Devuelve (posición de cada vista, factor)."""
    ax0, ay0, ax1, ay1 = area_util(w_notas)
    ax, ay = ax1 - ax0, ay1 - ay0
    fac, filas, alto = 1.0, [], 0.0
    for fac in FACTORES:
        items = [{"i": i, "w": w * fac, "h": h * fac} for i, (w, h) in enumerate(tamanos)]
        filas = _empaquetar(items, ax)
        alto = sum(fl["h"] for fl in filas) + GAP * (len(filas) - 1)
        if alto <= ay and all(fl["w"] <= ax for fl in filas):
            break
    pos: list = [None] * len(tamanos)
    libre = max(ay - alto, 0)
    sep = GAP + libre / (len(filas) + 1)
    y = ay0 + (sep - GAP)
    for fl in filas:
        n = len(fl["items"])
        esp = GAP + (ax - fl["w"]) / (n + 1)
        x = ax0 + esp - GAP
        for it in fl["items"]:
            pos[it["i"]] = (x, y + (fl["h"] - it["h"]) / 2)
            x += it["w"] + esp
        y += fl["h"] + sep
    return pos, fac


def lugar_libre(ocupados: list, w: float, h: float, util: list) -> tuple[float, float]:
    """Primer lugar (barrido de arriba a la izquierda, cada 5 mm) donde cabe un rectángulo w × h sin tocar los ocupados."""
    x0, y0, x1, y1 = util
    y = y0
    while y + h <= y1:
        x = x0
        while x + w <= x1:
            if all(x + w + 4 <= a or x >= c + 4 or y + h + 4 <= b or y >= e + 4 for a, b, c, e in ocupados):
                return x, y
            x += 5
        y += 5
    return x0, y0


def posiciones(vistas: list[dict], w_notas: float, cajas_notas: list | None = None) -> tuple[list[tuple[float, float]], float]:
    """Posición de cada vista en la hoja: la guardada en el editor (pos) o, si ninguna la tiene, el acomodo automático.
    Las que no tienen posición se ponen en el primer lugar libre de toda la hoja (sin tapar las notas). Devuelve
    (posiciones, factor de reducción)."""
    if not any(v.get("pos") for v in vistas):
        return disponer([(v["ancho_mm"], v["alto_mm"]) for v in vistas], w_notas)
    util = area_hoja()
    pos: list = [None] * len(vistas)
    ocupados = [list(c) for c in cajas_notas or []]
    for i, v in enumerate(vistas):
        if v.get("pos"):
            pos[i] = (float(v["pos"]["x"]), float(v["pos"]["y"]))
            ocupados.append([pos[i][0], pos[i][1], pos[i][0] + v["ancho_mm"], pos[i][1] + v["alto_mm"]])
    for i, v in enumerate(vistas):
        if pos[i] is None:
            pos[i] = lugar_libre(ocupados, v["ancho_mm"], v["alto_mm"], util)
            ocupados.append([pos[i][0], pos[i][1], pos[i][0] + v["ancho_mm"], pos[i][1] + v["alto_mm"]])
    return pos, 1.0


def componer(vistas: list[dict], d: dict, empresa: dict | None = None) -> tuple[str, dict]:
    """vistas: [{svg, ancho_mm, alto_mm, escala, pos?}] en el orden de la lámina. Con pos ({x, y} en mm, esquina superior
    izquierda) la vista va exactamente ahí (editor de láminas); sin pos, acomodo automático. Devuelve (svg, info)."""
    empresa = empresa or {}
    s_notas, w_notas, cajas = notas_y_cajas(d)
    pos, fac = posiciones(vistas, w_notas, cajas)
    cuerpo = []
    util = area_hoja()
    cabe = True
    for i, v in enumerate(vistas):
        x, y = pos[i]
        w, h = v["ancho_mm"] * fac, v["alto_mm"] * fac
        cabe = cabe and util[0] - 0.5 <= x and util[1] - 0.5 <= y and x + w <= util[2] + 0.5 and y + h <= util[3] + 0.5 \
            and all(x + w <= a + 0.5 or x >= c - 0.5 or y + h <= b + 0.5 or y >= e - 0.5 for a, b, c, e in cajas)
        svg = _reescalar(v["svg"], fac).replace(MARCA_NUMERO, str(i + 1))
        dom = parseString(svg.encode("utf-8"))
        s = dom.documentElement
        s.setAttribute("x", f"{x:.3f}"); s.setAttribute("y", f"{y:.3f}")
        s.setAttribute("width", f"{w:.3f}"); s.setAttribute("height", f"{h:.3f}")
        cuerpo.append(s.toxml())
    filas = []
    escalas = sorted({round(int(re.sub(r"\D", "", v.get("escala", "1:100").split(":")[-1]) or 100) / fac)
                      for v in vistas if not v.get("sin_escala")})
    escala_txt = f"1 : {escalas[0]}" if len(escalas) == 1 else ("Como se indica" if escalas else "")
    hoja = ('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'xmlns:ifc="http://www.ifcopenshell.org/ns" width="{W:.0f}mm" height="{H:.0f}mm" viewBox="0 0 {W:.0f} {H:.0f}">\n'
            f"<style>{ESTILO}</style>\n"
            f'<rect width="{W:.0f}" height="{H:.0f}" fill="#fff"/>\n'
            + _caja(MX0, MY0, MX1, MY1, "marco") + "\n"
            + rotulo(d, empresa, escala_txt) + "\n" + s_notas + "\n" + "\n".join(cuerpo) + "\n</svg>")
    return hoja, {"factor": fac, "escala": escala_txt, "filas": len(filas), "cabe": cabe}


def a_png(svg: str, ancho: int = 1800) -> bytes:
    import cairosvg
    return cairosvg.svg2png(bytestring=svg.encode("utf-8"), output_width=ancho, background_color="white")


def a_pdf(svgs: list[str]) -> bytes:
    import cairosvg
    from pypdf import PdfReader, PdfWriter
    w = PdfWriter()
    for s in svgs:
        for p in PdfReader(io.BytesIO(cairosvg.svg2pdf(bytestring=s.encode("utf-8")))).pages:
            w.add_page(p)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()
