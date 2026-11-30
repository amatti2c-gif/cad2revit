# -*- coding: utf-8 -*-
"""Arma laminas A1 (SVG + PDF) a partir de los dibujos SVG anotados."""
import os, re, sys, subprocess
from xml.dom.minidom import parse

OUT = sys.argv[1] if len(sys.argv) > 1 else "out"
DEST = sys.argv[2] if len(sys.argv) > 2 else "laminas"
os.makedirs(DEST, exist_ok=True)
W, H = 841.0, 594.0          # A1 horizontal
MARCO = 10.0                 # margen del marco
COL = 130.0                  # ancho de la columna de rotulo
GAP = 10.0
PROYECTO = "MODELO MODULOS VF"
EMPRESA = "AMATT I²C"
FECHA = "29-11-2026"

LAMINAS = []
for i, m in enumerate("ABCDE"):
    LAMINAS.append(("L%d" % (2 * i + 1), "FUNDACIONES MOD. %s" % m, ["PLANTA FUNDACIONES MOD. %s" % m, "VISTA 3D MOD. %s" % m]))
    LAMINAS.append(("L%d" % (2 * i + 2), "ESTRUCTURA MOD. %s" % m,
                    ["ESTRUCTURA CUBIERTA MOD. %s" % m, "ELEVACION SUR MOD. %s" % m, "ELEVACION ESTE MOD. %s" % m,
                     "CORTE A-A MOD. %s" % m, "CORTE B-B MOD. %s" % m, "VISTA 3D MOD. %s" % m]))

ESCALAS = [(1.0, "1:100"), (0.8, "1:125"), (2 / 3, "1:150"), (0.5, "1:200")]


def leer(nombre):
    dom = parse(os.path.join(OUT, nombre + ".svg"))
    s = dom.documentElement
    vb = list(map(float, s.getAttribute("viewBox").split()))
    return dom, vb


def empaquetar(items, ancho):
    filas = []
    for it in sorted(items, key=lambda r: -r[2]):
        for fl in filas:
            if fl["w"] + GAP + it[1] <= ancho:
                fl["items"].append(it); fl["w"] += GAP + it[1]; fl["h"] = max(fl["h"], it[2]); break
        else:
            filas.append({"items": [it], "w": it[1], "h": it[2]})
    return filas


def rotulo(numero, titulo, escala_txt):
    x = W - MARCO - COL
    y0, y1 = MARCO, H - MARCO
    t = []
    t.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" class="marco"/>' % (x, y0, COL, y1 - y0))
    filas = [(y1 - 110, "PROYECTO", PROYECTO, 5), (y1 - 88, "CONTENIDO", titulo, 5), (y1 - 66, "ESCALA", escala_txt, 4),
             (y1 - 50, "FECHA", FECHA, 4), (y1 - 34, "ESPECIALIDAD", "ESTRUCTURAS", 4)]
    for yy, et, val, tam in filas:
        t.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" class="fina"/>' % (x, yy, x + COL, yy))
        t.append('<text x="%.1f" y="%.1f" class="etq">%s</text>' % (x + 3, yy + 4, et))
        t.append('<text x="%.1f" y="%.1f" style="font-size:%.1fpx" class="val">%s</text>' % (x + 3, yy + 4 + tam + 2, tam, val))
    t.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" class="fina"/>' % (x, y1 - 18, x + COL, y1 - 18))
    t.append('<text x="%.1f" y="%.1f" class="etq">LAMINA</text>' % (x + 3, y1 - 14))
    t.append('<text x="%.1f" y="%.1f" style="font-size:10px;font-weight:bold" class="val" text-anchor="end">%s</text>' % (x + COL - 4, y1 - 4, numero))
    t.append('<text x="%.1f" y="%.1f" style="font-size:9px;font-weight:bold" class="val">%s</text>' % (x + 3, y0 + 14, EMPRESA))
    t.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" class="fina"/>' % (x, y0 + 20, x + COL, y0 + 20))
    t.append('<text x="%.1f" y="%.1f" class="etq">NOTAS</text>' % (x + 3, y0 + 26))
    notas = ["DIBUJOS GENERADOS DESDE EL MODELO IFC.", "ARMADURAS CON VALORES REFERENCIALES,", "VERIFICAR CON MEMORIA DE CALCULO.",
             "COTAS EN METROS SALVO INDICACION."]
    for i, n in enumerate(notas):
        t.append('<text x="%.1f" y="%.1f" style="font-size:2.6px" class="val">%s</text>' % (x + 3, y0 + 32 + i * 4.2, n))
    return "\n".join(t)


