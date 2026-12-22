"""Modelo 3D para análisis y diseño (pestaña «Análisis y diseño», modo 3D): los elementos que se seleccionan en Revit con el botón
«Modelo 3D a análisis» (pilares, vigas y diagonales de acero, y muros), con la misma estructura que el modelo 2D de un
eje: muros de marco plataforma como láminas con la rigidez del Manual (Ec. 2.22), mallados en su propio plano con la
misma rutina del 2D; cargas NCh1537 / NCh432 / NCh433:2026; combinaciones NCh3171; análisis con PyNite (estático y
modal espectral en X e Y, CQC) y diseño de acero AISC 360-16 (flexión en los dos ejes) y de muros de madera.

Ejes: X e Y en planta, Z vertical (m, tonf). Barras de PyNite: con Z vertical, en una barra horizontal el eje local z
es vertical, así que la flexión por gravedad (eje fuerte) es en torno al eje local y (My, Iy = eje fuerte).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import numpy as np

from .diseno_acero import FY_A270ES, Perfil
from .eje_cargas import (A0_ZONA, SUELOS_DS61, ParametrosCargas, cmax, cp_muro_sotavento, cp_techo_barlovento,
                         cp_techo_plano, cp_techo_sotavento, criterio_e, espectro_ds61, lr_techo, q_viento,
                         reduccion_lr, sistema_sismico)
from .eje_pynite import (FACTOR_VERTICAL, G_ACC, VN_OSB_9_5_8D, _cqc, _reacciones, _unpartition_rapido)
from .eje_revit import ACERO, ParametrosMuroMadera, _seccion, mallar

VERSION_3D = 3
MASA_OBJETIVO = 0.90
MODOS_MAX = 400
TOL = 0.003                     # m: puntos que caen sobre una barra (para partirla)
TOL_NUDO = 0.02                 # m: puntos a menos de esta distancia son el mismo nudo (evita tramos de pocos mm que
                                # dejan la rigidez mal condicionada: uniones de Revit con 1 a 2 cm de desfase)
TOL_UNION = 0.10                # m: barras que pasan a menos de esto se unen (excentricidades de modelación en Revit)
TOL_ENLACE = 0.03               # m: desfases mayores se unen con un enlace rígido; menores, directo (≤ 3 cm de ajuste)
R_CONVERGENCIA = 0.12           # m: 3 o más extremos de barras a menos de esto convergen a un mismo nudo (menos que
                                # la separación de barandas o costaneras paralelas, ~20 cm)


@dataclass
class Modelo3D:
    nombre: str
    nudos: dict = field(default_factory=dict)          # nombre → (x, y, z)
    barras: list = field(default_factory=list)         # (nombre, ni, nj, seccion)
    giro: dict = field(default_factory=dict)           # barra → giro de la sección (°)
    areas: list = field(default_factory=list)          # (nombre, [nudos], seccion_area)
    apoyos: dict = field(default_factory=dict)         # nudo → "empotrado" | "rotula" | "deslizante" | "x" (horizontal)
    apoyos_defecto: dict = field(default_factory=dict)
    materiales: dict = field(default_factory=dict)
    secciones: dict = field(default_factory=dict)
    secciones_area: dict = field(default_factory=dict)
    roles: dict = field(default_factory=dict)          # barra → pilar | viga | techo | diagonal
    origen: dict = field(default_factory=dict)         # barra / área → id de Revit
    liberaciones: dict = field(default_factory=dict)   # barra → (rótula i, rótula j)
    l_fuera: dict = field(default_factory=dict)
    resumen_muros: list = field(default_factory=list)  # con el marco del muro: a (x, y), u (ux, uy)
    normal_area: dict = field(default_factory=dict)    # área → normal horizontal del muro (nx, ny)
    avisos: list = field(default_factory=list)
    sin_apoyo: list = field(default_factory=list)
    excluidos_auto: list = field(default_factory=list)
    dir_costaneras: list = field(default_factory=list)  # direcciones en planta (ux, uy) de las costaneras excluidas
    superficies: list = field(default_factory=list)
    nudos_convergencia: list = field(default_factory=list)
    desviaciones: list = field(default_factory=list)   # elementos que se apartan de su eje de Revit (cm)  # nudos donde se juntaron extremos que en Revit no coincidían    # envolvente sin rigidez: {id, tipo techo|muro, tris, vanos?}
    origen_xy: tuple = (0.0, 0.0)


# ------------------------------------------------------------------------------------------------- malla
T_TUBO_DEFECTO = 0.005          # m: espesor de un tubo circular cuando Revit no lo da


def _seccion3d(m: dict, s: dict, avisos: list, cambios: dict | None = None) -> str:
    """Como _seccion del 2D, más tubos circulares («D240mm», «Ø140», dims D y t) y cajones cuyas medidas vienen en
    el nombre («300x100x3»): si las dimensiones de la familia no calzan con el nombre, manda el nombre."""
    nombre = (m.get("seccion") or "SIN_NOMBRE").replace(" ", "_")
    if nombre in s:
        return nombre
    d = dict(m.get("dims") or {})
    cam = (cambios or {}).get(nombre) or {}
    txt = str(m.get("seccion") or "") + " " + str(m.get("familia") or "")
    es_circ = bool(re.search(r"circ|tubo|pipe|redond|Ø|ø|\bD\d", txt, re.I)) or ("D" in d and "bf" not in d)
    circ = (re.search(r"(?:\bD|Ø|ø|diam\w*\s*)\s*(\d+(?:[.,]\d+)?)\s*(mm)?", txt, re.I) or
            re.search(r"(\d+(?:[.,]\d+)?)\s*mm", txt, re.I)) if es_circ else None
    caja = re.search(r"(\d+(?:[.,]\d+)?)\s*[xX×]\s*(\d+(?:[.,]\d+)?)\s*[xX×]\s*(\d+(?:[.,]\d+)?)(?!\s*[xX×])", txt)
    mm = lambda v: float(str(v).replace(",", ".")) / 1000                                    # noqa: E731
    if cam.get("forma") == "Pipe" or ("D" in cam) or ((circ or (es_circ and "D" in d)) and not cam.get("forma")):
        D_nom = mm(circ.group(1)) if circ else None
        D_fam = d.get("D") or (d.get("d") if not D_nom else None)
        D = cam.get("D") or cam.get("d") or (D_nom if D_nom and (not D_fam or abs(D_fam - D_nom) > 0.2 * D_nom) else D_fam) or 0.1
        if not cam and D_nom and D_fam and abs(D_fam - D_nom) > 0.2 * D_nom:
            avisos.append(f"Sección {nombre}: la familia dice Ø{D_fam * 1000:.0f} mm y el nombre Ø{D_nom * 1000:.0f} mm; se usó el "
                          "nombre (revísalo en «Secciones de acero»)")
        t = cam.get("t") or d.get("t")
        if not t:
            t = T_TUBO_DEFECTO
            avisos.append(f"Sección {nombre}: tubo circular Ø{D * 1000:.0f} mm; Revit no dio el espesor, se usó "
                          f"{t * 1000:.0f} mm (cámbialo en «Secciones de acero»)")
        s[nombre] = {"forma": "Pipe", "material": "ACERO", "d": float(D), "bf": float(D), "t": float(t)}
        return nombre
    # sección cambiada en la app: manda sobre Revit; si le falta algún dato, se completa (no se vuelve a Revit)
    if cam.get("forma") == "Box" and cam.get("d"):
        dd = float(cam["d"])
        s[nombre] = {"forma": "Box", "material": "ACERO", "d": dd, "bf": float(cam.get("bf") or d.get("bf") or dd),
                     "t": float(cam.get("t") or d.get("t") or cam.get("tw") or 0.003)}
        return nombre
    if cam.get("forma") == "I" and cam.get("d"):
        dd = float(cam["d"])
        s[nombre] = {"forma": "I", "material": "ACERO", "d": dd, "bf": float(cam.get("bf") or d.get("bf") or dd / 2),
                     "tw": float(cam.get("tw") or d.get("tw") or cam.get("t") or 0.006),
                     "tf": float(cam.get("tf") or d.get("tf") or cam.get("t") or 0.008)}
        return nombre
    if caja and not cam and not all(k in d for k in ("tw", "tf")):
        a, b, t = (mm(caja.group(i)) for i in (1, 2, 3))
        # el orden del nombre (alto × ancho o ancho × alto) se toma de la familia: si en Revit d < b y en el nombre el
        # primero es el mayor, el nombre está como ancho × alto (p. ej. RHS «360x100x3» con d 50, b 180 a escala ½)
        invertido = "d" in d and "bf" in d and abs(d["d"] - d["bf"]) > 1e-6 and abs(a - b) > 1e-6 and ((d["d"] < d["bf"]) != (a < b))
        if invertido:
            a, b = b, a
        if not ("d" in d and "bf" in d and "t" in d) or abs(d["d"] - a) > 0.2 * a or abs(d["bf"] - b) > 0.2 * b:
            if "d" in d:
                avisos.append(f"Sección {nombre}: las dimensiones de la familia (d {d.get('d', 0) * 1000:.0f}, b "
                              f"{d.get('bf', 0) * 1000:.0f} mm) no calzan con el nombre; se usó el nombre: cajón de alto "
                              f"{a * 1000:.0f} y ancho {b * 1000:.0f} mm, e = {t * 1000:g} mm" +
                              (" (en la familia el nombre va como ancho × alto)" if invertido else ""))
            s[nombre] = {"forma": "Box", "material": "ACERO", "d": a, "bf": b, "t": t}
            return nombre
    return _seccion(m, s, avisos, cambios)


def _mas_cercanos(a0, da, b0, db):
    """Parámetros (ta, tb) en [0, 1] de los puntos más cercanos entre dos segmentos a0 + ta·da y b0 + tb·db."""
    r_ = a0 - b0
    A, B, C, D, E = da @ da, da @ db, db @ db, da @ r_, db @ r_
    den = A * C - B * B
    ta = min(max((B * E - C * D) / den, 0.0), 1.0) if den > 1e-12 else 0.0
    tb = (B * ta + E) / C
    if tb < 0 or tb > 1:
        tb = min(max(tb, 0.0), 1.0)
        ta = min(max((B * tb - D) / A, 0.0), 1.0)
    return float(ta), float(tb)


def _dist_segmento(q, a, b) -> float:
    """Distancia de q a la RECTA a–b (fuera de su eje): alargar o acortar una barra por su propio eje no cuenta."""
    ab = b - a
    t = float((q - a) @ ab) / max(float(ab @ ab), 1e-12)
    return float(np.linalg.norm(q - (a + t * ab)))


def _clave(p):
    return (round(p[0] / TOL), round(p[1] / TOL), round(p[2] / TOL))


TOL_SIMETRIA = 0.06            # m: un elemento tiene su simétrico si sus extremos calzan con el espejo a menos de esto
MIN_SIMETRICOS = 0.90          # fracción de elementos con simétrico para tratar la estructura como simétrica


def _simetrizar(elementos: list[dict]) -> list[str]:
    """Estructura simétrica en Revit con diferencias de modelación de 1 a 3 cm entre elementos simétricos: cada par
    simétrico (respecto de un eje X o Y en planta) se lleva a su posición promedio exacta. Así las uniones, que se
    deciden con tolerancias de pocos cm, salen iguales a ambos lados y una estructura simétrica da resultados
    simétricos. Modifica p0 y p1 de los elementos; devuelve avisos."""
    avisos = []
    if len(elementos) < 4:
        return avisos
    for ax in (0, 1):
        P0 = np.array([e["p0"] for e in elementos], float)
        P1 = np.array([e["p1"] for e in elementos], float)
        todos = np.vstack([P0, P1])
        c = (todos[:, ax].min() + todos[:, ax].max()) / 2
        for _ in range(2):                                   # el eje de simetría: centro y luego ajuste fino
            def espejo(P):
                Q = P.copy()
                Q[:, ax] = 2 * c - Q[:, ax]
                return Q
            M0, M1 = espejo(P0), espejo(P1)
            pareja = [None] * len(elementos)
            for i in range(len(elementos)):
                d_dir = np.maximum(np.linalg.norm(P0 - M0[i], axis=1), np.linalg.norm(P1 - M1[i], axis=1))
                d_inv = np.maximum(np.linalg.norm(P0 - M1[i], axis=1), np.linalg.norm(P1 - M0[i], axis=1))
                j1, j2 = int(np.argmin(d_dir)), int(np.argmin(d_inv))
                if d_dir[j1] <= TOL_SIMETRIA and d_dir[j1] <= d_inv[j2]:
                    pareja[i] = (j1, False)
                elif d_inv[j2] <= TOL_SIMETRIA:
                    pareja[i] = (j2, True)
            ok = [i for i in range(len(elementos)) if pareja[i] is not None]
            if len(ok) < MIN_SIMETRICOS * len(elementos):
                # casi simétrica: se avisa qué elementos no tienen su simétrico (los resultados no lo serán)
                pil = [i for i in range(len(elementos)) if elementos[i].get("_pilar")]
                pil_ok = [i for i in pil if pareja[i] is not None]
                vig = [i for i in range(len(elementos)) if not elementos[i].get("_pilar") and elementos[i].get("tipo") != "diagonal"]
                vig_ok = [i for i in vig if pareja[i] is not None]
                if pil and len(pil_ok) >= 0.7 * len(pil) and (len(pil_ok) < len(pil) or len(vig_ok) < len(vig)) and \
                        len(vig_ok) >= 0.7 * max(len(vig), 1):
                    malos_p = [str(elementos[i].get("id")) for i in pil if pareja[i] is None]
                    malos_v = [str(elementos[i].get("id")) for i in vig if pareja[i] is None]
                    diag = [i for i in range(len(elementos)) if elementos[i].get("tipo") == "diagonal"]
                    malos_d = sum(1 for i in diag if pareja[i] is None)
                    avisos.append(
                        f"La estructura es casi simétrica respecto de un eje {'Y' if ax == 0 else 'X'} pero no del todo: "
                        + (f"{len(malos_p)} pilar(es) sin su simétrico ({', '.join(malos_p[:10])})" if malos_p else "todos los pilares tienen su simétrico")
                        + (f"; {len(malos_v)} viga(s) sin su simétrica ({', '.join(malos_v[:10])}{'…' if len(malos_v) > 10 else ''})" if malos_v else "")
                        + (f"; {malos_d} de {len(diag)} diagonales (enrejado de cerchas) sin su simétrica" if malos_d else "")
                        + ". Por eso los esfuerzos y el diseño no salen simétricos: revisa en Revit si falta o sobra algún elemento")
                break
            medios = [(P0[i, ax] + (P1 if pareja[i][1] else P0)[pareja[i][0], ax]) / 2 for i in ok] + \
                     [(P1[i, ax] + (P0 if pareja[i][1] else P1)[pareja[i][0], ax]) / 2 for i in ok]
            c = float(np.median(medios))
        else:
            ajuste = 0.0
            N0, N1 = P0.copy(), P1.copy()
            for i in ok:
                j, inv = pareja[i]
                q0, q1 = (M1[j], M0[j]) if inv else (M0[j], M1[j])     # el espejo del par, en el orden de i
                # espejo de los extremos de j respecto del eje: M0/M1 son espejos de los de i; usar los de j
                Pj0, Pj1 = P0[j].copy(), P1[j].copy()
                Pj0[ax], Pj1[ax] = 2 * c - Pj0[ax], 2 * c - Pj1[ax]
                q0, q1 = (Pj1, Pj0) if inv else (Pj0, Pj1)
                N0[i], N1[i] = (P0[i] + q0) / 2, (P1[i] + q1) / 2
                ajuste = max(ajuste, float(np.linalg.norm(N0[i] - P0[i])), float(np.linalg.norm(N1[i] - P1[i])))
            for i in ok:
                elementos[i]["p0"] = tuple(float(x) for x in N0[i])
                elementos[i]["p1"] = tuple(float(x) for x in N1[i])
            if ajuste > 0.001:
                avisos.append(f"Estructura simétrica respecto de un eje {'Y' if ax == 0 else 'X'} (x = {c:.3f} m)".replace(
                    "x = ", "x = " if ax == 0 else "y = ") +
                    f": {len(ok)} de {len(elementos)} elementos tienen su simétrico; las diferencias de modelación en Revit "
                    f"(hasta {ajuste * 100:.1f} cm) se igualaron para que ambos lados se unan igual y den los mismos resultados")
    return avisos


def mallar3d(datos: dict, pm: ParametrosMuroMadera | None = None, *, malla: float = 0.5, apoyo_pilares: str = "rotula",
             opciones: dict | None = None) -> Modelo3D:
    pm = pm or ParametrosMuroMadera()
    op = opciones or {}
    excluir = {str(x) for x in op.get("excluir") or []}
    mod = Modelo3D(nombre=datos.get("nombre") or "Modelo 3D")
    mod.materiales["ACERO"] = dict(ACERO)
    # origen: esquina de los elementos en planta (números chicos)
    xs_ = [p[0] for e in (datos.get("pilares") or []) + (datos.get("vigas") or []) for p in (e["p0"], e["p1"])]
    ys_ = [p[1] for e in (datos.get("pilares") or []) + (datos.get("vigas") or []) for p in (e["p0"], e["p1"])]
    xs_ += [p[0] for w in datos.get("muros") or [] for p in (w["a"], w["b"])]
    ys_ += [p[1] for w in datos.get("muros") or [] for p in (w["a"], w["b"])]
    ox, oy = (min(xs_), min(ys_)) if xs_ else (0.0, 0.0)
    mod.origen_xy = (ox, oy)
    om = datos.get("omitidos") or []
    if om:
        mod.avisos.append("Revit no exportó " + "; ".join(f"{o.get('n')} {o.get('motivo')}" for o in om))
    P = lambda p: (float(p[0]) - ox, float(p[1]) - oy, float(p[2]))                       # noqa: E731

    pilares = []
    vigas = []
    hormigon_acero, hormigon_fuera = [], []

    def _acero_o_aviso(e, que):
        """Elementos con material hormigón en Revit: si su sección es de acero (tubo «D240mm», cajón «400x300x3», perfil
        con espesor) se modelan como acero y se avisa; si no, no se modelan (también con aviso)."""
        if e.get("material") != "hormigon":
            return True
        txt = f"{e.get('seccion', '')} {e.get('familia', '')}"
        acero = bool(re.search(r"\d+\s*[xX×]\s*\d+\s*[xX×]\s*\d+|circ|tubo|pipe|\bD\s*\d+|Ø|\b(HEA|HEB|IPE|IN|HN|W)\s*\d+|\b[LC]\s*\d+", txt, re.I))
        (hormigon_acero if acero else hormigon_fuera).append(f"{que} {e.get('id')} ({e.get('seccion', '')})")
        return acero
    for c in datos.get("pilares") or []:
        if str(c.get("id")) in excluir or c.get("material") == "madera" or not _acero_o_aviso(c, "pilar"):
            continue
        pilares.append({**c, "p0": P(c["p0"]), "p1": P(c["p1"])})
    for v in datos.get("vigas") or []:
        if str(v.get("id")) in excluir or v.get("material") == "madera" or not _acero_o_aviso(v, "viga"):
            continue
        if v.get("costanera") and not op.get("incluir_costaneras"):
            mod.excluidos_auto.append(str(v.get("id")))
            dx_, dy_ = v["p1"][0] - v["p0"][0], v["p1"][1] - v["p0"][1]
            if math.hypot(dx_, dy_) > 0.1:
                mod.dir_costaneras.append((dx_ / math.hypot(dx_, dy_), dy_ / math.hypot(dx_, dy_)))
            continue
        vigas.append({**v, "p0": P(v["p0"]), "p1": P(v["p1"])})
    if hormigon_acero:
        mod.avisos.append(f"{len(hormigon_acero)} elemento(s) con material «hormigón» en Revit pero sección de acero: se modelan como "
                          "acero (corrige su material en Revit si corresponde): " + ", ".join(hormigon_acero[:12]))
    if hormigon_fuera:
        mod.avisos.append(f"{len(hormigon_fuera)} elemento(s) de hormigón no se modelan (la app diseña acero y madera): "
                          + ", ".join(hormigon_fuera[:12]))
    if op.get("simetrizar", True):
        for c in pilares:
            c["_pilar"] = True
        mod.avisos += _simetrizar(pilares + vigas)
    original = {str(e.get("grupo") or e.get("id")): [] for e in pilares + vigas}
    for e in pilares + vigas:
        original[str(e.get("grupo") or e.get("id"))].append((np.array(e["p0"], float), np.array(e["p1"], float)))
    if mod.excluidos_auto:
        mod.avisos.append(f"{len(mod.excluidos_auto)} costanera(s) de sistemas de vigas no se modelan (se verifican en la pestaña «Elementos secundarios»)")
    # Regla general (como los «offsets» rígidos de SAP2000): cada barra CONSERVA su eje de Revit. Para llegar a otro elemento
    # su extremo solo se alarga o acorta por su propio eje; si aún queda a un lado, se une con un enlace rígido corto.
    enlaces = []

    def mover(v, k, q):
        q = np.array(q, float)
        p0_, p1_ = np.array(v["p0"], float), np.array(v["p1"], float)
        u_ = p1_ - p0_
        L_ = float(np.linalg.norm(u_))
        if L_ < 1e-9:
            v[k] = tuple(float(x) for x in q)
            return
        u_ /= L_
        base_ = p0_ if k == "p0" else p1_
        proy = base_ + float((q - base_) @ u_) * u_                       # punto de su eje frente a q
        if float(np.linalg.norm(q - proy)) <= TOL_ENLACE:
            v[k] = tuple(float(x) for x in q)
        else:
            v[k] = tuple(float(x) for x in proy)
            enlaces.append((tuple(float(x) for x in proy), tuple(float(x) for x in q)))

    def cortar(v, q):
        """Parte la barra v donde se une a q: en el punto de SU eje frente a q (+ enlace rígido si q queda a un lado)."""
        q = np.array(q, float)
        p0_, p1_ = np.array(v["p0"], float), np.array(v["p1"], float)
        u_ = p1_ - p0_
        L2 = float(u_ @ u_)
        proy = p0_ + (float((q - p0_) @ u_) / L2 if L2 > 1e-12 else 0.0) * u_
        if float(np.linalg.norm(q - proy)) <= TOL_ENLACE:
            v.setdefault("cortes", []).append(tuple(float(x) for x in q))
        else:
            v.setdefault("cortes", []).append(tuple(float(x) for x in proy))
            enlaces.append((tuple(float(x) for x in proy), tuple(float(x) for x in q)))

    # extremos de vigas junto a un pilar (≤ 0,40 m en planta, dentro de su altura): hasta el eje del pilar
    for v in vigas:
        _d = np.subtract(v["p1"], v["p0"])
        if abs(float(_d[2])) > 0.9 * float(np.linalg.norm(_d)):
            continue                                       # barra vertical (montante junto al pilar): conserva su eje
        for k in ("p0", "p1"):
            x, y, z = v[k]
            for c in pilares:
                cx, cy = c["p0"][0], c["p0"][1]
                if math.hypot(x - cx, y - cy) <= 0.40 and min(c["p0"][2], c["p1"][2]) - 0.4 <= z <= max(c["p0"][2], c["p1"][2]) + 0.4:
                    mover(v, k, (cx, cy, z))
                    break
    # pilar que no llega por poco a una viga que pasa sobre él (≤ 0,30 m en altura, ≤ 0,10 m en planta, p. ej. por la
    # justificación de la viga en Revit): su cabeza se lleva al punto de la viga sobre su eje y la viga se parte ahí
    unidos = []
    for c in pilares:
        cx, cy, ztop = c["p1"]
        mejor = None
        for v in vigas:
            (x0, y0, z0), (x1, y1, z1) = v["p0"], v["p1"]
            L2 = (x1 - x0) ** 2 + (y1 - y0) ** 2
            if L2 < 1e-9:
                continue
            t = ((cx - x0) * (x1 - x0) + (cy - y0) * (y1 - y0)) / L2
            if not (-0.02 <= t <= 1.02):
                continue
            t = min(max(t, 0.0), 1.0)
            px, py = x0 + t * (x1 - x0), y0 + t * (y1 - y0)
            dp = math.hypot(px - cx, py - cy)
            if dp > TOL_UNION:
                continue
            zv = z0 + t * (z1 - z0)
            if abs(zv - ztop) <= 0.30 and (mejor is None or abs(zv - ztop) + dp < mejor[0]):
                mejor = (abs(zv - ztop) + dp, (px, py, zv), v)
        if mejor is not None:
            q, v = mejor[1], mejor[2]
            if math.dist(q, c["p1"]) > 0.005:
                unidos.append((str(c.get("id")), abs(q[2] - ztop), math.hypot(q[0] - cx, q[1] - cy)))
            # el pilar sigue vertical por su eje hasta la altura de la viga; si la viga pasa a un lado, enlace rígido
            if math.hypot(q[0] - cx, q[1] - cy) > TOL_ENLACE:
                c["p1"] = (cx, cy, q[2])
                enlaces.append(((cx, cy, q[2]), q))
            else:
                c["p1"] = q
            v.setdefault("cortes", []).append(q)
    if unidos:
        mod.avisos.append(f"{len(unidos)} pilar(es) cuya cabeza no tocaba la viga en Revit se unieron a ella (separación hasta "
                          f"{1000 * max(u[1] for u in unidos):.0f} mm en altura y {1000 * max(u[2] for u in unidos):.0f} mm en "
                          f"planta, p. ej. por la justificación de la viga): " + ", ".join(u[0] for u in unidos[:15]) +
                          ("…" if len(unidos) > 15 else ""))
    # nudos de convergencia: 3 o más elementos que terminan cerca (≤ 20 cm) son un mismo nudo que en Revit no se modeló
    # exacto (p. ej. vigas radiales que llegan al centro de una cubierta): sus extremos van a un punto común (la cabeza
    # del pilar si hay uno ahí; si no, el promedio)
    ext = [(v, k) for v in vigas for k in ("p0", "p1")]
    cab = [(c, "p1") for c in pilares] + [(c, "p0") for c in pilares if c.get("colgante")]
    usados_c = set()
    fijos_conv = []                                        # nudos de convergencia ya resueltos: no se vuelven a mover
    nudos_conv = []
    pts = [np.array(v[k], float) for v, k in ext]
    for i in range(len(ext)):
        if i in usados_c:
            continue
        cerca = [j for j in range(len(ext)) if j not in usados_c and np.linalg.norm(pts[j] - pts[i]) <= R_CONVERGENCIA]
        if len({id(ext[j][0]) for j in cerca}) < 3:
            continue
        cen = np.mean([pts[j] for j in cerca], axis=0)
        cerca = [j for j in range(len(ext)) if j not in usados_c and np.linalg.norm(pts[j] - cen) <= R_CONVERGENCIA]
        if len({id(ext[j][0]) for j in cerca}) < 3:
            continue
        disp = max(np.linalg.norm(pts[j] - pts[k]) for j in cerca for k in cerca)
        usados_c.update(cerca)
        if disp <= TOL_NUDO:
            continue                                      # ya es un solo nudo
        pil = [c[k] for c, k in cab if np.linalg.norm(np.array(c[k], float) - cen) <= R_CONVERGENCIA]
        if not pil:
            # el nudo queda junto al FUSTE de un pilar (vigas y diagonales que llegan a media altura): va sobre el eje
            # del pilar a esa altura, para que el pilar se parta ahí siempre (si no, según unos mm de diferencia en
            # Revit, a un lado se une al pilar y al otro no, y una estructura simétrica da resultados asimétricos)
            for c in pilares:
                (cx, cy, za), zb_ = c["p0"], c["p1"][2]
                if math.hypot(cen[0] - cx, cen[1] - cy) <= R_CONVERGENCIA and min(za, zb_) < cen[2] < max(za, zb_):
                    pil.append((cx, cy, float(cen[2])))
        q = tuple(float(x) for x in (min(pil, key=lambda p_: np.linalg.norm(np.array(p_) - cen)) if pil else cen))
        for j in cerca:
            v, k = ext[j]
            mover(v, k, q)
            fijos_conv.append(tuple(v[k]))
        fijos_conv.append(tuple(float(x) for x in q))
        nudos_conv.append((q, len({id(ext[j][0]) for j in cerca}), disp,
                           sorted({str(ext[j][0].get("grupo") or ext[j][0].get("id")) for j in cerca})))
    if nudos_conv:
        mod.avisos.append(
            f"{len(nudos_conv)} nudo(s) donde llegan varias barras que en Revit no terminan en el mismo punto (problema de la "
            f"modelación original): se unieron en un nudo común. " + "; ".join(
                f"{n} barras a ≤ {disp * 100:.0f} cm entre sí en x {q[0]:.2f}, y {q[1]:.2f}, z {q[2]:.2f} m "
                f"({', '.join(ids[:6])}{'…' if len(ids) > 6 else ''})" for q, n, disp, ids in nudos_conv[:8]) +
            (" …" if len(nudos_conv) > 8 else "") + ". Conviene corregirlo en Revit")
        mod.nudos_convergencia = [{"p": list(q), "n": n, "dispersion": disp, "ids": ids} for q, n, disp, ids in nudos_conv]
    # vigas que se cruzan o se tocan a menos de 0,10 m (extremos que no llegan justo, uniones excéntricas en Revit):
    # se unen en un nudo común; las cabezas de pilar no se mueven
    cabezas = [c["p1"] for c in pilares] + fijos_conv
    fijo = lambda p_: any(math.dist(p_, q) < TOL_NUDO for q in cabezas)                      # noqa: E731
    n_uniones = 0
    alto_v = {}
    secs_tmp: dict = {}
    for v in vigas:
        try:
            sx = secs_tmp[_seccion3d(v, secs_tmp, [], op.get("secciones"))]
            rot = abs(math.sin(math.radians(float(v.get("giro") or 0))))
            alto_v[id(v)] = float(sx["d"] if sx["forma"] == "Pipe" or rot < 0.7 else sx["bf"])
        except Exception:                                              # noqa: BLE001
            alto_v[id(v)] = 0.1
    n_encima = 0
    for ia in range(len(vigas)):
        for ib in range(ia + 1, len(vigas)):
            A, B = vigas[ia], vigas[ib]
            a0, a1, b0, b1 = (np.array(A["p0"], float), np.array(A["p1"], float), np.array(B["p0"], float), np.array(B["p1"], float))
            da, db = a1 - a0, b1 - b0
            La, Lb = float(np.linalg.norm(da)), float(np.linalg.norm(db))
            if La < 1e-3 or Lb < 1e-3 or abs(float(da @ db)) / (La * Lb) > 0.995:
                continue
            ta, tb = _mas_cercanos(a0, da, b0, db)
            pa, pb = a0 + ta * da, b0 + tb * db
            dab = pb - pa
            sep = float(np.linalg.norm(dab))
            tol_ab = TOL_UNION
            if sep > TOL_UNION and abs(float(dab[2])) > 0.8 * sep:          # una encima de la otra: se apoyan
                tol_ab = max(TOL_UNION, (alto_v[id(A)] + alto_v[id(B)]) / 2 + 0.03)
            if sep > tol_ab:
                continue
            if sep > TOL_UNION:
                # apoyo de una barra sobre otra (cercha sobre viga, costanera sobre cuerda): NO se mueve ninguna; cada
                # una se parte en su punto del cruce y se unen con un enlace rígido entre sus ejes
                n_encima += 1
                A.setdefault("cortes", []).append(tuple(float(x) for x in pa))
                B.setdefault("cortes", []).append(tuple(float(x) for x in pb))
                enlaces.append((tuple(float(x) for x in pa), tuple(float(x) for x in pb)))
                continue
            ext_a = "p0" if ta * La <= TOL_UNION else ("p1" if (1 - ta) * La <= TOL_UNION else None)
            ext_b = "p0" if tb * Lb <= TOL_UNION else ("p1" if (1 - tb) * Lb <= TOL_UNION else None)
            if ext_a and ext_b:
                q = A[ext_a] if fijo(A[ext_a]) else (B[ext_b] if fijo(B[ext_b]) else tuple(pa))
            elif ext_b:
                q = B[ext_b] if fijo(B[ext_b]) else tuple(pa)
            elif ext_a:
                q = A[ext_a] if fijo(A[ext_a]) else tuple(pb)
            else:
                if sep > TOL_ENLACE:
                    # se cruzan por su interior a unos cm (costanera sobre una cuerda, viga radial sobre la viga de borde):
                    # ninguna se dobla; se parten en su punto y se unen con un enlace rígido
                    A.setdefault("cortes", []).append(tuple(float(x) for x in pa))
                    B.setdefault("cortes", []).append(tuple(float(x) for x in pb))
                    enlaces.append((tuple(float(x) for x in pa), tuple(float(x) for x in pb)))
                    n_uniones += 1
                    continue
                q = tuple(pa)
            q = tuple(float(x) for x in q)
            for V_, ext in ((A, ext_a), (B, ext_b)):
                if ext and not fijo(V_[ext]):
                    mover(V_, ext, q)
                else:
                    cortar(V_, q)
            n_uniones += 1
    if n_encima:
        mod.avisos.append(f"{n_encima} apoyo(s) de una barra sobre otra (p. ej. cerchas sobre vigas, costaneras sobre cuerdas): cada "
                          "barra conserva su eje de Revit y se unen con un enlace rígido vertical entre ambos ejes (no se diseña)")
    if n_uniones:
        mod.avisos.append(f"{n_uniones} unión(es) entre vigas que en Revit no se tocan exactamente (≤ {TOL_UNION * 100:.0f} cm): "
                          "se unieron en un nudo común")

    celdas: dict = {}                       # celda de TOL_NUDO → nudos (búsqueda en las 27 vecinas)

    def buscar(p):
        cx, cy, cz = (int(math.floor(v / TOL_NUDO)) for v in p[:3])
        mejor, dmin = None, TOL_NUDO
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                for k in (-1, 0, 1):
                    for n in celdas.get((cx + i, cy + j, cz + k), ()):
                        dd = math.dist(mod.nudos[n], p[:3])
                        if dd < dmin:
                            mejor, dmin = n, dd
        return mejor

    def nudo(p):
        n = buscar(p)
        if n is None:
            n = f"N{len(mod.nudos) + 1}"
            while n in mod.nudos:
                n += "b"
            mod.nudos[n] = (round(float(p[0]), 4), round(float(p[1]), 4), round(float(p[2]), 4))
            celdas.setdefault(tuple(int(math.floor(v / TOL_NUDO)) for v in mod.nudos[n]), []).append(n)
        return n

    # ---- muros: cada uno se malla en su plano con la rutina del 2D (con los pilares y vigas de su plano) ----
    roles_muro = {str(k): v for k, v in (op.get("rol_muro") or {}).items()}
    # techos y otros elementos de área de Revit: sin rigidez, reciben peso, Lr y viento (techo si su normal media es
    # más vertical que horizontal; si no, cerramiento)
    for t in (datos.get("techos") or []) + (datos.get("superficies") or []):
        if str(t.get("id")) in excluir:
            continue
        tris = [[P(q) for q in tri] for tri in t.get("triangulos") or [] if len(tri) == 3]
        if not tris:
            continue
        nz = sum(abs(float(np.cross(np.subtract(b, a), np.subtract(c, a))[2])) for a, b, c in tris)
        nt = sum(float(np.linalg.norm(np.cross(np.subtract(b, a), np.subtract(c, a)))) for a, b, c in tris) or 1.0
        tipo = roles_muro.get(str(t.get("id"))) or ("techo" if nz / nt > 0.5 else "muro")
        if tipo == "excluir":
            continue
        mod.superficies.append({"id": str(t["id"]), "tipo": "techo" if tipo == "techo" else "muro",
                                "nombre": f"{t.get('categoria', '')} {t.get('tipo', '')}".strip(), "tris": tris})
    for w in datos.get("muros") or []:
        if str(w.get("id")) in excluir or w.get("material") == "hormigon":
            continue
        ax_, ay_ = float(w["a"][0]) - ox, float(w["a"][1]) - oy
        bx_, by_ = float(w["b"][0]) - ox, float(w["b"][1]) - oy
        rol = roles_muro.get(str(w.get("id"))) or ("estructural" if w.get("material") == "madera" else "cerramiento")
        if rol == "cerramiento":
            L_ = math.hypot(bx_ - ax_, by_ - ay_)
            if L_ < 0.1:
                continue
            ux_, uy_ = (bx_ - ax_) / L_, (by_ - ay_) / L_
            perfil = sorted((float(t_), float(z_)) for t_, z_ in (w.get("perfil") or [[0, w["z0"] + 2.4], [L_, w["z0"] + 2.4]]))
            if perfil[0][0] > 0:
                perfil.insert(0, (0.0, perfil[0][1]))
            if perfil[-1][0] < L_:
                perfil.append((L_, perfil[-1][1]))
            Q = lambda t_, z_: (ax_ + ux_ * t_, ay_ + uy_ * t_, z_)                         # noqa: E731
            z0_ = float(w["z0"])
            tris = []
            for (t0_, za), (t1_, zb) in zip(perfil, perfil[1:]):
                if t1_ - t0_ < 1e-6:
                    continue
                tris.append([Q(t0_, z0_), Q(t1_, z0_), Q(t1_, zb)])
                tris.append([Q(t0_, z0_), Q(t1_, zb), Q(t0_, za)])
            mod.superficies.append({"id": str(w["id"]), "tipo": "muro", "nombre": w.get("tipo", ""), "tris": tris,
                                    "marco": (ax_, ay_, ux_, uy_),
                                    "vanos": [(v["t0"], v["t1"], v["z0"], v["z1"]) for v in w.get("vanos") or []]})
            continue
        L = math.hypot(bx_ - ax_, by_ - ay_)
        if L < 0.2:
            continue
        ux, uy = (bx_ - ax_) / L, (by_ - ay_) / L
        tpos = lambda x, y: (x - ax_) * ux + (y - ay_) * uy          # noqa: E731
        dist = lambda x, y: abs((x - ax_) * uy - (y - ay_) * ux)      # noqa: E731
        en_plano_p = [c for c in pilares if dist(c["p0"][0], c["p0"][1]) <= 0.30 and -0.4 <= tpos(c["p0"][0], c["p0"][1]) <= L + 0.4]
        en_plano_v = [v for v in vigas if dist(v["p0"][0], v["p0"][1]) <= 0.30 and dist(v["p1"][0], v["p1"][1]) <= 0.30]
        eje = {
            "eje": f"muro {w.get('id')}",
            "pilares": [{"id": c["id"], "seccion": c["seccion"], "material": "acero", "x0": tpos(*c["p0"][:2]),
                         "x1": tpos(*c["p1"][:2]), "z0": c["p0"][2], "z1": c["p1"][2], "dims": c.get("dims") or {}}
                        for c in en_plano_p],
            "vigas": [{"id": v["id"], "seccion": v["seccion"], "material": "acero", "tipo": v.get("tipo", "viga"),
                       "x0": tpos(*v["p0"][:2]), "z0": v["p0"][2], "x1": tpos(*v["p1"][:2]), "z1": v["p1"][2],
                       "dims": v.get("dims") or {}} for v in en_plano_v],
            "muros": [{"id": w["id"], "tipo": w.get("tipo", ""), "material": w.get("material", "madera"), "x0": 0.0, "x1": L,
                       "z0": w["z0"], "espesor": w.get("espesor", 0.1), "nucleo": w.get("nucleo", w.get("espesor", 0.1)),
                       "perfil": w.get("perfil") or [[0, w["z0"] + 2.4], [L, w["z0"] + 2.4]],
                       "vanos": [{"x0": v["t0"], "x1": v["t1"], "z0": v["z0"], "z1": v["z1"], "puerta": v.get("puerta")}
                                 for v in w.get("vanos") or []]}],
        }
        m2 = mallar(eje, pm, malla=malla, apoyo_pilares=apoyo_pilares,
                    opciones={"muros": op.get("muros") or {}, "recortar_pilares": False})
        a3 = lambda n_: (ax_ + ux * m2.nudos[n_][0], ay_ + uy * m2.nudos[n_][0], m2.nudos[n_][1])   # noqa: E731
        nudos_areas = set()
        for nombre, ns, sec in m2.areas:
            nn = [nudo(a3(n_)) for n_ in ns]
            nombre3 = f"M{w['id']}_{nombre}"
            mod.areas.append((nombre3, nn, sec))
            mod.origen[nombre3] = str(w["id"])
            mod.normal_area[nombre3] = (uy, -ux)
            nudos_areas.update(ns)
        for sec, d in m2.secciones_area.items():
            mod.secciones_area[sec] = d
        for k, d in m2.materiales.items():
            mod.materiales.setdefault(k, d)
        # apoyos de la base del muro (los de los pilares se ponen después, con los pilares)
        pil_x = {round(tpos(*c["p0"][:2]), 3) for c in en_plano_p}
        for n_, t_ in m2.apoyos.items():
            if n_ in nudos_areas and round(m2.nudos[n_][0], 3) not in pil_x:
                mod.apoyos[nudo(a3(n_))] = t_
        for seg in m2.resumen_muros:
            mod.resumen_muros.append({**seg, "a": (ax_, ay_), "u": (ux, uy)})

    # ---- barras: pilares y vigas, partidas en todos los nudos que caen sobre ellas ----
    for c in pilares:
        nudo(c["p0"]); nudo(c["p1"])
    for v in vigas:
        nudo(v["p0"]); nudo(v["p1"])
    for pa_, pb_ in enlaces:                               # extremos de los enlaces rígidos (parten las barras ahí)
        nudo(pa_); nudo(pb_)
        for q in v.get("cortes") or ():
            nudo(q)
    coords = {n: np.array(p) for n, p in mod.nudos.items()}

    def barra(p0, p1, sec, rol, origen, giro, cortes=(), tol_sobre=2 * TOL):
        p0, p1 = np.array(p0, float), np.array(p1, float)
        d = p1 - p0
        L = float(np.linalg.norm(d))
        if L < 1e-3:
            return
        u = d / L
        sobre = []
        for n, q in coords.items():
            w_ = q - p0
            t = float(w_ @ u)
            if 1e-3 < t < L - 1e-3 and np.linalg.norm(w_ - t * u) < tol_sobre:
                sobre.append((t, n))
        for q in cortes:                                  # uniones que quedan levemente fuera del eje de la barra
            t = float((np.array(q) - p0) @ u)
            if 1e-3 < t < L - 1e-3:
                sobre.append((t, nudo(q)))
        sobre = sorted(dict((n, t) for t, n in sorted(sobre)).items(), key=lambda x: x[1])
        sobre = [(t, n) for n, t in sobre]
        cadena = [nudo(p0)] + [n for _, n in sorted(sobre)] + [nudo(p1)]
        for a, b in zip(cadena, cadena[1:]):
            if a == b:
                continue
            nombre = f"F{len(mod.barras) + 1}"
            mod.barras.append((nombre, a, b, sec))
            mod.roles[nombre] = rol
            mod.origen[nombre] = origen
            mod.giro[nombre] = giro
    for c in pilares:
        sec = _seccion3d(c, mod.secciones, mod.avisos, op.get("secciones"))
        # un pilar se parte en todo nudo a ≤ 2 cm de su eje (la cabeza pudo ajustarse unos mm hacia la viga que llega:
        # con 6 mm, un nudo a media altura quedaba fuera a un lado y dentro al otro de una estructura simétrica)
        barra(c["p0"], c["p1"], sec, "pilar", str(c["id"]), float(c.get("giro") or 0), tol_sobre=TOL_NUDO)
        base = c["p0"] if c["p0"][2] <= c["p1"][2] else c["p1"]
        mod.apoyos[nudo(base)] = (op.get("apoyos") or {}).get(str(c["id"]), apoyo_pilares)
    # techo: vigas inclinadas o sin otra viga encima (reciben el peso del techo, la sobrecarga y el viento)
    def encima(v):
        (x0, y0, z0), (x1, y1, z1) = v["p0"], v["p1"]
        xm, ym, zm = (x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2
        for o in vigas:
            if o is v:
                continue
            (a0, b0, c0), (a1, b1, c1) = o["p0"], o["p1"]
            L2 = (a1 - a0) ** 2 + (b1 - b0) ** 2
            if L2 < 1e-9:
                continue
            t = ((xm - a0) * (a1 - a0) + (ym - b0) * (b1 - b0)) / L2
            if 0 <= t <= 1 and math.hypot(a0 + t * (a1 - a0) - xm, b0 + t * (b1 - b0) - ym) < 0.5 and c0 + t * (c1 - c0) > zm + 0.3:
                return True
        return False
    for v in vigas:
        rol = "diagonal" if v.get("tipo") == "diagonal" else (
            "techo" if abs(v["p1"][2] - v["p0"][2]) > 0.05 or not encima(v) else "viga")
        sec = _seccion3d(v, mod.secciones, mod.avisos, op.get("secciones"))
        barra(v["p0"], v["p1"], sec, rol, str(v["id"]), float(v.get("giro") or 0), v.get("cortes") or ())

    # ---- voladizos: extremos de viga que no llegan a nada (la línea de Revit puede ser más larga que la viga) ----
    grado_n: dict = {}
    for _, a_, b_, _ in mod.barras:
        grado_n[a_] = grado_n.get(a_, 0) + 1
        grado_n[b_] = grado_n.get(b_, 0) + 1
    largos = []
    for v in vigas:
        segs = [b for b in mod.barras if mod.origen.get(b[0]) == str(v["id"])]
        for k in ("p0", "p1"):
            n_ = buscar(v[k])
            if n_ is None or grado_n.get(n_, 0) != 1 or n_ in mod.apoyos:
                continue
            seg = next((b for b in segs if n_ in b[1:3]), None)
            if seg is not None:
                L_ = math.dist(mod.nudos[seg[1]], mod.nudos[seg[2]])
                if L_ > 1.5:
                    largos.append((str(v["id"]), L_))
    if largos:
        mod.avisos.append(f"{len(largos)} viga(s) con un voladizo libre de más de 1,5 m (hasta {max(l for _, l in largos):.2f} m): "
                          + ", ".join(i for i, _ in largos[:12]) + ("…" if len(largos) > 12 else "") +
                          ". Si en Revit la viga es más corta o llega a un pilar, vuelve a exportar con el complemento al día "
                          "(recorta la viga a su geometría) o incluye ese pilar")

    # ---- fidelidad con Revit: cada elemento contra su eje de Revit. «Quiebre»: un nudo intermedio fuera del eje (la barra
    # se dobló, error de modelación); «extremo»: un extremo llevado a otro eje (unión al eje del pilar, idealización) ----
    por_el: dict = {}
    for f, a, b, _ in mod.barras:
        o = mod.origen.get(f)
        if o in original:
            por_el.setdefault(o, []).append((a, b))
    mod.desviaciones = []
    for o, segs in por_el.items():
        cuenta: dict = {}
        for a, b in segs:
            cuenta[a] = cuenta.get(a, 0) + 1
            cuenta[b] = cuenta.get(b, 0) + 1
        dq = {"quiebre": 0.0, "extremo": 0.0}
        for n_, c_ in cuenta.items():
            q = np.array(mod.nudos[n_], float)
            dmin = min(_dist_segmento(q, p0, p1) for p0, p1 in original[o])
            k_ = "extremo" if c_ == 1 else "quiebre"
            dq[k_] = max(dq[k_], dmin)
        if max(dq.values()) > 0.01:
            mod.desviaciones.append({"origen": o, "quiebre_cm": round(100 * dq["quiebre"], 1), "extremo_cm": round(100 * dq["extremo"], 1)})
    mod.desviaciones.sort(key=lambda x: (-x["quiebre_cm"], -x["extremo_cm"]))
    quiebres = [x for x in mod.desviaciones if x["quiebre_cm"] > 3.0]
    extremos = [x for x in mod.desviaciones if x["extremo_cm"] > 3.0 and x["quiebre_cm"] <= 3.0]
    if quiebres:
        mod.avisos.insert(0, f"REVISAR: {len(quiebres)} elemento(s) quedan quebrados respecto de Revit (un nudo intermedio a más de "
                             f"3 cm de su eje, hasta {quiebres[0]['quiebre_cm']:.0f} cm): " +
                             ", ".join(f"{x['origen']} ({x['quiebre_cm']:.0f} cm)" for x in quiebres[:10]))
    if extremos:
        mod.avisos.append(f"{len(extremos)} elemento(s) con un extremo llevado al eje del pilar o de la barra a la que llegan (más de 3 cm, "
                          f"hasta {max(x['extremo_cm'] for x in extremos):.0f} cm): idealización usual del modelo de análisis; revísalos "
                          "si en Revit no llegan a ese elemento: " + ", ".join(x["origen"] for x in extremos[:10]) +
                          ("…" if len(extremos) > 10 else ""))

    # ---- enlaces rígidos de los apoyos de una barra sobre otra ----
    if enlaces:
        mod.secciones["ENLACE_RIGIDO"] = {"forma": "Box", "material": "ACERO", "d": 0.20, "bf": 0.20, "t": 0.01}
        for pa_, pb_ in enlaces:
            barra(pa_, pb_, "ENLACE_RIGIDO", "enlace", "enlace", 0.0)

    # ---- apoyos y uniones cambiados a mano ----
    mod.apoyos_defecto = dict(mod.apoyos)
    for clave, tipo in (op.get("apoyos_nudo") or {}).items():
        try:
            q = [float(c) for c in str(clave).split(",")]
        except ValueError:
            continue
        if len(q) != 3:
            continue
        n_ = next((n for n, p in mod.nudos.items() if max(abs(p[i] - q[i]) for i in range(3)) < 2e-3), None)
        if n_ is None:
            continue
        if tipo == "libre":
            mod.apoyos.pop(n_, None)
        elif tipo in ("empotrado", "rotula", "deslizante", "x"):
            mod.apoyos[n_] = tipo
    for v in vigas:
        u = (op.get("uniones") or {}).get(str(v["id"])) or {}
        segs = [b for b in mod.barras if mod.origen.get(b[0]) == str(v["id"])]
        for lado, p in (("i", v["p0"]), ("j", v["p1"])):
            if u.get(lado) != "rotula":
                continue
            n_p = buscar(p)
            for nb, a_, b_, _ in segs:
                for k_, n_ in ((0, a_), (1, b_)):
                    if n_ == n_p:
                        li = list(mod.liberaciones.get(nb, (False, False)))
                        li[k_] = True
                        mod.liberaciones[nb] = tuple(li)
    mod.l_fuera = {str(k): v for k, v in (op.get("l_fuera") or {}).items() if v not in (None, "")}

    # ---- estabilidad: se sacan los elementos sin camino a un apoyo y los pilares rotulados sueltos arriba ----
    vecinos: dict = {}
    for _, a_, b_, _ in mod.barras:
        vecinos.setdefault(a_, set()).add(b_)
        vecinos.setdefault(b_, set()).add(a_)
    for _, ns, _ in mod.areas:
        for n_ in ns:
            vecinos.setdefault(n_, set()).update(ns)
    alcanzados, pila = set(mod.apoyos), list(mod.apoyos)
    while pila:
        n_ = pila.pop()
        for m_ in vecinos.get(n_, ()):
            if m_ not in alcanzados:
                alcanzados.add(m_)
                pila.append(m_)
    grado: dict = {}
    for _, a_, b_, _ in mod.barras:
        grado[a_] = grado.get(a_, 0) + 1
        grado[b_] = grado.get(b_, 0) + 1
    en_area = {n_ for _, ns, _ in mod.areas for n_ in ns}
    for nb, a_, b_, _ in list(mod.barras):
        if mod.roles.get(nb) != "pilar":
            continue
        base, cab = (a_, b_) if mod.nudos[a_][2] <= mod.nudos[b_][2] else (b_, a_)
        if mod.apoyos.get(base) in ("rotula", "deslizante", "x") and grado.get(cab, 0) == 1 and cab not in en_area:
            alcanzados.discard(cab)
            alcanzados.discard(base)
    sueltas = [b for b in mod.barras if b[1] not in alcanzados or b[2] not in alcanzados]
    sueltas_a = [a for a in mod.areas if a[1][0] not in alcanzados]
    # nudos que no quedaron en ninguna barra ni lámina (p. ej. extremos de enlaces que coincidieron): fuera
    usados0 = {n_ for b in mod.barras for n_ in b[1:3]} | {n_ for a in mod.areas for n_ in a[1]}
    mod.nudos = {k: v for k, v in mod.nudos.items() if k in usados0}
    mod.apoyos = {k: v for k, v in mod.apoyos.items() if k in usados0}
    mod.sin_apoyo = sorted({mod.origen.get(x[0]) for x in sueltas + sueltas_a if mod.origen.get(x[0])} - {"enlace"})
    if sueltas or sueltas_a:                               # (los enlaces sueltos se quitan sin aviso)
        mod.barras = [b for b in mod.barras if b[1] in alcanzados and b[2] in alcanzados]
        mod.areas = [a for a in mod.areas if a[1][0] in alcanzados]
        usados = {n_ for b in mod.barras for n_ in b[1:3]} | {n_ for a in mod.areas for n_ in a[1]}
        mod.nudos = {k: v for k, v in mod.nudos.items() if k in usados}
        mod.apoyos = {k: v for k, v in mod.apoyos.items() if k in usados}
        quedan = {b[0] for b in mod.barras} | {a[0] for a in mod.areas}
        for dic in (mod.roles, mod.giro, mod.liberaciones, mod.normal_area):
            for k in [k for k in dic if k not in quedan]:
                dic.pop(k)
        if mod.sin_apoyo:
            mod.avisos.append("Sin apoyo o inestables (no se modelan): " + ", ".join(mod.sin_apoyo))
    if not mod.barras and not mod.areas:
        mod.avisos.append("El modelo no tiene elementos para analizar")
    return mod


# ------------------------------------------------------------------------------------------------- cargas
@dataclass
class Cargas3D:
    patrones: dict = field(default_factory=dict)       # nombre → tipo
    barras: list = field(default_factory=list)         # (barra, patrón, (fx, fy, fz) tonf/m global, por largo de barra)
    nudos: list = field(default_factory=list)          # (nudo, patrón, (fx, fy, fz) tonf)
    combos: dict = field(default_factory=dict)
    resumen: list = field(default_factory=list)
    trib: dict = field(default_factory=dict)           # barra de techo → ancho tributario (m)
    barras_pt: list = field(default_factory=list)      # (barra, patrón, x desde el nudo i (m), (fx, fy, fz) tonf global)
    envolvente: dict = field(default_factory=dict)     # resumen de techos y cerramientos (áreas, cargas por barra)
    peso_partes: dict = field(default_factory=dict)    # peso (tonf) de las cargas permanentes aplicadas: cubierta, cerramientos


def _vigas_que_cargan(mod: Modelo3D, techo: list) -> tuple[list, str]:
    """El techo se apoya en las vigas de una sola dirección (las que reciben las costaneras), para no contar dos veces su
    peso: perpendiculares a las costaneras si se conocen; si no, las de la dirección de las vigas inclinadas (tijerales);
    si no, las paralelas al lado corto de la planta (los marcos)."""
    def dirs(f):
        _, a, b, _ = next(x for x in mod.barras if x[0] == f)
        (x0, y0, z0), (x1, y1, z1) = mod.nudos[a], mod.nudos[b]
        h = math.hypot(x1 - x0, y1 - y0)
        return (np.array([x1 - x0, y1 - y0]) / h if h > 1e-6 else None), abs(z1 - z0) > 0.05
    info = {f: dirs(f) for f in techo}
    if mod.dir_costaneras:
        uc = np.array(mod.dir_costaneras[0])
        return [f for f, (u, _) in info.items() if u is not None and abs(u @ uc) < 0.5], "perpendiculares a las costaneras"
    incl = [u for u, i in info.values() if i and u is not None]
    if incl:
        uc = incl[0]
        return [f for f, (u, _) in info.items() if u is not None and abs(u @ uc) > 0.866], "en la dirección de las vigas inclinadas"
    xy = np.array([q[:2] for q in mod.nudos.values()])
    uc = np.array([1.0, 0.0]) if np.ptp(xy[:, 0]) <= np.ptp(xy[:, 1]) else np.array([0.0, 1.0])
    return [f for f, (u, _) in info.items() if u is not None and abs(u @ uc) > 0.866], "paralelas al lado corto de la planta"


def _ancho_tributario(mod: Modelo3D, techo: list, defecto: float) -> dict:
    """Ancho tributario de cada barra de techo: la mitad de la distancia en planta a las vigas de techo paralelas
    vecinas a cada lado (que se traslapan); si solo hay a un lado, la mitad de esa; si no hay, el ancho dado."""
    seg = {}
    for f in techo:
        _, a, b, _ = next(x for x in mod.barras if x[0] == f)
        seg[f] = (np.array(mod.nudos[a][:2]), np.array(mod.nudos[b][:2]))
    out = {}
    for f, (p0, p1) in seg.items():
        d = p1 - p0
        L = float(np.linalg.norm(d))
        if L < 1e-6:
            out[f] = defecto
            continue
        u = d / L
        nrm = np.array([-u[1], u[0]])
        lados = {1: [], -1: []}
        for g, (q0, q1) in seg.items():
            if g == f or mod.origen.get(g) == mod.origen.get(f):
                continue
            e = q1 - q0
            le = float(np.linalg.norm(e))
            if le < 1e-6 or abs(float(e @ u) / le) < 0.98:
                continue
            ta, tb = sorted((float((q0 - p0) @ u), float((q1 - p0) @ u)))
            if tb < 0.05 * L or ta > 0.95 * L:
                continue
            dd = float(((q0 + q1) / 2 - p0) @ nrm)
            if abs(dd) > 0.05:
                lados[1 if dd > 0 else -1].append(abs(dd))
        d1, d2 = min(lados[1], default=None), min(lados[-1], default=None)
        if d1 is None and d2 is None:
            out[f] = defecto
        else:
            out[f] = min(((d1 or 0) + (d2 or 0)) / 2 if d1 and d2 else (d1 or d2) / 2, 10.0)
    return out


PASO_TECHO = 0.20       # m: grilla en planta de la cubierta (simétrica, independiente de la triangulación de Revit)


def _muestras_techo(sup: dict, paso: float = PASO_TECHO) -> tuple[list, list]:
    """Puntos de una cubierta en una grilla regular en planta centrada en ella: una estructura simétrica recibe una carga
    simétrica aunque Revit triangule la cubierta de forma asimétrica. Cada punto lleva el área de cubierta que
    representa (paso² / |nz|). Devuelve (puntos, triángulos casi verticales que se muestrean aparte)."""
    out, verticales = [], []
    tris = []
    for tri in sup["tris"]:
        a, b, c_ = (np.array(q, float) for q in tri)
        n = np.cross(b - a, c_ - a)
        A2 = float(np.linalg.norm(n))
        if A2 < 1e-9:
            continue
        n /= A2
        if n[2] < 0:
            n = -n
        (tris if n[2] >= 0.2 else verticales).append((a, b, c_, n))
    if not tris:
        return out, verticales
    P = np.array([q[:2] for a, b, c_, _ in tris for q in (a, b, c_)])
    lo, hi = P.min(axis=0), P.max(axis=0)
    cen = (lo + hi) / 2
    # celdas que llenan la planta de la cubierta, centradas en ella (simétricas respecto de su centro)
    nx, ny = max(1, int(math.ceil((hi[0] - lo[0]) / paso - 1e-9))), max(1, int(math.ceil((hi[1] - lo[1]) / paso - 1e-9)))
    gx = cen[0] + (np.arange(nx) - (nx - 1) / 2) * paso
    gy = cen[1] + (np.arange(ny) - (ny - 1) / 2) * paso
    G = np.array(np.meshgrid(gx, gy, indexing="ij")).reshape(2, -1).T
    libre = np.ones(len(G), bool)
    for a, b, c_, n in tris:
        x0, y0 = min(a[0], b[0], c_[0]), min(a[1], b[1], c_[1])
        x1, y1 = max(a[0], b[0], c_[0]), max(a[1], b[1], c_[1])
        idx = np.nonzero(libre & (G[:, 0] >= x0 - 1e-9) & (G[:, 0] <= x1 + 1e-9) & (G[:, 1] >= y0 - 1e-9) & (G[:, 1] <= y1 + 1e-9))[0]
        if not len(idx):
            continue
        M = np.array([[b[0] - a[0], c_[0] - a[0]], [b[1] - a[1], c_[1] - a[1]]])
        if abs(np.linalg.det(M)) < 1e-12:
            continue
        uv = np.linalg.solve(M, (G[idx] - a[:2]).T).T
        dentro = (uv[:, 0] >= -1e-9) & (uv[:, 1] >= -1e-9) & (uv.sum(axis=1) <= 1 + 1e-9)
        for k, (u_, v_) in zip(idx[dentro], uv[dentro]):
            q = a + u_ * (b - a) + v_ * (c_ - a)
            out.append((q, paso * paso / n[2], n, "techo", sup["id"]))
        libre[idx[dentro]] = False
    # el área de los puntos suma exactamente la de la cubierta (corrige el borde de la grilla)
    area = sum(float(np.linalg.norm(np.cross(b - a, c_ - a))) / 2 for a, b, c_, _ in tris)
    suma = sum(q[1] for q in out)
    if suma > 0:
        out = [(q, A * area / suma, n, t_, i_) for q, A, n, t_, i_ in out]
    return out, verticales


def _muestras(mod: Modelo3D, paso: float = 0.5):
    """Puntos de las superficies de la envolvente con su área, normal hacia afuera, tipo e id: [(p, A, n, tipo, id)].
    Las cubiertas se muestrean en una grilla regular en planta (simétrica); los cerramientos, por triángulo. Los vanos de
    los cerramientos no reciben viento ni peso."""
    out = []
    if not mod.superficies:
        return out
    pts_all = np.array([q for s_ in mod.superficies for tri in s_["tris"] for q in tri] + list(mod.nudos.values()))
    centro = pts_all.mean(axis=0)
    for sup in mod.superficies:
        tris_sup = sup["tris"]
        if sup["tipo"] == "techo":
            pts, verticales = _muestras_techo(sup)
            out += pts
            tris_sup = [(a, b, c_) for a, b, c_, _ in verticales]
        for tri in tris_sup:
            a, b, c_ = (np.array(q, float) for q in tri)
            n = np.cross(b - a, c_ - a)
            A2 = float(np.linalg.norm(n))
            if A2 < 1e-9:
                continue
            n /= A2
            area = A2 / 2
            if sup["tipo"] == "techo":
                if n[2] < 0:
                    n = -n
            elif (np.array([*((a + b + c_) / 3)[:2], 0]) - np.array([*centro[:2], 0])) @ n < 0:
                n = -n
            k = max(1, int(math.ceil(math.sqrt(area) / paso)))
            for i in range(k):
                for j in range(k - i):
                    for (u_, v_) in ([((i + 1 / 3) / k, (j + 1 / 3) / k)] + ([((i + 2 / 3) / k, (j + 2 / 3) / k)] if i + j < k - 1 else [])):
                        q = a + u_ * (b - a) + v_ * (c_ - a)
                        if sup.get("vanos"):
                            ax_, ay_, ux_, uy_ = sup["marco"]
                            t_ = (q[0] - ax_) * ux_ + (q[1] - ay_) * uy_
                            if any(t0 <= t_ <= t1 and z0 <= q[2] <= z1 for t0, t1, z0, z1 in sup["vanos"]):
                                continue
                        out.append((q, area / (k * k), n, sup["tipo"], sup["id"]))
    return out


def _repartir(mod: Modelo3D, muestras, fuerzas, patron: str, c: "Cargas3D", roles=None) -> dict:
    """Lleva la fuerza de cada punto de la envolvente a la barra más cercana (techo: vigas; muros: cualquier barra),
    agrupada en tramos de ≤ 0,75 m como cargas puntuales. Devuelve {barra: (fuerza total, distancia máx)}."""
    cand = [b for b in mod.barras if roles is None or mod.roles.get(b[0]) in roles] or list(mod.barras)
    if not cand or not muestras:
        return {}
    P0 = np.array([mod.nudos[b[1]] for b in cand])
    D = np.array([mod.nudos[b[2]] for b in cand]) - P0
    L = np.linalg.norm(D, axis=1)
    Q = np.array([m_[0] for m_ in muestras])
    W = Q[:, None, :] - P0[None, :, :]
    t = np.clip(np.einsum("mbk,bk->mb", W, D) / np.maximum(L ** 2, 1e-12), 0, 1)
    dist = np.linalg.norm(W - t[:, :, None] * D[None, :, :], axis=2)
    k = np.argmin(dist, axis=1)
    acum: dict = {}
    for i, kb in enumerate(k):
        f = np.asarray(fuerzas[i], float)
        if not f.any():
            continue
        b = cand[kb]
        nb = max(1, int(math.ceil(L[kb] / 0.75)))
        tramo = min(int(t[i, kb] * nb), nb - 1)
        e = acum.setdefault(b[0], {"L": float(L[kb]), "nb": nb, "f": np.zeros((nb, 3)), "d": 0.0})
        e["f"][tramo] += f
        e["d"] = max(e["d"], float(dist[i, kb]))
    out = {}
    for f_, e in acum.items():
        for tramo in range(e["nb"]):
            if np.abs(e["f"][tramo]).sum() > 1e-9:
                c.barras_pt.append((f_, patron, (tramo + 0.5) * e["L"] / e["nb"], tuple(float(x) for x in e["f"][tramo])))
        out[f_] = (e["f"].sum(axis=0), e["d"])
    return out


def _repartir_techo(mod: Modelo3D, muestras, fuerzas, patron: str, c: "Cargas3D") -> dict:
    """Carga de la cubierta a las VIGAS DE TECHO por área tributaria: cada punto de la cubierta (grilla regular en
    planta) va a la viga de techo más cercana en planta bajo la cubierta, es decir, el área de cada viga la limitan
    las bisectrices con sus vecinas (vigas paralelas: la mitad del espaciamiento a cada lado; vigas radiales: el sector
    entre bisectrices). Los empates se reparten por igual, de modo que una estructuración simétrica recibe una carga
    simétrica. Las cerchas y los pilares reciben la carga a través de las vigas (análisis). Un punto sin viga de techo
    debajo va a la barra de techo más cercana. Devuelve {barra: (fuerza total, distancia máx)}."""
    cand = [b for b in mod.barras if mod.roles.get(b[0]) == "techo"]
    if not cand:
        return _repartir(mod, muestras, fuerzas, patron, c, ("techo", "viga"))
    if not muestras:
        return {}
    P0 = np.array([mod.nudos[b[1]] for b in cand], float)
    D = np.array([mod.nudos[b[2]] for b in cand], float) - P0
    Dxy = D[:, :2]
    L2 = np.maximum(np.einsum("bk,bk->b", Dxy, Dxy), 1e-12)
    L3 = np.linalg.norm(D, axis=1)
    tol = 0.05 / np.sqrt(L2)
    Qtodo = np.array([m_[0] for m_ in muestras], float)
    acum: dict = {}
    sin_viga = []
    INF = 1e9

    def cargar(kb, tt, f, d):
        b = cand[kb]
        nb = max(1, int(math.ceil(L3[kb] / 0.75)))
        tramo = min(int(tt * nb), nb - 1)
        e = acum.setdefault(b[0], {"L": float(L3[kb]), "nb": nb, "f": np.zeros((nb, 3)), "d": 0.0})
        e["f"][tramo] += f
        e["d"] = max(e["d"], float(d))

    for i0 in range(0, len(Qtodo), 1500):                             # por bloques (memoria)
        Q = Qtodo[i0:i0 + 1500]
        W = Q[:, None, :2] - P0[None, :, :2]
        t_raw = np.einsum("mbk,bk->mb", W, Dxy) / L2
        t = np.clip(t_raw, 0.0, 1.0)
        V = P0[None, :, :2] + t[:, :, None] * Dxy[None, :, :] - Q[:, None, :2]   # al punto más cercano de cada viga
        dist = np.linalg.norm(V, axis=2)
        zb = P0[None, :, 2] + t * D[None, :, 2]
        valida = (t_raw >= -tol) & (t_raw <= 1 + tol) & (zb <= Q[:, None, 2] + 0.15) & (zb >= Q[:, None, 2] - 1.5)
        di = np.where(valida, dist, INF)
        dmin = di.min(axis=1)
        for i in range(len(Q)):
            f = np.asarray(fuerzas[i0 + i], float)
            if not f.any():
                continue
            if dmin[i] >= INF:
                sin_viga.append(i0 + i)
                continue
            # área tributaria: a la viga más cercana en planta; si hay empate (punto sobre la bisectriz entre vigas),
            # se reparte por igual (simetría)
            ks = np.nonzero(di[i] <= dmin[i] + 1e-3)[0]
            for kb in ks:
                cargar(int(kb), t[i, kb], f / len(ks), dmin[i])
    out = {}
    for f_, e in acum.items():
        for tramo in range(e["nb"]):
            if np.abs(e["f"][tramo]).sum() > 1e-9:
                c.barras_pt.append((f_, patron, (tramo + 0.5) * e["L"] / e["nb"], tuple(float(x) for x in e["f"][tramo])))
        out[f_] = (e["f"].sum(axis=0), e["d"])
    if sin_viga:
        for f_, (F_, d_) in _repartir(mod, [muestras[i] for i in sin_viga], [fuerzas[i] for i in sin_viga], patron, c,
                                       ("techo", "viga")).items():
            F0, d0 = out.get(f_, (np.zeros(3), 0.0))
            out[f_] = (F0 + F_, max(d0, d_))
    return out


# viento con techo: dos casos por dirección según el techo (NCh432): «_Z+» succión máxima del techo (Cp menor y +GCpi:
# el techo tira hacia +Z) y «_Z-» presión máxima del techo (Cp mayor y −GCpi: hacia −Z)
SUF_ZSUC, SUF_ZPRES = "_Z+", "_Z-"
VIENTOS_3D = [("W+X", (1.0, 0.0)), ("W-X", (-1.0, 0.0)), ("W+Y", (0.0, 1.0)), ("W-Y", (0.0, -1.0))]


def _cargas_envolvente(mod, p, c, qh, h, casos, Bx, By, xmin, xmax, ymin, ymax):
    """Techos y cerramientos de Revit (sin rigidez): peso (D), sobrecarga Lr y viento NCh432 sobre su superficie,
    llevados a la barra más cercana. Con techo, cada dirección de viento tiene dos casos: a (Cp del techo de succión y
    presión interior +GCpi) y b (Cp de presión a barlovento y −GCpi); cerrado = hay cerramientos o muros."""
    mu = _muestras(mod)
    if not mu:
        return
    hay_muros = any(s_["tipo"] == "muro" for s_ in mod.superficies) or bool(mod.areas)
    hay_techo = any(s_["tipo"] == "techo" for s_ in mod.superficies)
    gcpi = p.gcpi if hay_muros else 0.0
    i_t = [i for i, m_ in enumerate(mu) if m_[3] == "techo"]
    i_m = [i for i, m_ in enumerate(mu) if m_[3] == "muro"]
    area_t = sum(mu[i][1] for i in i_t)
    area_m = sum(mu[i][1] for i in i_m)
    env = {"area_techo": area_t, "area_cerramientos": area_m, "cerrado": hay_muros, "por_barra": {}}
    if area_t:
        c.peso_partes[f"Cubierta de Revit ({p.peso_techo * 1000:.0f} kgf/m² × {area_t:.1f} m²)"] = p.peso_techo * area_t
    if area_m:
        c.peso_partes[f"Cerramientos de Revit ({p.peso_cerramiento * 1000:.0f} kgf/m² × {area_m:.1f} m²)"] = p.peso_cerramiento * area_m
    # gravitacionales
    if i_t:
        sub = [mu[i] for i in i_t]
        rep = _repartir_techo(mod, sub, [(0.0, 0.0, -p.peso_techo * m_[1]) for m_ in sub], "DEAD", c)
        pend = max((math.degrees(math.acos(min(1.0, abs(m_[2][2])))) for m_ in sub), default=0.0)
        # reparto por elemento de Revit: un elemento que se lleva gran parte del techo es sospechoso (techo apoyado en
        # algo que no corresponde, o las barras que lo reciben no se modelaron)
        por_el: dict = {}
        for f_, (F_, dmax) in rep.items():
            o = mod.origen.get(f_, f_)
            e = por_el.setdefault(o, [0.0, 0.0, f_])
            e[0] += -float(F_[2])
            e[1] = max(e[1], dmax)
        tot_d = sum(v[0] for v in por_el.values())
        n_vt = len(por_el) or 1
        if tot_d > 0 and len(por_el) >= 3:
            sec_de = {b[0]: b[3] for b in mod.barras}
            for o, (F_, dmax, f_) in sorted(por_el.items(), key=lambda kv: -kv[1][0])[:3]:
                if F_ / tot_d > 0.30:
                    mod.avisos.append(f"El elemento {o} ({sec_de.get(f_, '')}, {mod.roles.get(f_)}) recibe el {100 * F_ / tot_d:.0f} % del "
                                      f"peso del techo (puntos del techo hasta a {dmax:.2f} m de él): revisa en Revit que el techo apoye "
                                      "sobre él y que las barras que realmente lo reciben (cuerdas, vigas, costaneras) estén en el modelo")
        env["reparto_techo"] = {o: v[0] / tot_d for o, v in por_el.items()} if tot_d > 0 else {}
        lr = lr_techo(p, max(area_t / n_vt, 1.0), math.tan(math.radians(pend)) * 100)
        # Lr por m² de proyección horizontal; la reducción por área usa el área que llega a cada viga (aprox. la media)
        _repartir_techo(mod, sub, [(0.0, 0.0, -lr * m_[1] * abs(m_[2][2])) for m_ in sub], "LR", c)
        c.resumen.append(f"Techo de Revit: {area_t:.1f} m²; D {p.peso_techo * 1000:.0f} kgf/m² y Lr {lr * 1000:.0f} kgf/m² "
                         f"(proyección horizontal) repartidos a {n_vt} vigas de techo por área tributaria (bisectrices entre vigas "
                         "vecinas, en planta); de ahí bajan por la estructura a las cerchas y los pilares")
    if i_m:
        sub = [mu[i] for i in i_m]
        _repartir(mod, sub, [(0.0, 0.0, -p.peso_cerramiento * m_[1]) for m_ in sub], "DEAD", c)
        c.resumen.append(f"Cerramientos de Revit: {area_m:.1f} m² (descontados los vanos); peso {p.peso_cerramiento * 1000:.0f} kgf/m² "
                         "y viento llevados al pilar o viga más cercano")
    # viento: se rehacen los casos W (con techo, a y b)
    nombres = [n for n, _ in casos]
    if hay_techo:
        for n in nombres:
            c.patrones.pop(n, None)
            for sfx in (SUF_ZSUC, SUF_ZPRES):
                c.patrones[n + sfx] = "WIND"
        c.nudos = [x for x in c.nudos if x[1] not in nombres] + [(x[0], x[1] + sfx, x[2]) for x in c.nudos if x[1] in nombres
                                                                  for sfx in (SUF_ZSUC, SUF_ZPRES)]
        c.barras = [x for x in c.barras if x[1] not in nombres] + [(x[0], x[1] + sfx, x[2]) for x in c.barras if x[1] in nombres
                                                                    for sfx in (SUF_ZSUC, SUF_ZPRES)]
    for nombre_w, dvec in casos:
        d3 = np.array([dvec[0], dvec[1], 0.0])
        L_ = Bx if abs(dvec[0]) > 0.5 else By
        B_ = By if abs(dvec[0]) > 0.5 else Bx
        cp_sot = cp_muro_sotavento(L_ / B_)
        borde = xmin if dvec[0] > 0.5 else xmax if dvec[0] < -0.5 else ymin if dvec[1] > 0.5 else ymax
        for sfx in ((SUF_ZSUC, SUF_ZPRES) if hay_techo else [""]):
            pat = nombre_w + sfx
            fz = []
            for q, A, n, tipo, _ in mu:
                if tipo == "muro":
                    cosn = float(n @ d3)
                    cp = p.cp_barlovento_muro if cosn < -0.7 else (cp_sot if cosn > 0.7 else -0.7)
                    pn = qh * p.g_rafaga * cp                    # la presión interior se anula entre muros opuestos
                else:
                    theta = math.degrees(math.acos(min(1.0, abs(float(n[2])))))
                    h_l = h / max(L_, 1e-6)
                    # NCh432 Tabla 15: con viento paralelo a la cumbrera (la cara no mira a barlovento ni a sotavento) se
                    # usan las zonas por distancia al borde de barlovento, como en un techo plano, para cualquier pendiente
                    nh = np.asarray(n[:2], float)
                    paralelo = float(np.linalg.norm(nh)) > 1e-9 and abs(float(nh @ np.array(dvec))) < 0.5 * float(np.linalg.norm(nh))
                    if theta < 10 or paralelo:
                        dist = abs((q[0] if abs(dvec[0]) > 0.5 else q[1]) - borde)
                        cp = cp_techo_plano(dist, h, h_l)
                        cp = cp if sfx != SUF_ZPRES else max(cp, -0.18)
                    elif float(n[:2] @ np.array(dvec)) < 0:      # cara a barlovento
                        c1, c2 = cp_techo_barlovento(theta, h_l)
                        cp = min(c1, c2) if sfx != SUF_ZPRES else max(c1, c2)
                    else:
                        cp = cp_techo_sotavento(theta, h_l)
                    pn = qh * (p.g_rafaga * cp - (gcpi if sfx != SUF_ZPRES else -gcpi))
                fz.append(tuple(-pn * A * n))                    # p > 0 empuja contra la superficie (opuesto a la normal)
            res = _repartir_techo(mod, [mu[i] for i in i_t], [fz[i] for i in i_t], pat, c) if i_t else {}
            res.update(_repartir(mod, [mu[i] for i in i_m], [fz[i] for i in i_m], pat, c) if i_m else {})
            tot = np.sum([np.array(f_) for f_ in fz], axis=0) if fz else np.zeros(3)
            env["por_barra"][pat] = {"Fx": float(tot[0]), "Fy": float(tot[1]), "Fz": float(tot[2])}
    c.envolvente = env
    if hay_techo and not hay_muros:
        mod.avisos.append("El modelo de Revit trae la cubierta pero ningún muro ni cerramiento: el viento se calcula como techo "
                          "abierto (sin presión interior GCpi). Si el edificio es cerrado, incluye sus muros o cerramientos en la "
                          "selección de «Modelo 3D a análisis»")
    c.resumen.append("Viento en la envolvente de Revit: muros (barlovento Cp 0,8, sotavento según L/B, laterales −0,7) y techo "
                     "(NCh432 Tabla 15 según su pendiente y la dirección del viento: normal a la cumbrera, barlovento con sus dos "
                     "Cp y sotavento; paralelo a la cumbrera o pendiente < 10°, Cp por zonas según la distancia al borde de "
                     "barlovento); por dirección, dos casos: "
                     "«_Z+» techo con succión máxima (hacia +Z) y «_Z-» techo con presión máxima (hacia −Z)"
                     + (f"; edificio cerrado: GCpi ±{p.gcpi:.2f} en el techo (_Z+: +, más succión; _Z-: −)" if hay_muros else
                        "; sin muros ni cerramientos: techo abierto, sin presión interior")
                     + "; el techo, a las vigas de techo por ancho tributario; los cerramientos, a la barra más cercana")


CF_BARRA = {"Pipe": 1.2, "Box": 2.0, "I": 2.0}     # NCh432 / ASCE 7 (Fig. 29.4-1 y 29.5): coef. de fuerza de barras sueltas


def _ejes_seccion(u: np.ndarray, giro: float) -> tuple[np.ndarray, np.ndarray]:
    """Direcciones (en el plano de la sección) de la altura d y del ancho bf de una barra de eje u, con la convención de
    PyNite: barras verticales con local z = −X (d según X) y horizontales/inclinadas con d en el plano vertical que las
    contiene; giro en grados en torno al eje de la barra."""
    if abs(u[2]) > 0.999:
        dv, bv = np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0])
    else:
        bv = np.cross(np.array([0.0, 0.0, 1.0]), u)
        bv /= np.linalg.norm(bv)
        dv = np.cross(u, bv)
    g = math.radians(giro or 0.0)
    return math.cos(g) * dv + math.sin(g) * bv, -math.sin(g) * dv + math.cos(g) * bv


def _viento_barras(mod: Modelo3D, p: ParametrosCargas, c: "Cargas3D", casos, z_base: float) -> int:
    """Viento sobre las barras que ninguna superficie cubre (sin cerramiento, sin techo encima, fuera de los muros):
    w = qz·G·Cf·(ancho expuesto) por metro, con qz a la altura media de la barra y el ancho de la sección proyectado
    perpendicular al viento (cara expuesta según su orientación); solo la componente del viento normal al eje."""
    mu = _muestras(mod, 0.5)
    Q = np.array([m_[0] for m_ in mu]) if mu else np.zeros((0, 3))
    en_area = {n for _, ns, _ in mod.areas for n in ns}
    n_exp = 0
    pats = {n: [x for x in c.patrones if x in (n, n + SUF_ZSUC, n + SUF_ZPRES)] for n, _ in casos}
    for f, a, b, sec in mod.barras:
        if mod.roles.get(f) == "enlace":
            continue
        if a in en_area and b in en_area:
            continue                                              # dentro de un muro estructural (el muro recibe el viento)
        A_, B_ = np.array(mod.nudos[a], float), np.array(mod.nudos[b], float)
        L = float(np.linalg.norm(B_ - A_))
        if L < 1e-6:
            continue
        if len(Q):
            pts = [A_ + t * (B_ - A_) for t in (0.2, 0.5, 0.8)]
            if all(float(np.min(np.linalg.norm(Q - q, axis=1))) < 0.6 for q in pts):
                continue                                          # cubierta por el techo o un cerramiento
        u = (B_ - A_) / L
        s_ = mod.secciones.get(sec) or {}
        forma = s_.get("forma", "I")
        dv, bv = _ejes_seccion(u, mod.giro.get(f, 0.0))
        zq = (A_[2] + B_[2]) / 2 - z_base
        qz = q_viento(p, max(zq, 0.0))
        cf = CF_BARRA.get(forma, 2.0)
        n_exp += 1
        for nombre_w, dvec in casos:
            d3 = np.array([dvec[0], dvec[1], 0.0])
            dn = d3 - (d3 @ u) * u                              # viento normal al eje de la barra
            sn = float(np.linalg.norm(dn))
            if sn < 1e-6:
                continue
            e = np.cross(u, dn / sn)                            # dirección del ancho expuesto en la sección
            ancho = s_.get("d", 0.1) if forma == "Pipe" else abs(e @ dv) * s_.get("d", 0.1) + abs(e @ bv) * s_.get("bf", 0.1)
            w = qz * p.g_rafaga * cf * ancho * sn               # tonf/m, en la dirección de dn
            fvec = w * dn / sn * sn                             # componente normal: ∝ sen²
            for pat in pats[nombre_w]:
                c.barras.append((f, pat, (float(fvec[0]), float(fvec[1]), float(fvec[2]))))
    return n_exp


def cargas3d(mod: Modelo3D, p: ParametrosCargas) -> Cargas3D:
    c = Cargas3D()
    c.patrones = {"DEAD": "DEAD", "LR": "ROOF LIVE"}
    sup_techo = any(s_["tipo"] == "techo" for s_ in mod.superficies)
    techo, criterio = _vigas_que_cargan(mod, [f for f, r in mod.roles.items() if r == "techo"])
    if sup_techo:
        techo = []
    elif p.sin_cubierta:
        techo = []                                     # estructura abierta sin cubierta: ni peso de techo, ni Lr, ni succión
        c.resumen.append("Estructura sin cubierta: no se aplican el peso del techo, la sobrecarga Lr ni la succión del viento en el "
                         "techo; el viento actúa solo sobre las barras")                                     # el techo de Revit reparte su peso, Lr y viento directamente
    defecto = float(p.ancho_colaborante or 1.0)
    trib = _ancho_tributario(mod, techo, defecto) if not p.ancho_colaborante else {f: defecto for f in techo}
    c.trib = trib
    zs = [z for _, _, z in mod.nudos.values()] or [0.0]
    z_base = min(zs)
    xy = np.array([q[:2] for q in mod.nudos.values()]) if mod.nudos else np.zeros((1, 2))
    Bx, By = float(np.ptp(xy[:, 0])) or 1.0, float(np.ptp(xy[:, 1])) or 1.0
    if techo:
        c.resumen.append("Ancho tributario de las vigas de techo: " + ("dado en la app, " + f"{defecto:.2f} m" if p.ancho_colaborante else
                         "la mitad de la distancia a las vigas de techo paralelas vecinas (en planta)") +
                         f"; el techo se apoya en las vigas {criterio}" +
                         (f"; rango {min(trib.values()):.2f}–{max(trib.values()):.2f} m" if trib else ""))
        c.resumen.append(f"D techo: {p.peso_techo * 1000:.0f} kgf/m² × ancho tributario, sobre las vigas de techo")
    pendiente = {}
    for f in techo:
        _, a, b, _ = next(x for x in mod.barras if x[0] == f)
        (x0, y0, z0), (x1, y1, z1) = mod.nudos[a], mod.nudos[b]
        h = math.hypot(x1 - x0, y1 - y0)
        pendiente[f] = abs(z1 - z0) / h if h > 1e-6 else 0.0
        c.barras.append((f, "DEAD", (0.0, 0.0, -p.peso_techo * trib[f])))
        k_ = f"Cubierta por ancho tributario ({p.peso_techo * 1000:.0f} kgf/m² sobre las vigas de techo)"
        c.peso_partes[k_] = c.peso_partes.get(k_, 0.0) + p.peso_techo * trib[f] * math.dist(mod.nudos[a], mod.nudos[b])
        at = max(h, 1.0) * trib[f]
        lr = lr_techo(p, at, pendiente[f] * 100)
        cos = h / max(math.hypot(h, z1 - z0), 1e-9)
        c.barras.append((f, "LR", (0.0, 0.0, -lr * trib[f] * cos)))          # por m² de proyección horizontal
    if techo:
        red = reduccion_lr(max(trib.values()) * 3, max(pendiente.values()) * 100)
        c.resumen.append(f"Lr NCh1537: Lo {p.lo_techo * 1000:.0f} kgf/m²" + (" reducida por R1·R2 (§8.2) según el área tributaria y la "
                         f"pendiente de cada viga (p. ej. R2 = {red['R2']:.2f}), mínimo 0,3 kPa" if p.reducir_lr else ", sin reducir"))
    # ---- viento NCh432 (simplificado para el modelo 3D): muros exteriores (barlovento 0,8 y sotavento según L/B con
    # q_h; laterales −0,7) y succión en el techo (Cp −0,7 con GCpi +0,18), en ±X y ±Y ----
    h = max((max(zs) - z_base) * 0.85, 1.0)
    qh = q_viento(p, h)
    nudos_area = {}
    for nombre, ns, sec in mod.areas:
        nudos_area[nombre] = ns
    muros_info = {}
    for nombre, ns, _ in mod.areas:
        w = mod.origen.get(nombre)
        pts = np.array([mod.nudos[n] for n in ns])
        muros_info.setdefault(w, {"pts": [], "normal": mod.normal_area[nombre]})["pts"].append(pts)
    for wid, info in muros_info.items():
        allp = np.vstack(info["pts"])
        info["c"] = allp[:, :2].mean(axis=0)
    xmin, xmax, ymin, ymax = float(xy[:, 0].min()), float(xy[:, 0].max()), float(xy[:, 1].min()), float(xy[:, 1].max())
    casos = [(n, np.array(d)) for n, d in VIENTOS_3D]
    for nombre_w, dvec in casos:
        c.patrones[nombre_w] = "WIND"
        L_ = Bx if abs(dvec[0]) > 0.5 else By
        B_ = By if abs(dvec[0]) > 0.5 else Bx
        cp_sot = cp_muro_sotavento(L_ / B_)
        for wid, info in muros_info.items():
            nrm = np.array(info["normal"])
            cx_, cy_ = info["c"]
            borde_x = min(abs(cx_ - xmin), abs(cx_ - xmax)) < 0.6
            borde_y = min(abs(cy_ - ymin), abs(cy_ - ymax)) < 0.6
            if abs(nrm @ dvec) > 0.7:                                 # muro perpendicular al viento
                if not (borde_x if abs(dvec[0]) > 0.5 else borde_y):
                    continue                                         # muro interior
                barlov = (cx_ - (xmin if dvec[0] > 0 else xmax) if abs(dvec[0]) > 0.5 else cy_ - (ymin if dvec[1] > 0 else ymax))
                cp = p.cp_barlovento_muro if abs(barlov) < 0.6 else cp_sot
                sentido = dvec * (1 if cp > 0 else -1)                # presión empuja a sotavento; succión tira hacia afuera (también a sotavento)
                pres = abs(qh * p.g_rafaga * cp)
                f_dir = dvec if cp > 0 else dvec                      # barlovento empuja; sotavento succiona: ambos en +dvec
                del sentido
            else:
                if not (borde_y if abs(dvec[0]) > 0.5 else borde_x):
                    continue
                cp = -0.7
                pres = abs(qh * p.g_rafaga * cp)
                exterior = np.array([1.0, 0.0]) if abs(dvec[0]) <= 0.5 and cx_ > (xmin + xmax) / 2 else (
                    np.array([-1.0, 0.0]) if abs(dvec[0]) <= 0.5 else (np.array([0.0, 1.0]) if cy_ > (ymin + ymax) / 2 else np.array([0.0, -1.0])))
                f_dir = exterior                                     # succión: hacia afuera
            for nombre, ns, _ in mod.areas:
                if mod.origen.get(nombre) != wid:
                    continue
                pts = np.array([mod.nudos[n] for n in ns])
                # área del polígono en el plano del muro (coordenada horizontal a lo largo del muro y z)
                u = np.array([-info["normal"][1], info["normal"][0]])
                tt = pts[:, :2] @ u
                zz = pts[:, 2]
                area = 0.5 * abs(sum(tt[k] * zz[(k + 1) % len(ns)] - tt[(k + 1) % len(ns)] * zz[k] for k in range(len(ns))))
                F = pres * area / len(ns)
                for n in ns:
                    c.nudos.append((n, nombre_w, (F * f_dir[0], F * f_dir[1], 0.0)))
        for f in techo:
            pn = qh * (p.g_rafaga * -0.7 - p.gcpi)                    # succión (negativa: hacia arriba)
            c.barras.append((f, nombre_w, (0.0, 0.0, -pn * trib[f])))
    if techo:
        mod.avisos.append("El modelo de Revit no trae la cubierta: el viento del techo se aproxima con Cp −0,7 uniforme y "
                          f"GCpi +{p.gcpi:.2f} sobre las vigas de techo (conservador). Para el viento NCh432 por zonas (Tabla 15, "
                          "según la pendiente, barlovento/sotavento y la distancia al borde) y la presión interior según haya "
                          "muros, incluye la cubierta y los muros o cerramientos en la selección de «Modelo 3D a análisis» en Revit")
    if mod.superficies:
        _cargas_envolvente(mod, p, c, qh, h, casos, Bx, By, xmin, xmax, ymin, ymax)
    n_exp = _viento_barras(mod, p, c, casos, z_base)
    if n_exp:
        c.resumen.append(f"Viento sobre {n_exp} barra(s) sin cerramiento ni techo que las cubra: qz·G·Cf por el ancho de la cara "
                         "expuesta (la dimensión de la sección perpendicular al viento, según su orientación y giro); Cf 2,0 en "
                         "cajones y perfiles I, 1,2 en tubos; solo la componente del viento normal al eje; sin reducción por "
                         "apantallamiento entre marcos (conservador)")
    c.resumen.append(f"Viento NCh432 (simplificado 3D): q_h = {qh * 1000:.1f} kgf/m² (V {p.v_viento} m/s, exposición {p.exposicion}, "
                     f"h {h:.2f} m, I {p.importancia_viento:g}{' categoría ' + p.categoria if p.categoria else ''}); muros exteriores: barlovento Cp {p.cp_barlovento_muro:.1f}, sotavento según L/B, laterales −0,7; "
                     + (f"techo (sin cubierta de Revit, aproximado): succión Cp −0,7 con GCpi +{p.gcpi:.2f}; " if techo else "") + "casos según la dirección del viento: W+X, W-X, W+Y, W-Y")
    sis = sistema_sismico(p)
    s_, t0_, tp_, n_, pp_ = SUELOS_DS61[p.suelo]
    c.resumen.append(f"Sismo NCh433:2026: zona {p.zona} (A0 {A0_ZONA[p.zona]:.2f} g), suelo {p.suelo} (S {s_}, T0 {t0_} s), "
                     f"I {p.importancia_sismo}{' (categoría ' + p.categoria + ')' if p.categoria else ''}; {sis['texto']}; "
                     + ("método estático (6.2) para estructura de un nivel con diafragma: Q0 = 0,8·C·I·P (6.2.7), C de 6.2.3.1 "
                        "con T* del modo de mayor masa en cada dirección, entre A0·S/6g y Cmáx; fuerzas aplicadas a las masas; "
                        "torsión accidental ±0,10·b (6.2.8)" if p.un_nivel_diafragma else
                        "análisis modal espectral en X y en Y (CQC), cada uno con su T*; corte basal entre Qmín y Qmáx por dirección"))
    c.resumen.append(criterio_e(p))
    c.patrones["E"] = "QUAKE"
    c.combos["C1_1.4D"] = {"DEAD": 1.4}
    c.combos["C2_1.2D+0.5Lr"] = {"DEAD": 1.2, "LR": 0.5}
    for w in [n for n, t in c.patrones.items() if t == "WIND"]:
        c.combos[f"C3b_1.2D+1.6Lr+0.8({w})"] = {"DEAD": 1.2, "LR": 1.6, w: 0.8}
        c.combos[f"C4_1.2D+1.6({w})+0.5Lr"] = {"DEAD": 1.2, w: 1.6, "LR": 0.5}
        c.combos[f"C6_0.9D+1.6({w})"] = {"DEAD": 0.9, w: 1.6}
    c.combos["C5_1.2D+1.4E"] = {"DEAD": 1.2, "E": 1.4}
    c.combos["C7_0.9D+1.4E"] = {"DEAD": 0.9, "E": 1.4}
    return c


# ------------------------------------------------------------------------------------------------- análisis
def _capacidades3d(p: Perfil, g: dict, L_y: float, L_z: float, Lb: float, Fy: float) -> dict:
    """Capacidades con flexión en los dos ejes (AISC 360-16): eje fuerte con capacidades() del 2D; eje débil F6/F7."""
    from .diseno_acero import capacidades
    cap = capacidades(p, L_y, L_z, Lb, Fy=Fy)
    E = 2.0e8 / 9.80665                                    # tonf/m²
    # corte en el plano del ancho (Vy): AISC 360-16 G4 (cajón: las 2 paredes de ancho b) y G6 (I: las 2 alas)
    if p.forma == "Pipe":
        cap["phiVny"] = cap["phiVn"]
    elif p.forma == "Box":
        h_t = max(p.bf - 3 * p.t, p.t) / p.t
        kv = 5.0
        Cv = 1.0 if h_t <= 1.10 * math.sqrt(kv * E / Fy) else 1.10 * math.sqrt(kv * E / Fy) / h_t
        cap["phiVny"] = 0.9 * 0.6 * Fy * 2 * max(p.bf - 3 * p.t, p.t) * p.t * Cv
    else:
        b_t = (p.bf / 2) / p.tf
        kv = 1.2
        Cv = 1.0 if b_t <= 1.10 * math.sqrt(kv * E / Fy) else 1.10 * math.sqrt(kv * E / Fy) / b_t
        cap["phiVny"] = 0.9 * 0.6 * Fy * 2 * p.bf * p.tf * Cv
    if p.forma == "Pipe":
        cap["phiMny"] = cap["phiMn"]
        return cap
    if p.forma == "Box":
        Zy = g.get("Zy") or g["Iy"] / (p.bf / 2)
        Mny = Fy * Zy
        lam = (p.d - 3 * p.t) / p.t
        raiz = math.sqrt(2.0e8 / 9.80665 / Fy)
        if lam > 1.12 * raiz:
            Mny *= max(0.6, 1.12 * raiz / lam)
    else:
        Sy = g["Iy"] / (p.bf / 2)
        Zy = p.tf * p.bf ** 2 / 2 + (p.d - 2 * p.tf) * p.tw ** 2 / 4
        Mny = min(Fy * Zy, 1.6 * Fy * Sy)
    cap["phiMny"] = 0.9 * Mny
    return cap


def _razon_biaxial(Pu, Mux, Muy, Vu, cap, Vy=None, Vz=None) -> dict:
    """AISC 360-16 H1-1 con flexión en los dos ejes (Pu + compresión). Corte: Vz (en el plano del alto d, por las almas)
    contra φVn y Vy (en el plano del ancho b, por las alas o paredes laterales) contra φVny."""
    Pc = cap["phiPn"] if Pu >= 0 else cap["phiTn"]
    pr = abs(Pu) / Pc if Pc > 0 else 0.0
    m_ = Mux / cap["phiMn"] + Muy / cap["phiMny"]
    if pr >= 0.2:
        it, ec = pr + 8 / 9 * m_, "H1-1a"
    else:
        it, ec = pr / 2 + m_, "H1-1b"
    if Vy is not None and Vz is not None:
        cz = Vz / cap["phiVn"] if cap.get("phiVn") else 0.0
        cy = Vy / cap["phiVny"] if cap.get("phiVny") else cz
        return {"interaccion": it, "corte": max(cz, cy), "ecuacion": ec}
    return {"interaccion": it, "corte": Vu / cap["phiVn"] if cap["phiVn"] else 0.0, "ecuacion": ec}


def cargas_para_visor(mod: Modelo3D, cargas: Cargas3D) -> dict:
    """Esquema de cada estado de carga puro (sin mayorar) para el visor: en cada barra, intensidades (tonf/m, global)
    en posiciones t ∈ [0, 1]; las cargas puntuales de la envolvente se muestran como intensidad de su tramo (F/tramo);
    en los nudos, fuerzas (tonf). D incluye el peso propio de las barras y de los muros."""
    out = {n: {"tipo": t, "barras": {}, "nudos": {}} for n, t in cargas.patrones.items() if t != "QUAKE"}
    largo = {f: math.dist(mod.nudos[a], mod.nudos[b]) for f, a, b, _ in mod.barras}

    def poner(pat, f, t, v):
        if pat in out and any(abs(x) > 1e-9 for x in v):
            out[pat]["barras"].setdefault(f, []).append([round(t, 4), *(round(float(x), 6) for x in v)])
    for f, a, b, sec in mod.barras:                               # peso propio
        if mod.roles.get(f) == "enlace":                          # enlace rígido: sin peso
            continue
        s_ = mod.secciones.get(sec) or {}
        try:
            A = Perfil(s_["forma"], s_["d"], s_["bf"], s_.get("tw", 0.0), s_.get("tf", 0.0), s_.get("t", 0.0)).props()["A"]
        except (KeyError, ZeroDivisionError, ValueError):
            continue
        for t in (0.1, 0.5, 0.9):
            poner("DEAD", f, t, (0.0, 0.0, -7.85 * A))
    for f, pat, v in cargas.barras:
        for t in (0.1, 0.3, 0.5, 0.7, 0.9):
            poner(pat, f, t, v)
    for f, pat, x, v in cargas.barras_pt:
        L = largo.get(f) or 1.0
        tramo = L / max(1, int(math.ceil(L / 0.75)))
        poner(pat, f, x / L, tuple(c_ / tramo for c_ in v))
    for nombre, ns, sec in mod.areas:                             # peso propio de los muros, en sus nudos
        a_ = mod.secciones_area[sec]
        pts = np.array([mod.nudos[n] for n in ns])
        nrm = np.array([*mod.normal_area[nombre], 0.0])
        u = np.cross(np.array([0, 0, 1.0]), nrm)
        tt, zz = pts @ u, pts[:, 2]
        area = 0.5 * abs(sum(tt[k] * zz[(k + 1) % len(ns)] - tt[(k + 1) % len(ns)] * zz[k] for k in range(len(ns))))
        w = mod.materiales[a_["material"]]["gamma"] * a_["espesor"] * area / len(ns)
        for n in ns:
            e = out["DEAD"]["nudos"].setdefault(n, [0.0, 0.0, 0.0])
            e[2] -= w
    for n, pat, v in cargas.nudos:
        if pat in out:
            e = out[pat]["nudos"].setdefault(n, [0.0, 0.0, 0.0])
            for k in range(3):
                e[k] += v[k]
    for d in out.values():
        d["barras"] = [[f, vals] for f, vals in d["barras"].items()]
        d["nudos"] = [[n, *[round(x, 6) for x in v]] for n, v in d["nudos"].items() if any(abs(x) > 1e-9 for x in v)]
    return out


def lineas_fundacion(apoyos: list[dict], tol: float = 0.30) -> list[dict]:
    """Agrupa los apoyos del modelo 3D en líneas de fundación corrida: apoyos alineados en X (misma y ± tol) o en Y
    (misma x ± tol), primero las líneas con más apoyos; los que quedan solos forman una fundación propia (aislada).
    Devuelve [{nombre, dir: (ex, ey), coord, apoyos: [{…, "t": posición sobre la línea}]}]."""
    pend = {a["nudo"]: a for a in apoyos}
    cand = []
    for eje, k, otro in (("X", 1, 0), ("Y", 0, 1)):
        grupos = []
        for a in sorted(apoyos, key=lambda a: a["xyz"][k]):
            if grupos and abs(a["xyz"][k] - grupos[-1][-1]["xyz"][k]) <= tol:
                grupos[-1].append(a)
            else:
                grupos.append([a])
        for g in grupos:
            if len(g) >= 2:
                cand.append((eje, g))
    cand.sort(key=lambda c: -len(c[1]))
    lineas = []
    for eje, g in cand:
        libres = [a for a in g if a["nudo"] in pend]
        if len(libres) < 2:
            continue
        for a in libres:
            pend.pop(a["nudo"], None)
        k = 1 if eje == "X" else 0
        coord = float(np.mean([a["xyz"][k] for a in libres]))
        e = (1.0, 0.0) if eje == "X" else (0.0, 1.0)
        lineas.append({"dir": e, "eje": eje, "coord": coord,
                       "apoyos": sorted([{**a, "t": float(a["xyz"][0 if eje == "X" else 1])} for a in libres], key=lambda a: a["t"])})
    for a in pend.values():
        lineas.append({"dir": (1.0, 0.0), "eje": "X", "coord": float(a["xyz"][1]), "aislada": True,
                       "apoyos": [{**a, "t": float(a["xyz"][0])}]})
    for i, l_ in enumerate(lineas):
        otro = "y" if l_["eje"] == "X" else "x"
        l_["nombre"] = (f"F{i + 1}: " + ("fundación aislada" if l_.get("aislada") else f"línea en {l_['eje']}") +
                        f", {otro} = {l_['coord']:.2f} m, {len(l_['apoyos'])} apoyo(s)")
    return lineas


def _area_poligono(P) -> float:
    x, y = np.asarray(P, float)[:, 0], np.asarray(P, float)[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def _dist_poligono(p, P) -> float:
    P = np.asarray(P, float)[:, :2]
    d = np.inf
    for a, b in zip(P, np.roll(P, -1, axis=0)):
        ab = b - a
        t = min(max(float((p - a) @ ab) / max(float(ab @ ab), 1e-12), 0.0), 1.0)
        d = min(d, float(np.linalg.norm(p - (a + t * ab))))
    return d


def _dentro(p, P) -> bool:
    P = np.asarray(P, float)[:, :2]
    x, y = p
    c = False
    for (x1, y1), (x2, y2) in zip(P, np.roll(P, -1, axis=0)):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            c = not c
    return c


def _desplazar(P, d):
    """Polígono desplazado d hacia adentro (lados paralelos, vértices en la intersección de lados vecinos)."""
    P = np.asarray(P, float)[:, :2]
    if _area_poligono(P) < 0:
        P = P[::-1]
    n = len(P)
    lineas = []
    for i in range(n):
        a, b = P[i], P[(i + 1) % n]
        u = (b - a) / max(np.linalg.norm(b - a), 1e-12)
        lineas.append((a + d * np.array([-u[1], u[0]]), u))       # normal izquierda = hacia adentro (antihorario)
    out = []
    for i in range(n):
        (p1, u1), (p2, u2) = lineas[i - 1], lineas[i]
        M = np.array([u1, -u2]).T
        if abs(np.linalg.det(M)) < 1e-9:
            out.append(p2)
        else:
            t, _ = np.linalg.solve(M, p2 - p1)
            out.append(p1 + t * u1)
    return np.array(out)


def _simplificar(P, ang: float = 4.0):
    """Quita vértices casi alineados (arcos teselados) de un polígono cerrado."""
    P = list(np.asarray(P, float))
    cambio = True
    while cambio and len(P) > 3:
        cambio = False
        for i in range(len(P)):
            a, b, c = P[i - 1], P[i], P[(i + 1) % len(P)]
            u, v = b - a, c - b
            if np.linalg.norm(u) < 1e-6 or np.linalg.norm(v) < 1e-6 or \
                    math.degrees(math.acos(min(1.0, abs(float(u @ v)) / (np.linalg.norm(u) * np.linalg.norm(v))))) < ang and float(u @ v) > 0:
                P.pop(i)
                cambio = True
                break
    return np.array(P)


ANCHO_MAX_BANDA = 1.5      # m: más ancho que esto entre dos bordes enfrentados, la losa es llena (radier)


def _bandas_losa(ext, huecos, w_max: float = ANCHO_MAX_BANDA) -> tuple[list[tuple], float]:
    """Red de bandas de una losa de fundación con huecos (cimientos en grilla dibujados como una losa con un hueco
    por paño): el eje de cada banda es la línea media entre dos bordes rectos enfrentados (borde exterior–hueco o
    hueco–hueco) a no más de w_max. Los ejes colineales se unen y sus extremos se prolongan hasta el eje que cruzan,
    para que la red quede conectada. Devuelve ([(a, b, ancho)], fracción del borde sin banda enfrente)."""
    polys = [_simplificar(np.asarray(ext, float)[:, :2], 2.0)] + [_simplificar(np.asarray(h, float)[:, :2], 2.0) for h in huecos]

    def solido(q):
        return _dentro(q, polys[0]) and not any(_dentro(q, h) for h in polys[1:])
    bordes = []                                         # (a, u, n hacia el sólido, largo)
    for P in polys:
        for a, b in zip(P, np.roll(P, -1, axis=0)):
            L = float(np.linalg.norm(b - a))
            if L < 0.03:
                continue
            u = (b - a) / L
            n = np.array([-u[1], u[0]])
            m = (a + b) / 2
            if not solido(m + 0.01 * n):
                n = -n
            bordes.append((a, u, n, L))
    piezas = []
    sin_banda = 0.0
    total = 0.0
    for i, (a1, u1, n1, L1) in enumerate(bordes):
        total += L1
        cand = []
        for j, (a2, u2, n2, L2) in enumerate(bordes):
            if j == i or abs(float(u1[0] * u2[1] - u1[1] * u2[0])) > 0.03 or float(n1 @ n2) > -0.97:
                continue
            d = float((a2 - a1) @ n1)
            if not (0.02 < d <= w_max):
                continue
            t = sorted([float((a2 - a1) @ u1), float((a2 + L2 * u2 - a1) @ u1)])
            s0, s1 = max(0.0, t[0]), min(L1, t[1])
            if s1 - s0 > 0.02:
                cand.append((d, s0, s1))
        libres = [(0.0, L1)]                            # tramos del borde aún sin banda (la banda más cercana manda)
        for d, s0, s1 in sorted(cand):
            nuevos = []
            for x0, x1 in libres:
                y0, y1 = max(x0, s0), min(x1, s1)
                if y1 - y0 > 0.02:
                    p0, p1 = a1 + y0 * u1 + d / 2 * n1, a1 + y1 * u1 + d / 2 * n1
                    piezas.append((p0, p1, d))
                    if y0 - x0 > 0.02:
                        nuevos.append((x0, y0))
                    if x1 - y1 > 0.02:
                        nuevos.append((y1, x1))
                else:
                    nuevos.append((x0, x1))
            libres = nuevos
        sin_banda += sum(x1 - x0 for x0, x1 in libres)
    # cada banda aparece dos veces (desde cada borde): quitar duplicados
    unicas = []
    for p0, p1, d in piezas:
        if not any(abs(d - w) < 0.01 and ((np.linalg.norm(p0 - q0) < 0.02 and np.linalg.norm(p1 - q1) < 0.02) or
                                          (np.linalg.norm(p0 - q1) < 0.02 and np.linalg.norm(p1 - q0) < 0.02)) for q0, q1, w in unicas):
            unicas.append((p0, p1, d))
    segs = [[np.array(p0), np.array(p1), d] for p0, p1, d in unicas]
    # unir colineales separados por un cruce (hueco de a lo más el ancho de la banda que cruza)
    cambio = True
    while cambio:
        cambio = False
        for i in range(len(segs)):
            for j in range(i + 1, len(segs)):
                a0, a1_, w1 = segs[i]
                b0, b1, w2 = segs[j]
                u = (a1_ - a0) / np.linalg.norm(a1_ - a0)
                v = (b1 - b0) / np.linalg.norm(b1 - b0)
                if abs(float(u[0] * v[1] - u[1] * v[0])) > 0.03:
                    continue
                n = np.array([-u[1], u[0]])
                if abs(float((b0 - a0) @ n)) > 0.03 or abs(w1 - w2) > 0.01:
                    continue
                ts = sorted([(float((q - a0) @ u), q) for q in (a0, a1_, b0, b1)], key=lambda x: x[0])
                ta = sorted([0.0, float((a1_ - a0) @ u)])
                tb = sorted([float((b0 - a0) @ u), float((b1 - a0) @ u)])
                hueco = max(tb[0] - ta[1], ta[0] - tb[1])
                if hueco <= w_max + 0.05:
                    segs[i] = [a0 + ts[0][0] * u, a0 + ts[-1][0] * u, w1]
                    segs.pop(j)
                    cambio = True
                    break
            if cambio:
                break
    # prolongar extremos hasta el eje que cruzan (encuentros en T y en L)
    for _ in range(2):
        for k, (p0, p1, w) in enumerate(segs):
            u = (p1 - p0) / np.linalg.norm(p1 - p0)
            nuevos = [p0, p1]
            for e_, (q, sg) in enumerate(((p0, -1.0), (p1, 1.0))):
                mejor = None
                for m_, (c0, c1, w2) in enumerate(segs):
                    if m_ == k:
                        continue
                    v = (c1 - c0) / np.linalg.norm(c1 - c0)
                    M = np.array([sg * u, -v]).T
                    if abs(np.linalg.det(M)) < 0.2:
                        continue
                    t, sv = np.linalg.solve(M, c0 - q)
                    Lc = float(np.linalg.norm(c1 - c0))
                    lim = max(w, w2) + 0.05
                    if -0.01 <= t <= lim and -lim <= sv <= Lc + lim and (mejor is None or t < mejor[0]):
                        mejor = (t, q + t * sg * u)
                if mejor is not None and mejor[0] > 1e-4:
                    nuevos[e_] = mejor[1]
            segs[k] = [nuevos[0], nuevos[1], w]
    return [(a, b, w) for a, b, w in segs if np.linalg.norm(b - a) > 0.05], (sin_banda / total if total else 0.0)


def preparar_fundaciones_revit(fund: dict) -> tuple[list[dict], list[str], dict]:
    """Elementos de «Fundaciones a análisis» listos para el emparrillado: un cimiento en anillo (losa de fundación con
    hueco) se convierte en tramos de fundación corrida por su línea media, con el ancho de la banda; los dados chicos
    sobre un cimiento no son fundaciones (se informan); los radieres (losas llenas) no se modelan. Devuelve (elementos,
    avisos, extra para el visor: anillos y dados)."""
    avisos = []
    out = []
    extra = {"anillos": [], "dados": [], "radieres": []}
    els = list(fund.get("elementos") or [])
    for e in els:
        if e["clase"] != "losa":
            continue
        cont = [np.asarray(c, float) for c in e.get("contornos") or [] if len(c) >= 3]
        cont.sort(key=lambda c: -abs(_area_poligono(c)))
        huecos = [c for c in cont[1:] if all(_dentro(q[:2], cont[0]) for q in c[:3])] if cont else []
        if len(huecos) >= 2:
            # losa con varios huecos: cimientos en grilla (una banda entre cada par de bordes enfrentados)
            bandas, libre = _bandas_losa(cont[0], huecos)
            if bandas and libre < 0.35:
                base = {kk: v for kk, v in e.items() if kk != "contornos"}
                for k, (a, b, w) in enumerate(bandas):
                    out.append({**base, "id": f"{e['id']}-{k + 1}", "clase": "zapata_corrida", "a": [float(a[0]), float(a[1])],
                                "b": [float(b[0]), float(b[1])], "largo": float(np.linalg.norm(b - a)), "ancho": float(w),
                                "anillo": e["id"]})
                ws = sorted(w for _, _, w in bandas)
                extra["anillos"].append({"id": e["id"], "tipo": e.get("tipo", ""), "ext": cont[0][:, :2].tolist(),
                                         "int": huecos[0][:, :2].tolist(), "huecos": [h[:, :2].tolist() for h in huecos],
                                         "eje": [], "ejes": [[list(map(float, a)), list(map(float, b))] for a, b, _ in bandas],
                                         "ancho": ws[len(ws) // 2], "z_inf": e["z_inf"], "z_sup": e["z_sup"]})
                avisos.append(f"Cimiento en grilla {e.get('tipo', '')} (Revit {e['id']}): losa con {len(huecos)} huecos; se modela "
                              f"como {len(bandas)} bandas unidas por su línea media (ancho {ws[0] * 100:.0f}–{ws[-1] * 100:.0f} cm × "
                              f"{(e['z_sup'] - e['z_inf']) * 100:.0f} cm), una sola fundación" +
                              (f"; {libre * 100:.0f} % del borde sin banda enfrente (zonas de losa llena, no se modelan)" if libre > 0.05 else ""))
                continue
        if len(cont) >= 2:
            cont.sort(key=lambda c: -abs(_area_poligono(c)))
            ext, inte = cont[0], cont[1]
            w = float(np.median([_dist_poligono(q[:2], inte) for q in _simplificar(ext)]))
            if all(_dentro(q[:2], ext) for q in inte[:3]) and w <= ANCHO_MAX_BANDA:
                eje = _simplificar(_desplazar(ext, w / 2))
                n = len(eje)
                for k in range(n):
                    a, b = eje[k], eje[(k + 1) % n]
                    L = float(np.linalg.norm(b - a))
                    if L < 0.05:
                        continue
                    out.append({**{kk: v for kk, v in e.items() if kk != "contornos"}, "id": f"{e['id']}-{k + 1}",
                                "clase": "zapata_corrida", "a": [float(a[0]), float(a[1])], "b": [float(b[0]), float(b[1])],
                                "largo": L, "ancho": w, "anillo": e["id"]})
                extra["anillos"].append({"id": e["id"], "tipo": e.get("tipo", ""), "ext": ext[:, :2].tolist(),
                                         "int": inte[:, :2].tolist(), "huecos": [inte[:, :2].tolist()], "eje": eje.tolist(), "ancho": w,
                                         "z_inf": e["z_inf"], "z_sup": e["z_sup"]})
                avisos.append(f"Cimiento en anillo {e.get('tipo', '')} (Revit {e['id']}): banda de {w * 100:.0f} cm × "
                              f"{(e['z_sup'] - e['z_inf']) * 100:.0f} cm; se modela por su línea media en {n} tramos unidos")
                continue
        if e["ancho"] < 0.15 or "RADIER" in str(e.get("tipo", "")).upper():
            # radier (losa de piso) o franja de pocos cm (trozo de losa en Revit): no es una fundación
            extra["radieres"].append({k: e[k] for k in ("id", "tipo", "a", "b", "ancho", "z_inf", "z_sup")})
            avisos.append(f"Losa {e.get('tipo', '')} (Revit {e['id']}, {e['largo']:.2f} m × "
                          + (f"{e['ancho'] * 100:.1f} cm" if e["ancho"] < 1 else f"{e['ancho']:.2f} m") + "): "
                          + ("radier: no se modela como fundación" if "RADIER" in str(e.get("tipo", "")).upper()
                             else "franja demasiado angosta para ser una fundación; no se modela") +
                          " (si es una fundación, revisa su forma en Revit)")
            continue
        if e["largo"] > 3 * e["ancho"] and e["ancho"] < 2.0:
            out.append({**e, "clase": "zapata_corrida"})               # losa angosta y larga: fundación corrida
            continue
        rad = {k: e[k] for k in ("id", "tipo", "a", "b", "ancho", "z_inf", "z_sup")}
        if cont:
            rad["ext"] = max(cont, key=lambda c: abs(_area_poligono(c)))[:, :2].tolist()
        extra["radieres"].append(rad)
        avisos.append(f"Losa {e.get('tipo', '')} (Revit {e['id']}, {e['largo']:.1f} × {e['ancho']:.1f} m): no se modela como "
                      "fundación (radier o losa llena)" + ("" if e.get("contornos") else "; si es un cimiento en anillo, vuelve a "
                                                            "exportar con el complemento al día para leer su forma"))
    bases = [e for e in out] + [e for e in els if e["clase"] in ("zapata_corrida", "viga")]
    for e in els:
        if e["clase"] in ("zapata_corrida", "viga", "muro"):
            out.append(e) if e["clase"] == "muro" else None
            continue
        if e["clase"] != "zapata":
            continue
        chico = max(e["largo"], e["ancho"]) <= 0.6
        c = (np.array(e["a"]) + np.array(e["b"])) / 2
        sobre = any(abs(e["z_inf"] - b["z_sup"]) < 0.06 and
                    abs(float(np.cross(np.r_[np.subtract(b["b"], b["a"]), 0] / max(b["largo"], 1e-9), np.r_[c - np.array(b["a"]), 0])[2]))
                    <= b["ancho"] / 2 + 0.05 for b in bases)
        if chico and sobre:
            extra["dados"].append({k: e[k] for k in ("id", "tipo", "a", "b", "ancho", "largo", "z_inf", "z_sup")})
            continue
        out.append(e)
    out += [e for e in els if e["clase"] in ("zapata_corrida", "viga")]
    if extra["dados"]:
        avisos.append(f"{len(extra['dados'])} dado(s) sobre el cimiento (Revit «{extra['dados'][0]['tipo']}»): son el apoyo de los "
                      "pilares, no fundaciones; la carga del pilar baja al cimiento")
    return out, avisos, extra


def lineas_desde_revit(apoyos: list[dict], fund: dict, origen_xy, tol_apoyo: float = 0.10) -> tuple[list[dict], list[str]]:
    """Líneas de fundación con la geometría exportada de Revit («Fundaciones a análisis»): zapatas corridas, vigas y
    zapatas aisladas son las fundaciones; los muros (sobrecimientos) sobre ellas dan el pedestal. Los tramos colineales
    y continuos de una misma sección se juntan. A cada fundación van los apoyos del modelo 3D que caen sobre ella (en
    planta, dentro de su ancho + 10 cm). Devuelve (líneas con su geometría, avisos); los apoyos que no caen sobre
    ninguna quedan en líneas automáticas."""
    ox, oy = origen_xy or (0.0, 0.0)
    elementos, avisos, _ = preparar_fundaciones_revit(fund)
    els = []
    for e in elementos:
        a = np.array([e["a"][0] - ox, e["a"][1] - oy])
        b = np.array([e["b"][0] - ox, e["b"][1] - oy])
        L = float(np.linalg.norm(b - a))
        u = (b - a) / L if L > 1e-6 else np.array([1.0, 0.0])
        els.append({**e, "A": a, "B": b, "L": L, "u": u})
    terreno = next((n["z"] for n in fund.get("niveles") or [] if "terreno" in str(n.get("nombre", "")).lower()), None)
    # dado (pedestal) modelado en Revit como otra fundación (p. ej. familia «PEDESTAL 200x200x350mm» en Structural
    # Foundations): una pieza más chica que la zapata, con su centro dentro de la planta de ella y apoyada en su cara
    # superior. Es el pedestal de esa zapata, no otra zapata
    dados: dict = {}
    zaps = [e for e in els if e["clase"] == "zapata"]
    for e in zaps:
        c = (e["A"] + e["B"]) / 2
        mejor = None
        for z in zaps:
            if z is e or max(e["L"], e["ancho"]) > min(z["L"], z["ancho"]) - 0.02 or abs(e["z_inf"] - z["z_sup"]) > 0.05:
                continue
            nz = np.array([-z["u"][1], z["u"][0]])
            d_ = c - (z["A"] + z["B"]) / 2
            if abs(float(d_ @ z["u"])) <= z["L"] / 2 + 0.02 and abs(float(d_ @ nz)) <= z["ancho"] / 2 + 0.02:
                if mejor is None or z["L"] * z["ancho"] < mejor["L"] * mejor["ancho"]:
                    mejor = z
        if mejor is not None:
            dados.setdefault(id(mejor), []).append(e)
    es_dado = {id(x) for v in dados.values() for x in v}
    if es_dado:
        avisos.append(f"{len(es_dado)} pieza(s) de Revit sobre una zapata, más chicas que ella (p. ej. "
                      f"«{next(x for v in dados.values() for x in v).get('tipo', '')}»): se toman como el pedestal de esa zapata")
    els = [e for e in els if id(e) not in es_dado]
    bases = [e for e in els if e["clase"] in ("zapata_corrida", "viga", "zapata", "losa")]
    muros = [e for e in els if e["clase"] == "muro"]
    usados = set()
    # sobrecimiento sin zapata debajo: es su propia fundación (zapata del ancho del muro, sin pedestal)
    for m in muros:
        sobre = [b for b in bases if abs(float(m["u"] @ b["u"])) > 0.98 and
                 abs(float((m["A"] + m["B"]) / 2 @ np.array([-b["u"][1], b["u"][0]]) - b["A"] @ np.array([-b["u"][1], b["u"][0]]))) <= b["ancho"] / 2 + 0.05
                 and abs(m["z_inf"] - b["z_sup"]) < 0.15]
        if not sobre:
            bases.append({**m, "clase": "muro_fundacion"})
    # juntar tramos colineales continuos de la misma sección
    bases.sort(key=lambda e: (round(float(e["u"][0]), 2), round(float(e["u"][1]), 2), e["z_inf"]))
    grupos = []
    for e in bases:
        for g in grupos:
            h = g[0]
            n = np.array([-h["u"][1], h["u"][0]])
            if (e["clase"] == h["clase"] != "zapata" and abs(float(e["u"] @ h["u"])) > 0.999 and abs(float((e["A"] - h["A"]) @ n)) < 0.05
                    and abs(e["ancho"] - h["ancho"]) < 0.02 and abs(e["z_inf"] - h["z_inf"]) < 0.05 and abs(e["z_sup"] - h["z_sup"]) < 0.05):
                ts = sorted([(float((x["A"] - h["A"]) @ h["u"]), float((x["B"] - h["A"]) @ h["u"])) for x in g])
                t0, t1 = sorted((float((e["A"] - h["A"]) @ h["u"]), float((e["B"] - h["A"]) @ h["u"])))
                if any(t0 <= b_ + 0.05 and t1 >= a_ - 0.05 for a_, b_ in [tuple(sorted(t)) for t in ts]):
                    g.append(e)
                    break
        else:
            grupos.append([e])
    lineas = []
    for g in grupos:
        h = g[0]
        u = h["u"]
        n = np.array([-u[1], u[0]])
        ts = [float((p - h["A"]) @ u) for x in g for p in (x["A"], x["B"])]
        t0, t1 = min(ts), max(ts)
        A = h["A"] + u * t0
        B_ = h["ancho"]
        z_inf, z_sup = min(x["z_inf"] for x in g), max(x["z_sup"] for x in g)
        # pedestal: muros paralelos sobre la zapata
        ped = [m for m in muros if abs(float(m["u"] @ u)) > 0.98 and abs(float(((m["A"] + m["B"]) / 2 - A) @ n)) <= B_ / 2 + 0.05
               and abs(m["z_inf"] - z_sup) < 0.15 and h["clase"] != "muro_fundacion"]
        geo = {"b_zapata": B_, "h_zapata": max(z_sup - z_inf, 0.05)}
        dd = [x for e_ in g for x in dados.get(id(e_), [])]
        if dd:                                            # dado de Revit sobre la zapata: su pedestal
            geo["b_pedestal"] = float(np.median([min(x["L"], x["ancho"]) for x in dd]))
            geo["h_pedestal"] = max(float(np.median([x["z_sup"] for x in dd])) - z_sup, 0.05)
        elif ped:
            geo["b_pedestal"] = float(np.median([m["ancho"] for m in ped]))
            geo["h_pedestal"] = max(float(np.median([m["z_sup"] for m in ped])) - z_sup, 0.05)
        elif h["clase"] == "muro_fundacion":
            geo["b_pedestal"], geo["h_pedestal"] = B_, 0.0
        else:
            geo["b_pedestal"], geo["h_pedestal"] = min(B_, 0.2), 0.0
        if terreno is not None:
            geo["profundidad"] = max(terreno - z_inf, geo["h_zapata"])
        if h["clase"] == "viga":                          # viga de fundación: rectángulo b × h, sin suelo encima
            geo.update({"b_pedestal": B_, "h_pedestal": 0.0, "profundidad": geo["h_zapata"]})
        eje = "X" if abs(u[0]) >= abs(u[1]) else "Y"
        # una fundación de Revit = un grupo: los tramos de un cimiento en anillo son UNA fundación
        orden = int(str(h["id"]).rsplit("-", 1)[1]) if h.get("anillo") and "-" in str(h["id"]) else 0
        lineas.append({"u": u, "n": n, "A": A, "L": t1 - t0, "geometria": geo, "eje": eje,
                       "ids": [x["id"] for x in g] + [m["id"] for m in ped] + [x["id"] for e_ in g for x in dados.get(id(e_), [])], "clase": h["clase"], "tipo": h.get("tipo", ""),
                       "aislada": h["clase"] == "zapata", "apoyos": [], "grupo": str(h.get("anillo") or h["id"]), "orden": orden,
                       "losa": bool(h.get("anillo")), "z_sello": float(z_inf), "z_sup": float(z_sup)})
    # apoyos sobre cada fundación (la más cercana)
    libres = []
    for a in apoyos:
        p = np.array(a["xyz"][:2])
        mejor = None
        for l_ in lineas:
            t = float((p - l_["A"]) @ l_["u"])
            d = abs(float((p - l_["A"]) @ l_["n"]))
            if -tol_apoyo <= t <= l_["L"] + tol_apoyo and d <= l_["geometria"]["b_zapata"] / 2 + tol_apoyo:
                if mejor is None or d < mejor[0]:
                    mejor = (d, l_, t)
        if mejor:
            mejor[1]["apoyos"].append({**a, "t": mejor[2]})
        else:
            libres.append(a)
    sin = [l_ for l_ in lineas if not l_["apoyos"]]
    if sin:
        avisos.append(f"{len(sin)} fundación(es) de Revit sin pilares ni muros encima: entran al emparrillado (unen a las "
                      "demás y apoyan en el suelo) con su peso propio: " + ", ".join(l_["ids"][0] for l_ in sin[:10]))
    out = []
    for l_ in lineas:
        l_["apoyos"].sort(key=lambda a: a["t"])
        ex, ey = float(l_["u"][0]), float(l_["u"][1])
        out.append({"dir": (ex, ey), "eje": l_["eje"], "coord": 0.0, "aislada": l_["aislada"], "revit": True,
                    "x0": 0.0, "x1": l_["L"], "geometria": l_["geometria"], "ids": l_["ids"],
                    "A": [float(l_["A"][0]), float(l_["A"][1])], "apoyos": l_["apoyos"], "grupo": l_["grupo"], "clase": l_["clase"],
                    "orden": l_["orden"], "tipo": l_["tipo"], "losa": l_.get("losa", False),
                    "z_sello": l_.get("z_sello"), "z_sup": l_.get("z_sup"),
                    "nombre_base": f"{'zapata aislada' if l_['aislada'] else ('viga de fundación' if l_['clase'] == 'viga' else ('losa de fundación' if l_.get('losa') else 'fundación corrida'))} {l_['tipo']} (Revit {l_['ids'][0]})"})
    out.sort(key=lambda l_: (-len(l_["apoyos"]), -l_["x1"]))
    if libres:
        avisos.append(f"{len(libres)} apoyo(s) del modelo 3D no caen sobre ninguna fundación de Revit: se agrupan en líneas automáticas")
        out += lineas_fundacion(libres)
    for i, l_ in enumerate(out):
        g = l_.get("geometria")
        if l_.get("revit"):
            l_["nombre"] = (f"F{i + 1}: {l_['nombre_base']}, L = {l_['x1']:.2f} m, {len(l_['apoyos'])} apoyo(s); zapata "
                            f"{g['b_zapata'] * 100:.0f}×{g['h_zapata'] * 100:.0f} cm" +
                            (f", pedestal {g['b_pedestal'] * 100:.0f}×{g['h_pedestal'] * 100:.0f} cm" if g["h_pedestal"] > 0.02 else ""))
        else:
            l_["nombre"] = f"F{i + 1}: " + l_["nombre"].split(": ", 1)[-1] + " (automática)"
    return out, avisos


def apoyos_de_linea(linea: dict) -> list[dict]:
    """Apoyos de una línea en el formato del análisis de fundación corrida del eje: casos [H en la línea, Rz, M en el
    plano vertical de la línea]; el sismo en la dirección de la línea va como EX y el vertical como EZ (el sismo
    perpendicular no carga la viga de fundación en su plano)."""
    ex, ey = linea["dir"]
    n = (ey, -ex)                                          # e × ẑ: eje del momento en el plano de la línea
    otro = "EY" if linea["eje"] == "X" else "EX"
    out = []
    for a in linea["apoyos"]:
        cs = {}
        for c, r in a["casos"].items():
            if c == otro:
                continue
            nombre = "EX" if c in ("EX", "EY") else c
            cs[nombre] = [r[0] * ex + r[1] * ey, r[2], r[3] * n[0] + r[4] * n[1]]
        out.append({"nudo": a["nudo"], "x": a["t"], "tipo": a["tipo"], "pilar": a.get("pilar"), "muro": a.get("muro"),
                    "casos": cs})
    return out


class ModeloInestable(ValueError):
    """El modelo tiene un mecanismo; el texto dice qué se mueve, hacia dónde y qué falta."""


def _mecanismo(m, mod: Modelo3D) -> str:
    """Modo de cuerpo rígido (valor propio ~0 de K11): dirección dominante y elementos de Revit que se mueven."""
    import scipy.sparse.linalg as sla
    from Pynite import Analysis
    try:
        combo = list(m.load_combos)[0]
        D1, _, _ = Analysis._partition_D(m)
        K11 = m.Ke(combo, False, False, True).tocsr()[D1, :][:, D1]
        n = K11.shape[0]
        if n <= 2500:
            w, V = np.linalg.eigh(K11.toarray())
            v = V[:, 0]
        else:
            w, V = sla.eigsh(K11.tocsc(), k=1, sigma=-1.0, which="LM")
            v = V[:, 0]
    except Exception:                                       # noqa: BLE001
        return ("El modelo 3D es inestable (matriz de rigidez singular): revise los apoyos y las uniones, o agregue "
                "arriostramiento (vigas, diagonales o muros) en ambas direcciones")
    ids = {nd.ID: nombre for nombre, nd in m.nodes.items()}
    mov: dict = {}
    for i, g in enumerate(D1):
        if abs(v[i]) > 0.2 * np.abs(v).max():
            mov.setdefault("DX DY DZ RX RY RZ".split()[g % 6], set()).add(ids[g // 6])
    gl = max(("DX", "DY", "DZ"), key=lambda k: len(mov.get(k, ())))
    nudos = mov.get(gl) or set().union(*mov.values())
    elems = sorted({mod.origen.get(b[0]) for b in mod.barras if b[1] in nudos or b[2] in nudos} |
                   {mod.origen.get(a[0]) for a in mod.areas if set(a[1]) & nudos} - {None})
    eje = {"DX": "X", "DY": "Y", "DZ": "vertical"}[gl]
    gira = [k for k in ("RX", "RY", "RZ") if mov.get(k)]
    txt = (f"El modelo 3D es inestable: hay un mecanismo en la dirección {eje}" +
           (f" (con giro {', '.join(gira)})" if gira else "") +
           f" que mueve {len(elems)} elemento(s) de Revit: {', '.join(elems[:12])}{'…' if len(elems) > 12 else ''}. ")
    if gl in ("DX", "DY"):
        txt += (f"Nada los amarra en {eje}: faltan vigas, diagonales o muros en esa dirección (¿se seleccionaron todos en "
                "Revit?), o use base empotrada en los pilares.")
    else:
        txt += "Revise que esos elementos lleguen a un apoyo o a otro elemento."
    return txt


def analizar3d(mod: Modelo3D, cargas: Cargas3D, pc: ParametrosCargas, *, fy: float = FY_A270ES, n_puntos: int = 7,
               avance=None, limites: dict | None = None) -> dict:
    from Pynite import Analysis, FEModel3D
    import scipy.sparse as sps
    import scipy.sparse.linalg as sla

    def paso(pct, etapa, hasta=None):
        if avance:
            avance(round(pct), etapa, round(hasta if hasta is not None else pct))
    paso(2, "Armando el modelo 3D en PyNite", 5)
    m = FEModel3D()
    for n, (x, y, z) in mod.nudos.items():
        m.add_node(n, x, y, z)
    for nombre, d in mod.materiales.items():
        m.add_material(nombre, d["E"], d["E"] / (2 * (1 + d["nu"])), d["nu"], 0.0)
    mat_area = {}
    for sec, a in mod.secciones_area.items():
        base = mod.materiales[a["material"]]
        E0, G0 = base["E"], base["E"] / (2 * (1 + base["nu"]))
        E_cal, G_cal = E0 * a["f11"], G0 * a["f12"]
        m.add_material(f"MAT_{sec}", 2 * G_cal, G_cal, 0.0, 0.0)
        mat_area[sec] = (f"MAT_{sec}", E_cal / (2 * G_cal))
    perfiles = {}
    for sec, s in mod.secciones.items():
        p = Perfil(s["forma"], s["d"], s["bf"], s.get("tw", 0.0), s.get("tf", 0.0), s.get("t", 0.0))
        g = p.props()
        perfiles[sec] = (p, g)
        m.add_section(sec, g["A"], g["Ix"], g["Iy"], g["J"])          # 3D (Z vertical): Iy local = eje fuerte
    for f, a, b, sec in mod.barras:
        m.add_member(f, a, b, "ACERO", sec, rotation=float(mod.giro.get(f, 0.0)))
    for f, (ri, rj) in mod.liberaciones.items():
        m.def_releases(f, Ryi=bool(ri), Rzi=bool(ri), Ryj=bool(rj), Rzj=bool(rj))
    sub = {}
    extra = {}

    def nudo_xyz(p):
        k = tuple(round(v, 6) for v in p)
        if k not in extra:
            extra[k] = f"_P{len(extra) + 1}"
            m.add_node(extra[k], *p)
        return extra[k]
    for nombre, ns, sec in mod.areas:
        t_ = mod.secciones_area[sec]["espesor"]
        if len(ns) == 4:
            m.add_quad(nombre, *ns, t_, mat_area[sec][0], mat_area[sec][1], mat_area[sec][1])
            sub[nombre] = [nombre]
            continue
        Pt = [np.array(mod.nudos[n]) for n in ns]
        g_ = nudo_xyz(tuple(sum(Pt) / 3))
        med = [nudo_xyz(tuple((Pt[k] + Pt[(k + 1) % 3]) / 2)) for k in range(3)]
        sub[nombre] = []
        for k in range(3):
            q = f"{nombre}_{k + 1}"
            m.add_quad(q, ns[k], med[k], g_, med[k - 1], t_, mat_area[sec][0], mat_area[sec][1], mat_area[sec][1])
            sub[nombre].append(q)
    # apoyos; en los nudos solo de muros se fija el giro en torno a la normal del muro (las láminas de PyNite no
    # tienen rigidez de «perforación»); en nudos a los que todas las barras llegan rotuladas, los giros
    con_barra = {x for _, a, b, _ in mod.barras for x in (a, b)}
    rigidas = {}
    for f, a, b, _ in mod.barras:
        ri, rj = mod.liberaciones.get(f, (False, False))
        rigidas[a] = rigidas.get(a, 0) + (0 if ri else 1)
        rigidas[b] = rigidas.get(b, 0) + (0 if rj else 1)
    en_quad = {}
    for nombre, ns, _ in mod.areas:
        for n in ns:
            en_quad.setdefault(n, set()).add(tuple(round(v, 3) for v in mod.normal_area[nombre]))
    for nombre in sub:
        for q in sub[nombre]:
            for nn in (m.quads[q].i_node.name, m.quads[q].j_node.name, m.quads[q].m_node.name, m.quads[q].n_node.name):
                if nn.startswith("_P"):
                    en_quad.setdefault(nn, set()).add(tuple(round(v, 3) for v in mod.normal_area[nombre]))
    for n in list(mod.nudos) + list(extra.values()):
        t = mod.apoyos.get(n)
        dx = dy = t in ("rotula", "empotrado", "x")
        dz = t in ("rotula", "empotrado", "deslizante")
        rx = ry = rz = t == "empotrado"
        if n not in con_barra:
            normales = en_quad.get(n, set())
            for nx_, ny_ in normales:
                if abs(nx_) > 0.95:
                    rx = True
                elif abs(ny_) > 0.95:
                    ry = True
                else:
                    rx = ry = True
            rz = True if normales else rz
        elif rigidas.get(n, 0) == 0 and n not in en_quad:
            rx = ry = rz = True
        m.def_support(n, dx, dy, dz, rx, ry, rz)

    # ---- cargas ----
    peso_nudo: dict = {}
    partes: dict = {}                                   # desglose del peso (tonf), para evaluar el peso sísmico
    NOMBRE_ROL = {"pilar": "pilares", "viga": "vigas", "techo": "vigas de techo y cerchas", "diagonal": "diagonales", "costanera": "costaneras"}
    for f, a, b, sec in mod.barras:
        _, g = perfiles[sec]
        if mod.roles.get(f) == "enlace":            # enlace rígido entre ejes de barras: no es acero real, sin peso
            continue
        m.add_member_dist_load(f, "FZ", -7.85 * g["A"], -7.85 * g["A"], case="DEAD")
        L = float(np.linalg.norm(np.array(mod.nudos[b]) - np.array(mod.nudos[a])))
        for n in (a, b):
            peso_nudo[n] = peso_nudo.get(n, 0.0) + 7.85 * g["A"] * L / 2
        k_ = "Peso propio del acero: " + NOMBRE_ROL.get(mod.roles.get(f), str(mod.roles.get(f) or "otras barras"))
        partes[k_] = partes.get(k_, 0.0) + 7.85 * g["A"] * L
    for nombre, ns, sec in mod.areas:
        a = mod.secciones_area[sec]
        pts = np.array([mod.nudos[n] for n in ns])
        nrm = np.array([*mod.normal_area[nombre], 0.0])
        u = np.cross(np.array([0, 0, 1.0]), nrm)
        tt, zz = pts @ u, pts[:, 2]
        area = 0.5 * abs(sum(tt[k] * zz[(k + 1) % len(ns)] - tt[(k + 1) % len(ns)] * zz[k] for k in range(len(ns))))
        w = mod.materiales[a["material"]]["gamma"] * a["espesor"] * area / len(ns)
        for n in ns:
            m.add_node_load(n, "FZ", -w, case="DEAD")
            peso_nudo[n] = peso_nudo.get(n, 0.0) + w
        partes["Muros (láminas, peso propio)"] = partes.get("Muros (láminas, peso propio)", 0.0) + w * len(ns)
    pct_lr = max(float(getattr(pc, "pct_lr_sismo", 0.0) or 0.0), 0.0) / 100.0
    carga_dead = {"DEAD": 0.0, "LR": 0.0}
    for f, pat, (fx, fy_, fz) in cargas.barras:
        _, a, b, _ = next(x for x in mod.barras if x[0] == f)
        for d_, v in (("FX", fx), ("FY", fy_), ("FZ", fz)):
            if abs(v) > 1e-12:
                m.add_member_dist_load(f, d_, v, v, case=pat)
        if pat == "DEAD" or (pat == "LR" and pct_lr):
            L = float(np.linalg.norm(np.array(mod.nudos[b]) - np.array(mod.nudos[a])))
            fac_ = 1.0 if pat == "DEAD" else pct_lr
            for n in (a, b):
                peso_nudo[n] = peso_nudo.get(n, 0.0) + fac_ * abs(fz) * L / 2
            carga_dead[pat] += fac_ * abs(fz) * L
    for f, pat, x, (fx, fy_, fz) in cargas.barras_pt:
        _, a, b, _ = next(y for y in mod.barras if y[0] == f)
        for d_, v in (("FX", fx), ("FY", fy_), ("FZ", fz)):
            if abs(v) > 1e-12:
                m.add_member_pt_load(f, d_, v, x, case=pat)
        if pat == "DEAD" or (pat == "LR" and pct_lr):
            L = float(np.linalg.norm(np.array(mod.nudos[b]) - np.array(mod.nudos[a])))
            fac_ = 1.0 if pat == "DEAD" else pct_lr
            peso_nudo[a] = peso_nudo.get(a, 0.0) + fac_ * abs(fz) * (1 - x / L)
            peso_nudo[b] = peso_nudo.get(b, 0.0) + fac_ * abs(fz) * x / L
            carga_dead[pat] += fac_ * abs(fz)
    for n, pat, (fx, fy_, fz) in cargas.nudos:
        for d_, v in (("FX", fx), ("FY", fy_), ("FZ", fz)):
            if abs(v) > 1e-12:
                m.add_node_load(n, d_, v, case=pat)
        if pat == "DEAD" or (pat == "LR" and pct_lr):
            fac_ = 1.0 if pat == "DEAD" else pct_lr
            peso_nudo[n] = peso_nudo.get(n, 0.0) + fac_ * abs(fz)
            carga_dead[pat] += fac_ * abs(fz)
    # cargas permanentes aplicadas (cubierta, cerramientos): según cargas3d; lo que no se identifica, «otras»
    resto = carga_dead["DEAD"]
    for k_, v_ in (cargas.peso_partes or {}).items():
        partes[k_] = partes.get(k_, 0.0) + v_
        resto -= v_
    if resto > 1e-3 * max(carga_dead["DEAD"], 1e-9) and resto > 1e-4:
        partes["Otras cargas permanentes aplicadas"] = resto
    if pct_lr:
        partes[f"{100 * pct_lr:g} % de la sobrecarga de techo Lr (solo masa)"] = carga_dead["LR"]
    estaticos = [n for n, t in cargas.patrones.items() if t != "QUAKE"]
    for n in estaticos:
        m.add_load_combo(n, {n: 1.0})
    paso(5, f"Análisis estático: {len(estaticos)} casos de carga", 60)
    _calc = Analysis._calc_reactions
    Analysis._calc_reactions = lambda *a_, **k_: None
    Analysis._unpartition = _unpartition_rapido
    try:
        m.analyze_linear(check_statics=False)
    except Exception as e:
        if "singular" in str(e).lower() or "unstable" in str(e).lower():
            raise ModeloInestable(_mecanismo(m, mod)) from e
        raise
    finally:
        Analysis._calc_reactions = _calc
    K = _reacciones(m, estaticos)

    # ---- modal: masa concentrada (DX, DY, DZ) ----
    paso(60, "Análisis modal (masa de las cargas permanentes)", 72)
    D1_idx, D2_idx, D2 = Analysis._partition_D(m)
    K11, _, K21, _ = Analysis._partition(m, K, D1_idx, D2_idx)
    diag = np.zeros(len(m.nodes) * 6)
    for n, w in peso_nudo.items():
        i = m.nodes[n].ID * 6
        diag[i] = diag[i + 1] = diag[i + 2] = w / G_ACC
    M11, _, _, _ = Analysis._partition(m, sps.diags(diag).tocsr(), D1_idx, D2_idx)
    infl = {k: np.zeros(len(m.nodes) * 6) for k in "XYZ"}
    for nd in m.nodes.values():
        for k, o in zip("XYZ", (0, 1, 2)):
            infl[k][nd.ID * 6 + o] = 1.0
    r = {k: infl[k][D1_idx] for k in "XYZ"}
    Mr = {k: M11 @ r[k] for k in "XYZ"}
    masa = {k: float(r[k] @ Mr[k]) for k in "XYZ"}
    nmax = min(K11.shape[0] - 2, MODOS_MAX)
    nmod = min(max(int(pc.modos), 6), nmax)
    Kc, Mc = K11.tocsc(), M11.tocsc()
    while True:
        try:
            vals, vecs = sla.eigsh(Kc, k=nmod, M=Mc, sigma=0.0, which="LM")
        except (sla.ArpackError, sla.ArpackNoConvergence, RuntimeError):
            A = np.linalg.solve(Kc.toarray(), Mc.toarray())
            mu, V = np.linalg.eig(A)
            ok = (np.abs(mu.imag) < 1e-9 * max(np.abs(mu).max(), 1e-30)) & (mu.real > 1e-14 * max(np.abs(mu).max(), 1e-30))
            mu, V = mu.real[ok], V.real[:, ok]
            o_ = np.argsort(-mu)[:nmod]
            vals, vecs = 1.0 / mu[o_], V[:, o_]
            nmod = len(vals)
            nmax = min(nmax, nmod)
        o_ = np.argsort(vals)
        vals, vecs = vals[o_], vecs[:, o_]
        mm = np.einsum("ij,ij->j", vecs, np.asarray(M11 @ vecs))
        gam = {k: (vecs.T @ Mr[k]) / mm for k in "XYZ"}
        mef = {k: gam[k] ** 2 * mm for k in "XYZ"}
        part = {k: (mef[k].sum() / masa[k] if masa[k] else 1.0) for k in "XYZ"}
        if (part["X"] >= MASA_OBJETIVO and part["Y"] >= MASA_OBJETIVO) or nmod >= nmax:
            break
        paso(66, f"Análisis modal: {nmod} modos, masa X {100 * part['X']:.0f} %, Y {100 * part['Y']:.0f} %; agregando modos", 72)
        nmod = min(2 * nmod, nmax)
    omegas = np.sqrt(np.maximum(vals, 1e-12))
    periodos = 2 * math.pi / omegas

    # ---- espectro por dirección, corte basal entre Qmín y Qmáx ----
    paso(72, "Espectro NCh433:2026 y corte basal en X e Y", 74)
    sis = sistema_sismico(pc)
    s_suelo = SUELOS_DS61[pc.suelo][0]
    a0g = A0_ZONA[pc.zona]
    peso = masa["X"] * G_ACC
    q_min = pc.importancia_sismo * s_suelo * a0g * peso / 6
    q_max = pc.importancia_sismo * cmax(sis["R"]) * s_suelo * a0g * peso
    dirs = {}
    for k in "XY":
        i_f = int(np.argmax(mef[k]))
        t_est = float(periodos[i_f])
        esp = espectro_ds61(pc, t_est)
        tn, sa = zip(*esp)
        Sa = lambda T, tn=tn, sa=sa: float(np.interp(T, tn, sa)) * G_ACC               # noqa: E731
        q_modo = [float(gam[k][i] * (vecs[:, i] @ Mr[k]) * Sa(periodos[i])) for i in range(nmod)]
        q0 = float(_cqc([np.array([q]) for q in q_modo], list(omegas))[0])
        factor = 1.0
        if 0 < q0 < q_min:
            factor = q_min / q0
        elif q0 > q_max:
            factor = q_max / q0
        r_est = 1 + t_est / (0.10 * SUELOS_DS61[pc.suelo][1] + t_est / sis["R0"])
        dirs[k] = {"T": t_est, "Sa": Sa, "q0": q0, "factor": factor, "R_estrella": r_est, "espectro": esp, "i_fund": i_f}
    # método estático para estructuras de un nivel con diafragma (6.2.3 y 6.2.7): C con el T* de cada dirección
    estatico = bool(pc.un_nivel_diafragma)
    if estatico:
        _, _, tp_s, n_s, _ = SUELOS_DS61[pc.suelo]
        for k in "XY":
            T_ = max(dirs[k]["T"], 1e-6)
            C_ = 2.75 * s_suelo * a0g / sis["R"] * (tp_s / T_) ** n_s
            C_lim = min(max(C_, s_suelo * a0g / 6), cmax(sis["R"]) * s_suelo * a0g)
            dirs[k].update({"metodo": "estático (6.2.7)", "C_formula": C_, "C": C_lim, "C_usado": 0.8 * C_lim,
                            "q0": 0.8 * C_lim * pc.importancia_sismo * peso, "factor": 1.0})
        alto = float(np.ptp([q[2] for q in mod.nudos.values()])) if mod.nudos else 0.0
        if alto > 20.0:
            mod.avisos.append(f"Método estático: la estructura mide {alto:.1f} m de alto; NCh433 6.2.1 lo permite solo hasta "
                              "20 m (y 5 niveles). Usa el análisis modal espectral")
    fv = FACTOR_VERTICAL if pc.sismo_vertical else 0.0                    # sin sismo vertical: EZ = 0 (NCh433 5.8.2)
    Sv = lambda T: fv * max(dirs["X"]["Sa"](T), dirs["Y"]["Sa"](T))                      # noqa: E731
    coef = {k: np.array([dirs[k]["factor"] * gam[k][i] * dirs[k]["Sa"](periodos[i]) / omegas[i] ** 2 for i in range(nmod)]) for k in "XY"}
    coef["Z"] = np.array([gam["Z"][i] * Sv(periodos[i]) / omegas[i] ** 2 for i in range(nmod)])
    aporta = [i for i in range(nmod) if i < pc.modos or any(masa[k] and mef[k][i] / masa[k] > 1e-4 for k in "XYZ")]
    modos_combo = []
    for i in aporta:
        nombre = f"_MODO{i + 1}"
        m.add_load_combo(nombre, {})
        Analysis._store_displacements(m, vecs[:, i].reshape(-1, 1), D2 * 0, D1_idx, D2_idx, m.load_combos[nombre])
        modos_combo.append(nombre)
    om_a = [float(omegas[i]) for i in aporta]
    cx, cy, cz = coef["X"][aporta], coef["Y"][aporta], coef["Z"][aporta]
    d_est = {}
    if estatico:
        # fuerzas estáticas: aceleración horizontal uniforme C·I·g en todas las masas (un nivel: A_k = 1, 6.2.5); su
        # respuesta entra como un «modo» más con coeficiente 1 en su dirección y 0 en las demás (la CQC la deja tal cual)
        for k in "XY":
            f_k = np.asarray(M11 @ r[k]).ravel() * dirs[k]["C_usado"] * pc.importancia_sismo * G_ACC
            d_est[k] = sla.spsolve(K11.tocsc(), f_k).reshape(-1, 1)
            m.add_load_combo(f"_EST{k}", {})
            Analysis._store_displacements(m, d_est[k], D2 * 0, D1_idx, D2_idx, m.load_combos[f"_EST{k}"])
        modos_combo += ["_ESTX", "_ESTY"]
        om_a += [1.0, 1.0]
        cero = np.zeros(len(aporta))
        cx, cy, cz = np.r_[cero, 1.0, 0.0], np.r_[cero, 0.0, 1.0], np.r_[cz, 0.0, 0.0]
    factor_d = {k: max(dirs[k]["factor"], 1.0) / dirs[k]["factor"] for k in "XY"}  # Qmáx no reduce desplazamientos
    # masa vertical que no captan los modos: respuesta estática con Sa(0)
    r_res = r["Z"] - vecs @ gam["Z"]
    f_res = np.asarray(M11 @ r_res).ravel() * Sv(0.0)
    d_res = sla.spsolve(K11.tocsc(), f_res).reshape(-1, 1)
    m.add_load_combo("_RESZ", {})
    Analysis._store_displacements(m, d_res, D2 * 0, D1_idx, D2_idx, m.load_combos["_RESZ"])

    # torsión accidental (6.3.3): × (1 + 0,6·|d|/B) según la distancia en planta al centro de masas, perpendicular al sismo
    xyz = np.array(list(mod.nudos.values()))
    pesos = np.array([peso_nudo.get(n, 0.0) for n in mod.nudos])
    cm = (pesos @ xyz[:, :2] / pesos.sum()) if pesos.sum() > 0 else xyz[:, :2].mean(axis=0)
    Bx, By = float(np.ptp(xyz[:, 0])) or 1.0, float(np.ptp(xyz[:, 1])) or 1.0

    # modal: e = ±0,05·b (6.3.3) → 1 + 0,6·|d|/b; estático de un nivel: e = ±0,10·b (6.2.8) → 1 + 1,2·|d|/b
    c_tor = 1.2 if estatico else 0.6

    def f_tor(pt, k):
        if k == "X":
            return 1 + c_tor * abs(pt[1] - cm[1]) / By
        return 1 + c_tor * abs(pt[0] - cm[0]) / Bx

    independientes = pc.combinacion_direcciones != "100/30"

    def env_e(val, pt):
        """val(combo) → array; pt: punto en planta del elemento. EX, EY (con torsión accidental), EZ y E: direcciones
        independientes (máx(EX, EY), NCh433 5.8.1) o 100/30; con sismo vertical, 100/30 entre horizontal y vertical."""
        resp = [np.asarray(val(c), float) for c in modos_combo]
        ex = _cqc([k * v for k, v in zip(cx, resp)], om_a) * f_tor(pt, "X")
        ey = _cqc([k * v for k, v in zip(cy, resp)], om_a) * f_tor(pt, "Y")
        ez = np.sqrt(_cqc([k * v for k, v in zip(cz, resp)], om_a) ** 2 + np.asarray(val("_RESZ"), float) ** 2)
        if independientes:
            eh = np.maximum(ex, ey)
            return ex, ey, ez, np.maximum(eh + 0.3 * ez, 0.3 * eh + ez)
        return ex, ey, ez, np.maximum.reduce([ex + 0.3 * ey + 0.3 * ez, 0.3 * ex + ey + 0.3 * ez, 0.3 * ex + 0.3 * ey + ez])

    # ---- fuerzas en las barras: N, Vy, Vz, T, My (fuerte), Mz (débil) en n_puntos ----
    sin_cargas = set(modos_combo) | {"_RESZ"}
    t_unit = np.linspace(0.0, 1.0, n_puntos)

    def fuerzas(f, combo):
        mb = m.members[f]
        if combo in sin_cargas:
            fl = np.asarray(mb.f(combo)).ravel()
            return (np.full(n_puntos, fl[0]), np.full(n_puntos, fl[1]), np.full(n_puntos, fl[2]),
                    -fl[4] + (fl[10] + fl[4]) * t_unit, fl[5] + (-fl[11] - fl[5]) * t_unit)
        L = mb.L()
        xs = np.linspace(0, L, n_puntos)
        return (np.array([mb.axial(x, combo) for x in xs]), np.array([mb.shear("Fy", x, combo) for x in xs]),
                np.array([mb.shear("Fz", x, combo) for x in xs]), np.array([mb.moment("My", x, combo) for x in xs]),
                np.array([mb.moment("Mz", x, combo) for x in xs]))
    res_barra = {}
    for k_b, (f, a, b, _) in enumerate(mod.barras):
        if k_b % 10 == 0:
            paso(74 + 16 * k_b / max(len(mod.barras), 1), f"Esfuerzos en las barras ({k_b + 1} de {len(mod.barras)})", 90)
        est = {c: fuerzas(f, c) for c in estaticos}
        cache = {}

        def comp(c, k, f=f):
            if c not in cache:
                cache[c] = fuerzas(f, c)
            return cache[c][k]
        pt = (np.array(mod.nudos[a]) + np.array(mod.nudos[b])) / 2
        E = tuple(env_e(lambda c, k=k: comp(c, k), pt)[3] for k in range(5))
        res_barra[f] = (est, E)

    # ---- diseño de acero AISC 360-16 (flexión biaxial) por elemento de Revit ----
    paso(90, "Diseño de acero AISC 360-16", 94)
    por_elemento = {}
    for f, a, b, sec in mod.barras:
        if mod.roles.get(f) == "enlace":
            continue
        por_elemento.setdefault((mod.origen.get(f), sec), []).append(f)
    acero = []
    for (orig, sec), fs in por_elemento.items():
        p, g = perfiles[sec]
        L = sum(m.members[f].L() for f in fs)
        tramos = [m.members[f].L() for f in fs]
        L_plano = max(tramos)                         # eje fuerte: entre los nudos a los que llegan otros elementos
        lf = mod.l_fuera.get(str(orig))
        if lf == "plano":
            L_fuera = L_plano
        else:
            try:
                L_fuera = min(float(lf), L) if lf not in (None, "", "completo") else L
            except (TypeError, ValueError):
                L_fuera = L
        cap = _capacidades3d(p, g, L_plano, L_fuera, L_fuera, fy)
        rol_e = mod.roles.get(fs[0], "viga")
        # tramos más cortos que el alto del perfil (o 15 cm) son zona de nudo: no gobiernan el diseño de la barra (la
        # fuerza que pasa ahí de un elemento a otro es de la conexión)
        lim_nudo = max(0.15, float(p.d))
        fs_dis = [f for f in fs if m.members[f].L() >= lim_nudo] or fs
        peor = None
        for cn, fac in cargas.combos.items():
            fe = fac.get("E", 0.0)
            for f in fs_dis:
                est, E = res_barra[f]
                tot = [sum(fac.get(c, 0) * est[c][k] for c in estaticos if c in fac) for k in range(5)]
                for s in ((1,), (-1,)) if fe else ((0,),):
                    N = tot[0] + s[0] * fe * E[0]
                    Vy = np.abs(tot[1]) + abs(fe) * E[1]
                    Vz = np.abs(tot[2]) + abs(fe) * E[2]
                    My = np.abs(tot[3]) + abs(fe) * E[3]
                    Mz = np.abs(tot[4]) + abs(fe) * E[4]
                    for k in range(n_puntos):
                        rz = _razon_biaxial(float(N[k]), float(My[k]), float(Mz[k]), float(max(Vy[k], Vz[k])), cap,
                                            Vy=float(Vy[k]), Vz=float(Vz[k]))
                        val = max(rz["interaccion"], rz["corte"])
                        if peor is None or val > peor["razon"]:
                            peor = {"razon": val, "interaccion": rz["interaccion"], "corte": rz["corte"], "combo": cn,
                                    "Pu": float(N[k]), "Mux": float(My[k]), "Muy": float(Mz[k]),
                                    "Vu": float(max(Vy[k], Vz[k])), "Vy": float(Vy[k]), "Vz": float(Vz[k]),
                                    "ecuacion": rz["ecuacion"], "barra": f,
                                    "x": float(k / max(n_puntos - 1, 1) * m.members[f].L()), "L_barra": float(m.members[f].L())}
        notas = list(cap["notas"])
        pu_rel = (peor or {}).get("Pu", 0.0) / cap["phiPn"] if cap["phiPn"] > 0 else 0.0
        if rol_e not in ("pilar", "diagonal") and pu_rel < 0.2:
            notas = [n for n in notas if not (n.startswith("esbeltez") or "en compresión" in n)]
        acero.append({"origen": orig, "seccion": sec, "rol": rol_e, "barras": fs, "L": L, "L_plano": L_plano, "L_fuera": L_fuera,
                      **(peor or {"razon": 0.0}), "phiPn": cap["phiPn"], "phiMnx": cap["phiMn"], "phiMny": cap["phiMny"],
                      "phiVn": cap["phiVn"], "phiVny": cap.get("phiVny"), "KL_r": cap["KL/r"], "notas": notas})
    acero.sort(key=lambda r_: -r_["razon"])

    # ---- muros de madera: corte en su plano en la fila de la base de cada segmento ----
    paso(94, "Verificación de muros de madera", 97)
    asd = {"D+W": {"DEAD": 1.0, "W": 1.0}, "D+E": {"DEAD": 1.0, "E": 1.0}, "D+0,75W+0,75Lr": {"DEAD": 1.0, "W": 0.75, "LR": 0.75},
           "D+0,75E": {"DEAD": 1.0, "E": 0.75}, "0,6D+W": {"DEAD": 0.6, "W": 1.0}, "0,6D+E": {"DEAD": 0.6, "E": 1.0}}
    vientos = [n for n, t in cargas.patrones.items() if t == "WIND"]
    madera = []
    for seg in mod.resumen_muros:
        (ax_, ay_), (ux, uy) = seg["a"], seg["u"]
        x0, x1, H = seg["x0"], seg["x1"], seg["H"]
        cuads = [(nombre, ns) for nombre, ns, sec in mod.areas if sec == seg["seccion"]]
        if not cuads:
            continue

        def tz(n):
            x, y, z = mod.nudos[n]
            return (x - ax_) * ux + (y - ay_) * uy, z
        z_min = min(tz(n)[1] for _, ns in cuads for n in ns)
        fila = [(nombre, ns) for nombre, ns in cuads if min(tz(n)[1] for n in ns) <= z_min + 1e-6]
        t_ = mod.secciones_area[seg["seccion"]]["espesor"]

        def V_fila(combo, comp=2):
            v = 0.0
            for nombre, ns in fila:
                ts = [tz(n)[0] for n in ns]
                vals_ = []
                for q in sub[nombre]:
                    s_ = np.asarray(m.quads[q].membrane(0, 0, True, combo)).ravel()
                    vals_.append(s_[comp])
                v += float(np.mean(vals_)) * t_ * (max(ts) - min(ts))
            return v
        Vest = {c: V_fila(c) for c in ["DEAD", "LR"] + vientos}
        Nest = {c: -V_fila(c, 1) for c in ("DEAD", "LR")}
        pt = (ax_ + ux * (x0 + x1) / 2, ay_ + uy * (x0 + x1) / 2)
        VE = float(env_e(lambda c: np.array([V_fila(c)]), pt)[3][0])
        NEz = float(env_e(lambda c: np.array([V_fila(c, 1)]), pt)[2][0])
        pm = seg.get("parametros", {})
        vn = VN_OSB_9_5_8D.get(int(pm.get("espaciamiento_clavos", 100)), 0.48) * int(pm.get("tableros", 1))
        L = seg["L"]
        peor = None
        peor_t = (0.0, "")
        b_ext = float(pm.get("b_ext", 0.10))
        Lp = max(L - 1.5 * b_ext - 0.1, 0.3)
        for cn, fac in asd.items():
            for w in (vientos if "W" in fac else [None]):
                V = abs(sum(fac.get(c, 0) * Vest[c] for c in ("DEAD", "LR")) + (fac.get("W", 0) * Vest[w] if w else 0.0)) \
                    + fac.get("E", 0) * VE
                cap_ = vn * (1.4 if w else 1.0)
                fu = V / L / cap_
                if peor is None or fu > peor["FU"]:
                    peor = {"FU": fu, "combo": cn + (f" ({w})" if w else ""), "v": V / L, "vn": cap_}
                Ng = max(sum(fac.get(c, 0) * Nest[c] for c in ("DEAD", "LR")) - fac.get("E", 0) * NEz, 0.0)
                T = V * H / Lp - Ng * L / (2 * Lp)
                if T > peor_t[0]:
                    peor_t = (T, cn + (f" ({w})" if w else ""))
        madera.append({"muro": seg["muro"], "x0": x0, "x1": x1, "L": L, "H": H, **peor, "T_anclaje": peor_t[0],
                       "combo_anclaje": peor_t[1]})
    madera.sort(key=lambda r_: -r_["FU"])

    # ---- deformaciones: deriva sísmica y lateral por viento de los pilares; flecha vertical de las vigas ----
    lim = {"viga_total": 240.0, "lateral_viento": 200.0, "deriva_sismo": sis["deriva"], **(limites or {})}
    deform = []
    pil = {}
    for f, a, b, _ in mod.barras:
        if mod.roles.get(f) == "pilar":
            pil.setdefault(mod.origen.get(f), set()).update((a, b))
    for orig, ns in pil.items():
        ns = sorted(ns, key=lambda n: mod.nudos[n][2])
        nb, nt = ns[0], ns[-1]
        Hh = mod.nudos[nt][2] - mod.nudos[nb][2]
        if Hh <= 0.1:
            continue
        for k, attr in (("X", "DX"), ("Y", "DY")):
            dd = lambda c, a=attr: np.array([getattr(m.nodes[nt], a)[c] - getattr(m.nodes[nb], a)[c]])   # noqa: E731
            coefk = cx if k == "X" else cy
            resp = [dd(c) for c in modos_combo]
            de = float(_cqc([kk * v for kk, v in zip(coefk, resp)], om_a)[0]) * f_tor(mod.nudos[nt][:2], k) * factor_d[k]
            deform.append({"elemento": orig, "tipo": f"Pilar (deriva sísmica {k})", "combo": f"E{k} (espectral, CQC)",
                           "delta_mm": de * 1000, "limite_mm": lim["deriva_sismo"] * Hh * 1000,
                           "criterio": f"{lim['deriva_sismo']}·H", "L": Hh, "razon": de / (lim["deriva_sismo"] * Hh)})
            dw = max((abs(float(dd(w)[0] + dd("DEAD")[0])) for w in vientos), default=0.0)
            deform.append({"elemento": orig, "tipo": f"Pilar (lateral por viento {k})", "combo": "D+W",
                           "delta_mm": dw * 1000, "limite_mm": Hh / lim["lateral_viento"] * 1000,
                           "criterio": f"H/{lim['lateral_viento']:g}", "L": Hh, "razon": dw / (Hh / lim["lateral_viento"])})
    vg = {}
    for f, a, b, _ in mod.barras:
        if mod.roles.get(f) in ("viga", "techo"):
            vg.setdefault(mod.origen.get(f), []).append((a, b))
    for orig, segs in vg.items():
        ns = []
        for a, b in segs:
            ns += [a, b]
        ns = list(dict.fromkeys(ns))
        pts = np.array([mod.nudos[n] for n in ns])
        d_ = pts - pts[0]
        eje = d_[np.argmax(np.linalg.norm(d_, axis=1))]
        Lv = float(np.linalg.norm(eje)) or 1.0
        ts = d_ @ (eje / Lv)
        o_ = np.argsort(ts)
        ns = [ns[i] for i in o_]
        ts = ts[o_]
        dz = np.array([m.nodes[n].DZ["DEAD"] + m.nodes[n].DZ["LR"] for n in ns])
        flecha = float(np.max(np.abs(dz - (dz[0] + (dz[-1] - dz[0]) * (ts - ts[0]) / max(ts[-1] - ts[0], 1e-9)))))
        deform.append({"elemento": orig, "tipo": "Viga (vertical)", "combo": "D+Lr", "delta_mm": flecha * 1000,
                       "limite_mm": Lv / lim["viga_total"] * 1000, "criterio": f"L/{lim['viga_total']:g}", "L": Lv,
                       "razon": flecha / (Lv / lim["viga_total"])})
    deform.sort(key=lambda d: -d["razon"])

    # ---- reacciones basales por estado ----
    apoyos = list(mod.apoyos)
    casos = []
    for c in estaticos:
        rx = sum(m.nodes[n].RxnFX[c] for n in apoyos)
        ry = sum(m.nodes[n].RxnFY[c] for n in apoyos)
        rz = sum(m.nodes[n].RxnFZ[c] for n in apoyos)
        casos.append({"caso": c, "tipo": cargas.patrones.get(c), "Rx": rx, "Ry": ry, "Rz": rz})
    for k in "XY":
        casos.append({"caso": f"E{k}", "tipo": "QUAKE", "corte_basal": dirs[k]["q0"] * dirs[k]["factor"],
                      "corte_espectral": dirs[k]["q0"], "factor": dirs[k]["factor"], "T": dirs[k]["T"],
                      "metodo": dirs[k].get("metodo", "modal espectral"), "C": dirs[k].get("C_usado")})
    # reacciones de cada apoyo (cargas de la fundación): estados puros [Rx, Ry, Rz, Mx, My, Mz]; sismo EX y EY por CQC
    # con la torsión accidental del apoyo y el signo del modo fundamental de esa dirección; EZ con la masa faltante
    gl2 = np.asarray(D2_idx).ravel().astype(int)
    pos2 = {int(g_): k for k, g_ in enumerate(gl2)}
    RK = np.asarray(K21 @ vecs[:, aporta])
    if estatico:
        RK = np.hstack([RK, np.asarray(K21 @ d_est["X"]), np.asarray(K21 @ d_est["Y"])])
    Rres = np.asarray(K21 @ d_res).ravel()
    i_dom = {k: aporta.index(dirs[k]["i_fund"]) if dirs[k]["i_fund"] in aporta else 0 for k in "XY"}
    if estatico:
        i_dom = {"X": len(aporta), "Y": len(aporta) + 1}
    i_dz = int(np.argmax(np.abs(cz))) if len(cz) else 0
    apoyos_out = []
    for n_, t_ in mod.apoyos.items():
        nd = m.nodes[n_]
        idx = [pos2.get(nd.ID * 6 + k) for k in range(6)]
        fila = np.array([RK[j, :] if j is not None else np.zeros(RK.shape[1]) for j in idx])      # 6 × modos
        cs = {c: [float(nd.RxnFX[c]), float(nd.RxnFY[c]), float(nd.RxnFZ[c]),
                  float(nd.RxnMX[c]), float(nd.RxnMY[c]), float(nd.RxnMZ[c])] for c in estaticos}
        for k, coefk in (("X", cx), ("Y", cy)):
            modos_ = [coefk[i] * fila[:, i] for i in range(len(modos_combo))]
            v = _cqc(modos_, om_a) * f_tor(mod.nudos[n_][:2], k) if modos_ else np.zeros(6)
            sg = np.sign(modos_[i_dom[k]]) if modos_ else np.ones(6)
            cs[f"E{k}"] = [float(x) for x in v * np.where(sg == 0, 1, sg)]
        modos_z = [cz[i] * fila[:, i] for i in range(len(modos_combo))]
        rres = np.array([Rres[j] if j is not None else 0.0 for j in idx])
        vz = np.sqrt((_cqc(modos_z, om_a) if modos_z else np.zeros(6)) ** 2 + rres ** 2)
        dom = modos_z[i_dz] if modos_z and np.abs(modos_z[i_dz]).sum() > np.abs(rres).sum() else rres
        if pc.sismo_vertical:
            cs["EZ"] = [float(x) for x in vz * np.where(np.sign(dom) == 0, 1, np.sign(dom))]
        pil = next((mod.origen.get(f) for f, a, b, _ in mod.barras if mod.roles.get(f) == "pilar" and n_ in (a, b)), None)
        mur = next((mod.origen.get(a_) for a_, ns, _ in mod.areas if n_ in ns), None)
        apoyos_out.append({"nudo": n_, "xyz": [float(v) for v in mod.nudos[n_]], "tipo": t_, "pilar": pil, "muro": mur,
                           "casos": cs})

    # ---- evaluación del peso sísmico ----
    total_ = float(sum(peso_nudo.values()))
    suma_rz = float(sum(a_["casos"]["DEAD"][2] for a_ in apoyos_out)) if apoyos_out else 0.0
    xy_ = np.array([q[:2] for q in mod.nudos.values()])
    area_pl = float(np.ptp(xy_[:, 0]) * np.ptp(xy_[:, 1])) if len(xy_) else 0.0
    peso_det = {
        "partes": [{"nombre": k_, "tonf": float(v_)} for k_, v_ in sorted(partes.items(), key=lambda kv: -kv[1])],
        "total_cargado": total_, "suma_partes": float(sum(partes.values())),
        "en_apoyos": total_ - peso, "peso_sismico": peso,
        "masa_xyz": {k: float(masa[k] * G_ACC) for k in "XYZ"},
        "suma_reacciones_D": suma_rz, "lr_en_masa": carga_dead["LR"], "pct_lr": 100 * pct_lr,
        "area_planta_m2": area_pl, "kgf_m2": 1000 * peso / area_pl if area_pl else None,
        "nota": "NCh433 5.5.1: peso sísmico = cargas permanentes + un % de la sobrecarga de uso (≥ 25 %, o ≥ 50 % donde es "
                "usual la aglomeración de personas o cosas); la sobrecarga de techo no se suele incluir. La masa de los nudos "
                "de apoyo no participa (no se mueven).",
    }
    chequeos = [("Suma del desglose = peso cargado en el modelo", abs(peso_det["suma_partes"] - total_) <= 0.01 * max(total_, 1e-6) + 1e-4,
                 f"{peso_det['suma_partes']:.3f} y {total_:.3f} tonf"),
                ("Reacciones verticales del caso D = peso permanente", abs(suma_rz - (total_ - carga_dead["LR"])) <= 0.01 * max(total_, 1e-6) + 1e-4,
                 f"ΣRz(D) {suma_rz:.3f} tonf y {total_ - carga_dead['LR']:.3f} tonf"),
                ("Misma masa en X, Y y Z", max(masa.values()) - min(masa.values()) <= 0.01 * max(max(masa.values()), 1e-9),
                 " / ".join(f"{k} {masa[k] * G_ACC:.3f}" for k in "XYZ") + " tonf")]
    peso_det["chequeos"] = [{"texto": t_, "ok": bool(o_), "detalle": d_} for t_, o_, d_ in chequeos]

    # ---- visor 3D ----
    paso(97, "Preparando el visor 3D", 100)
    razon_barra = {}
    for a_ in acero:
        for f in a_["barras"]:
            razon_barra[f] = a_["razon"]
    ver_modos = []
    pX = mef["X"] / masa["X"] if masa["X"] else mef["X"] * 0
    pY = mef["Y"] / masa["Y"] if masa["Y"] else mef["Y"] * 0
    # en el visor: los modos de mayor masa traslacional primero (X o Y), hasta 15
    for i in sorted(aporta, key=lambda i: -max(float(pX[i]), float(pY[i])))[:15]:
        nombre = f"_MODO{i + 1}"
        forma = {n: [round(m.nodes[n].DX[nombre], 5), round(m.nodes[n].DY[nombre], 5), round(m.nodes[n].DZ[nombre], 5)] for n in mod.nudos}
        ver_modos.append({"n": i + 1, "T": float(periodos[i]), "masa_x": float(pX[i]), "masa_y": float(pY[i]), "forma": forma})
    visor = {"nudos": {n: list(p) for n, p in mod.nudos.items()},
             "barras": [[f, a, b, mod.origen.get(f), mod.roles.get(f), sec, razon_barra.get(f)] for f, a, b, sec in mod.barras],
             "quads": [[nombre, ns, mod.origen.get(nombre)] for nombre, ns, _ in mod.areas],
             "apoyos": mod.apoyos, "modos": ver_modos,
             "deformada_D": {n: [m.nodes[n].DX["DEAD"], m.nodes[n].DY["DEAD"], m.nodes[n].DZ["DEAD"]] for n in mod.nudos}}
    madera_fu = {m_["muro"]: max(m_["FU"], 0) for m_ in madera}
    visor["fu_muros"] = madera_fu
    return {
        "version": VERSION_3D, "tipo": "3d", "periodos": [float(x) for x in periodos[:60]],
        "modos_masa": [{"n": i + 1, "T": float(periodos[i]), "masa_x": float(pX[i]), "masa_y": float(pY[i]),
                        "masa_z": float(mef["Z"][i] / masa["Z"]) if masa["Z"] else 0.0} for i in range(nmod)],
        "masa_participante": {k: float(part[k]) for k in "XYZ"}, "n_modos": int(nmod),
        "direcciones": {k: {kk: (v if kk != "Sa" else None) for kk, v in d.items() if kk != "Sa"} for k, d in dirs.items()},
        "q_min": q_min, "q_max": q_max, "peso_sismico": peso, "peso_sismico_detalle": peso_det, "sistema": sis, "centro_masas": [float(cm[0]), float(cm[1])],
        "acero": acero, "madera": madera, "deformaciones": deform, "casos": casos, "combos_lrfd": cargas.combos,
        "patrones": cargas.patrones, "resumen_cargas": cargas.resumen, "avisos": mod.avisos, "sin_apoyo": mod.sin_apoyo,
        "visor": visor, "conteo": {"nudos": len(mod.nudos), "barras": len(mod.barras), "shells": len(mod.areas)},
        "apoyos": apoyos_out, "origen_xy": list(mod.origen_xy),
        "sismo_vertical": bool(pc.sismo_vertical), "combinacion_direcciones": pc.combinacion_direcciones,
        "metodo_sismo": "estático un nivel (6.2.7)" if estatico else "modal espectral", "criterio_sismo": criterio_e(pc),
    }
