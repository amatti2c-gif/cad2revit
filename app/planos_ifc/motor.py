# -*- coding: utf-8 -*-
"""Motor de planos desde IFC (Bonsai) sin Blender: lee el modelo, crea las cámaras de dibujo (como las de Bonsai) y
dibuja cada vista con ifcopenshell.draw; después la anota (ejes, cotas, niveles, etiquetas) y la posprocesa.

Basado en el flujo «flujo_ifc_laminas» (pipeline_un / anotar / postpro / componer). Las cámaras nuevas se crean en
memoria sobre una copia del modelo: el IFC del usuario no se modifica."""
from __future__ import annotations

import math
import os
import re
import tempfile
import threading

import numpy as np
import ifcopenshell
import ifcopenshell.api
import ifcopenshell.util.element as ue
import ifcopenshell.util.placement as up
import ifcopenshell.util.unit as uu

EXCLUIR_DEF = "IfcOpeningElement,IfcReinforcingBar"
TIPOS = {"planta": "PLAN_VIEW", "elevacion": "ELEVATION_VIEW", "corte": "SECTION_VIEW", "3d": "ELEVATION_VIEW",
         "detalle_planta": "PLAN_VIEW", "detalle_seccion": "SECTION_VIEW"}


# ------------------------------------------------------------------------------------------- lectura
def a_metros(ruta: str) -> str:
    """Deja el IFC en metros (el dibujo y las anotaciones trabajan en metros). Devuelve la unidad original si lo
    convirtió («milímetros»…) o "" si ya estaba en metros."""
    f = ifcopenshell.open(ruta)
    esc = uu.calculate_unit_scale(f)
    if abs(esc - 1.0) < 1e-9:
        return ""
    nombre = {0.001: "milímetros", 0.01: "centímetros", 0.3048: "pies", 0.0254: "pulgadas"}.get(round(esc, 6), f"unidades de {esc:g} m")
    uu.convert_file_length_units(f, "METER").write(ruta)
    return nombre


def _origen(e):
    try:
        return up.get_local_placement(e.ObjectPlacement)[:3, 3]
    except Exception:                                      # noqa: BLE001
        return None


def niveles(f) -> list[dict]:
    out = {}
    for s in f.by_type("IfcBuildingStorey"):
        z = round(float(up.get_local_placement(s.ObjectPlacement)[2, 3]) if s.ObjectPlacement else float(s.Elevation or 0), 3)
        out.setdefault(z, []).append(s.Name)
    return [{"nombre": v[0], "z": z} for z, v in sorted(out.items())]


def ejes(f) -> list[dict]:
    vistos, out = set(), []
    for g in f.by_type("IfcGrid"):
        m = up.get_local_placement(g.ObjectPlacement)
        for ax in list(g.UAxes or []) + list(g.VAxes or []) + list(g.WAxes or []):
            c = ax.AxisCurve
            if not c.is_a("IfcPolyline"):
                continue
            pts = [m @ np.array(list(p.Coordinates)[:2] + [0.0, 1.0]) for p in c.Points]
            a, b = pts[0][:2], pts[-1][:2]
            k = (ax.AxisTag, round(a[0], 2), round(a[1], 2), round(b[0], 2), round(b[1], 2))
            if k in vistos:
                continue
            vistos.add(k)
            out.append({"tag": ax.AxisTag, "a": [float(a[0]), float(a[1])], "b": [float(b[0]), float(b[1])]})
    return out


def camaras(f) -> list[dict]:
    out = []
    for a in f.by_type("IfcAnnotation"):
        if a.ObjectType != "DRAWING":
            continue
        ps = ue.get_pset(a, "EPset_Drawing") or {}
        out.append({"nombre": a.Name, "guid": a.GlobalId, "vista": ps.get("TargetView"), "escala": ps.get("HumanScale") or "1:100",
                    "centro": [float(x) for x in (_origen(a) if _origen(a) is not None else (0, 0, 0))]})
    return out


