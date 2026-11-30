# -*- coding: utf-8 -*-
"""Completa el IFC de Bonsai: placas, materiales y armaduras (zapatas, pedestales,
cimientos corridos / radier en anillo, vigas de fundacion). Se ejecuta con ifcopenshell."""
import sys, math
from collections import Counter
import numpy as np
import ifcopenshell, ifcopenshell.api, ifcopenshell.geom
import ifcopenshell.util.element as ue
import ifcopenshell.util.unit as uu
import ifcopenshell.util.representation as ur
import ifcopenshell.util.shape as us
from ifcopenshell.util.shape_builder import ShapeBuilder
from shapely.geometry import Polygon, MultiPolygon, LineString, Point
from shapely.ops import unary_union

SRC, DST = sys.argv[1], sys.argv[2]
# ---------------- PARAMETROS REFERENCIALES (m) - reemplazar por los del calculo -------------
P = {
    "zapata":   {"recub": 0.05, "diam": 0.010, "esp": 0.15, "gancho": 0.10},
    "pedestal": {"recub": 0.04, "diam_long": 0.012, "diam_estribo": 0.008, "esp_estribo": 0.15},
    "corrido":  {"recub": 0.04, "diam_long": 0.010, "diam_estribo": 0.008, "esp_estribo": 0.20, "traslapo": 0.50},
    "radier":   {"recub": 0.04, "diam": 0.008, "esp": 0.20},
    "viga":     {"recub": 0.03, "diam_long": 0.010, "diam_estribo": 0.006, "esp_estribo": 0.15},
}
ACERO = "ACERO A630-420H"
log = []
def L(m):
    print(m); log.append(m)

f = ifcopenshell.open(SRC)
u = uu.calculate_unit_scale(f)
body = ur.get_context(f, "Model", "Body", "MODEL_VIEW")
sb = ShapeBuilder(f)
gs = ifcopenshell.geom.settings()

def reclasificar(viejo, clase, tipo_pred):
    """cambia la clase IFC manteniendo GlobalId, atributos comunes y relaciones"""
    import ifcopenshell.util.element as _ue
    decl = ifcopenshell.ifcopenshell_wrapper.schema_by_name(f.schema).declaration_by_name(clase)
    nombres = [a.name() for a in decl.all_attributes()]
    info = viejo.get_info(recursive=False)
    attrs = {k: v for k, v in info.items() if k in nombres and k not in ("id", "type")}
    if "PredefinedType" in nombres:
        attrs["PredefinedType"] = tipo_pred
    nuevo = f.create_entity(clase, **attrs)
    for inv in f.get_inverse(viejo):
        _ue.replace_attribute(inv, viejo, nuevo)
    f.remove(viejo)
    return nuevo

# ---------------- 1) placas DirectShape -> IfcPlate ----------------
n = 0
for e in list(f.by_type("IfcBuildingElementProxy")):
    if "PLACA" in (e.Name or "").upper():
        nuevo = reclasificar(e, "IfcPlate", "USERDEFINED"); nuevo.ObjectType = "PLACA BASE"
        n += 1
L("Proxies -> IfcPlate: %d (quedan %d proxies)" % (n, len(f.by_type("IfcBuildingElementProxy"))))

# ---------------- 2) materiales ----------------
def material(nombre, cat):
    return next((m for m in f.by_type("IfcMaterial") if m.Name == nombre), None) or \
        ifcopenshell.api.run("material.add_material", f, name=nombre, category=cat)
