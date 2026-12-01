# -*- coding: utf-8 -*-
"""Anotaciones calculadas desde el IFC sobre un SVG de ifcopenshell.draw:
ejes con burbuja, cotas encadenadas y totales, niveles (en elevaciones/cortes)."""
import re, json
import numpy as np
from xml.dom.minidom import parse
import ifcopenshell, ifcopenshell.util.placement as up, ifcopenshell.util.element as ue, ifcopenshell.util.unit

TXT = 2.2      # alto de texto (mm de papel)
R_BURBUJA = 3.2


class Proyector:
    def __init__(self, g):
        self.m4 = np.array(json.loads(g.getAttribute("ifc:plane")))
        m3 = np.array(json.loads(g.getAttribute("ifc:matrix3")))
        self.m3 = m3
        self.inv4 = np.linalg.inv(self.m4)
        self.k = m3[0][0]                         # unidades de papel por metro

    def a_svg(self, p):
        x = self.inv4 @ np.array([p[0], p[1], p[2], 1.0])
        u, v = x[0], -x[1]
        return (self.m3[0][0] * u + self.m3[0][1] * v + self.m3[0][2],
                self.m3[1][0] * u + self.m3[1][1] * v + self.m3[1][2])

    def profundidad(self):
        return self.m4[:3, 2]                     # direccion de vista (eje z del plano)


def rect_camara(f, dibujo, P):
    """Rectángulo (x0, y0, x1, y1) del bloque de recorte de la cámara en coordenadas del SVG."""
    m = up.get_local_placement(dibujo.ObjectPlacement)
    blk = dibujo.Representation.Representations[0].Items[0].TreeRootExpression
    esc = ifcopenshell.util.unit.calculate_unit_scale(f)
    o = np.array(blk.Position.Location.Coordinates) * esc
    lx, ly = blk.XLength * esc, blk.YLength * esc
    pts = [P.a_svg((m @ np.array([o[0] + a, o[1] + b, 0.0, 1.0]))[:3]) for a in (0, lx) for b in (0, ly)]
    xs, ys = [q[0] for q in pts], [q[1] for q in pts]
    return min(xs), min(ys), max(xs), max(ys)


def recortar(dom, rect):
    """Recorta los trazos del dibujo al rectángulo (los cortes rellenos como polígonos, el resto como líneas)."""
    from shapely.geometry import box, LineString, Polygon
    caja = box(*rect)

    def lineas(geo):
        if geo.is_empty:
            return []
        if geo.geom_type in ("LineString", "LinearRing"):
            return [(list(geo.coords), False)]
        if geo.geom_type == "Polygon":
            return [(list(geo.exterior.coords)[:-1], True)] + [(list(i.coords)[:-1], True) for i in geo.interiors]
        if hasattr(geo, "geoms"):
            return [x for g_ in geo.geoms for x in lineas(g_)]
        return []
    for p in list(dom.getElementsByTagName("path")):
        d = p.getAttribute("d")
        if not d or not d.lstrip().startswith("M"):
            continue
        en_corte = False
        n = p.parentNode
        while n is not None and getattr(n, "tagName", None) == "g":
            if "cut" in (n.getAttribute("class") or "").split():
                en_corte = True
            n = n.parentNode
        nuevo = []
        for sub in re.split(r"(?=M)", d):
            sub = sub.strip()
            if not sub:
                continue
            cerrado = sub.rstrip().endswith(("Z", "z"))
            nums = list(map(float, re.findall(r"-?\d+(?:\.\d+)?(?:e-?\d+)?", sub)))
            pts = list(zip(nums[0::2], nums[1::2]))
            if len(pts) < 2:
                continue
            if all(rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3] for x, y in pts):
                nuevo.append(sub)
                continue
            try:
                if cerrado and en_corte and len(pts) >= 3:
                    geo = Polygon(pts).buffer(0).intersection(caja)
                else:
                    geo = LineString(pts + ([pts[0]] if cerrado else [])).intersection(caja)
            except Exception:                              # noqa: BLE001
                continue
            for q, cer in lineas(geo):
                if len(q) >= 2:
                    nuevo.append("M" + " L".join("%.4f,%.4f" % c for c in q) + (" Z" if cer else ""))
        if nuevo:
            p.setAttribute("d", " ".join(nuevo))
        else:
            p.parentNode.removeChild(p)