def _zonas_de_camaras(f) -> list[dict]:
    """Zonas a partir de las cámaras de planta de Bonsai: su recorte en planta (unidas por el sufijo «MOD. X»)."""
    esc = uu.calculate_unit_scale(f)
    out = {}
    for a in f.by_type("IfcAnnotation"):
        if a.ObjectType != "DRAWING" or ((ue.get_pset(a, "EPset_Drawing") or {}).get("TargetView") != "PLAN_VIEW"):
            continue
        try:
            m = up.get_local_placement(a.ObjectPlacement)
            blk = a.Representation.Representations[0].Items[0].TreeRootExpression
            o = np.array(blk.Position.Location.Coordinates) * esc
            esq = [m @ np.array([o[0] + dx * blk.XLength * esc, o[1] + dy * blk.YLength * esc, 0, 1]) for dx in (0, 1) for dy in (0, 1)]
        except Exception:                                  # noqa: BLE001
            continue
        xs, ys = [p[0] for p in esq], [p[1] for p in esq]
        n = a.Name or "ZONA"
        n = n[n.find("MOD."):].strip() if "MOD." in n else n
        z = out.setdefault(n, {"nombre": n, "x0": min(xs), "y0": min(ys), "x1": max(xs), "y1": max(ys)})
        z.update({"x0": min(z["x0"], min(xs)), "y0": min(z["y0"], min(ys)), "x1": max(z["x1"], max(xs)), "y1": max(z["y1"], max(ys))})
    # el recorte de Bonsai suele ser mucho mayor que el módulo: se ajusta a los pilares que caen dentro
    pil = [o for o in (_origen(e) for e in f.by_type("IfcColumn")) if o is not None]
    for z in out.values():
        dentro = [p for p in pil if z["x0"] <= p[0] <= z["x1"] and z["y0"] <= p[1] <= z["y1"]]
        if dentro:
            d = np.array(dentro)[:, :2]
            z.update({"x0": float(d[:, 0].min()), "y0": float(d[:, 1].min()), "x1": float(d[:, 0].max()), "y1": float(d[:, 1].max())})
    return sorted(out.values(), key=lambda z: z["nombre"])


def zonas(f, gap: float = 8.0, est: list | None = None) -> list[dict]:
    """Zonas (módulos) del modelo: de las cámaras de planta de Bonsai si las hay; si no, las estructuras independientes
    detectadas (est); si no, grupos de pilares separados más de `gap` en planta."""
    zc = _zonas_de_camaras(f)
    if zc:                                   # más las estructuras que no cubre ninguna cámara de Bonsai
        return zc + [{k: z[k] for k in ("nombre", "x0", "y0", "x1", "y1")} for z in (est or [])
                     if z["nombre"] not in {c["nombre"] for c in zc}]
    if est:
        return [{k: z[k] for k in ("nombre", "x0", "y0", "x1", "y1")} for z in est]
    pts = [o[:2] for o in (_origen(e) for e in f.by_type("IfcColumn")) if o is not None]
    if not pts:
        pts = [o[:2] for o in (_origen(e) for e in f.by_type("IfcElement")) if o is not None]
    pts = np.array(pts)
    if not len(pts):
        return []
    # agrupamiento simple por cercanía (unión de puntos a menos de gap)
    padre = list(range(len(pts)))

    def raiz(k):
        while padre[k] != k:
            padre[k] = padre[padre[k]]
            k = padre[k]
        return k
    orden = np.argsort(pts[:, 0])
    for ii, i in enumerate(orden):
        for j in orden[ii + 1:]:
            if pts[j, 0] - pts[i, 0] > gap:
                break
            if np.linalg.norm(pts[j] - pts[i]) <= gap:
                padre[raiz(j)] = raiz(i)
    grupos = {}
    for k in range(len(pts)):
        grupos.setdefault(raiz(k), []).append(pts[k])
    cams = [c for c in camaras(f) if c["vista"] == "PLAN_VIEW"]
    out = []
    for g in sorted(grupos.values(), key=lambda g: (np.min(np.array(g)[:, 0]))):
        g = np.array(g)
        x0, y0 = g.min(0)
        x1, y1 = g.max(0)
        nombre = None
        for c in cams:
            cx, cy = c["centro"][:2]
            if x0 - 2 <= cx <= x1 + 2 and y0 - 2 <= cy <= y1 + 2:
                n = c["nombre"]
                nombre = n[n.find("MOD."):].strip() if "MOD." in n else n
                break
        out.append({"nombre": nombre or f"ZONA {len(out) + 1}", "x0": float(x0), "y0": float(y0), "x1": float(x1), "y1": float(y1)})
    return out


