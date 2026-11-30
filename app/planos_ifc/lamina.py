# -*- coding: utf-8 -*-
"""Lámina A1 (841 × 594 mm) con las vistas dibujadas desde el IFC y el rótulo de la oficina a la derecha: logo, consultor,
notas generales (acero y hormigón), propietario, revisiones, proyecto, título, número, fecha, dibujó/revisó, código y
escala. Salida SVG; PDF y PNG con cairosvg (el PDF de varias láminas se une con pypdf)."""

from __future__ import annotations

import base64
import io
import re
from xml.dom.minidom import parseString
from xml.sax.saxutils import escape

W, H = 841.0, 594.0
MARCO = 10.0
COL = 125.0                      # ancho de la columna del rótulo
GAP = 10.0
FACTORES = (1.0, 0.8, 2 / 3, 0.5, 0.4, 1 / 3, 0.25, 0.2)

NOTAS_ACERO = [
    "ACERO ESTRUCTURAL ASTM A36 / A572 GR.50 (PERFILES TUBULARES ASTM A500 GR.B).",
    "SOLDADURA E70XX SEGÚN AWS D1.1; FILETE MÍNIMO 5 mm SALVO INDICACIÓN.",
    "PERNOS ASTM A325, ANCLAJES SAE 1045 O ASTM F1554 GR.36.",
    "ANTICORROSIVO DOS MANOS Y ESMALTE DE TERMINACIÓN.",
    "DISEÑO SEGÚN AISC 360-16 Y NCh427.",
]
NOTAS_HORMIGON = [
    "HORMIGÓN G25 (NCh170), EMPLANTILLADO G05 e = 5 cm.",
    "ACERO DE REFUERZO A630-420H.",
    "RECUBRIMIENTO LIBRE 5 cm EN FUNDACIONES.",
    "SELLO DE FUNDACIÓN A VERIFICAR POR MECÁNICA DE SUELOS.",
    "DISEÑO SEGÚN ACI 318-19 Y NCh430.",
]

ESTILO = """
.marco{fill:none;stroke:#000;stroke-width:0.7}
.rot{fill:none;stroke:#000;stroke-width:0.35}
.fina{stroke:#000;stroke-width:0.18}
text{font-family:Arial,Helvetica,sans-serif;fill:#000}
text.etq{font-size:2.1px;fill:#444}
text.val{font-size:3px}
text.nota{font-size:2.1px}
text.tit{font-size:2.6px;font-weight:bold}
"""


def _t(x, y, s, clase="val", tam=None, ancla="start", negrita=False):
    st = []
    if tam:
        st.append(f"font-size:{tam:.2f}px")
    if negrita:
        st.append("font-weight:bold")
    return (f'<text x="{x:.2f}" y="{y:.2f}" class="{clase}" text-anchor="{ancla}"'
            + (f' style="{";".join(st)}"' if st else "") + f">{escape(str(s))}</text>")


def _l(x0, y0, x1, y1, clase="fina"):
    return f'<line x1="{x0:.2f}" y1="{y0:.2f}" x2="{x1:.2f}" y2="{y1:.2f}" class="{clase}"/>'


def _cortar(s: str, n: int) -> list[str]:
    """Parte un texto en líneas de hasta n caracteres."""
    out, linea = [], ""
    for p in str(s).split():
        if len(linea) + len(p) + 1 > n and linea:
            out.append(linea)
            linea = p
        else:
            linea = (linea + " " + p).strip()
    return out + ([linea] if linea else [])


def _logo(img: bytes | None, x, y, w, h) -> str:
    if not img:
        return ""
    tipo = "png" if img[:4] == b"\x89PNG" else "jpeg"
    try:
        from PIL import Image
        iw, ih = Image.open(io.BytesIO(img)).size
        k = min(w / iw, h / ih)
        w2, h2 = iw * k, ih * k
        x, y, w, h = x + (w - w2) / 2, y + (h - h2) / 2, w2, h2
    except Exception:                                     # noqa: BLE001
        pass
    return (f'<image x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" preserveAspectRatio="xMidYMid meet" '
            f'xlink:href="data:image/{tipo};base64,{base64.b64encode(img).decode()}"/>')