def extension(dom):
    xs, ys = [], []
    for p in dom.getElementsByTagName("path"):
        n = list(map(float, re.findall(r"-?\d+(?:\.\d+)?(?:e-?\d+)?", p.getAttribute("d"))))
        xs += n[0::2]; ys += n[1::2]
    return min(xs), min(ys), max(xs), max(ys)


def ejes_unicos(f):
    vistos, out = set(), []
    for g in f.by_type("IfcGrid"):
        m = up.get_local_placement(g.ObjectPlacement)
        for ax in list(g.UAxes or []) + list(g.VAxes or []):
            c = ax.AxisCurve
            if not c.is_a("IfcPolyline"):
                continue
            pts = [m @ np.array(list(p.Coordinates)[:2] + [0.0, 1.0]) for p in c.Points]
            a, b = pts[0][:2], pts[-1][:2]
            k = (ax.AxisTag, round(a[0], 2), round(a[1], 2), round(b[0], 2), round(b[1], 2))
            if k in vistos:
                continue
            vistos.add(k)
            out.append((ax.AxisTag, np.array(a), np.array(b)))
    return out


def niveles(f):
    out = {}
    for s in f.by_type("IfcBuildingStorey"):
        z = round(up.get_local_placement(s.ObjectPlacement)[2, 3], 3)
        out.setdefault(z, []).append(s.Name)
    return sorted(out.items())


class Lienzo:
    def __init__(self, dom):
        self.dom = dom
        self.g = dom.createElement("g"); self.g.setAttribute("class", "anotacion")
        dom.documentElement.appendChild(self.g)

    def _el(self, tag, **at):
        e = self.dom.createElement(tag)
        for k, v in at.items():
            e.setAttribute(k.replace("_", "-"), str(v))
        self.g.appendChild(e); return e

    def linea(self, x0, y0, x1, y1, clase="linea"):
        self._el("line", x1="%.3f" % x0, y1="%.3f" % y0, x2="%.3f" % x1, y2="%.3f" % y1, **{"class": clase})

    def texto(self, x, y, s, ancla="middle", rot=0, tam=TXT, clase="texto"):
        t = self._el("text", x="%.3f" % x, y="%.3f" % y, **{"text_anchor": ancla, "font_size": tam, "class": clase})
        if rot:
            t.setAttribute("transform", "rotate(%d %.3f %.3f)" % (rot, x, y))
        t.appendChild(self.dom.createTextNode(s))

    def burbuja(self, x, y, s):
        self._el("circle", cx="%.3f" % x, cy="%.3f" % y, r=R_BURBUJA, **{"class": "burbuja"})
        self.texto(x, y + TXT * 0.36, s)

    def cota_h(self, xs, y, k, sobre=True):
        xs = sorted(xs)
        self.linea(xs[0], y, xs[-1], y, "cota")
        for x in xs:
            self.linea(x, y - 1.2, x, y + 1.2, "cota")
            self.linea(x - 0.8, y + 0.8, x + 0.8, y - 0.8, "tick")
        for a, b in zip(xs, xs[1:]):
            if b - a > 9:
                self.texto((a + b) / 2, y - 0.8, "%.2f" % ((b - a) / k))

    def cota_v(self, ys, x, k):
        ys = sorted(ys)
        self.linea(x, ys[0], x, ys[-1], "cota")
        for y in ys:
            self.linea(x - 1.2, y, x + 1.2, y, "cota")
            self.linea(x - 0.8, y + 0.8, x + 0.8, y - 0.8, "tick")
        for a, b in zip(ys, ys[1:]):
            if b - a > 9:
                self.texto(x - 0.8, (a + b) / 2, "%.2f" % ((b - a) / k), rot=-90)