def elementos_detalle(f, cj: dict, zs: list) -> list[dict]:
    """Elementos para los detalles (zapatas, pedestales y pilares, placas base, vigas de fundación): uno por tipo y zona,
    con el GlobalId de un ejemplar."""
    clases = ("IfcFooting", "IfcColumn", "IfcPlate", "IfcBeam")
    vistos, out = set(), []
    for c in clases:
        for e in f.by_type(c):
            bb = cj.get(e.GlobalId)
            if bb is None:
                continue
            if c == "IfcBeam" and bb[1][2] > 0.6:            # solo vigas de fundación (bajo el terreno o casi)
                continue
            cen = (bb[0] + bb[1]) / 2
            zona = next((z["nombre"] for z in zs if z["x0"] - 1.5 <= cen[0] <= z["x1"] + 1.5 and z["y0"] - 1.5 <= cen[1] <= z["y1"] + 1.5), "")
            t = ue.get_type(e)
            nombre = re.sub(r":\d+$", "", str((t.Name if t is not None else None) or e.ObjectType or e.Name or c))
            k = (c, nombre, zona)
            if k in vistos:
                continue
            vistos.add(k)
            out.append({"guid": e.GlobalId, "clase": c, "nombre": nombre, "zona": zona,
                        "medidas": [round(float(x), 3) for x in (bb[1] - bb[0])]})
    return sorted(out, key=lambda x: (x["zona"], clases.index(x["clase"]), x["nombre"]))[:600]


def diagnostico(ruta: str, convertido_desde: str | None = None) -> dict:
    """Diagnóstico del modelo (guía de modelado, nivel alcanzado) con la geometría ya calculada."""
    from .diagnostico import diagnosticar
    f = ifcopenshell.open(ruta)
    cj = cajas(ruta, f)
    return diagnosticar(f, cj, estructuras(f, cj), convertido_desde)


def info(ruta: str, cj: dict | None = None, avance=None, convertido_desde: str | None = None) -> dict:
    from collections import Counter
    f = ifcopenshell.open(ruta)
    cj = cj if cj is not None else cajas(ruta, f, avance)
    if avance:
        avance(97, "Buscando estructuras independientes")
    est = estructuras(f, cj)
    zs = zonas(f, est=est)
    from .diagnostico import diagnosticar
    if avance:
        avance(98, "Revisando el modelo con la guía de modelado")
    try:
        diag = diagnosticar(f, cj, est, convertido_desde)
    except Exception as e:                                   # noqa: BLE001  (el diagnóstico nunca impide leer el modelo)
        diag = {"error": str(e)}
    return {"schema": f.schema, "diagnostico": diag, "origen": (diag or {}).get("origen"), "niveles": niveles(f), "ejes": ejes(f), "zonas": zs, "camaras": camaras(f),
            "estructuras": [{k: v for k, v in z.items() if k != "guids"} for z in est],
            "estructura_de": {g: k for k, z in enumerate(est) for g in z["guids"]},
            "elementos": dict(Counter(e.is_a() for e in f.by_type("IfcElement")).most_common()),
            "detalle": elementos_detalle(f, cj, zs),
            "tipos": sorted({(t.Name or "") for t in f.by_type("IfcTypeObject") if t.Name})[:400]}


# ------------------------------------------------------------------------------------------- cámaras
def _matriz(origen, eje_z, eje_x):
    z = np.asarray(eje_z, float); z /= np.linalg.norm(z)
    x = np.asarray(eje_x, float); x = x - (x @ z) * z; x /= np.linalg.norm(x)
    y = np.cross(z, x)
    m = np.eye(4)
    m[:3, 0], m[:3, 1], m[:3, 2], m[:3, 3] = x, y, z, origen
    return m


def crear_camara(f, nombre: str, vista: str, matriz: np.ndarray, ancho: float, alto: float, prof: float, escala: int = 100):
    """Cámara de dibujo como la de Bonsai: IfcAnnotation DRAWING con un bloque de recorte (ancho × alto × prof, m) que
    mira hacia −Z local, y EPset_Drawing (TargetView, escala)."""
    run = ifcopenshell.api.run
    s = 1.0 / uu.calculate_unit_scale(f)                  # unidades del archivo por metro
    a = run("root.create_entity", f, ifc_class="IfcAnnotation", name=nombre)
    a.ObjectType = "DRAWING"
    run("geometry.edit_object_placement", f, product=a, matrix=matriz)
    ctx = next((c for c in f.by_type("IfcGeometricRepresentationSubContext")
                if c.ContextIdentifier == "Body" and c.TargetView == "MODEL_VIEW"), None) or f.by_type("IfcGeometricRepresentationContext")[0]
    p = f.createIfcAxis2Placement3D(f.createIfcCartesianPoint((-ancho / 2 * s, -alto / 2 * s, -prof * s)), None, None)
    blk = f.createIfcBlock(p, ancho * s, alto * s, prof * s)
    rep = f.createIfcShapeRepresentation(ctx, "Body", "CSG", [f.createIfcCsgSolid(blk)])
    a.Representation = f.createIfcProductDefinitionShape(None, None, [rep])
    run("pset.edit_pset", f, pset=run("pset.add_pset", f, product=a, name="EPset_Drawing"),
        properties={"TargetView": vista, "Scale": f"1/{escala}", "HumanScale": f"1:{escala}", "HasLinework": True,
                    "HasAnnotation": True, "HasUnderlay": False})
    return a