hormigon = material("HORMIGON H25", "concrete")
acero_est = material("ACERO A36", "steel")
acero_perno = material("ACERO A307 (PERNOS)", "steel")
acero_arm = material(ACERO, "steel")
grupos = {hormigon: [], acero_est: [], acero_perno: []}
for e in f.by_type("IfcElement"):
    if e.is_a("IfcOpeningElement") or ue.get_material(e):
        continue
    t = ue.get_type(e); tn = ((t.Name if t else "") or "").upper(); nm = (e.Name or "").upper()
    if e.is_a("IfcFooting") or (e.is_a("IfcSlab") and "ROOF" not in nm) or "FUNDACION" in tn or "HORMIG" in nm:
        grupos[hormigon].append(e)
    elif e.is_a("IfcMechanicalFastener"):
        grupos[acero_perno].append(e)
    elif e.is_a(("IfcBeam")) or e.is_a("IfcColumn") or e.is_a("IfcMember") or e.is_a("IfcPlate"):
        grupos[acero_est].append(e)
for m, prods in grupos.items():
    if prods:
        ifcopenshell.api.run("material.assign_material", f, products=prods, type="IfcMaterial", material=m)
        L("Material %s -> %d elementos" % (m.Name, len(prods)))

# ---------------- 3) armaduras ----------------
for b in [b for b in f.by_type("IfcReinforcingBar") if (b.Name or "").startswith("ARM ")]:
    ifcopenshell.api.run("root.remove_product", f, product=b)
tipos = {}
def tipo_barra(d, rol):
    k = (round(d * 1000), rol)
    if k not in tipos:
        nombre = "BARRA %s %d" % ("ESTRIBO" if rol == "LIGATURE" else "PHI", k[0])
        t = next((x for x in f.by_type("IfcReinforcingBarType") if x.Name == nombre), None)
        if t is None:
            t = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcReinforcingBarType", predefined_type=rol, name=nombre)
            t.NominalDiameter = d / u; t.CrossSectionArea = math.pi * (d / 2) ** 2 / u ** 2; t.BarSurface = "TEXTURED"
            ifcopenshell.api.run("material.assign_material", f, products=[t], type="IfcMaterial", material=acero_arm)
        tipos[k] = t
    return tipos[k]

def cerrar(pts, lap):
    """recorrido cerrado -> abierto con traslapo sobre el primer tramo"""
    pts = [tuple(map(float, q)) for q in pts]
    if np.allclose(pts[0], pts[-1]):
        d0 = np.subtract(pts[1], pts[0]); d0 = d0 / (np.linalg.norm(d0) or 1)
        pts = pts + [tuple(np.add(pts[0], d0 * min(lap, np.linalg.norm(np.subtract(pts[1], pts[0])))))]
    return pts

def limpiar(pts):
    out = [pts[0]]
    for q in pts[1:]:
        if np.linalg.norm(np.subtract(q, out[-1])) > 1e-4:
            out.append(q)
    return out

def crear_set(host, nombre, d, rol, polis, extra=None, lap=0.06):
    polis = [limpiar(cerrar(p, lap)) for p in polis if len(p) >= 2]
    polis = [p for p in polis if len(p) >= 2]
    if not polis:
        return 0.0
    items, largo = [], 0.0
    for pts in polis:
        items.append(sb.create_swept_disk_solid(sb.polyline([tuple(c / u for c in q) for q in pts]), (d / 2) / u))
        largo += sum(np.linalg.norm(np.subtract(pts[i + 1], pts[i])) for i in range(len(pts) - 1))
    bar = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcReinforcingBar", predefined_type=rol, name="ARM " + nombre)
    bar.ObjectPlacement = f.createIfcLocalPlacement(host.ObjectPlacement, f.createIfcAxis2Placement3D(f.createIfcCartesianPoint((0.0, 0.0, 0.0))))
    ifcopenshell.api.run("geometry.assign_representation", f, product=bar, representation=sb.get_representation(body, items))
    ifcopenshell.api.run("type.assign_type", f, related_objects=[bar], relating_type=tipo_barra(d, rol))
    ifcopenshell.api.run("aggregate.assign_object", f, products=[bar], relating_object=host)
    peso = largo * 7850 * math.pi * (d / 2) ** 2
    pr = {"Cantidad": len(polis), "Diametro_mm": round(d * 1000), "LargoTotal_m": round(largo, 3), "Peso_kg": round(peso, 2)}
    pr.update(extra or {})
    ps = ifcopenshell.api.run("pset.add_pset", f, product=bar, name="MMVF_Armadura")
    ifcopenshell.api.run("pset.edit_pset", f, pset=ps, properties=pr)
    return peso

