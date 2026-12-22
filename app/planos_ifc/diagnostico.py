# -*- coding: utf-8 -*-
"""Diagnóstico automático del modelo IFC para la pestaña «Planos IFC»: revisa uno a uno los puntos de la «Guía de modelado
IFC» que se pueden comprobar en el archivo y dice hasta qué nivel llega el modelo (1 básico, 2 recomendado, 3 completo).

Cada revisión: {punto, nivel, titulo, estado, detalle, ejemplos, requerido}
  estado: "ok" (cumple), "aviso" (cumple a medias: revisar), "falta" (no cumple), "info" (dato útil, no se exige).
  requerido: si una «falta» en ese punto impide alcanzar su nivel."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict

import numpy as np
import ifcopenshell.util.element as ue
import ifcopenshell.util.placement as up

ESTRUCTURALES = ("IfcColumn", "IfcBeam", "IfcMember", "IfcFooting", "IfcPile", "IfcSlab", "IfcWall", "IfcPlate")
NO_ESTRUCTURAL = ("IfcFurnishingElement", "IfcDoor", "IfcWindow", "IfcCovering", "IfcFlowTerminal", "IfcFlowSegment",
                  "IfcFlowFitting", "IfcDistributionElement", "IfcCurtainWall", "IfcSanitaryTerminal", "IfcLightFixture",
                  "IfcGeographicElement", "IfcTransportElement")
NOMBRE_GENERICO = re.compile(r"^\s*(level|nivel|piso|floor|stor(e)?y|planta|n)\s*[-_ ]?\d+\s*$", re.I)
NIVELES = {1: "Básico", 2: "Recomendado", 3: "Completo"}


def _cruz(u, v) -> float:
    """Producto cruz en 2D (componente z)."""
    return float(u[0] * v[1] - u[1] * v[0])


def _nombre(e) -> str:
    t = ue.get_type(e)
    n = (t.Name if t is not None and t.Name else None) or e.Name or e.is_a()
    return re.sub(r":\d+$", "", str(n))


def _ejemplos(elementos, n: int = 6) -> list[str]:
    """Hasta n nombres distintos de elementos, para que el modelador los encuentre."""
    vistos = []
    for e in elementos:
        s = f"{e.is_a().replace('Ifc', '')}: {_nombre(e)}"
        if s not in vistos:
            vistos.append(s)
        if len(vistos) >= n:
            break
    return vistos


def _r(punto, nivel, titulo, estado, detalle, ejemplos=None, requerido=False):
    return {"punto": punto, "nivel": nivel, "titulo": titulo, "estado": estado, "detalle": detalle,
            "ejemplos": ejemplos or [], "requerido": requerido}


def _de_clases(f, clases) -> list:
    """Elementos de esas clases (con sus subclases), saltando las que no existen en el esquema del archivo (p. ej.
    IfcSanitaryTerminal o IfcGeographicElement son de IFC4: en un IFC2X3 by_type las rechaza con error)."""
    out = []
    for c in clases:
        try:
            out += f.by_type(c)
        except RuntimeError:
            pass
    return out


def _pl(n: int, uno: str, varios: str) -> str:
    return f"{n} {uno if n == 1 else varios}"


def origen_modelo(f) -> dict:
    """Programas que hicieron o editaron el IFC (Revit, Bonsai…), del encabezado y de IfcApplication."""
    progs = []
    for a in f.by_type("IfcApplication"):
        n = (a.ApplicationFullName or a.ApplicationIdentifier or "").strip()
        if n and n not in progs:
            progs.append(n)
    try:
        sis = (f.header.file_name.originating_system or "").strip()
    except Exception:                                         # noqa: BLE001
        sis = ""
    if sis and not any(sis.split()[0].lower() in p.lower() for p in progs):
        progs.append(sis)
    txt = " ".join(progs).lower()
    return {"programas": progs, "revit": "revit" in txt, "bonsai": "bonsai" in txt or "blenderbim" in txt}


def diagnosticar(f, cj: dict, est: list, convertido_desde: str | None = None) -> dict:
    """f: IFC abierto (en metros); cj: cajas por GlobalId; est: estructuras detectadas (motor.estructuras)."""
    out = []
    estruct = list({e.id(): e for e in _de_clases(f, ESTRUCTURALES)}.values())      # con sus subclases
    proxies = f.by_type("IfcBuildingElementProxy")
    columnas = f.by_type("IfcColumn")

    # ------------------------------------------------------------------ NIVEL 1
    out.append(_r("1.1", 1, "Formato IFC", "ok" if f.schema in ("IFC4", "IFC2X3", "IFC4X3", "IFC4X3_ADD2") else "aviso",
                  f"El archivo es {f.schema}." + ("" if f.schema in ("IFC4", "IFC2X3") else " La app está probada con IFC4."), requerido=True))
    out.append(_r("1.2", 1, "Unidades", "ok",
                  f"Unidades del archivo: {convertido_desde}; la app lo convirtió a metros." if convertido_desde else "El archivo está en metros."))
    otros = _de_clases(f, NO_ESTRUCTURAL)
    out.append(_r("1.3", 1, "Solo elementos estructurales",
                  "ok" if not otros else "aviso",
                  "No hay elementos de otras disciplinas." if not otros else
                  f"Hay {_pl(len(otros), 'elemento', 'elementos')} que no son de estructuras ("
                  + ", ".join(f"{n} {c.replace('Ifc', '')}" for c, n in Counter(e.is_a() for e in otros).most_common(4))
                  + "): aparecerán dibujados en las plantas y cortes.", _ejemplos(otros)))
    n_est = len(estruct)
    if n_est == 0 and not proxies:
        out.append(_r("1.4", 1, "Clase IFC de cada elemento", "falta", "No hay pilares, vigas, zapatas ni losas en el modelo.", requerido=True))
    elif proxies:
        frac = len(proxies) / max(1, len(proxies) + n_est)
        out.append(_r("1.4", 1, "Clase IFC de cada elemento", "falta" if frac > 0.5 else "aviso",
                      f"{_pl(len(proxies), 'elemento está', 'elementos están')} como objeto genérico (BuildingElementProxy): se dibujan, "
                      f"pero no se etiquetan ni se ofrecen para detalles. Asígnales su clase (pilar, viga…).", _ejemplos(proxies), requerido=True))
    else:
        out.append(_r("1.4", 1, "Clase IFC de cada elemento", "ok",
                      "Clases: " + ", ".join(f"{n} {c.replace('Ifc', '')}" for c, n in Counter(e.is_a() for e in estruct).most_common(6)) + ".",
                      requerido=True))
    sin_geo = [e for e in estruct + list(proxies) if e.GlobalId not in cj]
    out.append(_r("1.5", 1, "Geometría 3D de cada elemento",
                  "ok" if not sin_geo else ("falta" if len(sin_geo) > 0.5 * max(1, n_est) else "aviso"),
                  "Todos los elementos estructurales tienen geometría." if not sin_geo else
                  f"{_pl(len(sin_geo), 'elemento no tiene', 'elementos no tienen')} geometría 3D legible: no aparecerán en los planos.",
                  _ejemplos(sin_geo), requerido=True))
    # estructuras y piezas sueltas
    en_est = {g for z in est for g in z.get("guids", [])}
    sueltos = [e for e in estruct + list(proxies) if e.GlobalId in cj and e.GlobalId not in en_est]
    if not est:
        out.append(_r("1.8", 1, "Estructuras independientes", "falta", "No se detectó ninguna estructura.", requerido=True))
    else:
        out.append(_r("1.8", 1, "Estructuras independientes", "ok" if not sueltos else "aviso",
                      ("Se detectó " if len(est) == 1 else "Se detectaron ") + f"{_pl(len(est), 'estructura', 'estructuras')} (" + ", ".join(z["nombre"] for z in est) + ")"
                      + (f"; {_pl(len(sueltos), 'pieza suelta queda', 'piezas sueltas quedan')} fuera (en gris en la vista preliminar)." if sueltos else ".")
                      + " Si esperabas otra cantidad, revisa que los módulos estén separados al menos 1 m.", _ejemplos(sueltos)))

    # ------------------------------------------------------------------ NIVEL 2: niveles
    pisos = f.by_type("IfcBuildingStorey")
    cotas = []
    for s in pisos:
        try:
            z = float(up.get_local_placement(s.ObjectPlacement)[2, 3]) if s.ObjectPlacement else float(s.Elevation or 0)
        except Exception:                                   # noqa: BLE001
            z = float(s.Elevation or 0)
        cotas.append((s, round(z, 3)))
    if not pisos:
        out.append(_r("2.1", 2, "Niveles", "falta", "El modelo no tiene niveles (IfcBuildingStorey): no habrá plantas por nivel ni marcas de nivel.",
                      requerido=True))
    else:
        out.append(_r("2.1", 2, "Niveles", "ok" if len(pisos) > 1 else "aviso",
                      f"{_pl(len(pisos), 'nivel', 'niveles')}: " + ", ".join(f"{s.Name} ({z:+.2f})" for s, z in sorted(cotas, key=lambda x: x[1]))
                      + ("." if len(pisos) > 1 else ". Con un solo nivel no hay marcas de nivel útiles en las elevaciones."), requerido=True))
        genericos = [s.Name or "(sin nombre)" for s, _ in cotas if not s.Name or NOMBRE_GENERICO.match(s.Name)]
        out.append(_r("2.2", 2, "Nombres de los niveles", "ok" if not genericos else "aviso",
                      "Los niveles tienen nombres que se leen bien en los planos." if not genericos else
                      f"{_pl(len(genericos), 'nivel tiene', 'niveles tienen')} nombre genérico; así aparecerán en los planos.", genericos))
        por_cota = defaultdict(list)
        for s, z in cotas:
            por_cota[z].append(s.Name or "(sin nombre)")
        dobles = [f"{' / '.join(v)} en {z:+.2f}" for z, v in por_cota.items() if len(v) > 1]
        out.append(_r("2.3", 2, "Un nivel por cota", "ok" if not dobles else "aviso",
                      "Cada nivel está en su propia cota." if not dobles else "Niveles en la misma cota: solo se mostrará el primer nombre.", dobles))
        zmin = min(z for _, z in cotas)
        out.append(_r("2.4", 2, "Terreno cerca de la cota 0", "ok" if abs(zmin) < 20 else "aviso",
                      f"El nivel más bajo está en {zmin:+.2f} m." + ("" if abs(zmin) < 20 else
                      " Con cotas absolutas las vigas de fundación no se reconocen para los detalles (se buscan bajo +0,60 m).")))
        sin_nivel = [e for e in estruct if ue.get_container(e) is None and not ue.get_aggregate(e)]
        out.append(_r("2.5", 2, "Elementos asignados a su nivel", "ok" if not sin_nivel else "aviso",
                      "Todos los elementos estructurales pertenecen a un nivel." if not sin_nivel else
                      f"{_pl(len(sin_nivel), 'elemento no está asignado', 'elementos no están asignados')} a ningún nivel.", _ejemplos(sin_nivel)))

    # ------------------------------------------------------------------ NIVEL 2: ejes
    rejillas = f.by_type("IfcGrid")
    ejes = []                                                 # (tag, a, b, recto)
    for g in rejillas:
        try:
            m = up.get_local_placement(g.ObjectPlacement)
        except Exception:                                     # noqa: BLE001
            m = np.eye(4)
        for ax in list(g.UAxes or []) + list(g.VAxes or []) + list(g.WAxes or []):
            c = ax.AxisCurve
            if c is None:
                continue
            if c.is_a("IfcPolyline"):
                pts = [m @ np.array(list(p.Coordinates)[:2] + [0.0, 1.0]) for p in c.Points]
                a, b = pts[0][:2], pts[-1][:2]
                recto = all(abs(_cruz(b - a, q[:2] - a)) / (np.linalg.norm(b - a) or 1) < 0.01 for q in pts)
                ejes.append((ax.AxisTag or "", a, b, recto))
            else:
                ejes.append((ax.AxisTag or "", None, None, False))
    if not ejes:
        out.append(_r("2.6", 2, "Ejes como rejilla", "falta",
                      "No hay ejes de rejilla (IfcGrid): no habrá burbujas, cotas entre ejes ni cortes por eje. Si los dibujaste con líneas, "
                      "rehazlos con la herramienta Rejilla.", requerido=True))
    else:
        tags = sorted({t for t, *_ in ejes if t})
        out.append(_r("2.6", 2, "Ejes como rejilla", "ok",
                      f"{_pl(len(rejillas), 'rejilla', 'rejillas')} con {_pl(len(ejes), 'eje', 'ejes')}: " + ", ".join(tags[:30])
                      + (" …" if len(tags) > 30 else "") + ".", requerido=True))
        sin_tag = [t for t, *_ in ejes if not t.strip()]
        dup = []
        for z in est:                                          # nombres repetidos dentro de una estructura
            visto = defaultdict(list)
            for t, a, b, _ in ejes:
                if a is None or not t:
                    continue
                if max(a[0], b[0]) >= z["x0"] - 1 and min(a[0], b[0]) <= z["x1"] + 1 and max(a[1], b[1]) >= z["y0"] - 1 and min(a[1], b[1]) <= z["y1"] + 1:
                    visto[t].append((round(float(a[0]), 2), round(float(a[1]), 2), round(float(b[0]), 2), round(float(b[1]), 2)))
            dup += [f"{z['nombre']}: eje {t}" for t, ls in visto.items() if len(set(ls)) > 1]
        estado = "ok" if not sin_tag and not dup else "aviso"
        out.append(_r("2.7", 2, "Nombre de cada eje", estado,
                      "Todos los ejes tienen nombre y no se repiten dentro de una estructura." if estado == "ok" else
                      (f"{_pl(len(sin_tag), 'eje sin nombre', 'ejes sin nombre')}. " if sin_tag else "")
                      + ("Nombres de eje repetidos dentro de una misma estructura: el editor no sabe con cuál calzar." if dup else ""), dup))
        curvos = [t or "(sin nombre)" for t, a, b, recto in ejes if not recto]
        out.append(_r("2.8", 2, "Ejes rectos", "ok" if not curvos else "aviso",
                      "Todos los ejes son rectos." if not curvos else f"{_pl(len(curvos), 'eje no es recto', 'ejes no son rectos')}: se ignoran.", curvos))
        oblicuos = []
        for t, a, b, recto in ejes:
            if a is None or not recto:
                continue
            ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 90
            if 0.5 < ang < 89.5:
                oblicuos.append(f"{t or '(sin nombre)'} ({ang:.1f}°)")
        out.append(_r("2.9", 2, "Ejes paralelos a X e Y", "ok" if not oblicuos else "aviso",
                      "Todos los ejes son paralelos a X o Y del proyecto." if not oblicuos else
                      f"{_pl(len(oblicuos), 'eje oblicuo', 'ejes oblicuos')}: no se anotan en plantas ni elevaciones (sí sirven para corte por eje).",
                      oblicuos))
        # pilares sobre cruces de ejes
        rectos = [(np.array(a, float), np.array(b, float)) for t, a, b, ok in ejes if a is not None and ok]
        def cerca(p, a, b):
            u = b - a
            L = np.linalg.norm(u) or 1
            u = u / L
            s = float((p - a) @ u)
            return -1 <= s <= L + 1 and abs(_cruz(u, p - a)) <= 0.30
        pil = [(e, (cj[e.GlobalId][0][:2] + cj[e.GlobalId][1][:2]) / 2) for e in columnas if e.GlobalId in cj]
        fuera = [e for e, p in pil if sum(1 for a, b in rectos if cerca(p, a, b)) < 2]
        if pil:
            frac = 1 - len(fuera) / len(pil)
            out.append(_r("2.10", 2, "Ejes que pasan por los pilares", "ok" if frac >= 0.6 else "aviso",
                          f"{round(100 * frac)} % de los pilares queda en un cruce de ejes (a menos de 30 cm)."
                          + ("" if frac >= 0.6 else " La opción «solo ejes principales» podría ocultar ejes válidos."), _ejemplos(fuera)))

    # ------------------------------------------------------------------ NIVEL 2: tipos
    sin_tipo = [e for e in estruct if ue.get_type(e) is None or not (ue.get_type(e).Name or "").strip()]
    if estruct:
        frac = len(sin_tipo) / len(estruct)
        out.append(_r("2.11", 2, "Tipos con nombre descriptivo",
                      "ok" if not sin_tipo else ("falta" if frac > 0.5 else "aviso"),
                      "Todos los elementos estructurales tienen un tipo con nombre: es el texto de las etiquetas." if not sin_tipo else
                      f"{_pl(len(sin_tipo), 'elemento no tiene', 'elementos no tienen')} tipo con nombre: sus etiquetas mostrarán el nombre del elemento o la clase.",
                      _ejemplos(sin_tipo), requerido=True))
        # un tipo con perfiles distintos (solo se puede ver en elementos extruidos)
        # solo elementos de una pieza con perfil paramétrico (Revit parte algunos en trozos por las uniones), con las
        # medidas ordenadas (200x250 = 250x200) y al milímetro
        perfiles = defaultdict(set)
        for e in estruct:
            if not e.is_a("IfcColumn") and not e.is_a("IfcBeam") and not e.is_a("IfcMember"):
                continue                                     # losas y cubiertas tienen medidas propias de cada pieza
            t = ue.get_type(e)
            if t is None or not e.Representation:
                continue
            body = [rep for rep in e.Representation.Representations if rep.RepresentationIdentifier == "Body"]
            items = [it for rep in body for it in rep.Items]
            if len(items) != 1 or not items[0].is_a("IfcExtrudedAreaSolid") or items[0].SweptArea is None:
                continue
            pr = items[0].SweptArea
            medidas = sorted(round(float(v), 3) for k, v in pr.get_info().items() if isinstance(v, float))
            if medidas:
                perfiles[t.Name or "(sin nombre)"].add((pr.is_a(),) + tuple(medidas))
        mezclados = [n for n, s in perfiles.items() if len(s) > 1]
        out.append(_r("2.12", 2, "Un tipo por cada sección", "ok" if not mezclados else "aviso",
                      "Cada tipo tiene una sola sección." if not mezclados else
                      f"{_pl(len(mezclados), 'tipo agrupa', 'tipos agrupan')} secciones distintas: compartirán una misma etiqueta.", mezclados))
        pedestales = [e for e in columnas if "PEDESTAL" in _nombre(e).upper()]
        ped_zap = [e for e in f.by_type("IfcFooting") if "PEDESTAL" in _nombre(e).upper()]
        if f.by_type("IfcFooting"):
            if pedestales:
                est_p, txt = "ok", f"{_pl(len(pedestales), 'pedestal identificado', 'pedestales identificados')} como pilar con tipo propio."
            elif ped_zap:
                est_p, txt = "info", (f"{_pl(len(ped_zap), 'pedestal está modelado', 'pedestales están modelados')} como fundación (IfcFooting). "
                                      "También sirve: se etiquetan y se ofrecen para detalles.")
            else:
                est_p, txt = "info", "No se encontraron pedestales por su tipo. Si los hay, dales un tipo propio («PEDESTAL 250x250») para distinguirlos."
            out.append(_r("2.13", 2, "Pedestales con tipo propio", est_p, txt, _ejemplos(ped_zap)))
        corridos = []
        for e in columnas:
            if e.GlobalId not in cj or not e.ObjectPlacement:
                continue
            o = up.get_local_placement(e.ObjectPlacement)[:2, 3]
            a, b = cj[e.GlobalId]
            if np.linalg.norm(o - (a[:2] + b[:2]) / 2) > 1.0:
                corridos.append(e)
        if columnas:
            out.append(_r("2.14", 2, "Pilares insertados en su punto real", "ok" if not corridos else "aviso",
                          "Los pilares tienen su punto de inserción sobre el pilar." if not corridos else
                          f"{_pl(len(corridos), 'pilar tiene', 'pilares tienen')} el punto de inserción lejos del pilar (por ejemplo en el origen).",
                          _ejemplos(corridos)))

    # ------------------------------------------------------------------ NIVEL 3
    camaras = [a for a in f.by_type("IfcAnnotation") if a.ObjectType == "DRAWING"]
    origen = origen_modelo(f)
    # los dibujos de Bonsai son opcionales: sin ellos la app arma las vistas con niveles, ejes y estructuras
    if not camaras:
        txt = ("Revit no exporta sus vistas al IFC, así que aquí no aplica: la app arma las vistas con los niveles, ejes y "
               "estructuras, y tú las eliges y ajustas en el navegador de proyecto y el editor de láminas. (Opcional: abrir el IFC "
               "en Bonsai y agregarle dibujos.)") if origen["revit"] and not origen["bonsai"] else \
              ("El modelo no trae dibujos de Bonsai (opcional): la app arma las vistas con los niveles, ejes y estructuras.")
        out.append(_r("3.1", 3, "Vistas guardadas en el modelo (dibujos de Bonsai)", "info", txt))
    else:
        out.append(_r("3.1", 3, "Vistas guardadas en el modelo (dibujos de Bonsai)", "ok",
                      f"{_pl(len(camaras), 'dibujo', 'dibujos')} de Bonsai: se usan para proponer las láminas de cada módulo."))
        sin_mod = [a.Name or "(sin nombre)" for a in camaras if "MOD." not in (a.Name or "")]
        out.append(_r("3.2", 3, "Nombres «… MOD. X»", "ok" if not sin_mod else "aviso",
                      "Todos los dibujos indican su módulo." if not sin_mod else
                      f"{_pl(len(sin_mod), 'dibujo no termina', 'dibujos no terminan')} en «MOD. X»: no se agrupan por módulo.", sin_mod, requerido=False))
        mods = defaultdict(list)
        for a in camaras:
            n = a.Name or ""
            if "MOD." in n:
                mods[n[n.find("MOD."):].strip()].append(n.upper())
        faltan = []
        for m, ns in sorted(mods.items()):
            if not any("FUNDAC" in x for x in ns):
                faltan.append(f"{m}: sin vista de fundaciones")
            if not any("3D" in x for x in ns):
                faltan.append(f"{m}: sin vista 3D")
        out.append(_r("3.3", 3, "Vistas de fundaciones y 3D por módulo", "ok" if not faltan else "aviso",
                      "Cada módulo tiene su vista de fundaciones y su vista 3D." if not faltan else "A algunos módulos les falta una vista:", faltan))
        grandes = []
        for a in camaras:
            try:
                blk = a.Representation.Representations[0].Items[0].TreeRootExpression
                area = blk.XLength * blk.YLength
            except Exception:                                 # noqa: BLE001
                continue
            n = a.Name or ""
            z = next((z for z in est if z["nombre"] and z["nombre"] in n), None)
            ref = ((z["x1"] - z["x0"] + 4) * (z["y1"] - z["y0"] + 4)) if z else None
            if ref and area > 4 * ref:
                grandes.append(f"{n} ({blk.XLength:.0f} × {blk.YLength:.0f} m)")
        out.append(_r("3.4", 3, "Caja de cada dibujo ajustada al módulo", "ok" if not grandes else "aviso",
                      "Las cajas de los dibujos están ajustadas." if not grandes else
                      f"{_pl(len(grandes), 'dibujo tiene', 'dibujos tienen')} una caja mucho mayor que su módulo: se dibujan más lento.", grandes[:8]))
        sin_esc = [a.Name or "(sin nombre)" for a in camaras if not (ue.get_pset(a, "EPset_Drawing") or {}).get("Scale")]
        out.append(_r("3.5", 3, "Escala de cada dibujo", "ok" if not sin_esc else "aviso",
                      "Todos los dibujos tienen escala." if not sin_esc else "Dibujos sin escala (se usará 1:100):", sin_esc))
    placas, pernos, barras = f.by_type("IfcPlate"), f.by_type("IfcMechanicalFastener"), f.by_type("IfcReinforcingBar")
    out.append(_r("3.6", 3, "Placas base", "ok" if placas else "falta",
                  f"{_pl(len(placas), 'placa', 'placas')} en el modelo." if placas else "No hay placas (IfcPlate): los detalles de unión salen sin placa base.",
                  requerido=True))
    out.append(_r("3.7", 3, "Pernos y anclajes", "ok" if pernos else "falta",
                  f"{_pl(len(pernos), 'perno', 'pernos')} en el modelo." if pernos else "No hay pernos (IfcMechanicalFastener): los detalles salen sin pernos."))
    out.append(_r("3.8", 3, "Armaduras modeladas", "ok" if barras else "info",
                  f"{_pl(len(barras), 'barra', 'barras')} de refuerzo: se dibujan en los detalles." if barras else
                  "No hay barras en el modelo: los detalles de armaduras salen del cálculo de fundaciones de la app (pestaña «Fundaciones»)."))
    zap = f.by_type("IfcFooting")
    out.append(_r("3.9", 3, "Fundaciones como piezas separadas", "ok" if zap else "falta",
                  f"{_pl(len(zap), 'fundación modelada', 'fundaciones modeladas')} como pieza propia." if zap else
                  "No hay fundaciones (IfcFooting) en el modelo: no habrá detalles de zapatas.", requerido=True))
    sin_mat = [e for e in estruct if ue.get_material(e) is None]
    if estruct:
        out.append(_r("3.10", 3, "Materiales asignados", "ok" if not sin_mat else "aviso",
                      "Todos los elementos estructurales tienen material." if not sin_mat else
                      f"{_pl(len(sin_mat), 'elemento sin', 'elementos sin')} material.", _ejemplos(sin_mat)))

    # ------------------------------------------------------------------ nivel alcanzado
    nivel = 0
    for n in (1, 2, 3):
        req = [r for r in out if r["nivel"] == n and r["requerido"]]
        if any(r["estado"] == "falta" for r in req):
            break
        nivel = n
    cuenta = Counter((r["nivel"], r["estado"]) for r in out)
    siguiente = nivel + 1 if nivel < 3 else None
    pendientes = [r["punto"] for r in out if siguiente and r["nivel"] == siguiente and r["estado"] == "falta" and r["requerido"]]
    return {"nivel": nivel, "nombre": NIVELES.get(nivel, "No usable"), "revisiones": out, "origen": origen,
            "resumen": {"ok": sum(1 for r in out if r["estado"] == "ok"), "aviso": sum(1 for r in out if r["estado"] == "aviso"),
                        "falta": sum(1 for r in out if r["estado"] == "falta")},
            "para_siguiente": pendientes, "por_nivel": {str(n): {e: cuenta.get((n, e), 0) for e in ("ok", "aviso", "falta", "info")} for n in (1, 2, 3)}}