def _zona(info_z, nombre):
    return next((z for z in info_z if z["nombre"] == nombre), info_z[0] if info_z else None)


def camara_de_vista(f, v: dict, zs: list, nivs: list, ejes_l: list, cj: dict | None = None):
    """Crea (en memoria) la cámara de una vista definida por la pestaña. v: {tipo, nombre, zona, nivel, eje, direccion,
    elemento, escala, corte, profundidad, margen}."""
    tipo = v["tipo"]
    esc = int(v.get("escala") or (10 if tipo.startswith("detalle") else 100))
    if tipo == "bonsai":
        cam = next(a for a in f.by_type("IfcAnnotation") if a.ObjectType == "DRAWING" and a.Name == v["camara"])
        if v.get("escala"):                  # ifcopenshell.draw usa la escala guardada en la cámara: se cambia en memoria
            ps = ue.get_pset(cam, "EPset_Drawing")
            if ps and ps.get("id"):
                ifcopenshell.api.run("pset.edit_pset", f, pset=f.by_id(ps["id"]),
                                     properties={"Scale": f"1/{esc}", "HumanScale": f"1:{esc}"})
        return cam
    z = _zona(zs, v.get("zona"))
    mg = float(v.get("margen") or 2.0)
    x0, y0, x1, y1 = z["x0"] - mg, z["y0"] - mg, z["x1"] + mg, z["y1"] + mg
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    zmin = min(n["z"] for n in nivs) - 1.5 if nivs else -2.0
    zmax = max(n["z"] for n in nivs) + 2.0 if nivs else 10.0
    nombre = v.get("nombre") or tipo
    if tipo == "planta":
        zn = next((n["z"] for n in nivs if n["nombre"] == v.get("nivel")), zmax)
        zc = zn + float(v.get("corte") if v.get("corte") not in (None, "") else 1.0)
        prof = float(v.get("profundidad") or max(zc - zmin, 1.0))
        return crear_camara(f, nombre, "PLAN_VIEW", _matriz((cx, cy, zc), (0, 0, 1), (1, 0, 0)), x1 - x0, y1 - y0, prof, esc)
    if tipo == "elevacion":
        d = {"N": (0, -1), "S": (0, 1), "E": (-1, 0), "O": (1, 0)}[v.get("direccion") or "S"]   # hacia dónde mira
        ancho = (x1 - x0) if d[1] else (y1 - y0)
        largo = (y1 - y0) if d[1] else (x1 - x0)
        o = np.array([cx - d[0] * (largo / 2 + 1), cy - d[1] * (largo / 2 + 1), (zmin + zmax) / 2])
        zl = -np.array([d[0], d[1], 0.0])
        xl = np.cross((0, 0, 1), zl)
        return crear_camara(f, nombre, "ELEVATION_VIEW", _matriz(o, zl, xl), ancho, zmax - zmin, largo + 2, esc)
    if tipo == "corte":
        e = next(a for a in ejes_l if a["tag"] == v.get("eje"))
        a_, b_ = np.array(e["a"]), np.array(e["b"])
        u = (b_ - a_) / np.linalg.norm(b_ - a_)
        n = np.array([-u[1], u[0]])
        if v.get("sentido") == "-":
            n = -n
        c = a_ + u * (((np.array([cx, cy]) - a_) @ u))
        # recorte: el ancho de la zona a lo largo del eje; profundidad hacia adelante
        ext = [((np.array(p) - c) @ u) for p in ((x0, y0), (x1, y0), (x0, y1), (x1, y1))]
        ancho = max(ext) - min(ext)
        cc = c + u * (max(ext) + min(ext)) / 2
        prof = float(v.get("profundidad") or 3.0)
        zl = -np.array([n[0], n[1], 0.0])
        xl = np.cross((0, 0, 1), zl)
        o = np.array([cc[0], cc[1], (zmin + zmax) / 2])
        return crear_camara(f, nombre, "SECTION_VIEW", _matriz(o, zl, xl), ancho, zmax - zmin, prof, esc)
    if tipo == "3d":
        d = np.array([1.0, 1.0, -0.8]); d /= np.linalg.norm(d)                 # mira desde el SO, desde arriba
        if v.get("azimut") is not None and v.get("elevacion") is not None:
            # orientación elegida en el editor: posición de la cámara respecto del centro (grados, ejes del IFC)
            a_ = math.radians(float(v["azimut"]))
            e_ = math.radians(max(-85.0, min(85.0, float(v["elevacion"]))))   # sin planta exacta: hace falta un «arriba»
            d = -np.array([math.cos(e_) * math.cos(a_), math.cos(e_) * math.sin(a_), math.sin(e_)])
        elif v.get("direccion") in ("NE", "NO", "SE"):
            d = {"NE": np.array([-1.0, -1.0, -0.8]), "NO": np.array([1.0, -1.0, -0.8]), "SE": np.array([-1.0, 1.0, -0.8])}[v["direccion"]]
            d /= np.linalg.norm(d)
        zl = -d
        xl = np.cross((0, 0, 1), zl)
        c = np.array([cx, cy, (zmin + zmax) / 2])
        R = math.dist((x0, y0, zmin), (x1, y1, zmax)) / 2
        return crear_camara(f, nombre, "ELEVATION_VIEW", _matriz(c - d * (R + 2), zl, xl), 2 * R, 2 * R, 2 * R + 4, int(v.get("escala") or 200))
    if tipo in ("detalle_planta", "detalle_seccion"):
        el = f.by_guid(v["elemento"]) if v.get("elemento") else None
        if el is None:
            raise ValueError("Elige el elemento del detalle")
        bb = cj[el.GlobalId] if cj and el.GlobalId in cj else caja_elemento(f, el)
        (ex0, ey0, ez0), (ex1, ey1, ez1) = bb
        m2 = float(v.get("margen") if v.get("margen") not in (None, "") else 0.25)
        ecx, ecy = (ex0 + ex1) / 2, (ey0 + ey1) / 2
        if tipo == "detalle_planta":
            zc = ez1 + 0.30
            return crear_camara(f, nombre, "PLAN_VIEW", _matriz((ecx, ecy, zc), (0, 0, 1), (1, 0, 0)),
                                ex1 - ex0 + 2 * m2, ey1 - ey0 + 2 * m2, zc - ez0 + 0.3, esc)
        eje_x = (v.get("direccion") or "X") == "X"
        zl = np.array([0.0, -1.0, 0.0]) if eje_x else np.array([1.0, 0.0, 0.0])          # corte por el centro
        xl = np.cross((0, 0, 1), zl)
        ancho = (ex1 - ex0) if eje_x else (ey1 - ey0)
        o = np.array([ecx, ecy, (ez0 + ez1) / 2 + 0.3])
        prof = ((ey1 - ey0) if eje_x else (ex1 - ex0)) / 2 + m2
        return crear_camara(f, nombre, "SECTION_VIEW", _matriz(o, zl, xl), ancho + 2 * m2, ez1 - ez0 + 2 * m2 + 0.8, prof, esc)
    raise ValueError(f"Tipo de vista desconocido: {tipo}")