def rango(a, b, esp):
    if b <= a: return [(a + b) / 2]
    n = max(1, int(math.floor((b - a) / esp + 1e-6)))
    return [a + i * (b - a) / n for i in range(n + 1)]

def malla(e):
    sh = ifcopenshell.geom.create_shape(gs, e)
    v = np.array(sh.geometry.verts).reshape(-1, 3); fc = np.array(sh.geometry.faces).reshape(-1, 3)
    return sh, v, fc

def huella(v, fc):
    tris = [Polygon(v[t][:, :2]) for t in fc]
    tris = [t for t in tris if t.is_valid and t.area > 1e-9]
    return unary_union(tris).buffer(0)

pesos = Counter(); cont = Counter()
def suma(k, p): pesos[k] += p

# zapatas y pedestales
for e in f.by_type("IfcFooting"):
    try:
        sh, v, fc = malla(e); (x0, y0, z0), (x1, y1, z1) = v.min(0), v.max(0)
        t = ue.get_type(e); es_ped = "PEDESTAL" in (((t.Name if t else "") or "") + (e.Name or "")).upper()
        if es_ped:
            q = P["pedestal"]; r, dl, de = q["recub"], q["diam_long"], q["diam_estribo"]
            xa, xb, ya, yb = x0 + r + de + dl / 2, x1 - r - de - dl / 2, y0 + r + de + dl / 2, y1 - r - de - dl / 2
            suma(dl, crear_set(e, "PEDESTAL LONG %d" % e.id(), dl, "MAIN", [[(x, y, z0 + r), (x, y, z1 - r)] for x, y in ((xa, ya), (xb, ya), (xb, yb), (xa, yb))]))
            xe0, xe1, ye0, ye1 = x0 + r + de / 2, x1 - r - de / 2, y0 + r + de / 2, y1 - r - de / 2
            suma(de, crear_set(e, "PEDESTAL ESTRIBOS %d" % e.id(), de, "LIGATURE",
                 [[(xe0, ye0, z), (xe1, ye0, z), (xe1, ye1, z), (xe0, ye1, z), (xe0, ye0, z)] for z in rango(z0 + r + de, z1 - r - de, q["esp_estribo"])],
                 {"Espaciamiento_m": q["esp_estribo"]}))
            cont["pedestales"] += 1
        else:
            q = P["zapata"]; r, d = q["recub"], q["diam"]; g = max(0.0, min(q["gancho"], (z1 - z0) - 2 * r - 2 * d))
            za, zb = z0 + r + d / 2, z0 + r + 1.5 * d
            suma(d, crear_set(e, "ZAPATA INF X %d" % e.id(), d, "MAIN", [[(x0 + r, y, za + g), (x0 + r, y, za), (x1 - r, y, za), (x1 - r, y, za + g)] for y in rango(y0 + r + d, y1 - r - d, q["esp"])], {"Espaciamiento_m": q["esp"]}))
            suma(d, crear_set(e, "ZAPATA INF Y %d" % e.id(), d, "MAIN", [[(x, y0 + r, zb + g), (x, y0 + r, zb), (x, y1 - r, zb), (x, y1 - r, zb + g)] for x in rango(x0 + r + d, x1 - r - d, q["esp"])], {"Espaciamiento_m": q["esp"]}))
            cont["zapatas"] += 1
    except Exception as ex:
        cont["error_fundacion"] += 1; L("Fundacion %d: %s" % (e.id(), ex))

