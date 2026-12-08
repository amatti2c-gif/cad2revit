"""Orquesta la lectura de planos y genera el modelo intermedio (JSON) que
consume el add-in de Revit. Toda la lógica de 'qué se modela' vive aquí; el
add-in solo construye lo que el JSON indica."""
from __future__ import annotations

import math

import json
import string
from pathlib import Path

from shapely.geometry import Polygon

from . import __version__
from .aberturas import asignar_a_muros, clasificar_inserciones
from .config import Configuracion, ErrorConfiguracion
from .dxf_reader import Segmento, DibujoCAD, leer
from . import entramado as entramado_mod
from . import ejes as ejes_mod
from . import aberturas as aberturas_mod
from . import cortes as cortes_mod
from . import vistas as vistas_mod
from . import marcos as marcos_mod
from . import cotas as cotas_mod
from . import tramos as tramos_mod
from .estructura import (asignar_tipo_muro, contorno_exterior, detectar_columnas, generar_fundaciones,
                         generar_vigas, marcar_estructurales)
from .muros import quitar_encimados, sugerir_capas_muro, Muro, detectar_muros
from .niveles import ajustar_niveles, leer_cotas

ALTURA_POR_DEFECTO = 2.60


# ---------------------------------------------------------------- tipos según LOD
def _simplificar(tipo: dict, modo: str) -> dict:
    nucleo = next(c for c in tipo["capas"] if c["funcion"] == "estructura")
    if modo == "generico":
        return {"nombre": f"Genérico {round(tipo['espesor_total'] * 100)} cm", "estructural": tipo.get("estructural", False),
                "capas": [{"funcion": "estructura", "material": None, "espesor": tipo["espesor_total"]}]}
    return {"nombre": tipo["nombre"], "estructural": tipo.get("estructural", False),
            "capas": [{"funcion": "estructura", "material": nucleo["material"], "espesor": tipo["espesor_total"]}]}


def _tipos_salida(definidos: list[dict], usados: set[str], modo: str) -> tuple[list[dict], dict[str, str]]:
    """Devuelve los tipos a crear y un mapa nombre original -> nombre final."""
    out, mapa = [], {}
    for t in definidos:
        if t["nombre"] not in usados:
            continue
        t2 = dict(t) if modo == "compuesto" else _simplificar(t, modo)
        t2.pop("espesor_total", None)
        mapa[t["nombre"]] = t2["nombre"]
        if all(o["nombre"] != t2["nombre"] for o in out):
            out.append(t2)
    return out, mapa


def _partir_terminacion(tipo: dict) -> tuple[dict, dict | None]:
    """Separa las capas superiores no estructurales (terminación) de una losa."""
    capas = tipo["capas"]
    k = next(i for i, c in enumerate(capas) if c["funcion"] == "estructura")
    if k == 0:
        return tipo, None
    est = {"nombre": f"{tipo['nombre']} - estructura", "estructural": True, "capas": capas[k:]}
    ter = {"nombre": f"{tipo['nombre']} - terminación", "estructural": False, "capas": capas[:k]}
    return est, ter