def aplicar_recorte(f, cam, recorte) -> None:
    """Recorte de la vista (como la «crop region» de Revit): fracciones [u0, v0, u1, v1] de la región original de la
    cámara, u hacia la derecha y v hacia abajo en el papel (0..1; se acepta algo más para agrandarla)."""
    u0, v0, u1, v1 = [float(x) for x in recorte]
    u0, u1 = sorted((max(-1.0, min(2.0, u0)), max(-1.0, min(2.0, u1))))
    v0, v1 = sorted((max(-1.0, min(2.0, v0)), max(-1.0, min(2.0, v1))))
    if u1 - u0 < 0.02 or v1 - v0 < 0.02:
        return
    blk = cam.Representation.Representations[0].Items[0].TreeRootExpression
    px, py, pz = blk.Position.Location.Coordinates
    XL, YL = blk.XLength, blk.YLength
    nx0, nx1 = px + u0 * XL, px + u1 * XL
    arriba = py + YL                                   # en el papel, y crece hacia abajo = −Y local
    ny0, ny1 = arriba - v1 * YL, arriba - v0 * YL
    blk.Position = f.createIfcAxis2Placement3D(f.createIfcCartesianPoint((float(nx0), float(ny0), float(pz))), None, None)
    blk.XLength, blk.YLength = float(nx1 - nx0), float(ny1 - ny0)