# cimientos corridos / radier en anillo / losas de fundacion (cualquier forma en planta)
for e in f.by_type("IfcSlab"):
    if getattr(e, "PredefinedType", None) != "BASESLAB":
        continue
    try:
        sh, v, fc = malla(e); z0, z1 = v[:, 2].min(), v[:, 2].max()
        poly = huella(v, fc)
        ancho = 2 * poly.area / max(poly.length, 1e-9) * 2      # ancho medio de la franja
        nom = (e.Name or "").split(":")[1] if ":" in (e.Name or "") else (e.Name or "")
        q = P["corrido"]; r, dl, de = q["recub"], q["diam_long"], q["diam_estribo"]
        if ancho < 2 * r + 2 * dl + 0.02 or (z1 - z0) < 2 * r + 2 * dl:
            L("Losa %d (%s): muy angosta (%.3f m) - se omite" % (e.id(), nom, ancho)); cont["omitidas"] += 1; continue
        if ancho > 1.5:   # losa/radier ancho: malla inferior y superior recortada a la huella
            q2 = P["radier"]; d = q2["diam"]; zona = poly.buffer(-q2["recub"])
            (bx0, by0, bx1, by1) = zona.bounds
            for zz, tag in ((z0 + q2["recub"] + d / 2, "INF"), (z1 - q2["recub"] - 1.5 * d, "SUP")):
                lx, ly = [], []
                for y in rango(by0, by1, q2["esp"]):
                    seg = zona.intersection(LineString([(bx0 - 1, y), (bx1 + 1, y)]))
                    for s in getattr(seg, "geoms", [seg]):
                        if s.length > 0.1: lx.append([(c[0], c[1], zz) for c in s.coords])
                for x in rango(bx0, bx1, q2["esp"]):
                    seg = zona.intersection(LineString([(x, by0 - 1), (x, by1 + 1)]))
                    for s in getattr(seg, "geoms", [seg]):
                        if s.length > 0.1: ly.append([(c[0], c[1], zz + d) for c in s.coords])
                suma(d, crear_set(e, "LOSA %s X %d" % (tag, e.id()), d, "MAIN", lx, {"Espaciamiento_m": q2["esp"]}))
                suma(d, crear_set(e, "LOSA %s Y %d" % (tag, e.id()), d, "MAIN", ly, {"Espaciamiento_m": q2["esp"]}))
            cont["losas"] += 1
            continue
        # franja (cimiento corrido / anillo): 4 barras longitudinales siguiendo el recorrido + estribos
        zona = poly.buffer(-(r + de + dl / 2), join_style=2)
        polys = list(getattr(zona, "geoms", [zona]))
        longs = []
        for pg in polys:
            for anillo in [pg.exterior] + list(pg.interiors):
                xy = list(anillo.coords)
                for zz in (z0 + r + de + dl / 2, z1 - r - de - dl / 2):
                    longs.append([(c[0], c[1], zz) for c in xy])
        suma(dl, crear_set(e, "CORRIDO LONG %d" % e.id(), dl, "MAIN", longs, {"Recorrido": nom}, lap=q["traslapo"]))
        # estribos: a lo largo del borde exterior, cerrando contra el borde opuesto mas cercano
        est = []
        zest = poly.buffer(-(r + de / 2), join_style=2)
        for pg in getattr(zest, "geoms", [zest]):
            ext = pg.exterior; bordes = [LineString(i.coords) for i in pg.interiors]
            n_est = max(2, int(ext.length / q["esp_estribo"]))
            for i in range(n_est):
                p1 = ext.interpolate(i * ext.length / n_est)
                if bordes:
                    otro = min(bordes, key=lambda b: b.distance(p1)); p2 = otro.interpolate(otro.project(p1))
                else:
                    continue
                if p1.distance(p2) > ancho * 1.6:   # esquina rara: se omite
                    continue
                za_, zb_ = z0 + r + de / 2, z1 - r - de / 2
                est.append([(p1.x, p1.y, za_), (p2.x, p2.y, za_), (p2.x, p2.y, zb_), (p1.x, p1.y, zb_), (p1.x, p1.y, za_)])
        suma(de, crear_set(e, "CORRIDO ESTRIBOS %d" % e.id(), de, "LIGATURE", est, {"Espaciamiento_m": q["esp_estribo"]}))
        cont["cimientos_corridos"] += 1
        L("Corrido %d (%s): ancho %.2f m, %d barras long, %d estribos" % (e.id(), nom, ancho, len(longs), len(est)))
    except Exception as ex:
        cont["error_losa"] += 1; L("Losa %d: %s" % (e.id(), ex))