ESTILO_ANOT = """
.anotacion line.linea{stroke:#000;stroke-width:0.13}
.anotacion line.eje{stroke:#000;stroke-width:0.13;stroke-dasharray:6,1.5,1,1.5}
.anotacion line.nivel{stroke:#000;stroke-width:0.13;stroke-dasharray:3,1.5}
.anotacion line.cota, .anotacion line.tick{stroke:#000;stroke-width:0.13}
.anotacion line.tick{stroke-width:0.35}
.anotacion circle.burbuja{fill:#fff;stroke:#000;stroke-width:0.25}
.anotacion text{font-family:Arial,Helvetica,sans-serif;fill:#000;stroke:none}
.anotacion text.titulo{font-weight:bold}
.anotacion rect.caja-etq{fill:#fff;stroke:#000;stroke-width:0.13}
.anotacion circle.punto{fill:#000;stroke:none}
"""


def anotar(svg_in, svg_out, f, dibujo, titulo=None, escala="1:100", opciones=None, vista=None, cajas=None):
    """opciones: ejes, cotas, niveles, etiquetas, solo_ejes_con_pilares (bool). vista: definición de la vista."""
    op = {"ejes": True, "cotas": True, "niveles": True, "etiquetas": False, "solo_ejes_con_pilares": False, **(opciones or {})}
    es_detalle = str((vista or {}).get("tipo", "")).startswith("detalle")
    con_recorte = bool((vista or {}).get("recorte"))
    es_3d = (vista or {}).get("tipo") == "3d" or "3D" in str((vista or {}).get("nombre", "")).upper()
    if es_3d:                                    # axonométrica: sin ejes, cotas ni niveles
        op.update(ejes=False, cotas=False, niveles=False)
    dom = parse(svg_in)
    g = next(x for x in dom.getElementsByTagName("g") if x.hasAttribute("ifc:plane"))
    P = Proyector(g)
    bloque = rect_camara(f, dibujo, P)   # región del modelo (bloque de la cámara) en el papel
    if es_detalle or con_recorte:        # draw no recorta lateralmente al bloque: se recorta aquí
        recortar(dom, bloque)
    x0, y0, x1, y1 = extension(dom)
    L = Lienzo(dom)
    vista = (ue.get_pset(dibujo, "EPset_Drawing") or {}).get("TargetView", "")
    prof = P.profundidad()
    k = P.k
    es_planta = vista in ("PLAN_VIEW", "REFLECTED_PLAN_VIEW") or abs(prof[2]) > 0.9

    # ---------- ejes
    vert, hori = [], []
    pilares = [up.get_local_placement(c.ObjectPlacement)[:2, 3] for c in f.by_type("IfcColumn") if c.ObjectPlacement]
    for tag, a, b in ejes_unicos(f):
        if op["solo_ejes_con_pilares"] and pilares:
            u_ = (b - a) / (np.linalg.norm(b - a) or 1)
            dist = [abs(float((p - a) @ np.array([-u_[1], u_[0]]))) for p in pilares]
            if min(dist) > 0.30:
                continue
        d = b - a; d = d / (np.linalg.norm(d) or 1)
        zc = 0.0
        pa, pb = P.a_svg((a[0], a[1], zc)), P.a_svg((b[0], b[1], zc))
        def solapa(a0, a1, c0, c1):
            a0, a1 = min(a0, a1), max(a0, a1)
            return (min(a1, c1) - max(a0, c0)) >= 0.3 * (c1 - c0)
        if es_planta:
            if abs(pa[0] - pb[0]) < 0.5:   # eje vertical en la planta
                if x0 - 1 <= pa[0] <= x1 + 1 and solapa(pa[1], pb[1], y0, y1):
                    vert.append((pa[0], tag))
            elif abs(pa[1] - pb[1]) < 0.5:
                if y0 - 1 <= pa[1] <= y1 + 1 and solapa(pa[0], pb[0], x0, x1):
                    hori.append((pa[1], tag))
        else:
            # en elevacion el eje se ve como linea vertical si es paralelo a la direccion de vista
            if abs(abs(np.dot(np.append(d, 0), prof)) - 1) < 0.02 and x0 - 1 <= pa[0] <= x1 + 1:
                vert.append((pa[0], tag))
    def depurar(lst):
        lst = sorted(lst); out = []
        for v, t in lst:
            if out and abs(out[-1][0] - v) < 0.8:
                continue
            out.append((v, t))
        return out
    vert, hori = depurar(vert), depurar(hori)
    # posición de cada eje en el papel (para alinear vistas por sus ejes en el editor), aunque no se dibujen
    ejes_pos = {"v": [[str(t), round(float(x), 3)] for x, t in vert], "h": [[str(t), round(float(y), 3)] for y, t in hori]}
    if not op["ejes"]:
        vert, hori = [], []
    top = y0 - 12
    sep = 2 * R_BURBUJA + 0.6
    ant, nivel = None, 0
    for x, t in vert:                     # burbujas escalonadas si los ejes estan muy juntos
        nivel = nivel + 1 if (ant is not None and x - ant < sep and nivel < 2) else 0
        yb = top - nivel * (sep + 1)
        L.linea(x, yb + R_BURBUJA, x, y1 + 4, "eje")
        L.burbuja(x, yb, t); ant = x
    ant, nivel = None, 0
    for y, t in hori:
        nivel = nivel + 1 if (ant is not None and y - ant < sep and nivel < 2) else 0
        xb = x0 - 12 - nivel * (sep + 1)
        L.linea(xb + R_BURBUJA, y, x1 + 4, y, "eje")
        L.burbuja(xb, y, t); ant = y

    # ---------- cotas
    ybajo = y1 + 9
    if not op["cotas"]:
        vert_c, hori_c = [], []
    else:
        vert_c, hori_c = vert, hori
    vert, hori, _vert_e, _hori_e = vert_c, hori_c, vert, hori
    if len(vert) >= 2:
        L.cota_h([v[0] for v in vert], ybajo, k)
        if len(vert) > 2:
            L.cota_h([vert[0][0], vert[-1][0]], ybajo + 6, k)
    if es_planta and len(hori) >= 2:
        L.cota_v([h[0] for h in hori], x1 + 9, k)
        if len(hori) > 2:
            L.cota_v([hori[0][0], hori[-1][0]], x1 + 15, k)

    vert, hori = _vert_e, _hori_e
    # ---------- cotas de detalle: medidas de los elementos que se ven (zapata, pedestal, placa)
    if es_detalle and op["cotas"]:
        _cotas_detalle(L, f, P, dibujo, x0, y0, x1, y1, k, cajas)
    # ---------- etiquetas de perfiles (una por tipo, con línea guía)
    if op["etiquetas"]:
        _etiquetas(L, f, P, dibujo, x0, y0, x1, y1, es_detalle, cajas)
    # ---------- altura de cada nivel en el papel (para calzar elevaciones y cortes entre sí en el editor)
    if not es_planta and not es_3d:
        c = P.m4[:3, 3]
        ejes_pos["n"] = [[str(nombres[0]), round(float(P.a_svg((c[0], c[1], z))[1]), 3)] for z, nombres in niveles(f)
                         if y0 - 8 <= P.a_svg((c[0], c[1], z))[1] <= y1 + 3]
    # ---------- niveles (solo elevaciones y cortes)
    if not es_planta and op["niveles"]:
        ult = None
        for z, nombres in niveles(f):
            y = P.a_svg((0, 0, z))[1]
            # usa un punto en el plano de la vista para y correcto
            c = P.m4[:3, 3]
            y = P.a_svg((c[0], c[1], z))[1]
            if not (y0 - 8 <= y <= y1 + 3):
                continue
            if ult is not None and abs(ult - y) < 3.5:
                continue
            ult = y
            L.linea(x1 + 2, y, x1 + 14, y, "nivel")
            L.texto(x1 + 15, y + TXT * 0.35, "%+.2f  %s" % (z, nombres[0]), ancla="start")

    # ---------- titulo
    if titulo:
        from xml.dom.minidom import parseString
        from .titulos import titulo_vista
        frag = parseString('<svg xmlns="http://www.w3.org/2000/svg">' + titulo_vista(x0, y1 + 24, titulo, None if es_3d else escala)
                           + "</svg>").documentElement.firstChild
        dom.documentElement.appendChild(dom.importNode(frag, True))

    st = dom.createElement("style"); st.appendChild(dom.createCDATASection(ESTILO_ANOT))
    dom.documentElement.appendChild(st)
    open(svg_out, "w", encoding="utf-8").write(dom.toxml())
    return {"ejes_v": len(vert), "ejes_h": len(hori), "bloque": [round(float(x), 3) for x in bloque], "ejes_pos": ejes_pos}