def caja_elemento(f, el):
    """Caja (mín, máx) del elemento en coordenadas del mundo (m), con su geometría Body."""
    import ifcopenshell.geom
    s = ifcopenshell.geom.settings()
    s.set("use-world-coords", True)
    rep = next((r for r in (el.Representation.Representations if el.Representation else []) if r.RepresentationIdentifier == "Body"), None)
    sh = ifcopenshell.geom.create_shape(s, el, rep) if rep is not None else ifcopenshell.geom.create_shape(s, el)
    v = np.array(sh.geometry.verts).reshape(-1, 3)
    return v.min(0), v.max(0)


# ------------------------------------------------------------------------------------------- dibujo
_CANDADO = threading.Lock()


SIN_MALLA = ("IfcReinforcingBar", "IfcMechanicalFastener")       # muy pesados para la vista preliminar


def cajas(ruta_ifc: str, f=None, avance=None) -> dict:
    """Caja (mín, máx en m, mundo) de cada elemento del IFC, por GlobalId. Se calcula una vez (iterador de geometría en
    paralelo) y se guarda junto al IFC: Revit/Bonsai exportan B-reps con coordenadas absolutas y colocación en el
    origen, así que la colocación no sirve para saber dónde está un elemento. En la misma pasada se guarda la malla
    liviana del modelo para la vista preliminar (ruta + ".malla.bin"). avance(pct, etapa) informa el progreso."""
    import json
    import multiprocessing
    import struct
    import ifcopenshell.geom
    cache, malla = ruta_ifc + ".cajas.json", ruta_ifc + ".malla.bin"
    if all(os.path.exists(x) and os.path.getmtime(x) >= os.path.getmtime(ruta_ifc) for x in (cache, malla)):
        try:
            return {k: (np.array(a), np.array(b)) for k, (a, b) in json.load(open(cache, encoding="utf-8")).items()}
        except Exception:                                   # noqa: BLE001
            pass
    f = f or ifcopenshell.open(ruta_ifc)
    total = max(1, len(f.by_type("IfcElement")))
    s = ifcopenshell.geom.settings(); s.set("use-world-coords", True)
    it = ifcopenshell.geom.iterator(s, f, max(1, multiprocessing.cpu_count()), exclude=["IfcOpeningElement", "IfcSpace", "IfcAnnotation"])
    out = {}
    verts, caras, elems, clases = [], [], [], []
    nv = nc = n = 0
    if it.initialize():
        while True:
            sh = it.get()
            v = np.array(sh.geometry.verts, dtype=np.float64).reshape(-1, 3)
            n += 1
            if len(v):
                out[sh.guid] = (v.min(0), v.max(0))
                e = f.by_id(sh.id)
                clase = e.is_a()
                if clase not in SIN_MALLA:
                    c = np.array(sh.geometry.faces, dtype=np.uint32)
                    if clase not in clases:
                        clases.append(clase)
                    elems.append([sh.guid, clases.index(clase), nv, len(v), nc, len(c)])
                    verts.append(v)
                    caras.append(c + nv)
                    nv += len(v)
                    nc += len(c)
            if avance and n % 40 == 0:
                avance(min(95, round(100 * n / total)), f"Leyendo la geometría: {n} de ~{total} elementos")
            if not it.next():
                break
    try:
        json.dump({k: [a.tolist(), b.tolist()] for k, (a, b) in out.items()}, open(cache, "w", encoding="utf-8"))
        V = np.concatenate(verts) if verts else np.zeros((0, 3))
        org = V.min(0) if len(V) else np.zeros(3)
        cab = json.dumps({"origen": [float(x) for x in org], "clases": clases, "elementos": elems}).encode("utf-8")
        cab += b" " * (-len(cab) % 4)
        with open(malla + ".tmp", "wb") as fh:
            fh.write(b"MALL" + struct.pack("<I", len(cab)) + cab)
            fh.write((V - org).astype(np.float32).tobytes())
            fh.write((np.concatenate(caras) if caras else np.zeros(0, np.uint32)).astype(np.uint32).tobytes())
        os.replace(malla + ".tmp", malla)
    except OSError:
        pass
    return out