# vigas de fundacion (caja orientada segun el eje real de la viga)
for e in f.by_type("IfcBeam"):
    t = ue.get_type(e)
    if "FUNDACION" not in ((t.Name if t else "") or "").upper():
        continue
    try:
        sh, v, fc = malla(e)
        if len(v) == 0:
            L("Viga %d sin geometria - se omite" % e.id()); cont["vigas_omitidas"] += 1; continue
        c = v.mean(0)
        xy = v[:, :2] - c[:2]
        w, vec = np.linalg.eigh(np.cov(xy.T))
        ex = np.array([vec[0, 1], vec[1, 1], 0.0]); ex /= np.linalg.norm(ex)       # eje largo
        ey = np.array([-ex[1], ex[0], 0.0]); ez = np.array([0.0, 0.0, 1.0])
        loc = np.c_[(v - c) @ ex, (v - c) @ ey, (v - c) @ ez]
        a, b = loc.min(0), loc.max(0)
        llena = us.get_volume(sh.geometry) / max(float(np.prod(b - a)), 1e-12)
        if llena < 0.45:
            L("Viga %d de forma irregular (%.0f%%) - se omite" % (e.id(), 100 * llena)); cont["vigas_omitidas"] += 1; continue
        q = P["viga"]; r, dl, de = q["recub"], q["diam_long"], q["diam_estribo"]
        def W(s_, y_, z_):
            return tuple(c + ex * s_ + ey * y_ + ez * z_)
        yl, yh = a[1] + r + de + dl / 2, b[1] - r - de - dl / 2
        zl, zh = a[2] + r + de + dl / 2, b[2] - r - de - dl / 2
        longs = [[W(a[0] + r, y_, z_), W(b[0] - r, y_, z_)] for y_ in (yl, yh) for z_ in (zl, zh)]
        suma(dl, crear_set(e, "VIGA FUND LONG %d" % e.id(), dl, "MAIN", longs))
        ye0, ye1, ze0, ze1 = a[1] + r + de / 2, b[1] - r - de / 2, a[2] + r + de / 2, b[2] - r - de / 2
        est = [[W(s_, ye0, ze0), W(s_, ye1, ze0), W(s_, ye1, ze1), W(s_, ye0, ze1), W(s_, ye0, ze0)]
               for s_ in rango(a[0] + r + 0.05, b[0] - r - 0.05, q["esp_estribo"])]
        suma(de, crear_set(e, "VIGA FUND ESTRIBOS %d" % e.id(), de, "LIGATURE", est, {"Espaciamiento_m": q["esp_estribo"]}))
        cont["vigas_fundacion"] += 1
    except Exception as ex_:
        cont["error_viga"] += 1; L("Viga %d: %s" % (e.id(), ex_))

L("Elementos armados: %s" % dict(cont))
tot = 0
for d in sorted(pesos):
    L("  PHI %d mm: %.1f kg" % (round(d * 1000), pesos[d])); tot += pesos[d]
L("  TOTAL ACERO DE REFUERZO: %.1f kg" % tot)
f.write(DST)
L("Escrito: %s" % DST)
open(DST + ".log.txt", "w", encoding="utf-8").write("\n".join(log))