# ----------------------------------------------------------------------------------- etiquetas y cotas
CLASES_ETQ = ("IfcColumn", "IfcBeam", "IfcMember", "IfcFooting", "IfcPlate", "IfcSlab", "IfcMechanicalFastener")


def _nombre_tipo(e):
    t = ue.get_type(e)
    n = (t.Name if t is not None else None) or e.ObjectType or e.Name or e.is_a()
    n = re.sub(r":\d+$", "", str(n).replace("_", " ").strip())     # sin el id de Revit al final
    return n.split(":", 1)[1] if n.count(":") == 1 and len(n.split(":", 1)[1]) > 6 else n


def _en_camara(f, dibujo):
    """Función que dice si un punto del mundo está dentro del bloque de recorte de la cámara."""
    m = up.get_local_placement(dibujo.ObjectPlacement)
    inv = np.linalg.inv(m)
    blk = dibujo.Representation.Representations[0].Items[0].TreeRootExpression
    esc = ifcopenshell.util.unit.calculate_unit_scale(f)
    o = np.array(blk.Position.Location.Coordinates) * esc
    lx, ly, lz = blk.XLength * esc, blk.YLength * esc, blk.ZLength * esc

    def dentro(p):
        q = inv @ np.array([p[0], p[1], p[2], 1.0])
        return o[0] <= q[0] <= o[0] + lx and o[1] <= q[1] <= o[1] + ly and o[2] - 0.05 <= q[2] <= o[2] + lz + 0.05
    return dentro