ESTRUCTURALES = ("IfcColumn", "IfcBeam", "IfcMember", "IfcFooting", "IfcPile", "IfcPlate", "IfcSlab", "IfcWall",
                 "IfcWallStandardCase", "IfcRoof", "IfcRailing", "IfcStair", "IfcBuildingElementProxy")


def estructuras(f, cj: dict, gap: float = 1.0, minimo: int = 3) -> list[dict]:
    """Estructuras independientes del IFC: grupos de elementos cuya huella en planta se toca o queda a menos de `gap` m.
    Cada una: nombre (el módulo de Bonsai si una cámara de planta la cubre), caja en planta y en altura, n.º de elementos
    por clase. Grupos con menos de `minimo` elementos se dejan fuera (piezas sueltas)."""
    el = []
    for c in ESTRUCTURALES:
        for e in f.by_type(c):
            bb = cj.get(e.GlobalId)
            if bb is not None and e.is_a() == c:
                el.append((e, bb))
    if not el:
        return []
    padre = list(range(len(el)))

    def raiz(k):
        while padre[k] != k:
            padre[k] = padre[padre[k]]
            k = padre[k]
        return k
    h = gap / 2
    orden = sorted(range(len(el)), key=lambda k: el[k][1][0][0])
    activos: list[int] = []
    for i in orden:
        a0, a1 = el[i][1]
        activos = [j for j in activos if el[j][1][1][0] + h >= a0[0] - h]
        for j in activos:
            b0, b1 = el[j][1]
            if a0[1] - h <= b1[1] + h and b0[1] - h <= a1[1] + h:
                padre[raiz(j)] = raiz(i)
        activos.append(i)
    grupos: dict = {}
    for k in range(len(el)):
        grupos.setdefault(raiz(k), []).append(el[k])
    cams = _zonas_de_camaras(f)
    out = []
    for g in grupos.values():
        if len(g) < minimo:
            continue
        mn = np.min([bb[0] for _, bb in g], axis=0)
        mx = np.max([bb[1] for _, bb in g], axis=0)
        cx, cy = (mn[0] + mx[0]) / 2, (mn[1] + mx[1]) / 2
        nombre = next((z["nombre"] for z in cams if z["x0"] - 3 <= cx <= z["x1"] + 3 and z["y0"] - 3 <= cy <= z["y1"] + 3), None)
        from collections import Counter
        out.append({"nombre": nombre, "x0": float(mn[0]), "y0": float(mn[1]), "x1": float(mx[0]), "y1": float(mx[1]),
                    "z0": float(mn[2]), "z1": float(mx[2]), "n": len(g),
                    "clases": dict(Counter(e.is_a() for e, _ in g).most_common()), "guids": [e.GlobalId for e, _ in g]})
    out.sort(key=lambda z: (round(z["x0"] / 5), z["y0"]))
    if all(z["nombre"] for z in out) and out:
        out.sort(key=lambda z: z["nombre"])                  # módulos de Bonsai: en orden A, B, C…
    for k, z in enumerate(out, 1):
        z["nombre"] = z["nombre"] or (f"ESTRUCTURA {k}" if len(out) > 1 else "ESTRUCTURA")
    vistos: dict = {}
    for z in out:                                         # dos grupos bajo la misma cámara: A, A (2)…
        vistos[z["nombre"]] = vistos.get(z["nombre"], 0) + 1
        if vistos[z["nombre"]] > 1:
            z["nombre"] = f"{z['nombre']} ({vistos[z['nombre']]})"
    return out


def _cercanos(f, cam, excl: str, cj: dict) -> list:
    """Elementos cuya caja toca el bloque de la cámara (los de un detalle), para no dibujar el modelo entero a 1:10."""
    m = up.get_local_placement(cam.ObjectPlacement)
    inv = np.linalg.inv(m)
    s = uu.calculate_unit_scale(f)
    blk = cam.Representation.Representations[0].Items[0].TreeRootExpression
    o = np.array(blk.Position.Location.Coordinates) * s
    lado = np.array([blk.XLength, blk.YLength, blk.ZLength]) * s
    fuera = {x.strip() for x in excl.split(",") if x.strip()}
    out = []
    for g, (a, b) in cj.items():
        esq = np.array([[x, y, z, 1.0] for x in (a[0], b[0]) for y in (a[1], b[1]) for z in (a[2], b[2])])
        q = (inv @ esq.T).T[:, :3]
        if np.all(q.max(0) >= o - 0.01) and np.all(q.min(0) <= o + lado + 0.01):
            try:
                e = f.by_guid(g)
            except RuntimeError:
                continue
            if not any(e.is_a(c) for c in fuera):
                out.append(e)
    return out