def rotulo(d: dict, empresa: dict, escala_txt: str) -> str:
    """Columna derecha. d: proyecto, titulo, numero (código de lámina), numero_proyecto, fecha, dibujo, reviso,
    propietario, autoriza, revisiones [{n, descripcion, fecha}], notas_acero, notas_hormigon (listas o None)."""
    x0, x1 = W - MARCO - COL, W - MARCO
    y0, yf = MARCO, H - MARCO
    t = [f'<rect x="{x0:.2f}" y="{y0:.2f}" width="{COL:.2f}" height="{yf - y0:.2f}" class="rot"/>']
    cx = x0 + 3
    # --- logo y consultor
    t.append(_logo(empresa.get("logo"), x0 + 4, y0 + 3, COL - 8, 22))
    y = y0 + 27
    if not empresa.get("logo"):
        t.append(_t(x0 + COL / 2, y0 + 16, empresa.get("nombre") or "", "val", 7, "middle", True))
    t.append(_l(x0, y, x1, y, "rot"))
    t.append(_t(cx, y + 3.5, "CONSULTOR", "etq"))
    for i, s in enumerate([empresa.get("nombre") or "", empresa.get("calculista") or "",
                           ("RUT " + empresa["rut"]) if empresa.get("rut") else ""]):
        if s:
            t.append(_t(cx, y + 8 + i * 4, s, "val", 2.8, negrita=i == 0))
    y += 20
    # --- notas generales
    t.append(_l(x0, y, x1, y, "rot"))
    t.append(_t(x0 + COL / 2, y + 4.5, "NOTAS GENERALES", "tit", ancla="middle"))
    y += 8
    for titulo, notas in (("ESTRUCTURAS METÁLICAS", d.get("notas_acero")), ("HORMIGÓN ARMADO", d.get("notas_hormigon"))):
        notas = NOTAS_ACERO if notas is None and titulo.startswith("EST") else NOTAS_HORMIGON if notas is None else notas
        if not notas:
            continue
        t.append(_t(cx, y + 2, titulo, "nota", negrita=True))
        y += 4.5
        for i, n in enumerate(notas, 1):
            for j, ln in enumerate(_cortar(n, 68)):
                t.append(_t(cx + (0 if j == 0 else 4), y, (f"{i}. " if j == 0 else "") + ln, "nota"))
                y += 3
        y += 2
    # --- desde abajo hacia arriba: código, datos, título, proyecto, revisiones, propietario
    yb = yf
    filas = []
    alto_codigo = 18
    filas.append(("codigo", yb - alto_codigo, yb)); yb -= alto_codigo
    filas.append(("dibujo", yb - 10, yb)); yb -= 10
    filas.append(("fecha", yb - 10, yb)); yb -= 10
    filas.append(("titulo", yb - 18, yb)); yb -= 18
    filas.append(("proyecto", yb - 18, yb)); yb -= 18
    revs = d.get("revisiones") or [{"n": "0", "descripcion": "EMITIDO PARA CONSTRUCCIÓN", "fecha": d.get("fecha", "")}]
    alto_rev = 8 + 4 * max(len(revs), 3)
    filas.append(("revisiones", yb - alto_rev, yb)); yb -= alto_rev
    filas.append(("propietario", yb - 22, yb)); yb -= 22
    for k, a, b in filas:
        t.append(_l(x0, a, x1, a, "rot"))
        mid = x0 + COL / 2
        if k == "codigo":
            t.append(_l(mid + 15, a, mid + 15, b))
            t.append(_t(cx, a + 3.5, "LÁMINA", "etq"))
            t.append(_t(x0 + (COL / 2 + 15) / 2, b - 4, d.get("numero") or "", "val", 10, "middle", True))
            t.append(_t(mid + 18, a + 3.5, "ESCALA", "etq"))
            t.append(_t((mid + 15 + x1) / 2, b - 5, escala_txt, "val", 4.5, "middle", True))
        elif k == "dibujo":
            t.append(_l(mid, a, mid, b))
            t.append(_t(cx, a + 3, "DIBUJADO POR", "etq")); t.append(_t(cx, b - 2, d.get("dibujo") or "", "val", 3))
            t.append(_t(mid + 3, a + 3, "COMPROBADO POR", "etq")); t.append(_t(mid + 3, b - 2, d.get("reviso") or "", "val", 3))
        elif k == "fecha":
            t.append(_l(mid, a, mid, b))
            t.append(_t(cx, a + 3, "NÚMERO DE PROYECTO", "etq")); t.append(_t(cx, b - 2, d.get("numero_proyecto") or "", "val", 3))
            t.append(_t(mid + 3, a + 3, "FECHA", "etq")); t.append(_t(mid + 3, b - 2, d.get("fecha") or "", "val", 3))
        elif k in ("titulo", "proyecto"):
            t.append(_t(cx, a + 3.5, "CONTENIDO" if k == "titulo" else "PROYECTO", "etq"))
            for i, ln in enumerate(_cortar(d.get(k) or "", 38)[:3]):
                t.append(_t(mid, a + 8.5 + i * 4.3, ln, "val", 3.6, "middle", True))
        elif k == "revisiones":
            c1, c2 = x0 + 10, x1 - 22
            t.append(_t(cx, a + 3.5, "N.º", "etq")); t.append(_t(c1 + 2, a + 3.5, "DESCRIPCIÓN", "etq"))
            t.append(_t(c2 + 2, a + 3.5, "FECHA", "etq"))
            t.append(_l(x0, a + 5, x1, a + 5)); t.append(_l(c1, a, c1, b)); t.append(_l(c2, a, c2, b))
            for i, r in enumerate(revs[:8]):
                yy = a + 8.8 + i * 4
                t.append(_t(cx, yy, r.get("n", ""), "val", 2.6)); t.append(_t(c1 + 2, yy, str(r.get("descripcion", ""))[:46], "val", 2.6))
                t.append(_t(c2 + 2, yy, r.get("fecha", ""), "val", 2.6))
        elif k == "propietario":
            t.append(_l(mid, a, mid, b))
            t.append(_t(cx, a + 3.5, "PROPIETARIO", "etq")); t.append(_t(mid + 3, a + 3.5, "AUTORIZADO POR", "etq"))
            for i, ln in enumerate(_cortar(d.get("propietario") or "", 30)[:4]):
                t.append(_t(cx, a + 9 + i * 3.6, ln, "val", 2.7))
            for i, ln in enumerate(_cortar(d.get("autoriza") or "", 30)[:4]):
                t.append(_t(mid + 3, a + 9 + i * 3.6, ln, "val", 2.7))
    return "\n".join(x for x in t if x)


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
    """Cambia el texto 'ESC. 1:N' por la escala real cuando la vista se reduce para caber en la lámina."""
    def r(m):
        n = int(m.group(1))
        return f"ESC. 1:{round(n / fac)}"
    return re.sub(r"ESC\. 1:(\d+)", r, svg) if fac != 1 else svg