def _cajas(f, dibujo, clases, cj=None):
    """(elemento, mín, máx) de los elementos de esas clases que caen en la cámara (geometría Body)."""
    import ifcopenshell.geom
    dentro = _en_camara(f, dibujo)
    if cj:                                   # cajas precalculadas: el centro de la caja dentro de la cámara
        out = []
        for c in clases:
            for e in f.by_type(c):
                bb = cj.get(e.GlobalId)
                if bb is not None and dentro((bb[0] + bb[1]) / 2):
                    out.append((e, bb[0], bb[1]))
        return out
    cand = [e for c in clases for e in f.by_type(c)]
    cand = [e for e in cand if e.ObjectPlacement and dentro(up.get_local_placement(e.ObjectPlacement)[:3, 3])]
    s = ifcopenshell.geom.settings(); s.set("use-world-coords", True)
    out = []
    for e in cand[:400]:
        try:
            rep = next((r for r in e.Representation.Representations if r.RepresentationIdentifier == "Body"), None)
            sh = ifcopenshell.geom.create_shape(s, e, rep) if rep is not None else ifcopenshell.geom.create_shape(s, e)
            v = np.array(sh.geometry.verts).reshape(-1, 3)
            out.append((e, v.min(0), v.max(0)))
        except Exception:                                  # noqa: BLE001
            continue
    return out