def _dibujar_solo(dr, s, f, elementos: list):
    """ifcopenshell.draw con un iterador limitado a esos elementos (draw no tiene filtro por instancia). La cámara debe
    ir en la lista: draw la lee del mismo iterador."""
    import ifcopenshell.geom
    if len(elementos) < 2:
        raise ValueError("No hay elementos dentro del detalle")
    orig = ifcopenshell.geom.iterator

    def it(ajustes, archivo, *a, **kw):
        kw.pop("exclude", None)
        kw["include"] = elementos
        return orig(ajustes, archivo, *a, **kw)
    with _CANDADO:
        ifcopenshell.geom.iterator = it
        try:
            return dr.main(s, [f])
        finally:
            ifcopenshell.geom.iterator = orig


def dibujar(ruta_ifc: str, v: dict, opciones: dict | None = None, carpeta: str | None = None) -> dict:
    """Dibuja una vista: SVG posprocesado (mm de papel) con sus anotaciones. Devuelve {svg, ancho_mm, alto_mm, info}."""
    import ifcopenshell.draw as dr
    from .anotar import anotar
    from .postpro import postprocesar
    op = {"ejes": True, "cotas": True, "niveles": True, "etiquetas": True, "titulo": True, "armaduras": False, **(opciones or {})}
    carpeta = carpeta or tempfile.mkdtemp(prefix="vista_")
    f = ifcopenshell.open(ruta_ifc)
    nivs, ej = niveles(f), ejes(f)
    cj = cajas(ruta_ifc, f)
    zs = zonas(f, est=estructuras(f, cj))
    cam = camara_de_vista(f, v, zs, nivs, ej, cj)
    if v.get("recorte"):
        aplicar_recorte(f, cam, v["recorte"])
    guid = cam.GlobalId
    for a in list(f.by_type("IfcAnnotation")):                 # solo la cámara de esta vista
        if a.id() != cam.id():
            f.remove(a)
    excl = EXCLUIR_DEF if not (op.get("armaduras") or v.get("tipo", "").startswith("detalle")) else "IfcOpeningElement"
    esc = int(v.get("escala") or (10 if v.get("tipo", "").startswith("detalle") else 100))
    s = dr.draw_settings(drawing_guid=guid, auto_floorplan=False, cells=False, exclude_entities=excl, scale=1 / esc,
                         width=2000, height=2000)
    if v.get("tipo", "").startswith("detalle") or v.get("recorte"):     # solo lo que cae en la región: más rápido
        svg = _dibujar_solo(dr, s, f, _cercanos(f, cam, excl, cj) + [cam])
    else:
        svg = dr.main(s, [f])
    raw = os.path.join(carpeta, "vista.raw.svg")
    open(raw, "wb").write(svg if isinstance(svg, bytes) else svg.encode())
    titulo = v.get("titulo") or v.get("nombre") or ""
    info_a = anotar(raw, raw + ".an.svg", f, cam, titulo=titulo if op["titulo"] else None, escala=f"1:{esc}", opciones=op, vista=v, cajas=cj)
    w, h = postprocesar(raw + ".an.svg", os.path.join(carpeta, "vista.svg"))
    final = open(os.path.join(carpeta, "vista.svg"), encoding="utf-8").read()
    m = re.search(r'viewBox="([-\d.e]+) ([-\d.e]+) ', final)
    b = info_a.get("bloque")
    bloque = [b[0] - float(m.group(1)), b[1] - float(m.group(2)), b[2] - float(m.group(1)), b[3] - float(m.group(2))] if (m and b) else None
    ejes_vista = None
    if m and info_a.get("ejes_pos"):                       # en coordenadas de la vista (origen arriba a la izquierda)
        ox, oy = float(m.group(1)), float(m.group(2))
        ep = info_a["ejes_pos"]
        ejes_vista = {"v": [[t, round(x - ox, 3)] for t, x in ep["v"]], "h": [[t, round(y - oy, 3)] for t, y in ep["h"]],
                      "n": [[t, round(y - oy, 3)] for t, y in ep.get("n") or []]}
    return {"svg": final, "ancho_mm": w, "alto_mm": h, "info": info_a, "escala": f"1:{esc}", "bloque": bloque, "ejes": ejes_vista}