# ---------------------------------------------------------------- contornos
def _contorno(dib: DibujoCAD, muros: list[Muro], cfg) -> list[tuple[float, float]] | None:
    losas = cfg.estructuracion.get("losas") or {}
    modo = losas.get("contorno", "auto")
    poly = None
    if modo in ("capa", "auto"):
        polis = [Polygon(p) for p in dib.polilineas_en(cfg.capa("losas")) if len(p) >= 3]
        if polis:
            poly = max(polis, key=lambda p: p.area)
    if poly is None and modo in ("muros", "auto"):
        poly = contorno_exterior(muros)
        if poly is not None:
            perim = [m.espesor for m in muros if m.perimetral] or [m.espesor for m in muros]
            e = sorted(perim)[len(perim) // 2]
            borde = losas.get("borde_en", "cara_exterior")
            if borde == "eje":
                poly = poly.buffer(-e / 2, join_style="mitre")
            elif borde == "cara_interior":
                poly = poly.buffer(-e, join_style="mitre")
    if poly is None or poly.is_empty:
        return None
    poly = poly.simplify(0.005)
    coords = [(round(x, 4), round(y, 4)) for x, y in list(poly.exterior.coords)[:-1]]
    return coords


def _nombres_ejes(n: int, estilo: str) -> list[str]:
    if estilo == "letras":
        letras = [c for c in string.ascii_uppercase if c not in "IO"]
        return [letras[i % len(letras)] * (i // len(letras) + 1) for i in range(n)]
    return [str(i + 1) for i in range(n)]


def _caja(dib: DibujoCAD) -> list[float] | None:
    if not dib.segmentos:
        return None
    xs = [p[0] for s in dib.segmentos for p in (s.a, s.b)]
    ys = [p[1] for s in dib.segmentos for p in (s.a, s.b)]
    return [min(xs), min(ys), max(xs), max(ys)]


def _alero_de_cortes(vistas_altura: list[dict]) -> float | None:
    """Altura de alero: de las vistas que muestran la pendiente (cortes/fachadas transversales a la cumbrera);
    una fachada paralela a la cumbrera muestra la cumbrera arriba y no sirve para el alero."""
    inclinadas = [v for v in vistas_altura if v.get("pendiente", 0) >= 3]
    aleros = sorted(v["alero"] for v in (inclinadas or vistas_altura) if v.get("alero"))
    return round(aleros[len(aleros) // 2], 2) if aleros else None


def _limpiar_contorno(cont: list) -> list:
    """Contorno válido para un techo de Revit: sin puntos repetidos ni alineados, sin bordes de menos de
    5 cm y en sentido antihorario."""
    try:
        poli = Polygon(cont).buffer(0)
        if poli.geom_type != "Polygon":
            poli = max(poli.geoms, key=lambda g: g.area)
        poli = Polygon(poli.exterior).simplify(0.02)
        pts = [list(map(lambda v: round(v, 4), q)) for q in list(poli.exterior.coords)[:-1]]
        limpio = []
        for q in pts:
            if not limpio or math.dist(q, limpio[-1]) >= 0.05:
                limpio.append(q)
        if len(limpio) > 3 and math.dist(limpio[0], limpio[-1]) < 0.05:
            limpio.pop()
        if Polygon(limpio).exterior.is_ccw is False:
            limpio.reverse()
        return limpio if len(limpio) >= 3 else cont
    except Exception:
        return cont


def _alinear_a_ejes(a, b, ejes: list, tol: float = 0.35):
    """Lleva un segmento (muro o marco) sobre el eje paralelo más cercano (a menos de `tol`) y sus extremos al
    cruce con el eje perpendicular más cercano. Devuelve (a, b, alineado)."""
    L = math.dist(a, b)
    if L < 1e-6 or not ejes:
        return a, b, False
    u = ((b[0] - a[0]) / L, (b[1] - a[1]) / L)
    m = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    mejor = None
    for e in ejes:
        p, q = e["inicio"], e["fin"]
        le = math.dist(p, q)
        if le < 1e-6:
            continue
        v = ((q[0] - p[0]) / le, (q[1] - p[1]) / le)
        if abs(u[0] * v[1] - u[1] * v[0]) > 0.05:
            continue
        d = abs((m[0] - p[0]) * v[1] - (m[1] - p[1]) * v[0])
        if d <= tol and (mejor is None or d < mejor[0]):
            mejor = (d, p, v)
    if mejor is None:
        return a, b, False
    _, p, v = mejor
    proy = lambda x: (p[0] + v[0] * ((x[0] - p[0]) * v[0] + (x[1] - p[1]) * v[1]),       # noqa: E731
                      p[1] + v[1] * ((x[0] - p[0]) * v[0] + (x[1] - p[1]) * v[1]))
    a2, b2 = proy(a), proy(b)
    # extremos: al cruce con un eje que corta a este (el más cercano, a menos de tol)
    def al_cruce(x):
        best = None
        for e in ejes:
            r, s_ = e["inicio"], e["fin"]
            le = math.dist(r, s_)
            if le < 1e-6:
                continue
            w = ((s_[0] - r[0]) / le, (s_[1] - r[1]) / le)
            den = v[0] * w[1] - v[1] * w[0]
            if abs(den) < 0.2:
                continue
            t = ((r[0] - p[0]) * w[1] - (r[1] - p[1]) * w[0]) / den
            c = (p[0] + v[0] * t, p[1] + v[1] * t)
            dd = math.dist(c, x)
            if dd <= tol and (best is None or dd < best[0]):
                best = (dd, c)
        return best[1] if best else x
    a3, b3 = al_cruce(a2), al_cruce(b2)
    if math.dist(a3, b3) < 0.5 * math.dist(a2, b2) or math.dist(a3, b3) < 0.05:
        # muro corto: sus dos extremos irían al mismo cruce; se deja sobre el eje con su largo
        a3, b3 = a2, b2
    r4 = lambda x: [round(x[0], 4), round(x[1], 4)]           # noqa: E731
    return r4(a3), r4(b3), True


def _muros_a_ejes(modelo: dict, adv: list) -> None:
    """Todos los muros sobre los ejes dibujados (con sus puertas y ventanas); se informan los que no calzan."""
    ejes = modelo.get("ejes") or []
    if not ejes:
        return
    movidos, fuera = 0, []
    for w in modelo["muros"]:
        if w.get("buhardilla"):
            continue
        a, b, ok = _alinear_a_ejes(w["inicio"], w["fin"], ejes)
        if not ok:
            fuera.append(w["id"])
            continue
        if math.dist(a, w["inicio"]) > 1e-4 or math.dist(b, w["fin"]) > 1e-4:
            movidos += 1
            L = math.dist(a, b) or 1.0
            u = ((b[0] - a[0]) / L, (b[1] - a[1]) / L)
            for ab in modelo["aberturas"]:
                if ab["muro"] != w["id"]:
                    continue
                t = (ab["centro"][0] - a[0]) * u[0] + (ab["centro"][1] - a[1]) * u[1]
                ab["centro"] = [round(a[0] + u[0] * t, 4), round(a[1] + u[1] * t, 4)]
            w["inicio"], w["fin"] = a, b
    # muros que tras alinearse quedaron uno sobre otro: se deja uno (con las aberturas de ambos)
    quitar = set()
    for i, w in enumerate(modelo["muros"]):
        for x in modelo["muros"][i + 1:]:
            if w["id"] in quitar or x["id"] in quitar or w["nivel"] != x["nivel"] or w.get("buhardilla") or x.get("buhardilla"):
                continue
            if {tuple(w["inicio"]), tuple(w["fin"])} == {tuple(x["inicio"]), tuple(x["fin"])}:
                quedar, sale = (x, w) if w["id"].startswith(f"{w['nivel']}-M") and not x["id"].startswith(f"{x['nivel']}-M") else (w, x)
                quitar.add(sale["id"])
                for ab in modelo["aberturas"]:
                    if ab["muro"] == sale["id"]:
                        ab["muro"] = quedar["id"]
    if quitar:
        modelo["muros"] = [w for w in modelo["muros"] if w["id"] not in quitar]
        adv.append(f"Muros repetidos sobre el mismo eje (se dejó uno): {', '.join(sorted(quitar))}")
    if movidos:
        adv.append(f"{movidos} muros alineados a los ejes")
    if fuera:
        adv.append(f"{len(fuera)} muros no calzan con ningún eje (a más de 35 cm): {', '.join(fuera[:20])}. "
                   "Agrega el eje que falte en Estructuración para alinearlos")


def _unir_para_vanos(modelo: dict, adv: list) -> None:
    """Una puerta o ventana que no cabe en su muro porque el muro se cortó en un eje (tramos) se queda donde la
    dibujaste: el muro se une con el tramo vecino de la misma línea y el mismo lego. Si aun así no cabe, se
    informa (y se centra en el muro para que Revit pueda crearla)."""
    unidos = []
    cambio = True
    while cambio:
        cambio = False
        muros = {w["id"]: w for w in modelo["muros"]}
        for ab in modelo["aberturas"]:
            w = muros.get(ab["muro"])
            if not w:
                continue
            (x1, y1), (x2, y2) = w["inicio"], w["fin"]
            L = math.hypot(x2 - x1, y2 - y1) or 1.0
            u = ((x2 - x1) / L, (y2 - y1) / L)
            t = (ab["centro"][0] - x1) * u[0] + (ab["centro"][1] - y1) * u[1]
            for lado, sale in ((0, t - ab["ancho"] / 2 < -0.02), (1, t + ab["ancho"] / 2 > L + 0.02)):
                if not sale:
                    continue
                punta = w["inicio"] if lado == 0 else w["fin"]
                hacia = (-u[0], -u[1]) if lado == 0 else u

                def en_linea(q):
                    return abs((q[0] - x1) * u[1] - (q[1] - y1) * u[0]) < 0.03

                def avance(q):
                    return (q[0] - punta[0]) * hacia[0] + (q[1] - punta[1]) * hacia[1]
                # el tramo siguiente de la misma línea y el mismo lego: pegado, o al otro lado del hueco de la puerta
                cands = [x for x in modelo["muros"] if x is not w and x["nivel"] == w["nivel"]
                         and x["tipo"] == w["tipo"] and not x.get("buhardilla")
                         and en_linea(x["inicio"]) and en_linea(x["fin"])
                         and -0.01 <= min(avance(x["inicio"]), avance(x["fin"])) <= ab["ancho"] + 1.5]
                vecino = min(cands, key=lambda x: min(avance(x["inicio"]), avance(x["fin"])), default=None)
                if vecino is None:
                    continue
                lejos = max((vecino["inicio"], vecino["fin"]), key=avance)
                if lado == 0:
                    w["inicio"] = list(lejos)
                else:
                    w["fin"] = list(lejos)
                for x in modelo["aberturas"]:
                    if x["muro"] == vecino["id"]:
                        x["muro"] = w["id"]
                modelo["muros"] = [x for x in modelo["muros"] if x is not vecino]
                unidos.append(f"{w['id']}+{vecino['id']}")
                cambio = True
                break
            if cambio:
                break
    if unidos:
        adv.append("Muros unidos para que quepa su puerta o ventana (cruzaba un eje): " + ", ".join(unidos))
    # lo que aún sobresale por un extremo libre (la puerta está en el hueco junto al muro): el muro se alarga
    alargados = []
    muros = {w["id"]: w for w in modelo["muros"]}
    for ab in modelo["aberturas"]:
        w = muros.get(ab["muro"])
        if not w:
            continue
        (x1, y1), (x2, y2) = w["inicio"], w["fin"]
        L = math.hypot(x2 - x1, y2 - y1) or 1.0
        u = ((x2 - x1) / L, (y2 - y1) / L)
        t = (ab["centro"][0] - x1) * u[0] + (ab["centro"][1] - y1) * u[1]
        t0, t1 = t - ab["ancho"] / 2, t + ab["ancho"] / 2
        if -ab["ancho"] - 0.5 <= t0 < -0.02:
            w["inicio"] = [round(x1 + u[0] * t0, 4), round(y1 + u[1] * t0, 4)]
            alargados.append(w["id"])
        elif L + 0.02 < t1 <= L + ab["ancho"] + 0.5:
            w["fin"] = [round(x1 + u[0] * t1, 4), round(y1 + u[1] * t1, 4)]
            alargados.append(w["id"])
    if alargados:
        adv.append("Muros alargados hasta el borde de su puerta o ventana: " + ", ".join(sorted(set(alargados))))
    # lo que aún no cabe: se ajusta dentro del muro y se avisa
    muros = {w["id"]: w for w in modelo["muros"]}
    for ab in modelo["aberturas"]:
        w = muros.get(ab["muro"])
        if not w:
            continue
        (x1, y1), (x2, y2) = w["inicio"], w["fin"]
        L = math.hypot(x2 - x1, y2 - y1) or 1.0
        u = ((x2 - x1) / L, (y2 - y1) / L)
        t = (ab["centro"][0] - x1) * u[0] + (ab["centro"][1] - y1) * u[1]
        tc = max(ab["ancho"] / 2, min(L - ab["ancho"] / 2, t)) if L >= ab["ancho"] else L / 2
        if abs(tc - t) > 0.02:
            adv.append(f"{ab['id']}: no cabe en {w['id']} donde está dibujada; se corrió {abs(tc - t) * 100:.0f} cm")
            ab["centro"] = [round(x1 + u[0] * tc, 4), round(y1 + u[1] * tc, 4)]


def ab_centro(ab):
    return list(ab.centro) if ab.centro else None


def _al_vidrio(c, u, ancho, espesor, segmentos):
    """Centro y ancho de la ventana según su vidrio: segmento paralelo al muro, dentro de su espesor, del largo de
    la ventana (±10 cm) y a menos de 0,8 m del centro supuesto. None si no hay."""
    mejor = None
    for sg in segmentos:
        dx, dy = sg.b[0] - sg.a[0], sg.b[1] - sg.a[1]
        L = math.hypot(dx, dy)
        if abs(L - ancho) > 0.1 or L < 0.3:
            continue
        if abs(dx / L * u[1] - dy / L * u[0]) > 0.02:
            continue
        mx, my = (sg.a[0] + sg.b[0]) / 2, (sg.a[1] + sg.b[1]) / 2
        perp = abs((mx - c[0]) * u[1] - (my - c[1]) * u[0])
        largo = abs((mx - c[0]) * u[0] + (my - c[1]) * u[1])
        if perp > espesor / 2 + 0.05 or largo > 0.8:
            continue
        if mejor is None or (largo, perp) < mejor[0]:
            mejor = ((largo, perp), (round(c[0] + u[0] * ((mx - c[0]) * u[0] + (my - c[1]) * u[1]), 4),
                                     round(c[1] + u[1] * ((mx - c[0]) * u[0] + (my - c[1]) * u[1]), 4)), round(L, 3))
    return ([mejor[1][0], mejor[1][1]], mejor[2]) if mejor else None


def _centrar_en_vanos_de_ejes(modelo: dict, adv: list) -> None:
    """Una puerta o ventana que casi llena el espacio entre dos ejes perpendiculares a su muro (diferencia de 10 cm o
    menos) queda centrada exactamente entre ellos (p. ej. la puerta doble de 1,80 entre los ejes 3 y 4)."""
    ejes = modelo.get("ejes") or []
    xs = sorted((e["inicio"][0] + e["fin"][0]) / 2 for e in ejes if abs(e["inicio"][0] - e["fin"][0]) < 1e-6)
    ys = sorted((e["inicio"][1] + e["fin"][1]) / 2 for e in ejes if abs(e["inicio"][1] - e["fin"][1]) < 1e-6)
    muros = {w["id"]: w for w in modelo["muros"]}
    centradas = []
    for a in modelo["aberturas"]:
        w = muros.get(a["muro"])
        if not w:
            continue
        horizontal = abs(w["fin"][0] - w["inicio"][0]) >= abs(w["fin"][1] - w["inicio"][1])
        pos, k = (xs, 0) if horizontal else (ys, 1)
        t = a["centro"][k]
        izq = max((v for v in pos if v <= t + 1e-6), default=None)
        der = min((v for v in pos if v >= t - 1e-6), default=None)
        if izq is None or der is None or der - izq < 0.3:
            continue
        if -0.02 <= (der - izq) - a["ancho"] <= 0.10 and abs(t - (izq + der) / 2) > 1e-4:
            c = list(a["centro"])
            c[k] = round((izq + der) / 2, 4)
            a["centro"] = c
            centradas.append(a["id"])
    if centradas:
        adv.append("Centradas entre sus dos ejes (llenan ese espacio): " + ", ".join(centradas))


def _centrar_en_muro(modelo: dict, adv: list) -> None:
    """Simetría: una ventana casi al centro de su muro queda centrada (después de unir muros para los vanos)."""
    ejes = modelo.get("ejes") or []
    xs = sorted((e["inicio"][0] + e["fin"][0]) / 2 for e in ejes if abs(e["inicio"][0] - e["fin"][0]) < 1e-6)
    ys = sorted((e["inicio"][1] + e["fin"][1]) / 2 for e in ejes if abs(e["inicio"][1] - e["fin"][1]) < 1e-6)
    muros = {w["id"]: w for w in modelo["muros"]}
    # simetría: una ventana casi al centro de su muro (35 cm o menos, medido entre los ejes de sus extremos) queda
    # centrada (p. ej. la ventana del frontón, al medio entre los ejes de borde)
    simetricas = []
    for a in modelo["aberturas"]:
        w = muros.get(a["muro"])
        if not w or a.get("categoria") != "ventana":
            continue
        horizontal = abs(w["fin"][0] - w["inicio"][0]) >= abs(w["fin"][1] - w["inicio"][1])
        pos, k = (xs, 0) if horizontal else (ys, 1)
        e0, e1 = sorted((w["inicio"][k], w["fin"][k]))
        e0 = min(pos, key=lambda v: abs(v - e0), default=e0) if pos and min(abs(v - e0) for v in pos) <= 0.35 else e0
        e1 = min(pos, key=lambda v: abs(v - e1), default=e1) if pos and min(abs(v - e1) for v in pos) <= 0.35 else e1
        medio, t = (e0 + e1) / 2, a["centro"][k]
        if e1 - e0 < a["ancho"] + 0.2 or abs(t - medio) > 0.35 or abs(t - medio) < 1e-4:
            continue
        otras = [o for o in modelo["aberturas"] if o is not a and o.get("muro") == a["muro"]]
        if any(abs(o["centro"][k] - medio) < (o["ancho"] + a["ancho"]) / 2 for o in otras):
            continue
        c = list(a["centro"])
        c[k] = round(medio, 4)
        a["centro"] = c
        simetricas.append(f"{a['id']} ({abs(t - medio):.2f} m)")
    if simetricas:
        adv.append("Centradas en su muro (simetría): " + ", ".join(simetricas))


def _ediciones_muros(modelo: dict, cfg, adv: list, hechos_q: set, hechos_e: set, avisar: bool) -> None:
    """Aplica muros_quitar y muros_editar del proyecto. hechos_* recuerdan qué ediciones ya calzaron con un muro;
    con avisar=True (última pasada) se advierte de las que no calzaron con ninguno."""
    def calza(d, q):
        qa, qb = tuple(q.get("inicio") or ()), tuple(q.get("fin") or ())
        return (d["nivel"] == q.get("nivel") and len(qa) == 2 and len(qb) == 2
                and ((math.dist(d["inicio"], qa) <= 0.2 and math.dist(d["fin"], qb) <= 0.2)
                     or (math.dist(d["inicio"], qb) <= 0.2 and math.dist(d["fin"], qa) <= 0.2)))

    def separar(q, excluir_dibujados):
        """Si la edición cubre solo una parte de un muro (p. ej. el plano unió dos tramos), el muro se corta y queda
        como muro aparte la parte cubierta. Devuelve el muro (pieza) que calza con la edición, o None."""
        qa, qb = q.get("inicio"), q.get("fin")
        if not qa or not qb or len(qa) != 2 or len(qb) != 2:
            return None
        if "-M" not in str(q.get("id") or ""):
            return None                           # solo muros del plano (los de tramos y los dibujados no se unen)
        for d in list(modelo["muros"]):
            if d["nivel"] != q.get("nivel") or d.get("buhardilla") or "-M" not in d["id"]:
                continue
            (x1, y1), (x2, y2) = d["inicio"], d["fin"]
            L = math.hypot(x2 - x1, y2 - y1)
            if L < 0.1:
                continue
            u = ((x2 - x1) / L, (y2 - y1) / L)
            if any(abs((p[0] - x1) * u[1] - (p[1] - y1) * u[0]) > 0.05 for p in (qa, qb)):
                continue
            ta, tb = sorted(((p[0] - x1) * u[0] + (p[1] - y1) * u[1]) for p in (qa, qb))
            if ta < -0.2 or tb > L + 0.2 or tb - ta < 0.1:
                continue
            ta, tb = max(ta, 0.0), min(tb, L)
            P = lambda t: [round(x1 + u[0] * t, 4), round(y1 + u[1] * t, 4)]      # noqa: E731
            piezas = [(0.0, ta), (ta, tb), (tb, L)]
            nuevos = []
            for k, (t0, t1) in enumerate(piezas):
                if t1 - t0 < 0.05:
                    continue
                nuevos.append(dict(d, id=d["id"] if k == 1 else f"{d['id']}{'abc'[k]}", inicio=P(t0), fin=P(t1),
                                   _t=(t0, t1)))
            pieza = next(n for n in nuevos if n["id"] == d["id"])
            i = modelo["muros"].index(d)
            modelo["muros"][i:i + 1] = [{k: v for k, v in n.items() if k != "_t"} for n in nuevos]
            for ab in modelo["aberturas"]:                 # cada abertura queda en la pieza donde está
                if ab["muro"] != d["id"]:
                    continue
                t = (ab["centro"][0] - x1) * u[0] + (ab["centro"][1] - y1) * u[1]
                dueno = next((n for n in nuevos if n["_t"][0] - 1e-6 <= t <= n["_t"][1] + 1e-6), None)
                if dueno:
                    ab["muro"] = dueno["id"]
            return next(m for m in modelo["muros"] if m["id"] == pieza["id"])
        return None

    def contenidos(q):
        """Tramos de muro que caen enteros dentro de la edición (el plano los cortó en varios, o un eje nuevo de las
        cotas dividió el tramo en dos)."""
        qa, qb = q.get("inicio"), q.get("fin")
        qid = str(q.get("id") or "")
        clase = "-M" if "-M" in qid else "-T" if "-T" in qid else None      # muros del plano o de tramos
        if not qa or not qb or len(qa) != 2 or len(qb) != 2 or clase is None:
            return []
        L = math.dist(qa, qb)
        if L < 0.1:
            return []
        u = ((qb[0] - qa[0]) / L, (qb[1] - qa[1]) / L)
        out = []
        for d in modelo["muros"]:
            if d["nivel"] != q.get("nivel") or clase not in d["id"] or d.get("buhardilla"):
                continue
            if any(abs((p[0] - qa[0]) * u[1] - (p[1] - qa[1]) * u[0]) > 0.05 for p in (d["inicio"], d["fin"])):
                continue
            ts = [(p[0] - qa[0]) * u[0] + (p[1] - qa[1]) * u[1] for p in (d["inicio"], d["fin"])]
            if min(ts) >= -0.2 and max(ts) <= L + 0.2:
                out.append(d)
        return out if len(out) > 1 else []

    fuera = set()
    for i, q in enumerate(cfg.proyecto.get("muros_quitar") or [], 1):
        # los muros dibujados en la app se borran de su propia lista, no con «quitar»
        hallados = {d["id"] for d in modelo["muros"] if calza(d, q) and d.get("capa_cad") != "dibujado en la app"}
        hallados |= {d["id"] for d in contenidos(q)}
        if not hallados:
            pieza = separar(q, True)
            if pieza:
                hallados = {pieza["id"]}
        if hallados:
            hechos_q.add(i)
            for hid in hallados:                  # qué «quitar» (índice en muros_quitar) sacó cada muro
                modelo.setdefault("_quitados_por", {}).setdefault(hid, []).append(i - 1)
        elif avisar and i not in hechos_q:
            adv.append(f"Muro quitado {i} ({q.get('nivel')}): ya no está en el modelo; no hay nada que quitar")
        fuera |= hallados
    if fuera:
        # sus puertas y ventanas no se pierden: se pasan al muro que quede en su lugar (ver _realojar)
        dirs = {d["id"]: (d["nivel"], d["inicio"], d["fin"]) for d in modelo["muros"] if d["id"] in fuera}
        modelo["muros"] = [d for d in modelo["muros"] if d["id"] not in fuera]
        modelo.setdefault("_huerfanas", []).extend(
            dict(a, _nivel=dirs[a["muro"]][0], _linea=[dirs[a["muro"]][1], dirs[a["muro"]][2]])
            for a in modelo["aberturas"] if a["muro"] in fuera)
        modelo["aberturas"] = [a for a in modelo["aberturas"] if a["muro"] not in fuera]
        adv.append(f"Muros quitados en la app: {', '.join(sorted(fuera))}")

    for i, q in enumerate(cfg.proyecto.get("muros_editar") or [], 1):
        hallados = [d for d in modelo["muros"] if calza(d, q)] or contenidos(q)
        if not hallados:
            pieza = separar(q, False)
            if pieza:
                hallados = [pieza]
        if not hallados:
            if avisar and i not in hechos_e:
                adv.append(f"Muro editado {i} ({q.get('nivel')}): ya no está en el modelo; no se aplica")
            continue
        hechos_e.add(i)
        t = cfg.tipo_muro(q["tipo"]) if q.get("tipo") else None
        if q.get("tipo") and t is None:
            adv.append(f"Muro editado {i}: el lego '{q['tipo']}' no está en el catálogo; se mantiene el tipo")
        for d in hallados:
            if t:
                d["tipo"] = q["tipo"]
            if q.get("estructural") is not None:
                d["estructural"] = bool(q["estructural"])
            d["editado"] = True


def _realojar(modelo: dict, adv: list) -> None:
    """Puertas y ventanas cuyo muro se eliminó en la app: pasan al muro que quedó en su lugar (dibujado, de un
    tramo u otro del plano), paralelo y a menos de 45 cm; si no hay ninguno, se informa."""
    huerfanas = modelo.pop("_huerfanas", [])
    if not huerfanas:
        return
    movidas, perdidas = 0, []
    for a in huerfanas:
        a = dict(a)
        nivel = a.pop("_nivel", None) or a["id"].split("-")[0]
        linea = a.pop("_linea", None)
        estricta = a.pop("_estricta", False)      # puerta: su muro va de la bisagra a la jamba, no en otra dirección
        u0 = None
        if linea:
            L0 = math.dist(linea[0], linea[1]) or 1.0
            u0 = ((linea[1][0] - linea[0][0]) / L0, (linea[1][1] - linea[0][1]) / L0)
        mejor = None
        for w in modelo["muros"]:
            if w["nivel"] != nivel or w.get("buhardilla"):
                continue
            (x1, y1), (x2, y2) = w["inicio"], w["fin"]
            L = math.hypot(x2 - x1, y2 - y1)
            if L < 0.3:
                continue
            ux, uy = (x2 - x1) / L, (y2 - y1) / L
            otra_dir = bool(u0) and abs(ux * u0[1] - uy * u0[0]) > 0.17   # se prefiere la dirección del muro original
            if otra_dir and estricta:
                continue
            dx, dy = a["centro"][0] - x1, a["centro"][1] - y1
            t, d = dx * ux + dy * uy, abs(dx * uy - dy * ux)
            # una puerta puede quedar en el hueco junto al extremo del muro (se une o se alarga después)
            holgura = a["ancho"] / 2 + 0.3 if a["categoria"] == "puerta" else 0.05
            if d > 0.45 or not (-holgura <= t <= L + holgura):
                continue
            holgura = min(t, L - t) - a["ancho"] / 2           # que el vano quepa en el muro
            nota = (otra_dir, holgura < -0.05, d)
            if mejor is None or nota < mejor[0]:
                # sin correrla: si no cabe, se une con el muro vecino o se alarga (_unir_para_vanos)
                tc = t if a["categoria"] == "puerta" else min(max(t, 0.0), L)
                mejor = (nota, w, (round(x1 + ux * tc, 4), round(y1 + uy * tc, 4)))
        if mejor:
            _, w, c = mejor
            modelo["aberturas"].append(dict(a, muro=w["id"], centro=list(c)))
            movidas += 1
        else:
            perdidas.append(a["id"])
            # se conserva: en Revit el vano se abre en el muro que el usuario tenga en ese lugar
            modelo.setdefault("aberturas_sin_muro", []).append(dict(
                {k: v for k, v in a.items() if not k.startswith("_")}, nivel=nivel, linea=linea))
    if movidas:
        adv.append(f"{movidas} puertas/ventanas de muros eliminados en la app pasaron al muro que quedó en su lugar")
    if perdidas:
        adv.append(f"{len(perdidas)} puertas/ventanas quedaron sin muro: se eliminó el suyo y no hay otro en su lugar "
                   "(si dibujaste muros dejando el hueco, el vano ya queda abierto): " + ", ".join(perdidas[:15]))


def _planos_techo(modelo: dict, sup: str | None) -> list:
    """Planos del techo inclinado si el nivel superior es el de la cubierta (los marcos de ese piso lo siguen)."""
    cub_nivel = next((l["nivel"] for l in modelo["losas"] if l.get("cubierta")), None)
    return marcos_mod.planos_de_cubierta(modelo.get("cubierta")) if sup and sup == cub_nivel else []


def _calzar(techo: list, planta: list) -> tuple[float, float]:
    """Desplazamiento que lleva el contorno del techo sobre el de la planta con la mayor coincidencia
    (área común / área unida): búsqueda gruesa de ±4 m cada 10 cm alrededor de los centros y luego fina."""
    from shapely import affinity
    t0, p0 = Polygon(techo).buffer(0), Polygon(planta).buffer(0)
    if t0.is_empty or p0.is_empty:
        return 0.0, 0.0
    (ax0, ay0, ax1, ay1), (bx0, by0, bx1, by1) = t0.bounds, p0.bounds
    cx, cy = (bx0 + bx1 - ax0 - ax1) / 2, (by0 + by1 - ay0 - ay1) / 2

    def calce(dx, dy):
        t = affinity.translate(t0, dx, dy)
        u = t.union(p0).area
        return t.intersection(p0).area / u if u else 0.0

    mejor = (calce(cx, cy), cx, cy)
    for paso, radio in ((0.1, 4.0), (0.01, 0.1)):
        n = int(round(radio / paso))
        bx, by = mejor[1], mejor[2]
        for i in range(-n, n + 1):
            for j in range(-n, n + 1):
                c = calce(bx + i * paso, by + j * paso)
                if c > mejor[0] + 1e-9:
                    mejor = (c, bx + i * paso, by + j * paso)
    return round(mejor[1], 3), round(mejor[2], 3)


def _unir_paralelas(lineas: list, sep: float = 0.3) -> list:
    out = []
    usadas = set()
    for i, (a, b) in enumerate(lineas):
        if i in usadas:
            continue
        L = math.dist(a, b) or 1.0
        u = ((b[0] - a[0]) / L, (b[1] - a[1]) / L)
        grupo = [(a, b)]
        for j in range(i + 1, len(lineas)):
            c, d = lineas[j]
            Lj = math.dist(c, d) or 1.0
            if abs((d[0] - c[0]) / Lj * u[1] - (d[1] - c[1]) / Lj * u[0]) > 0.02:
                continue
            dist = abs((c[0] - a[0]) * u[1] - (c[1] - a[1]) * u[0])
            ta = sorted(((c[0] - a[0]) * u[0] + (c[1] - a[1]) * u[1], (d[0] - a[0]) * u[0] + (d[1] - a[1]) * u[1]))
            if dist < sep and min(ta[1], L) - max(ta[0], 0.0) > 0.5 * min(L, Lj):
                grupo.append((c, d))
                usadas.add(j)
        if len(grupo) == 1:
            out.append((a, b))
            continue
        # desplazamiento medio, perpendicular a la primera línea
        nrm = (-u[1], u[0])
        off = sum((c[0] - a[0]) * nrm[0] + (c[1] - a[1]) * nrm[1] for c, _ in grupo) / len(grupo)
        out.append(((a[0] + nrm[0] * off, a[1] + nrm[1] * off), (b[0] + nrm[0] * off, b[1] + nrm[1] * off)))
    return out


def _ajuste_por_cortes(vistas_altura, lineas, cumbreras, muros_planta, cont, contorno_planta=None):
    """Desplazamiento de la planta de techo para que, en cada corte marcado en la planta, la cumbrera quede a la
    distancia de los muros que mide el corte. Un corte simétrico (cumbrera al centro de sus muros) manda sobre los
    demás y deja la cumbrera exactamente al centro de los muros de la planta. Devuelve (dx, dy, detalle) o None."""
    movs = []
    for v in vistas_altura:
        med, letra = v.get("medidas"), v.get("letra")
        if not med or letra not in lineas:
            continue
        a, b = lineas[letra]
        L = math.dist(a, b)
        if L < 1:
            continue
        u = ((b[0] - a[0]) / L, (b[1] - a[1]) / L)
        ancho_corte = med["muro_der"] - med["muro_izq"]
        opciones = []
        # caras de los muros que cruzan la línea de corte (un muro cortado por una ventana grande cuenta igual)
        caras = []
        for m in muros_planta:
            (xa, ya), (xb, yb) = m.a, m.b
            dx, dy = xb - xa, yb - ya
            lm = math.hypot(dx, dy)
            den = u[0] * dy - u[1] * dx
            if lm < 1e-9 or abs(den) < 1e-9:
                continue
            t = ((xa - a[0]) * dy - (ya - a[1]) * dx) / den
            k = ((xa - a[0]) * u[1] - (ya - a[1]) * u[0]) / den
            holgura = 2.0 / lm
            if -0.5 <= t <= L + 0.5 and -holgura <= k <= 1 + holgura:
                medio = m.espesor / 2 / max(0.2, abs(den) / lm)
                caras += [t - medio, t + medio]
        if len(caras) >= 2:
            opciones.append((min(caras), max(caras)))
        if contorno_planta and len(contorno_planta) >= 3:
            from shapely.geometry import LineString, Polygon
            try:
                cruce = Polygon(contorno_planta).intersection(
                    LineString([(a[0] - u[0] * 2, a[1] - u[1] * 2), (b[0] + u[0] * 2, b[1] + u[1] * 2)]))
                ts = [(q[0] - a[0]) * u[0] + (q[1] - a[1]) * u[1]
                      for g in getattr(cruce, "geoms", [cruce]) for q in getattr(g, "coords", [])]
                if len(ts) >= 2:
                    opciones.append((min(ts), max(ts)))
            except Exception:
                pass
        opciones = [o for o in opciones if abs((o[1] - o[0]) - ancho_corte) <= 0.4]
        if not opciones:
            continue
        f0, f1 = min(opciones, key=lambda o: abs((o[1] - o[0]) - ancho_corte))
        # la cumbrera de la planta de techo que cruza este corte
        mejor = None
        for c0, c1 in cumbreras:
            cx, cy = c1[0] - c0[0], c1[1] - c0[1]
            den = u[0] * cy - u[1] * cx
            if abs(den) < 1e-9:
                continue
            t = ((c0[0] - a[0]) * cy - (c0[1] - a[1]) * cx) / den
            k = ((c0[0] - a[0]) * u[1] - (c0[1] - a[1]) * u[0]) / den
            if -0.01 <= k <= 1.01 and f0 < t < f1:
                lc = math.hypot(cx, cy)
                centro = abs(t - (f0 + f1) / 2)
                if mejor is None or centro < mejor[0]:
                    mejor = (centro, t, (-cy / lc, cx / lc))
        if mejor is None:
            continue
        _, t_r, nrm = mejor
        d_izq, d_der = med["cumbrera"] - med["muro_izq"], med["muro_der"] - med["cumbrera"]
        simetrico = abs(d_izq - d_der) < 0.06
        if simetrico:
            t_obj = (f0 + f1) / 2                       # simétrico: exactamente al centro de los muros
        else:
            # el corte puede mirarse desde cualquier lado: la orientación más cercana a la planta de techo
            t_obj = min((f0 + d_izq, f1 - d_izq), key=lambda t: abs(t - t_r))
        # se mueve perpendicular a la cumbrera (la línea de corte puede no ser exactamente perpendicular)
        un = u[0] * nrm[0] + u[1] * nrm[1]
        d = (t_obj - t_r) * un
        movs.append((simetrico, d, nrm, f"{letra}-{letra}" + (" simétrico" if simetrico else "")))
    if not movs:
        return None
    if any(x[0] for x in movs):
        movs = [x for x in movs if x[0]]
    mx = sum(d * n[0] for _, d, n, _ in movs) / len(movs)
    my = sum(d * n[1] for _, d, n, _ in movs) / len(movs)
    if math.hypot(mx, my) < 1e-4 or math.hypot(mx, my) > 1.0:
        return None
    return mx, my, "corte " + ", ".join(x[3] for x in movs)


def _simetrizar_aleros(cont: list, bordes: list, cumbreras: list, tol: float = 0.15) -> tuple[list, str | None]:
    """Si los aleros extremos a ambos lados de la cumbrera vuelan casi lo mismo, quedan exactamente iguales
    (centrados en la cumbrera): las diferencias de dibujo de unos centímetros no deben romper la simetría."""
    if not cumbreras or len(bordes) < 2:
        return cont, None
    c0, c1 = max(cumbreras, key=lambda c: math.dist(*c))
    lc = math.dist(c0, c1) or 1.0
    u = ((c1[0] - c0[0]) / lc, (c1[1] - c0[1]) / lc)
    nrm = (-u[1], u[0])
    S = lambda p: (p[0] - c0[0]) * nrm[0] + (p[1] - c0[1]) * nrm[1]     # noqa: E731
    n = len(cont)
    paralelos = []
    for i in bordes:
        p, q = cont[i], cont[(i + 1) % n]
        L = math.dist(p, q) or 1.0
        if abs(((q[0] - p[0]) * nrm[0] + (q[1] - p[1]) * nrm[1]) / L) < 0.02:
            paralelos.append((S(p) + S(q)) / 2)
    if len(paralelos) < 2:
        return cont, None
    s_lo, s_hi = min(paralelos), max(paralelos)
    if not (s_lo < 0 < s_hi) or abs(-s_lo - s_hi) > tol or abs(-s_lo - s_hi) < 1e-4:
        return cont, None
    medio = (s_hi - s_lo) / 2
    out = []
    for p in cont:
        s = S(p)
        if abs(s - s_lo) < 0.005:
            d = -medio - s
        elif abs(s - s_hi) < 0.005:
            d = medio - s
        else:
            d = 0.0
        out.append([round(p[0] + nrm[0] * d, 4), round(p[1] + nrm[1] * d, 4)])
    return out, f"aleros iguales a ambos lados de la cumbrera ({medio:.2f} m), antes {-s_lo:.2f} y {s_hi:.2f} m"


def _cubierta(contorno, techo_cad, vistas_altura, dib_planta, adv, modelo, muros_planta=()) -> dict:
    """Forma de la cubierta: contorno de la planta de techo (alineado con la planta) o de la planta,
    pendiente desde cortes/fachadas y cumbrera desde la planta de techo o desde el corte más inclinado."""
    pendiente = max((v["pendiente"] for v in vistas_altura), default=0.0)
    cont = [list(p) for p in contorno]
    cumbreras, limatones = [], 0
    if techo_cad:
        # la planta de techo está dibujada en otro lugar: se lleva sobre la planta buscando el desplazamiento
        # con el que más calza su forma (no basta centrar: alas y accesos sobresalen distinto en cada una)
        # con cotas de ejes: se calza sobre la planta original y luego se reajusta igual que ella
        reaj = modelo.get("_reajuste")
        base = [list(reaj.inversa().p(q)) for q in contorno] if reaj else contorno
        dx, dy = _calzar(techo_cad["contorno"], base)
        R = (lambda q: reaj.p(q)) if reaj else (lambda q: (q[0], q[1]))          # noqa: E731
        cont = [[round(v, 3) for v in R((x + dx, y + dy))] for x, y in techo_cad["contorno"]]
        cumbreras = [(R((a[0] + dx, a[1] + dy)), R((b[0] + dx, b[1] + dy))) for a, b in techo_cad["cumbreras"]]
        limatones = techo_cad["limatones"]
        lineas_techo = [(R((a[0] + dx, a[1] + dy)), R((b[0] + dx, b[1] + dy))) for a, b in techo_cad.get("lineas", [])]
    else:
        lineas_techo = []
    # cortes marcados en la planta: letra -> línea de corte
    letras = {v["letra"] for v in vistas_altura if v.get("letra")}
    lineas = cortes_mod.marcas_corte(dib_planta, letras) if letras else {}
    for v in vistas_altura:
        linea = lineas.get(v.get("letra"))
        modelo["cortes"].append(dict(titulo=v["titulo"], tipo=v["tipo"], letra=v.get("letra"),
                                     linea=[list(linea[0]), list(linea[1])] if linea else None,
                                     alero=v["alero"], cumbrera=v["cumbrera"], pendiente=v["pendiente"]))
        if v.get("letra") and not linea:
            adv.append(f"{v['titulo']}: no se encontró la marca de corte {v['letra']} en la planta")
    # una cumbrera dibujada como dos líneas paralelas muy juntas (el caballete) es una sola: su eje
    cumbreras = _unir_paralelas(cumbreras)
    # Los cortes mandan: la planta de techo se corre (a lo largo de cada corte) hasta que la cumbrera quede
    # donde el corte la mide respecto de las caras exteriores de los muros
    if techo_cad and cumbreras and muros_planta:
        # los muros se miden ya alineados a los ejes (como quedarán en el modelo)
        if modelo.get("ejes"):
            from dataclasses import replace as _repl
            alineados = []
            for m_ in muros_planta:
                a_, b_, ok = _alinear_a_ejes(list(m_.a), list(m_.b), modelo["ejes"])
                alineados.append(_repl(m_, a=tuple(a_), b=tuple(b_)) if ok else m_)
            muros_planta = alineados
        mov = _ajuste_por_cortes(vistas_altura, lineas, cumbreras, muros_planta, cont, contorno)
        if mov:
            mx, my, detalle = mov
            cont = [[round(x + mx, 3), round(y + my, 3)] for x, y in cont]
            cumbreras = [((a[0] + mx, a[1] + my), (b[0] + mx, b[1] + my)) for a, b in cumbreras]
            lineas_techo = [((a[0] + mx, a[1] + my), (b[0] + mx, b[1] + my)) for a, b in lineas_techo]
            adv.append(f"Cubierta ubicada según los cortes ({detalle}): planta de techo corrida "
                       f"{math.hypot(mx, my) * 100:.0f} cm")
    dir_cumbrera = None
    inclinados = [v for v in vistas_altura if v.get("letra") in lineas and v["pendiente"] >= 3]
    if inclinados and not cumbreras:
        a, b = lineas[max(inclinados, key=lambda v: v["pendiente"])["letra"]]
        dir_cumbrera = (-(b[1] - a[1]), b[0] - a[0])        # la cumbrera es perpendicular al corte
    cont = _limpiar_contorno(cont)
    forma = cortes_mod.cubierta(cont, cumbreras, limatones, pendiente, dir_cumbrera)
    # el achurado de la planta de techo dice, borde por borde, por dónde escurre el agua (pendiente) y dónde
    # hay frontón: así se leen techos con varias cumbreras (p. ej. un acceso a dos aguas perpendicular)
    if forma["forma"] != "plana" and lineas_techo:
        por_achurado = cortes_mod.bordes_por_achurado(cont, lineas_techo)
        conocidos = [i for i, v in enumerate(por_achurado) if v is not None]
        if len(conocidos) >= 0.6 * len(cont) and sum(1 for v in por_achurado if v) >= 2:
            bordes = [i for i, v in enumerate(por_achurado) if v or (v is None and i in forma["bordes_pendiente"])]
            if bordes != forma["bordes_pendiente"]:
                adv.append("Cubierta: pendientes de cada borde leídas del achurado de la planta de techo "
                           f"({len(bordes)} bordes con pendiente, {len(cont) - len(bordes)} frontones)")
            forma = {"forma": "varias aguas" if len(bordes) > 2 else forma["forma"], "bordes_pendiente": bordes}
    if forma["forma"] != "plana" and not forma["bordes_pendiente"]:
        adv.append("Cubierta: no se pudo saber qué bordes llevan pendiente; se deja plana")
        forma = {"forma": "plana", "bordes_pendiente": []}
    # cuerpos del techo: cumbrera, pendiente y altura de alero de cada agua (consistente con las elevaciones)
    extra = {}
    if forma["forma"] in ("dos aguas", "varias aguas") and cumbreras:
        cont, nota = _simetrizar_aleros(cont, forma["bordes_pendiente"], cumbreras)
        if nota:
            adv.append("Cubierta: " + nota)
    if forma["forma"] in ("dos aguas", "varias aguas"):
        frontones = [fa for v in vistas_altura for fa in v.get("aguas") or []]
        cota_cub = next((nv["cota"] for nv in modelo["niveles"][::-1]), None) if modelo.get("niveles") else None
        cu = cortes_mod.cuerpos(cont, forma["bordes_pendiente"], pendiente, cumbreras, frontones, cota_cub)
        if cu:
            extra = cu
            for k, c in enumerate(cu["cuerpos"]):
                bs = [b for b, ck in zip(forma["bordes_pendiente"], cu["cuerpos_bordes"]) if ck == k]
                bajo = min(z for z, ck in zip(cu["alturas_bordes"], cu["cuerpos_bordes"]) if ck == k)
                altos = [z - bajo for z, ck in zip(cu["alturas_bordes"], cu["cuerpos_bordes"]) if ck == k and z - bajo > 0.05]
                adv.append(f"Cubierta, cuerpo {k + 1} ({len(bs)} aguas): pendiente {c['pendiente']}°, cumbrera a "
                           f"{c['alto']:.2f} m sobre el nivel de cubierta" + (f"; {len(altos)} alero(s) más alto(s) para llegar a la "
                                                                  f"misma cumbrera (hasta {max(altos):.2f} m)" if altos else ""))
    if vistas_altura:
        adv.append(f"Cubierta {forma['forma']}" + (f", pendiente {pendiente}°" if forma["forma"] != "plana" else "")
                   + f" (de {len(vistas_altura)} cortes/fachadas" + (" y la planta de techo)" if techo_cad else ")"))
    return {"forma": forma["forma"], "contorno": cont, "pendiente": pendiente if forma["forma"] != "plana" else 0.0,
            "bordes_pendiente": forma["bordes_pendiente"],
            "cumbreras": [[list(a), list(b)] for a, b in cumbreras], "aleros_de_planta_de_techo": bool(techo_cad),
            **extra}


# ---------------------------------------------------------------- principal
def _verificar_archivos(cfg: Configuracion) -> None:
    faltan = [r for r in [p["archivo"] for p in cfg.proyecto.get("plantas") or []]
              + [vistas_mod.archivo_de(e) for e in cfg.proyecto.get("elevaciones") or []]
              + ([vistas_mod.archivo_de(cfg.proyecto["techo"])] if cfg.proyecto.get("techo") else [])
              if not cfg.ruta(r).exists()]
    if faltan:
        raise ErrorConfiguracion("No se encuentran estos planos (revisa proyecto.yaml):\n  - " + "\n  - ".join(faltan))


def construir_modelo(cfg: Configuracion) -> dict:
    _verificar_archivos(cfg)
    lod = cfg.lod
    adv: list[str] = []
    unidades = cfg.capas_cad.get("unidades", "auto")
    det = cfg.deteccion

    # Niveles
    elevaciones = [vistas_mod.vista(leer(cfg.ruta(vistas_mod.archivo_de(e)), unidades), e)
                   for e in cfg.proyecto.get("elevaciones") or []]
    patron_nivel = cfg.capas_cad.get("patron_nivel", r"([+-]?\d+[.,]\d+)")
    vistas_altura = []          # cortes y fachadas: alero, cumbrera, pendiente, y letra del corte
    for e, dib_e in zip(cfg.proyecto.get("elevaciones") or [], elevaciones):
        zonas, zonas_dib = vistas_mod.zonas_reales(e), vistas_mod.zonas_de(e)
        caja = zonas[0] if zonas else _caja(dib_e)
        if caja is None:
            continue
        pf = cortes_mod.perfil(dib_e, caja, patron_nivel)
        tit = cortes_mod.titulos(leer(cfg.ruta(vistas_mod.archivo_de(e)), unidades), [zonas_dib[0] if zonas_dib else caja]).get(0)
        if pf:
            vistas_altura.append(dict(pf, titulo=tit[2] if tit else Path(vistas_mod.archivo_de(e)).name,
                                      tipo=tit[0] if tit else "elevacion", letra=tit[1] if tit else None,
                                      aguas=[(w, g, round(y - pf["base"], 3)) for w, g, y in cortes_mod.aguas(dib_e, caja)],
                                      medidas=cortes_mod.medidas_corte(dib_e, caja, pf["base"])))
    techo_cad = None
    if cfg.proyecto.get("techo"):
        t = cfg.proyecto["techo"]
        techo_cad = cortes_mod.techo(vistas_mod.vista(leer(cfg.ruta(vistas_mod.archivo_de(t)), unidades), t))
        if techo_cad is None:
            adv.append("Planta de techo: no se pudo leer el contorno de la cubierta; se usa el de la planta")
    cotas = leer_cotas(elevaciones, cfg.capas_cad.get("patron_nivel", r"([+-]?\d+[.,]\d+)"), cfg.capa("niveles"))
    niveles = ajustar_niveles(cfg.proyecto["niveles"], cotas, adv)
    alero = _alero_de_cortes(vistas_altura)
    con_planta = {p["nivel"] for p in cfg.proyecto.get("plantas") or []}
    # niveles sin planta entre medio (p. ej. N2 en un edificio de un piso): se omiten; el último se conserva (techo)
    if con_planta and len(niveles) > 2:
        sobran = [n["nombre"] for n in niveles[:-1] if n["nombre"] not in con_planta]
        if sobran:
            niveles = [n for n in niveles if n["nombre"] not in sobran]
            adv.append(f"Niveles sin planta omitidos: {', '.join(sobran)} (el edificio tiene planta en "
                       f"{', '.join(n['nombre'] for n in niveles if n['nombre'] in con_planta)})")
    if alero and len(niveles) > 1 and niveles[-1]["nombre"] not in con_planta:
        sup_n, previo = niveles[-1], niveles[-2]["cota"]
        if alero > previo + 1.5 and abs(sup_n["cota"] - alero) > 0.05:
            adv.append(f"Nivel {sup_n['nombre']}: cota {sup_n['cota']} reemplazada por {alero} "
                       "(altura de alero leída de los cortes/fachadas)")
            sup_n["cota"] = alero
    orden = [n["nombre"] for n in niveles]

    def siguiente(nivel: str) -> str | None:
        i = orden.index(nivel)
        return orden[i + 1] if i + 1 < len(orden) else None

    modelo = {
        "version": __version__, "unidades": "m", "proyecto": cfg.proyecto.get("nombre", ""),
        "lod": lod, "sistema_estructural": cfg.estructuracion.get("sistema"),
        "materiales": cfg.materialidades.get("materiales", []),
        "niveles": niveles, "ejes": [], "tipos_muro": [], "tipos_losa": [],
        "muros": [], "aberturas": [], "losas": [], "cielos": [], "columnas": [], "vigas": [],
        "fundaciones": {"corridas": [], "aisladas": []}, "recintos": [], "entramados": [], "marcos": [], "tramos": [], "advertencias": adv,
        "cortes": [], "cubierta": None,
    }
    cota = {n["nombre"]: n["cota"] for n in niveles}

    # Cotas de ejes (grilla de medidas cerradas): todo el plano y las ediciones se reajustan tramo a tramo entre ejes
    ejes_base_originales = [dict(e) for e in cfg.proyecto.get("ejes_base") or []]
    reaj, ajuste_ejes = cotas_mod.preparar(cfg.proyecto, adv)
    if reaj:
        cfg.proyecto["ejes_usuario"] = cotas_mod.ejes_usuario_reajustados(cfg.proyecto, reaj, ajuste_ejes["actuales"])
        modelo["_reajuste"] = reaj

    def espesor_tipo(nombre: str | None, grupos=("tipos_losa", "tipos_cubierta")) -> float:
        for g in grupos:
            for t in cfg.materialidades.get(g, []):
                if t["nombre"] == nombre:
                    return t.get("espesor_total", 0.0)
        return 0.0

    plantas = sorted(cfg.proyecto.get("plantas") or [], key=lambda p: orden.index(p["nivel"]))
    todos_muros: list[tuple[str, Muro]] = []
    tipos_losa_usados: set[str] = set()
    legos = cfg.proyecto.get("legos") or {}
    losa_def = legos.get("losa") or cfg.materialidades.get("tipo_losa_por_defecto")
    cub_def = legos.get("cubierta") or cfg.materialidades.get("tipo_cubierta_por_defecto")

    pendiente_entramado: list[tuple[str, float, float]] = []
    for idx, planta in enumerate(plantas):
        nivel = planta["nivel"]
        sup = siguiente(nivel)
        pref = nivel
        dib = vistas_mod.vista(leer(cfg.ruta(planta["archivo"]), unidades), planta)
        if reaj:
            if idx == 0:
                reaj.agrupar(dib)                 # las caras de cada muro se mueven juntas (no cambian espesores)
                reaj.ediciones(cfg.proyecto)      # y las ediciones de la app, igual que el plano
            dib = reaj.dibujo(dib)

        # 1) Aberturas/columnas (se clasifican antes para ayudar a unir muros)
        abert_ins, col_ins = clasificar_inserciones(dib.inserciones, cfg)
        # puertas dibujadas como arco suelto (sin bloque). Se leen siempre (aunque haya bloques en la capa de
        # puertas: puede ser una capa de muebles mal elegida), salvo donde ya hay un bloque de puerta
        def _sin_bloque(nuevas, categoria):
            ya = [i.punto for i, r in abert_ins if r.get("categoria") == categoria]
            return [(i, r) for i, r in nuevas if all(math.dist(i.punto, q) > 0.6 for q in ya)]
        arcos = _sin_bloque(aberturas_mod.puertas_de_arcos(dib.arcos, textos=dib.textos, segmentos=dib.segmentos), "puerta")
        if arcos:
            abert_ins += arcos
            adv.append(f"{nivel}: {len(arcos)} puertas leídas de los arcos de abatimiento")
        puntos_vano = [i.punto for i, _ in abert_ins]

        # 2) Muros
        segs_muro = dib.segmentos_en(cfg.capa("muros"))
        if not segs_muro and not (cfg.proyecto.get("capas") or {}).get("muros"):
            sug = sugerir_capas_muro(dib.segmentos, det)
            if sug:
                usar = {c for c, _ in sug}
                segs_muro = [s for s in dib.segmentos if s.capa in usar]
                adv.append(f"{nivel}: ninguna capa se llama «muro»; se usaron las que por su dibujo son muros: "
                           + ", ".join(f"{c} ({m} m)" for c, m in sug)
                           + " (puedes cambiarlas en Planos → Capas de tu plano)")
        muros = detectar_muros(segs_muro, det, puntos_vano, pref)
        # ventanas sin bloque: vano en el muro + rótulo de medidas cerca ("Anc:120 H:150 Ant:100")
        if True:
            rotulos = aberturas_mod.rotulos_ventana(dib.textos)
            if rotulos:
                vent = _sin_bloque(aberturas_mod.ventanas_en_vanos(muros, rotulos, puntos_vano, segmentos=dib.segmentos), "ventana")
                if vent:
                    abert_ins += vent
                    puntos_vano += [i.punto for i, _ in vent]
                    muros = detectar_muros(segs_muro, det, puntos_vano, pref)     # el muro continúa sobre la ventana
                    adv.append(f"{nivel}: {len(vent)} ventanas leídas de los rótulos de medidas "
                               f"({len(rotulos)} rótulos en el plano)")
        # las hojas de puerta dibujadas (dos líneas finas desde la bisagra) no son muros
        hojas = [(i.esquinas[0], i.esquinas[2]) for i, r in abert_ins if r.get("jamba") and i.esquinas]
        if hojas:
            def es_hoja(m):
                return any(abs(m.largo - math.dist(h, t)) < 0.15
                           and min(math.dist(m.a, h) + math.dist(m.b, t), math.dist(m.a, t) + math.dist(m.b, h)) < 0.2
                           for h, t in hojas)
            hojas_muro = [m for m in muros if es_hoja(m)]
            if hojas_muro:
                muros = [m for m in muros if m not in hojas_muro]
                adv.append(f"{nivel}: {len(hojas_muro)} hojas de puerta dibujadas no se toman como muros")
        # puertas plegables (rótulo «PP P:80» y zigzag, sin arco)
        pleg = aberturas_mod.puertas_plegables(dib.textos, dib.segmentos, muros,
                                               [i.punto for i, r in abert_ins if r.get("categoria") == "puerta"])
        if pleg:
            abert_ins += pleg
            puntos_vano += [i.punto for i, _ in pleg]
            adv.append(f"{nivel}: {len(pleg)} puertas plegables leídas de sus rótulos (PP)")
        muros, encimados = quitar_encimados(muros)
        if encimados:
            adv.append(f"{nivel}: {len(encimados)} 'muros' quedaban dentro de otros más gruesos (vidrios, marcos o muebles "
                       f"dibujados en el muro) y se descartaron: {', '.join(sorted({m.capa_cad for m in encimados}))}")
        if not muros:
            adv.append(f"{planta['archivo']}: no se detectaron muros (¿capas correctas en capas_cad.yaml?)")
        for m in muros:
            asignar_tipo_muro(m, cfg, adv)
        marcar_estructurales(muros, cfg)
        todos_muros += [(nivel, m) for m in muros]

        # 3) Aberturas
        if lod["aberturas"] != "ninguna":
            sin_muro = []
            for ab in asignar_a_muros(abert_ins, muros, cfg, pref, adv, sin_muro=sin_muro):
                modelo["aberturas"].append(dict(
                    id=ab.id, muro=ab.muro, categoria=ab.categoria, bloque_cad=ab.insercion.nombre,
                    modo=ab.modo or lod["aberturas"], familia=ab.familia, tipo=ab.tipo, centro=ab.centro,
                    ancho=ab.ancho, alto=ab.alto, antepecho=ab.antepecho))
            # cada ventana al centro de su vidrio dibujado (línea dentro del muro con el ancho de la ventana)
            por_id = {m.id: m for m in muros}
            n_aj = 0
            for d in [x for x in modelo["aberturas"] if x["id"].startswith(f"{pref}-V")] + \
                     [ab for ab in sin_muro if ab.categoria == "ventana"]:
                es_dict = isinstance(d, dict)
                c = d["centro"] if es_dict else ab_centro(d)
                m = por_id.get(d["muro"] if es_dict else d.muro)
                if m is None or c is None:
                    continue
                ancho = d["ancho"] if es_dict else d.ancho
                nuevo = _al_vidrio(c, m.direccion, ancho, m.espesor, dib.segmentos)
                if nuevo:                         # solo la posición: el ancho es el del rótulo
                    if es_dict:
                        d["centro"] = nuevo[0]
                    else:
                        d.centro = tuple(nuevo[0])
                    n_aj += 1
            # sin muro en el plano: quizás lo haya después (dibujado en la app o agregado por un tramo)
            modelo.setdefault("_huerfanas", []).extend(dict(
                id=ab.id, muro=None, categoria=ab.categoria, bloque_cad=ab.insercion.nombre,
                modo=ab.modo or lod["aberturas"], familia=ab.familia, tipo=ab.tipo, centro=list(ab.centro),
                ancho=ab.ancho, alto=ab.alto, antepecho=ab.antepecho, _nivel=nivel,
                **({"_linea": [list(ab.linea[0]), list(ab.linea[1])], "_estricta": True} if getattr(ab, "linea", None) else {}))
                for ab in sin_muro)

        # 4) Columnas y vigas
        columnas = detectar_columnas(col_ins, dib.polilineas_en(cfg.capa("columnas")), cfg, pref)
        if lod["columnas"]:
            for c in columnas:
                c.update(nivel=nivel, nivel_superior=sup)
                if sup is None:
                    c["altura"] = ALTURA_POR_DEFECTO
                modelo["columnas"].append(c)
        if lod["vigas"]:
            if sup is None:
                if columnas:
                    adv.append(f"{nivel}: no hay nivel superior; no se generan vigas")
            else:
                for v in generar_vigas(columnas, muros, cfg, pref):
                    v["nivel"] = sup
                    modelo["vigas"].append(v)

        # 5) Fundaciones (sólo nivel más bajo)
        if lod["fundaciones"] and idx == 0:
            f = generar_fundaciones(muros, columnas if lod["columnas"] else [], cfg)
            modelo["fundaciones"]["corridas"] += f["corridas"]
            modelo["fundaciones"]["aisladas"] += f["aisladas"]

        # 8) Ejes (desde la primera planta)
        if lod["ejes"] and idx == 0 and cfg.proyecto.get("ejes_base"):
            # ejes fijados en el proyecto (al editar la estructuración): no cambian aunque cambien los muros
            modelo["ejes"] += [dict(e, origen=e.get("origen") or "fijado",
                                    **({"inicio": list(reaj.p_eje(e["inicio"])), "fin": list(reaj.p_eje(e["fin"]))} if reaj else {}))
                               for e in cfg.proyecto["ejes_base"]]
        elif lod["ejes"] and idx == 0 and (cfg.estructuracion.get("ejes") or {}).get("leer_del_cad", True):
            ecfg = cfg.estructuracion.get("ejes") or {}
            lineas = ejes_mod.desde_cad(dib.segmentos_en(cfg.capa("ejes")))
            if lineas:
                modelo["ejes"] += ejes_mod.nombrar(lineas, ecfg, "plano CAD")
            elif muros and ecfg.get("generar_desde_muros", True):
                modelo["ejes"] += ejes_mod.nombrar(ejes_mod.desde_muros(muros), ecfg, "desde muros")
                adv.append(f"No se encontraron ejes en la capa de ejes del plano; se generaron {len(modelo['ejes'])} "
                           "ejes automáticos por las líneas de muros (elige tu capa de ejes en Planos → Capas de tu plano)")

        # 6) Losas, cubierta y cielos
        contorno = _contorno(dib, muros, cfg)
        if contorno is None:
            adv.append(f"{nivel}: no se pudo determinar el contorno de losa")
        else:
            if lod["losas"] and losa_def:
                modelo["losas"].append(dict(id=f"{pref}-L001", nivel=nivel, tipo=losa_def,
                                            contorno=contorno, cubierta=False))
                tipos_losa_usados.add(losa_def)
            es_ultima = idx == len(plantas) - 1
            if lod["cubierta"] and es_ultima and (cfg.estructuracion.get("losas") or {}).get("generar_cubierta", True):
                if sup is None:
                    adv.append(f"{nivel}: no hay nivel superior para la cubierta; agrega un nivel 'Cubierta'")
                elif cub_def:
                    cub = _cubierta(contorno, techo_cad, vistas_altura, dib, adv, modelo, muros)
                    modelo["losas"].append(dict(id=f"{sup}-L001", nivel=sup, tipo=cub_def,
                                                contorno=cub["contorno"], cubierta=True,
                                                pendiente=cub["pendiente"], bordes_pendiente=cub["bordes_pendiente"],
                                                forma=cub["forma"],
                                                **{k: cub[k] for k in ("pendientes_bordes", "alturas_bordes",
                                                                        "cuerpos_bordes", "cuerpos") if k in cub}))
                    modelo["cubierta"] = cub
                    tipos_losa_usados.add(cub_def)
            if lod["cielos"]:
                modelo["cielos"].append(dict(nivel=nivel, altura=lod["altura_cielo"], contorno=contorno))

        # 7) Recintos
        if lod["recintos"]:
            for t in dib.textos_en(cfg.capa("recintos")):
                modelo["recintos"].append(dict(nivel=nivel, nombre=t.texto, punto=t.punto))

        # 9) Entramado de madera: se genera al final, cuando ya se aplicaron las elecciones de los
        #    tramos (un tramo puede pasar a "tabique de madera")
        es_ultima = idx == len(plantas) - 1
        losa_sup = (cub_def if es_ultima else losa_def) if lod["losas"] and sup else None
        z0 = cota[nivel]
        pendiente_entramado.append((nivel, sup, z0, (cota[sup] - espesor_tipo(losa_sup)) if sup else z0 + ALTURA_POR_DEFECTO))

        # 10) Marcos de acero (líneas en capas de marcos)
        if lod.get("marcos"):
            segs_marco = []
            for sm in dib.segmentos_en(cfg.capa("marcos")):
                fa, fb, _ = _alinear_a_ejes(sm.a, sm.b, modelo.get("ejes") or [])
                segs_marco.append(Segmento(tuple(fa), tuple(fb), sm.capa))
            modelo["marcos"] += marcos_mod.generar(segs_marco, cfg, nivel, sup, cota, pref, adv,
                                                   planos_techo=_planos_techo(modelo, sup))

        for m in muros:
            d = dict(id=m.id, nivel=nivel, nivel_superior=sup, inicio=m.a, fin=m.b, espesor=m.espesor,
                     tipo=m.tipo, estructural=m.estructural, perimetral=m.perimetral, capa_cad=m.capa_cad)
            if sup is None:
                d["altura"] = ALTURA_POR_DEFECTO
            modelo["muros"].append(d)

    # ejes antes de las ediciones de la app (para fijarlos en el proyecto)
    # (con cotas, los del proyecto tal como están guardados: el reajuste se aplica en cada corrida)
    modelo["ejes_generados"] = ejes_base_originales if reaj else [dict(e) for e in modelo["ejes"]]
    # Ediciones hechas en la app: ejes (mover, extender, agregar, borrar) y muros dibujados
    if cfg.proyecto.get("ejes_usuario"):
        modelo["ejes"] = ejes_mod.editar(modelo["ejes"], cfg.proyecto["ejes_usuario"], adv)
    if reaj:
        modelo["ejes"] = cotas_mod.aplicar_a_ejes(modelo["ejes"], ajuste_ejes, adv)
    for i, w in enumerate(cfg.proyecto.get("muros_usuario") or [], 1):
        if w.get("nivel") not in orden:
            adv.append(f"Muro dibujado {i}: el nivel '{w.get('nivel')}' no existe; se omite")
            continue
        t = cfg.tipo_muro(w.get("tipo")) if w.get("tipo") else None
        if w.get("tipo") and t is None:
            adv.append(f"Muro dibujado {i}: el lego '{w['tipo']}' no está en el catálogo; se usa espesor 15 cm")
        d = dict(id=f"{w['nivel']}-D{i:03d}", nivel=w["nivel"], nivel_superior=siguiente(w["nivel"]),
                 inicio=[float(v) for v in w["inicio"]], fin=[float(v) for v in w["fin"]],
                 espesor=(t or {}).get("espesor_total", 0.15), tipo=w.get("tipo") or "Genérico 15 cm",
                 estructural=bool(w.get("estructural", (t or {}).get("estructural", False))),
                 perimetral=False, capa_cad="dibujado en la app")
        if d["nivel_superior"] is None:
            d["altura"] = ALTURA_POR_DEFECTO
        modelo["muros"].append(d)

    # Muros quitados / editados en la app (se reconocen por su posición: nivel y extremos). Se aplican antes
    # de los tramos y otra vez después, para alcanzar también los muros que crea la elección de un tramo.
    hechos_q, hechos_e = set(), set()
    _ediciones_muros(modelo, cfg, adv, hechos_q, hechos_e, avisar=False)

    # Propuesta de estructuración por tramos de eje (y elecciones del proyecto)
    if lod.get("marcos") and cfg.estructuracion.get("propuesta_por_ejes", True):
        modelo["tramos"] = tramos_mod.proponer(modelo, cfg, [p["nivel"] for p in plantas], siguiente,
                                               cota, adv, marcos_mod)
    _ediciones_muros(modelo, cfg, adv, hechos_q, hechos_e, avisar=True)
    # tramos con muro o tabique cuyo muro se quitó en la app: el panel de estructuración lo muestra (y permite
    # restaurarlo) en vez de dar por hecho que el muro está
    quitados_por = modelo.pop("_quitados_por", {})
    vivos = {m["id"] for m in modelo["muros"]}
    for tr in modelo.get("tramos") or []:
        for niv, an in (tr.get("niveles") or {}).items():
            ids = an.get("muros") or []
            if an.get("final") in ("tabique", "muro") and ids and not any(i in vivos for i in ids):
                idx = sorted({k for i in ids for k in quitados_por.get(i, [])})
                if idx:
                    # el resultado es lo que hay en el modelo: sin muro (la elección queda en final_elegido)
                    an["muro_quitado"] = idx
                    an["final_elegido"], an["tipo_muro_elegido"] = an["final"], an.get("tipo_muro")
                    an["final"], an["tipo_muro"] = "ninguno", None
                    an["motivo"] = (f"Elegiste {an['final_elegido']}, pero su muro está eliminado en tus cambios: "
                                    "en el modelo no hay muro aquí")
                    adv.append(f"Tramo {tr['id']} ({niv}): tiene elegido {an['final_elegido']}, pero su muro se quitó en "
                               "la app; queda sin muro (restáuralo en el panel del tramo o en la lista de cambios)")
    _realojar(modelo, adv)
    _muros_a_ejes(modelo, adv)
    _centrar_en_vanos_de_ejes(modelo, adv)
    _unir_para_vanos(modelo, adv)
    _centrar_en_muro(modelo, adv)

    # Nivel buhardilla (opcional, apagado por defecto): sobre cada muro del último piso que queda bajo el techo
    # inclinado se agrega un muro desde el nivel de cubierta hasta el techo (frontones), unido al techo en Revit
    buhardilla = []
    cub_nivel = next((l["nivel"] for l in modelo["losas"] if l.get("cubierta")), None)
    planos_cub = _planos_techo(modelo, cub_nivel) if cub_nivel else []
    if cfg.proyecto.get("buhardilla") and planos_cub:
        # solo los muros perimetrales (frontones); los interiores siguen llegando horizontales a su nivel
        for d in [x for x in modelo["muros"] if x.get("nivel_superior") == cub_nivel and x.get("perimetral")]:
            ts, h = marcos_mod._perfil_techo(tuple(d["inicio"]), tuple(d["fin"]), planos_cub, 0.0, [])
            alto = max(h(t) for t in ts) if ts else 0.0
            if alto < 0.5:
                continue                       # muros de alero: el techo apenas sube sobre ellos (no es frontón)
            nuevo = dict(d, id=f"{d['id']}-B", nivel=cub_nivel, nivel_superior=None, altura=round(alto + 0.05, 3),
                         unir_techo=True, buhardilla=True)
            buhardilla.append(nuevo)
        modelo["muros"] += buhardilla
        if buhardilla:
            adv.append(f"Nivel buhardilla: {len(buhardilla)} muros desde {cub_nivel} hasta el techo (frontones)")
        else:
            adv.append("Nivel buhardilla activado, pero ningún muro queda bajo una zona inclinada del techo")
    elif cfg.proyecto.get("buhardilla"):
        adv.append("Nivel buhardilla activado, pero la cubierta no es inclinada: no hay muros que completar")

    # Entramado de madera (tipos de muro con sección "entramado"), con el tipo final de cada muro
    if lod.get("entramado"):
        for nivel, sup_e, z0, z1 in pendiente_entramado:
            planos = None                      # muros del piso: horizontales hasta el nivel superior
            muros = [Muro(id=d["id"], a=tuple(d["inicio"]), b=tuple(d["fin"]), espesor=d["espesor"],
                          capa_cad=d["capa_cad"], tipo=d["tipo"], estructural=d["estructural"])
                     for d in modelo["muros"] if d["nivel"] == nivel]
            for m in muros:
                conf = (cfg.tipo_muro(m.tipo) or {}).get("entramado")
                if not conf:
                    continue
                abs_muro = [a for a in modelo["aberturas"] if a["muro"] == m.id]
                e = entramado_mod.generar(m, muros, conf, z0, z1, abs_muro, planos_techo=planos)
                if e["piezas"]:
                    e["nivel"] = nivel
                    modelo["entramados"].append(e)

        # muros de buhardilla: entramado desde el nivel de cubierta hasta la línea del techo
        for d in buhardilla:
            conf = (cfg.tipo_muro(d["tipo"]) or {}).get("entramado")
            if not conf:
                continue
            m = Muro(id=d["id"], a=tuple(d["inicio"]), b=tuple(d["fin"]), espesor=d["espesor"], capa_cad=d["capa_cad"],
                     tipo=d["tipo"], estructural=d["estructural"])
            otros = [Muro(id=x["id"], a=tuple(x["inicio"]), b=tuple(x["fin"]), espesor=x["espesor"], capa_cad=x["capa_cad"])
                     for x in buhardilla]
            z0 = cota[cub_nivel]
            e = entramado_mod.generar(m, otros, conf, z0, z0, [], planos_techo=planos_cub)
            if e["piezas"]:
                e["nivel"] = cub_nivel
                modelo["entramados"].append(e)

    # Marcos dibujados en la app (momento o arriostrado, con su lego)
    dibujados = cfg.proyecto.get("marcos_usuario") or []
    if dibujados and lod.get("marcos"):
        nombres = {t["nombre"] for t in cfg.materialidades.get("tipos_marco", [])}
        for nivel in orden:
            items = []
            for i, f in enumerate(dibujados, 1):
                if f.get("nivel") != nivel:
                    continue
                if f.get("tipo") not in nombres:
                    adv.append(f"Marco dibujado {i}: el lego '{f.get('tipo')}' no está en el catálogo de marcos; se omite")
                    continue
                fa, fb, _ = _alinear_a_ejes(f["inicio"], f["fin"], modelo.get("ejes") or [])
                items.append((Segmento(tuple(fa), tuple(fb), "dibujado en la app"), f["tipo"],
                              f"dibujado en la app #{i}"))
            if not items:
                continue
            vistas = {(round(c["punto"][0], 3), round(c["punto"][1], 3))
                      for f in modelo["marcos"] if f["nivel"] == nivel for c in f["columnas"]}
            n0 = 1 + sum(1 for f in modelo["marcos"] if f["nivel"] == nivel)
            sup = siguiente(nivel)
            modelo["marcos"] += marcos_mod.generar(items, cfg, nivel, sup, cota, nivel, adv, columnas_vistas=vistas,
                                                   numero_inicial=n0, planos_techo=_planos_techo(modelo, sup))
    for i, f in enumerate(dibujados, 1):
        if f.get("nivel") not in orden:
            adv.append(f"Marco dibujado {i}: el nivel '{f.get('nivel')}' no existe; se omite")

    if lod["escaleras"]:
        adv.append("Escaleras: aún no se generan automáticamente (pendiente en hoja de ruta)")

    # Tipos finales según LOD
    usados = {m["tipo"] for m in modelo["muros"]}
    tipos_m, mapa_m = _tipos_salida(cfg.materialidades.get("tipos_muro", []), usados, lod["muros"])
    for m in modelo["muros"]:
        if m["tipo"] in mapa_m:
            m["tipo"] = mapa_m[m["tipo"]]
        elif all(t["nombre"] != m["tipo"] for t in tipos_m):   # genérico creado al vuelo
            tipos_m.append({"nombre": m["tipo"], "estructural": m["estructural"],
                            "capas": [{"funcion": "estructura", "material": None, "espesor": m["espesor"]}]})
    modelo["tipos_muro"] = tipos_m

    defs_losa = cfg.materialidades.get("tipos_losa", []) + cfg.materialidades.get("tipos_cubierta", [])
    tipos_l, mapa_l = _tipos_salida(defs_losa, tipos_losa_usados, lod["muros"])
    losas_final = []
    for l in modelo["losas"]:
        l["tipo"] = mapa_l.get(l["tipo"], l["tipo"])
        if lod["terminaciones"] and not l["cubierta"]:
            t = next(t for t in tipos_l if t["nombre"] == l["tipo"])
            est, ter = _partir_terminacion(t)
            if ter is not None:
                esp_ter = round(sum(c["espesor"] for c in ter["capas"]), 4)
                for nuevo in (est, ter):
                    if all(x["nombre"] != nuevo["nombre"] for x in tipos_l):
                        tipos_l.append(nuevo)
                losas_final.append(dict(l, tipo=est["nombre"], desfase=-esp_ter))
                losas_final.append(dict(l, id=l["id"].replace("-L", "-T"), tipo=ter["nombre"], desfase=0.0,
                                        terminacion=True))
                continue
        losas_final.append(dict(l, desfase=0.0))
    if lod["terminaciones"]:
        usados_l = {l["tipo"] for l in losas_final}
        tipos_l = [t for t in tipos_l if t["nombre"] in usados_l]
    modelo["losas"] = losas_final
    modelo["tipos_losa"] = tipos_l

    # Materiales: sólo los que se usan (más el estructural)
    usados_mat = {c["material"] for t in tipos_m + tipos_l for c in t["capas"] if c["material"]}
    if cfg.estructuracion.get("material_estructural"):
        usados_mat.add(cfg.estructuracion["material_estructural"])
    usados_mat |= {e["material"] for e in modelo["entramados"] if e.get("material")}
    usados_mat |= {x["material"] for x in modelo["columnas"] + modelo["vigas"] if x.get("material")}
    usados_mat |= {f["material"] for f in modelo["marcos"]}
    modelo["materiales"] = [m for m in modelo["materiales"] if m["nombre"] in usados_mat]
    modelo["material_estructural"] = cfg.estructuracion.get("material_estructural")
    modelo.pop("_reajuste", None)
    return json.loads(json.dumps(modelo))   # tuplas -> listas: el modelo es JSON puro


def resumen(modelo: dict) -> str:
    f = modelo["fundaciones"]
    filas = [
        ("Niveles", len(modelo["niveles"])), ("Ejes", len(modelo["ejes"])),
        ("Muros", len(modelo["muros"])),
        ("  estructurales", sum(m["estructural"] for m in modelo["muros"])),
        ("Aberturas", len(modelo["aberturas"])), ("Losas", len(modelo["losas"])),
        ("Cielos", len(modelo["cielos"])), ("Columnas", len(modelo["columnas"])),
        ("Vigas", len(modelo["vigas"])), ("Fundaciones corridas", len(f["corridas"])),
        ("Zapatas aisladas", len(f["aisladas"])), ("Recintos", len(modelo["recintos"])),
        ("Advertencias", len(modelo["advertencias"])),
    ]
    return "\n".join(f"  {k:<22}{v}" for k, v in filas)


def guardar(modelo: dict, salida: str | Path) -> None:
    Path(salida).write_text(json.dumps(modelo, ensure_ascii=False, indent=2), encoding="utf-8")