resumen = []
for numero, titulo, dibujos in LAMINAS:
    datos = [(n,) + leer(n) for n in dibujos if os.path.exists(os.path.join(OUT, n + ".svg"))]
    ax, ay = W - 2 * MARCO - COL - 2 * GAP, H - 2 * MARCO - 2 * GAP
    for fac, esc in ESCALAS:
        items = [(n, vb[2] * fac, vb[3] * fac, dom, vb) for n, dom, vb in datos]
        filas = empaquetar(items, ax)
        alto = sum(fl["h"] for fl in filas) + GAP * (len(filas) - 1)
        if alto <= ay and max(fl["w"] for fl in filas) <= ax:
            break
    cuerpo = []
    libre = ay - alto
    sep = GAP + (libre / (len(filas) + 1) if libre > 0 else 0)
    y = MARCO + GAP + (sep - GAP if libre > 0 else 0)
    for fl in filas:
        esp = GAP if len(fl["items"]) == 1 else GAP + (ax - fl["w"]) / (len(fl["items"]) + 1)
        x = MARCO + GAP + ((ax - fl["w"]) / 2 if len(fl["items"]) == 1 else esp - GAP)
        for n, w, h, dom, vb in sorted(fl["items"], key=lambda r: r[0]):
            s = dom.documentElement
            s.setAttribute("x", "%.3f" % x); s.setAttribute("y", "%.3f" % (y + (fl["h"] - h) / 2))
            s.setAttribute("width", "%.3f" % w); s.setAttribute("height", "%.3f" % h)
            xml = s.toxml().replace("ESC. 1:100", "ESC. " + (esc if not n.startswith("VISTA 3D") else "S/E"))
            cuerpo.append(xml)
            x += w + esp
        y += fl["h"] + sep
    hoja = ('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            'xmlns:ifc="http://www.ifcopenshell.org/ns" width="%dmm" height="%dmm" viewBox="0 0 %d %d">\n' % (W, H, W, H) +
            '<style>.marco{fill:none;stroke:#000;stroke-width:0.7}.fina{stroke:#000;stroke-width:0.25}'
            'text.etq{font-family:Arial,Helvetica,sans-serif;font-size:2.4px;fill:#555}'
            'text.val{font-family:Arial,Helvetica,sans-serif;fill:#000}</style>\n'
            '<rect width="%d" height="%d" fill="#fff"/>\n' % (W, H) +
            '<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" class="marco"/>\n' % (MARCO, MARCO, W - 2 * MARCO, H - 2 * MARCO) +
            rotulo(numero, titulo, "INDICADAS" if True else esc) + "\n" + "\n".join(cuerpo) + "\n</svg>")
    base = os.path.join(DEST, "%s - %s" % (numero, titulo))
    open(base + ".svg", "w", encoding="utf-8").write(hoja)
    subprocess.run(["rsvg-convert", "-f", "pdf", "-o", base + ".pdf", base + ".svg"], check=True)
    subprocess.run(["rsvg-convert", "-w", "2000", "-b", "white", "-o", base + ".png", base + ".svg"], check=True)
    resumen.append("%s %-24s %d vistas, %d filas, escala %s, alto %.0f/%.0f mm" % (numero, titulo, len(datos), len(filas), esc, alto, ay))
print("\n".join(resumen))