def _etiquetas(L, f, P, dibujo, x0, y0, x1, y1, es_detalle, cj=None):
    import ifcopenshell.util.unit  # noqa: F401
    clases = CLASES_ETQ if es_detalle else CLASES_ETQ[:5]
    mejores = {}
    for e, a, b in _cajas(f, dibujo, clases, cj):
        c = (a + b) / 2
        pa, pb = P.a_svg(a), P.a_svg(b)
        largo = abs(pb[0] - pa[0]) + abs(pb[1] - pa[1])
        n = _nombre_tipo(e)
        if n not in mejores or largo > mejores[n][0]:
            mejores[n] = (largo, P.a_svg(c))
    puestos = []
    for n, (_, (px, py)) in sorted(mejores.items(), key=lambda kv: kv[1][1][1]):
        if not (x0 - 2 <= px <= x1 + 2 and y0 - 2 <= py <= y1 + 2):
            continue
        w = len(n) * TXT * 0.6 + 2
        for dx, dy in ((6, -6), (6, 6), (-6 - w, -6), (-6 - w, 6), (10, -12), (10, 12), (-10 - w, -12), (-10 - w, 12)):
            tx, ty = px + dx, py + dy
            caja = (tx - 1, ty - TXT - 1, tx + w, ty + 1)
            if all(caja[2] < q[0] or caja[0] > q[2] or caja[3] < q[1] or caja[1] > q[3] for q in puestos):
                break
        puestos.append(caja)
        L.linea(px, py, tx + (0 if dx > 0 else w), ty - TXT * 0.35, "linea")
        L._el("circle", cx="%.3f" % px, cy="%.3f" % py, r=0.5, **{"class": "punto"})
        L._el("rect", x="%.3f" % (tx - 0.8), y="%.3f" % (ty - TXT - 0.6), width="%.3f" % (w - 0.4), height="%.3f" % (TXT + 1.4),
              **{"class": "caja-etq"})
        L.texto(tx, ty, n, ancla="start", tam=TXT * 0.9)


def _cotas_detalle(L, f, P, dibujo, x0, y0, x1, y1, k, cj=None):
    """Medidas de los elementos del detalle: cadena horizontal con los bordes de cada elemento y cadena vertical."""
    cajas = _cajas(f, dibujo, ("IfcFooting", "IfcColumn", "IfcPlate", "IfcBeam", "IfcMember", "IfcSlab"), cj)
    if not cajas:
        return
    xs, ys = set(), set()
    for e, a, b in cajas:
        for p in ((a[0], a[1], a[2]), (b[0], b[1], b[2])):
            q = P.a_svg(p)
            if x0 - 1 <= q[0] <= x1 + 1:
                xs.add(round(q[0], 1))
            if y0 - 1 <= q[1] <= y1 + 1:
                ys.add(round(q[1], 1))
    xs, ys = sorted(xs), sorted(ys)
    if len(xs) >= 2:
        _cadena_h(L, xs, y1 + 6, k)
    if len(ys) >= 2:
        _cadena_v(L, ys, x1 + 6, k)


def _cadena_h(L, xs, y, k):
    L.linea(xs[0], y, xs[-1], y, "cota")
    for x in xs:
        L.linea(x, y - 1.2, x, y + 1.2, "cota"); L.linea(x - 0.8, y + 0.8, x + 0.8, y - 0.8, "tick")
    alto = False
    for a, b in zip(xs, xs[1:]):
        if b - a > 1:
            alto = (b - a < 6) and not alto              # textos de tramos cortos, alternados en altura
            L.texto((a + b) / 2, y - 0.8 - (2.6 if alto else 0), "%.3f" % ((b - a) / k), tam=TXT * 0.85)
    if len(xs) > 2:
        L.linea(xs[0], y + 5, xs[-1], y + 5, "cota")
        for x in (xs[0], xs[-1]):
            L.linea(x, y + 3.8, x, y + 6.2, "cota"); L.linea(x - 0.8, y + 5.8, x + 0.8, y + 4.2, "tick")
        L.texto((xs[0] + xs[-1]) / 2, y + 4.2, "%.3f" % ((xs[-1] - xs[0]) / k), tam=TXT * 0.85)


def _cadena_v(L, ys, x, k):
    L.linea(x, ys[0], x, ys[-1], "cota")
    for y in ys:
        L.linea(x - 1.2, y, x + 1.2, y, "cota"); L.linea(x - 0.8, y + 0.8, x + 0.8, y - 0.8, "tick")
    alto = False
    for a, b in zip(ys, ys[1:]):
        if b - a > 1:
            alto = (b - a < 6) and not alto
            L.texto(x - 0.8 - (2.6 if alto else 0), (a + b) / 2, "%.3f" % ((b - a) / k), rot=-90, tam=TXT * 0.85)