def componer(vistas: list[dict], d: dict, empresa: dict | None = None) -> tuple[str, dict]:
    """vistas: [{svg, ancho_mm, alto_mm, escala}] en el orden de la lámina. Devuelve (svg de la lámina, info)."""
    empresa = empresa or {}
    ax, ay = W - 2 * MARCO - COL - 2 * GAP, H - 2 * MARCO - 2 * GAP
    fac, filas, alto = 1.0, [], 0.0
    for fac in FACTORES:
        items = [{"i": i, "w": v["ancho_mm"] * fac, "h": v["alto_mm"] * fac} for i, v in enumerate(vistas)]
        filas = _empaquetar(items, ax)
        alto = sum(fl["h"] for fl in filas) + GAP * (len(filas) - 1)
        if alto <= ay and all(fl["w"] <= ax for fl in filas):
            break
    cuerpo = []
    libre = max(ay - alto, 0)
    sep = GAP + libre / (len(filas) + 1)
    y = MARCO + GAP + (sep - GAP)
    for fl in filas:
        n = len(fl["items"])
        esp = GAP + (ax - fl["w"]) / (n + 1)
        x = MARCO + GAP + esp - GAP
        for it in fl["items"]:
            v = vistas[it["i"]]
            dom = parseString(_reescalar(v["svg"], fac).encode("utf-8"))
            s = dom.documentElement
            s.setAttribute("x", f"{x:.3f}"); s.setAttribute("y", f"{y:.3f}")
            s.setAttribute("width", f"{it['w']:.3f}"); s.setAttribute("height", f"{it['h']:.3f}")
            cuerpo.append(s.toxml())
            x += it["w"] + esp
        y += fl["h"] + sep
    escalas = sorted({_reescalar("ESC. " + v.get("escala", "1:100"), fac)[5:] for v in vistas if not v.get("sin_escala")})
    escala_txt = escalas[0] if len(escalas) == 1 else "INDICADAS"
    hoja = ('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'xmlns:ifc="http://www.ifcopenshell.org/ns" width="{W:.0f}mm" height="{H:.0f}mm" viewBox="0 0 {W:.0f} {H:.0f}">\n'
            f"<style>{ESTILO}</style>\n"
            f'<rect width="{W:.0f}" height="{H:.0f}" fill="#fff"/>\n'
            f'<rect x="{MARCO}" y="{MARCO}" width="{W - 2 * MARCO}" height="{H - 2 * MARCO}" class="marco"/>\n'
            + rotulo(d, empresa, escala_txt) + "\n" + "\n".join(cuerpo) + "\n</svg>")
    return hoja, {"factor": fac, "escala": escala_txt, "filas": len(filas), "cabe": alto <= ay}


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
