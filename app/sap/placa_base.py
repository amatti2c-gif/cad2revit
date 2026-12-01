"""Placas base y pernos de anclaje de los pilares, con las reacciones de los apoyos del análisis (pestaña 6), según la
AISC Design Guide 1, 3.ª edición (Base Connection Design for Steel Structures, 2024), capítulo 4, y ACI 318-19 cap. 17.

Placa (DG1 4.3.1, 4.3.7, 4.3.8, 4.3.11):
- Aplastamiento: fp(max) = φc·0,85 f'c √(A2/A1) ≤ φc·1,7 f'c, φc = 0,65 (ec. 4-2, 4-3a).
- Solo compresión: l = máx(m, n, λn'), tmin = l √(2Pu / (0,9 Fy B N)) (4-10 a 4-15a); λn' solo en perfiles I;
  HSS rectangular con 0,95 d y 0,95 b, tubo circular con 0,8 D.
- Compresión y flexión: e = M/P, ecrit = N/2 − P/(2 qmax) (4-40). Con momento grande el hormigón está en fp(max) por
  hipótesis; la razón de aplastamiento es la de la condición 4-59 (4-66 con tracción): 2P(e ± f)/qmax ÷ (f + N/2)². Momento chico: Y = N − 2e, fp = P/(B Y) (4-42, 4-44).
  Momento grande: Y de la ec. 4-58, T = qmax Y − P (4-55); si no hay solución real (4-59) la placa es chica.
  Espesor en la interfaz de aplastamiento: tp = 1,49 l √(fp/Fy) si Y ≥ l, o 2,11 √(fp Y (l − Y/2)/Fy) (4-51a, 4-52a),
  con l = máx(m, n); en la interfaz traccionada: tp = 2,11 √(Tu x/(B Fy)), x = f − d/2 + tf/2 (4-61, 4-62a).
- Tracción y flexión (4.3.8): e > f → con compresión (4-63 a 4-66); e ≤ f → fuerza de cada perno ri = P/n + P e yi/Σyi²
  (4-67, en las dos direcciones).
- Flexión biaxial: (Mx/Mcx)² + (My/Mcy)² ≤ 1 (4-69), con Mcx y Mcy las resistencias a flexión en cada dirección para
  esa carga axial (buscadas con las mismas verificaciones).
Pernos (DG1 4.3.2, 4.3.3 y ACI 318-19 cap. 17):
- Acero: φNsa = 0,75 Ase futa (4-23, tabla 4-1), φVsa = 0,65·0,6 Ase futa (× 0,8 con mortero, ACI 17.7.1.2.1).
- Extracción con tuerca hexagonal pesada: φNpn = 0,70 ψc,P 8 Abrg f'c (4-25, tabla 4-2).
- Arranque del hormigón en tracción del grupo con los bordes del pedestal (ACI 17.6.2, h'ef con 3 o más bordes
  cercanos), desprendimiento lateral si hef > 2,5 ca1 (17.6.4), arranque por corte hacia el borde (17.7.2), pryout
  (17.7.3) e interacción (17.8). Con sismo, las resistencias del hormigón en tracción × 0,75 (17.10.5.4).
- Corte: por defecto lo toman solo los pernos más cercanos al borde en la dirección de la fuerza (DG1 4.3.3, por las
  holguras de las perforaciones); con golillas soldadas, todos. El roce es opcional: φ μ Pu, μ = 0,4, φ = 0,65, con
  φVn ≤ mín(φ 0,2 f'c Ac, φ 5,5 MPa Ac), φ = 0,75 (4-30); en algunos casos sísmicos no se permite.

Disposición (DG1 4.5.3, tabla 4-3): perforación y golilla según el diámetro del perno; perno a la cara del pilar con
holgura para la golilla y la soldadura; perno al borde de la placa con 2 in (50 mm) libres desde el borde de la
perforación. La placa debe caber en el pedestal o fundación donde apoya el pilar (50 mm libres a cada lado, para la
tolerancia de montaje) y el anclaje dentro de su alto (hef + 75 mm de recubrimiento). Se recomienda 6 da del perno al
borde del hormigón (ACI 17.9.2, pernos con torque).

Unidades internas: N, mm, MPa. Las reacciones vienen en tonf y tonf·m (como el análisis)."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

TONF = 9806.65                                       # N
IN2 = 645.16                                         # mm² por in²
# DG1 tabla 4-1 (área de tracción) y tabla 4-2 (área de apoyo de la tuerca hexagonal pesada)
PERNOS = {                                           # nombre: (diámetro mm, Ase mm², Abrg mm²)
    "3/8\"": (9.5, 0.0775 * IN2, None), "1/2\"": (12.7, 0.142 * IN2, None),
    "5/8\"": (15.9, 0.226 * IN2, 0.671 * IN2), "3/4\"": (19.1, 0.334 * IN2, 0.911 * IN2),
    "7/8\"": (22.2, 0.462 * IN2, 1.19 * IN2), "1\"": (25.4, 0.606 * IN2, 1.50 * IN2),
    "1 1/8\"": (28.6, 0.763 * IN2, 1.85 * IN2), "1 1/4\"": (31.8, 0.969 * IN2, 2.24 * IN2),
    "1 1/2\"": (38.1, 1.41 * IN2, 3.12 * IN2), "1 3/4\"": (44.5, 1.90 * IN2, 4.14 * IN2),
    "2\"": (50.8, 2.50 * IN2, 5.32 * IN2),
    "M10": (10.0, 58.0, None), "M12": (12.0, 84.3, None), "M16": (16.0, 157.0, None), "M20": (20.0, 245.0, None), "M22": (22.0, 303.0, None), "M24": (24.0, 353.0, None),
    "M27": (27.0, 459.0, None), "M30": (30.0, 561.0, None),
}
# DG1 tabla 4-3 (AISC Manual tabla 14-2): perforación de la placa, ancho y espesor mínimos de la golilla (mm), F1554 Gr.36
IN = 25.4
TABLA_43 = {
    # 3/8" y 1/2" no están en la tabla 4-3 (empieza en 3/4"): perforación d + 5/16" y golilla de 1 1/2" × 1/4"
    9.5: (0.6875 * IN, 1.5 * IN, 0.25 * IN), 12.7: (0.8125 * IN, 1.5 * IN, 0.25 * IN),
    15.9: (1.1875 * IN, 2.0 * IN, 0.25 * IN), 19.1: (1.3125 * IN, 2.0 * IN, 0.25 * IN),
    22.2: (1.5625 * IN, 2.5 * IN, 0.3125 * IN), 25.4: (1.8125 * IN, 3.0 * IN, 0.375 * IN),
    28.6: (1.9375 * IN, 3.0 * IN, 0.5 * IN), 31.8: (2.0625 * IN, 3.5 * IN, 0.5 * IN),
    38.1: (2.3125 * IN, 4.0 * IN, 0.5 * IN), 44.5: (2.75 * IN, 4.5 * IN, 0.625 * IN),
    50.8: (3.25 * IN, 5.0 * IN, 0.75 * IN),
}
BORDE_APOYO = 50.0                                   # mm libres de la placa al borde del pedestal (tolerancia de montaje)
RECUB_ANCLAJE = 75.0                                 # mm de hormigón bajo la cabeza del perno


def perforacion(da: float) -> dict:
    """Perforación y golilla de la tabla 4-3 (el perno métrico toma la fila del diámetro en pulgadas igual o mayor)."""
    k = min((x for x in TABLA_43 if x >= da - 0.3), default=max(TABLA_43))
    h, w, t = TABLA_43[k]
    return {"hueco": round(h, 1), "golilla": round(w, 1), "golilla_t": round(t, 1)}


ORDEN_AUTO = ["3/4\"", "7/8\"", "1\"", "1 1/8\"", "1 1/4\"", "1 1/2\"", "1 3/4\"", "2\""]   # 3/4" mínimo (DG1 4.2, OSHA)
GRADOS = {                                           # fya, futa (MPa)
    "ASTM F1554 Gr.36": (248.0, 400.0), "ASTM F1554 Gr.55": (380.0, 517.0), "ASTM F1554 Gr.105": (724.0, 862.0),
    "A630-420H (barra con hilo)": (420.0, 630.0),
}
ESPESORES = [10, 12, 15, 16, 18, 20, 22, 25, 28, 30, 32, 35, 38, 40, 45, 50, 55, 60, 65, 70]
HEF_AUTO = [150, 200, 250, 300, 350, 400, 450, 500, 600]
PHI_C = 0.65


@dataclass
class ParametrosPlaca:
    fc: float = 25.0                  # MPa (G25)
    agrietado: bool = True            # hormigón agrietado (ψc = 1,0)
    fy_placa: float = 250.0           # MPa (A36; A270ES: 270)
    n_pernos: int = 4                 # 2, 4, 6 u 8 (DG1/OSHA: mínimo 4)
    diametro: str = "auto"
    grado: str = "ASTM F1554 Gr.36"
    hef: float = 0.0                  # mm; 0 = automático
    N: float = 0.0                    # mm, largo de la placa (en el alto del perfil); 0 = automático
    B: float = 0.0                    # mm, ancho de la placa; 0 = automático
    t: float = 0.0                    # mm; 0 = automático
    borde_perno: float = 0.0          # mm del centro del perno al borde de la placa; 0 = automático (≥ 1,75 d, 40 mm)
    mortero: float = 25.0             # mm (0 = sin mortero)
    pedestal_x: float = 0.0           # mm, hormigón bajo la placa en x (si el pilar no tiene fundación); 0 = placa + 300
    pedestal_y: float = 0.0
    pedestal_alto: float = 600.0      # mm, alto del hormigón (ψh del corte y largo máximo del anclaje)
    roce: bool = False                # roce placa-hormigón (DG1 4-30); no se permite en algunos casos sísmicos
    corte_todos: bool = False         # todos los pernos toman corte (golillas soldadas); si no, solo los del borde
    sismo_075: bool = True            # ACI 17.10.5.4


# ------------------------------------------------------------------------------------------- geometría
def dims_columna(sec: dict | None) -> dict:
    """Medidas del pilar en mm desde la sección del análisis (m): forma, d (alto), bf (ancho), tf."""
    sec = sec or {}
    forma = sec.get("forma") or "Box"
    d = float(sec.get("d") or 0.15) * 1000
    bf = float(sec.get("bf") or sec.get("d") or 0.15) * 1000
    tf = float(sec.get("tf") or sec.get("t") or 0.006) * 1000
    return {"forma": forma, "d": d, "bf": bf if forma != "Pipe" else d, "tf": tf}


def geometria(col: dict, par: ParametrosPlaca, da: float) -> dict:
    """Placa, pernos (posiciones respecto al centro; x en el largo N, en el alto del perfil) y pedestal.
    Automático (DG1 4.5.3): perno al borde de la placa = media perforación + 50 mm libres; perno a la cara del pilar =
    media golilla + 10 mm de soldadura y holgura (al menos 1,5 da + 10 mm para la llave)."""
    pf = perforacion(da)
    e_b = par.borde_perno or math.ceil(max(pf["hueco"] / 2 + 50.0, 1.75 * da) / 5) * 5
    c_col = math.ceil(max(pf["golilla"] / 2 + 10.0, 1.5 * da + 10, 40.0) / 5) * 5
    n = par.n_pernos if par.n_pernos in (2, 4, 6, 8) else 4
    N = par.N or math.ceil((col["d"] + 2 * (c_col + e_b)) / 10) * 10
    if n == 2:
        B = par.B or math.ceil(max(col["bf"] + 50, 2 * e_b + 2 * da) / 10) * 10
    else:
        B = par.B or math.ceil((col["bf"] + 2 * (c_col + e_b)) / 10) * 10
    sx, sy = N - 2 * e_b, B - 2 * e_b
    if n == 2:
        pernos = [(-sx / 2, 0.0), (sx / 2, 0.0)]
    elif n == 4:
        pernos = [(x, y) for x in (-sx / 2, sx / 2) for y in (-sy / 2, sy / 2)]
    elif n == 6:
        pernos = [(x, y) for x in (-sx / 2, sx / 2) for y in (-sy / 2, 0.0, sy / 2)]
    else:
        pernos = [(x, y) for x in (-sx / 2, sx / 2) for y in (-sy / 2, sy / 2)] + \
                 [(-sx / 2, 0.0), (sx / 2, 0.0), (0.0, -sy / 2), (0.0, sy / 2)]
    Px = max(par.pedestal_x or N + 300, 1.0)
    Py = max(par.pedestal_y or B + 300, 1.0)
    N_min = math.ceil((col["d"] + 2 * (c_col + e_b)) / 10) * 10
    B_min = math.ceil(((col["bf"] + 2 * (c_col + e_b)) if n != 2 else max(col["bf"] + 50, 2 * e_b + 2 * da)) / 10) * 10
    # Px, Py: hormigón para el cálculo (al menos la placa); Px_apoyo, Py_apoyo: el real, para ver si la placa cabe
    return {"N": N, "B": B, "e_b": e_b, "c_col": c_col, "sx": sx, "sy": sy, "pernos": pernos, "Px": max(Px, N),
            "Py": max(Py, B), "Px_apoyo": Px, "Py_apoyo": Py, "n": n,
            **pf, "N_min": N_min, "B_min": B_min,
            "N_max": max(Px - 2 * BORDE_APOYO, 0.0), "B_max": max(Py - 2 * BORDE_APOYO, 0.0),
            "borde_placa": min((Px - N) / 2, (Py - B) / 2),
            "borde_pernos": min(min(p[0] + Px / 2, Px / 2 - p[0], p[1] + Py / 2, Py / 2 - p[1]) for p in pernos)}


def hef_maximo(par: ParametrosPlaca) -> float:
    return max(par.pedestal_alto - RECUB_ANCLAJE, 0.0)


def predimensionar(col: dict, par: ParametrosPlaca) -> dict:
    """Placa y disposición de pernos sin cargas (para los esquemas): con diámetro automático parte en 3/4"; con hef
    automático, el menor de la serie que cabe en el alto del hormigón."""
    da_nombre = par.diametro if par.diametro in PERNOS else ORDEN_AUTO[0]
    da = PERNOS[da_nombre][0]
    g = geometria(col, par, da)
    h_max = hef_maximo(par)
    hef = par.hef or next((h for h in HEF_AUTO if h <= h_max), HEF_AUTO[0])
    avisos = []
    if g["N"] > g["N_max"] + 1e-6 or g["B"] > g["B_max"] + 1e-6:
        avisos.append(f"La placa {g['N']:.0f} × {g['B']:.0f} mm no cabe en el hormigón {g['Px_apoyo']:.0f} × {g['Py_apoyo']:.0f} mm con "
                      f"{BORDE_APOYO:.0f} mm libres a cada lado (máximo {g['N_max']:.0f} × {g['B_max']:.0f}): agranda el pedestal "
                      "o usa un pilar o pernos más chicos.")
    if g["borde_pernos"] < 6 * da:
        avisos.append(f"Pernos a {g['borde_pernos']:.0f} mm del borde del hormigón: se recomienda ≥ 6 da = {6 * da:.0f} mm "
                      "(ACI 17.9.2) y reduce el arranque del hormigón.")
    if hef + RECUB_ANCLAJE > par.pedestal_alto + 1e-6:
        avisos.append(f"El anclaje hef = {hef:.0f} mm no cabe en el alto del hormigón ({par.pedestal_alto:.0f} mm, con "
                      f"{RECUB_ANCLAJE:.0f} mm de recubrimiento): máximo {h_max:.0f} mm.")
    return {"geometria": {**g, "da": da, "perno": da_nombre, "hef": hef, "hef_max": h_max, "mortero": par.mortero,
                          "alto": par.pedestal_alto, "t": par.t or None}, "columna_mm": col, "avisos": avisos}


# ------------------------------------------------------------------------------------------- hormigón de los pernos
def arranque_traccion(pts, hef, fc, Px, Py, agrietado=True) -> tuple[float, float]:
    """Ncbg (N) del grupo de pernos pts en tracción (ACI 17.6.2), con h'ef si hay 3 o más bordes a menos de 1,5 hef."""
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    bordes = [min(xs) + Px / 2, Px / 2 - max(xs), min(ys) + Py / 2, Py / 2 - max(ys)]
    ca_min = min(bordes)
    h = hef
    if sum(1 for c in bordes if c < 1.5 * hef) >= 3:
        s_max = max(max(xs) - min(xs), max(ys) - min(ys))
        h = min(hef, max(max(bordes) / 1.5, s_max / 3))
    h = max(h, 1.0)
    x0, x1 = max(min(xs) - 1.5 * h, -Px / 2), min(max(xs) + 1.5 * h, Px / 2)
    y0, y1 = max(min(ys) - 1.5 * h, -Py / 2), min(max(ys) + 1.5 * h, Py / 2)
    ANc = max(x1 - x0, 0) * max(y1 - y0, 0)
    ANco = 9 * h * h
    Nb = 10 * math.sqrt(fc) * h ** 1.5
    if 280 <= h <= 635:                                       # ACI 17.6.2.2.3 (permitido para pernos con cabeza)
        Nb = max(Nb, 3.9 * math.sqrt(fc) * h ** (5 / 3))
    psi_ed = 1.0 if ca_min >= 1.5 * h else 0.7 + 0.3 * ca_min / (1.5 * h)
    psi_c = 1.0 if agrietado else 1.25
    return min(ANc / ANco, len(pts)) * psi_ed * psi_c * Nb, h


def arranque_corte(pts, da, hef, fc, Px, Py, alto, direccion: str) -> tuple[float, int]:
    """Vcbg (N) hacia el borde en la dirección del corte (ACI 17.7.2) con la fila de pernos más cercana a ese borde;
    devuelve también cuántos pernos tiene esa fila."""
    k = 0 if direccion == "x" else 1
    c_fila = max(p[k] for p in pts)
    fila = [p for p in pts if abs(p[k] - c_fila) < 1]
    L_dir, L_perp = (Px, Py) if k == 0 else (Py, Px)
    ca1 = max(L_dir / 2 - c_fila, 1.0)
    perp = [p[1 - k] for p in fila]
    ca2 = min(min(perp) + L_perp / 2, L_perp / 2 - max(perp))
    ancho = max(min(max(perp) + 1.5 * ca1, L_perp / 2) - max(min(perp) - 1.5 * ca1, -L_perp / 2), 0)
    ha = max(alto, 1.0)
    AVc = ancho * min(1.5 * ca1, ha)
    AVco = 4.5 * ca1 * ca1
    le = min(hef, 8 * da)
    Vb = min(0.6 * (le / da) ** 0.2 * math.sqrt(da) * math.sqrt(fc) * ca1 ** 1.5, 3.7 * math.sqrt(fc) * ca1 ** 1.5)
    psi_ed = 1.0 if ca2 >= 1.5 * ca1 else 0.7 + 0.3 * ca2 / (1.5 * ca1)
    psi_h = max(1.0, math.sqrt(1.5 * ca1 / ha))
    return AVc / AVco * psi_ed * psi_h * Vb, len(fila)


def _abrg(da: float, tabla: float | None) -> float:
    """Área de apoyo de la tuerca hexagonal pesada (DG1 tabla 4-2; fuera de la tabla: entre caras F = 1,5 d + 1/8"
    (3,2 mm), ASTM A563, que reproduce la tabla)."""
    if tabla:
        return tabla
    F = 1.5 * da + 3.2
    return 0.866 * F * F - math.pi * da * da / 4


# ------------------------------------------------------------------------------------------- placa en una dirección
def _direccion(P, M, L, W, f, fp_max, l_cant, x_t, Fy):
    """DG1 4.3.7 / 4.3.8 en una dirección. P compresión (+) o tracción (−), M ≥ 0, L largo en la dirección del momento,
    W el otro, f distancia del centro a la línea de pernos traccionados, l_cant voladizo de aplastamiento (máx(m, n)),
    x_t brazo de los pernos a la cara del perfil. Devuelve dict: aplastamiento (razón), T (tracción de la línea de
    pernos; None = reparto elástico 4-67), t (espesor requerido), placa_chica, caso."""
    qmax = fp_max * W
    if P > 0:
        e = M / P
        ecrit = L / 2 - P / (2 * qmax)
        if e <= ecrit:                                             # momento chico (4-42, 4-44)
            Y = L - 2 * e
            fp = P / (W * Y)
            T, caso = 0.0, "momento chico" if M > 0 else "compresión"
        else:                                                      # momento grande (4-58, 4-55)
            disc = (f + L / 2) ** 2 - 2 * P * (e + f) / qmax
            if disc < 0:
                return {"aplastamiento": 9.9, "T": P * (e + f) / max(f + L / 2, 1.0), "t": 0.0, "placa_chica": True,
                        "caso": "placa insuficiente (ec. 4-59)"}
            Y = (f + L / 2) - math.sqrt(disc)
            T = qmax * Y - P
            fp, caso = fp_max, "momento grande"
            # con momento grande el hormigón trabaja a fp(max) por hipótesis: la razón es la de la ec. 4-59
            # (2 P (e + f) / qmax respecto de (f + N/2)²), que llega a 1 cuando la placa ya no alcanza
            razon_ap = 2 * P * (e + f) / qmax / (f + L / 2) ** 2
        t_c = 1.49 * l_cant * math.sqrt(fp / Fy) if Y >= l_cant else 2.11 * math.sqrt(max(fp * Y * (l_cant - Y / 2), 0) / Fy)
        t_t = 2.11 * math.sqrt(T * x_t / (W * Fy)) if T > 0 and x_t > 0 else 0.0
        return {"aplastamiento": razon_ap if caso == "momento grande" else fp / fp_max, "T": T, "t": max(t_c, t_t),
                "placa_chica": False, "caso": caso}
    Pt = -P                                                        # tracción
    if Pt <= 0 and M <= 0:
        return {"aplastamiento": 0.0, "T": 0.0, "t": 0.0, "placa_chica": False, "caso": "sin carga"}
    e = M / Pt if Pt > 0 else float("inf")
    if e > f:                                                      # tracción y momento con compresión (4-63 a 4-66)
        disc = (f + L / 2) ** 2 - (2 * Pt * (e - f) / qmax if Pt > 0 else 2 * M / qmax)
        if disc < 0:
            return {"aplastamiento": 9.9, "T": Pt + M / max(f, 1.0), "t": 0.0, "placa_chica": True,
                    "caso": "placa insuficiente (ec. 4-66)"}
        Y = (f + L / 2) - math.sqrt(disc)
        T = Pt + qmax * Y
        t_c = 1.49 * l_cant * math.sqrt(fp_max / Fy) if Y >= l_cant else 2.11 * math.sqrt(max(fp_max * Y * (l_cant - Y / 2), 0) / Fy)
        t_t = 2.11 * math.sqrt(T * x_t / (W * Fy)) if x_t > 0 else 0.0
        razon_ap = (2 * Pt * (e - f) / qmax if Pt > 0 else 2 * M / qmax) / (f + L / 2) ** 2     # ec. 4-66
        return {"aplastamiento": razon_ap, "T": T, "t": max(t_c, t_t), "placa_chica": False, "caso": "tracción y momento grande"}
    return {"aplastamiento": 0.0, "T": None, "t": 0.0, "placa_chica": False, "caso": "tracción"}  # e ≤ f: 4-67


# ------------------------------------------------------------------------------------------- conexión
class _Conexion:
    """Geometría y resistencias de una placa con sus pernos (independientes de la combinación)."""

    def __init__(self, col: dict, par: ParametrosPlaca, da_nombre: str, hef: float):
        self.par, self.col, self.hef, self.da_nombre = par, col, hef, da_nombre
        da, Ase, abrg_t = PERNOS[da_nombre]
        self.da = da
        fya, futa = GRADOS.get(par.grado, GRADOS["ASTM F1554 Gr.36"])
        futa = min(futa, 1.9 * fya, 860.0)
        self.g = g = geometria(col, par, da)
        self.N, self.B, self.n, self.pts = g["N"], g["B"], g["n"], g["pernos"]
        self.A1 = self.N * self.B
        A2 = max(g["Px"] * g["Py"], self.A1)
        self.fp_max = PHI_C * min(0.85 * par.fc * math.sqrt(min(A2 / self.A1, 4.0)), 1.7 * par.fc)
        forma = col["forma"]
        k_d = 0.8 if forma == "Pipe" else 0.95
        k_b = 0.8 if forma in ("I", "Pipe") else 0.95
        self.m = (self.N - k_d * col["d"]) / 2
        self.nn = (self.B - k_b * col["bf"]) / 2
        self.l = max(self.m, self.nn)
        self.f_x = g["sx"] / 2
        self.f_y = g["sy"] / 2 if self.n != 2 else 0.0
        self.x_tx = self.f_x - col["d"] / 2 + (col["tf"] / 2 if forma == "I" else 0)
        self.x_ty = self.f_y - col["bf"] / 2
        self.phiNsa = 0.75 * Ase * futa
        self.phiVsa = 0.65 * 0.6 * Ase * futa * (0.8 if par.mortero > 0 else 1.0)
        self.Abrg = _abrg(da, abrg_t)
        self.phiNpn = 0.70 * (1.0 if par.agrietado else 1.4) * 8 * self.Abrg * par.fc
        Ncb_todos, self.h_usado = arranque_traccion(self.pts, hef, par.fc, g["Px"], g["Py"], par.agrietado)
        self.phiNcb_todos = 0.70 * Ncb_todos
        self.phiVcp = 0.70 * (1.0 if hef < 65 else 2.0) * Ncb_todos
        self.vcb = {d_: arranque_corte(self.pts, da, hef, par.fc, g["Px"], g["Py"], par.pedestal_alto, d_) for d_ in ("x", "y")}
        # desprendimiento lateral (ACI 17.6.4) si hef > 2,5 ca1; grupo de dos pernos por borde (17.6.4.2)
        ca1 = min(min(p[0] + g["Px"] / 2, g["Px"] / 2 - p[0], p[1] + g["Py"] / 2, g["Py"] / 2 - p[1]) for p in self.pts)
        self.ca1_min = ca1
        if hef > 2.5 * ca1:
            Nsb = 13 * ca1 * math.sqrt(self.Abrg) * math.sqrt(par.fc)
            s = min(g["sx"], g["sy"]) if self.n > 2 else g["sx"]
            self.phiNsb = 0.70 * Nsb * ((1 + s / (6 * ca1)) / 2 if s < 6 * ca1 else 1.0)   # por perno
        else:
            self.phiNsb = None

    def fuerzas_pernos(self, P, Mx, My):
        """Tracción de cada perno (N). Con compresión: DG1 4.3.7 en cada dirección (la tracción de la línea se reparte
        entre sus pernos). Con tracción y e ≤ f: reparto elástico 4-67 en las dos direcciones."""
        pts, n = self.pts, self.n
        rx = _direccion(P, abs(My), self.N, self.B, self.f_x, self.fp_max, self.l, self.x_tx, self.par.fy_placa)
        ry = _direccion(P, abs(Mx), self.B, self.N, self.f_y if n != 2 else max(self.f_x, 1.0), self.fp_max, self.l,
                        self.x_ty, self.par.fy_placa) if (n != 2 or Mx) else \
            {"aplastamiento": 0.0, "T": 0.0, "t": 0.0, "placa_chica": False, "caso": "-"}
        T = [0.0] * n
        if rx["T"] is None or ry["T"] is None:                     # tracción con e ≤ f: 4-67 (biaxial)
            Sx = sum(p[0] ** 2 for p in pts) or 1.0
            Sy = sum(p[1] ** 2 for p in pts) or 1.0
            T = [max(-P / n + abs(My) * p[0] / Sx + abs(Mx) * p[1] / Sy, 0.0) for p in pts]
        else:
            lado_x = [i for i, p in enumerate(pts) if p[0] > 0.1]
            lado_y = [i for i, p in enumerate(pts) if p[1] > 0.1]
            for i in lado_x:
                T[i] += rx["T"] / max(len(lado_x), 1)
            for i in lado_y:
                T[i] += ry["T"] / max(len(lado_y), 1)
        return T, rx, ry

    def evaluar(self, P, Vx, Vy, Mx, My, sismo):
        """Razones demanda/capacidad de una combinación (P compresión +; N, N·mm)."""
        par = self.par
        T, rx, ry = self.fuerzas_pernos(P, Mx, My)
        r = {"aplastamiento": max(rx["aplastamiento"], ry["aplastamiento"])}
        t_req = max(rx["t"], ry["t"])
        if P > 0 and not Mx and not My:                            # solo compresión (4-10 a 4-15a)
            Pp = self.fp_max * self.A1
            l_ = max(self.m, self.nn)
            if self.col["forma"] == "I":
                X = min((4 * self.col["d"] * self.col["bf"] / (self.col["d"] + self.col["bf"]) ** 2) * P / Pp, 1.0)
                lam = min(2 * math.sqrt(X) / (1 + math.sqrt(max(1 - X, 0))), 1.0) if X > 0 else 0.0
                l_ = max(l_, lam * math.sqrt(self.col["d"] * self.col["bf"]) / 4)
            t_req = l_ * math.sqrt(2 * P / (0.9 * par.fy_placa * self.B * self.N))
            r["aplastamiento"] = P / Pp
        # tracción sin aplastamiento (levantamiento): cada perno flecta la placa hasta la cara del perfil; ancho
        # efectivo con reparto a 45° desde el perno (DG1 4.3.2 paso 4)
        if P <= 0 and max(T) > 0 and (rx["T"] is None or ry["T"] is None):
            x_ = max(min(self.x_tx, self.x_ty if self.n != 2 else self.x_tx), 1.0)
            b_eff = min(2 * x_, self.B if self.n == 2 else min(self.B, self.N) / 2)
            t_req = max(t_req, 2.11 * math.sqrt(max(T) * x_ / (max(b_eff, 1.0) * par.fy_placa)))
        r["placa_chica"] = rx["placa_chica"] or ry["placa_chica"]
        f_s = 0.75 if (sismo and par.sismo_075) else 1.0
        Tmax = max(T)
        trac = [p for p, t in zip(self.pts, T) if t > 1e-6]
        r["traccion_acero"] = Tmax / self.phiNsa
        if trac:
            Ncb, _ = arranque_traccion(trac, self.hef, par.fc, self.g["Px"], self.g["Py"], par.agrietado)
            r["arranque_traccion"] = sum(T) / (0.70 * f_s * Ncb)
        else:
            r["arranque_traccion"] = 0.0
        r["extraccion"] = Tmax / (f_s * self.phiNpn)
        if self.phiNsb:
            r["desprendimiento_lateral"] = Tmax / (f_s * self.phiNsb)
        # corte: menos el roce (DG1 4-30); lo toman los pernos del borde (o todos con golillas soldadas)
        V = math.hypot(Vx, Vy)
        if par.roce and P > 0:
            V = max(V - min(0.65 * 0.4 * P, 0.75 * min(0.2 * par.fc, 5.5) * self.A1), 0.0)
        n_fila = min(self.vcb["x"][1], self.vcb["y"][1]) if self.n > 2 else 1
        n_v = self.n if par.corte_todos else max(n_fila, 1)
        r["corte_acero"] = V / n_v / self.phiVsa
        if V > 0 and math.hypot(Vx, Vy) > 0:
            cx, cy = abs(Vx) / math.hypot(Vx, Vy), abs(Vy) / math.hypot(Vx, Vy)
            r["arranque_corte"] = max(V * cx / (0.70 * self.vcb["x"][0]), V * cy / (0.70 * self.vcb["y"][0]))
        else:
            r["arranque_corte"] = 0.0
        r["pryout"] = V / self.phiVcp if self.phiVcp > 0 else 0.0
        rN = max(r["traccion_acero"], r["arranque_traccion"], r["extraccion"], r.get("desprendimiento_lateral", 0.0))
        rV = max(r["corte_acero"], r["arranque_corte"], r["pryout"])
        r["interaccion"] = rV if rN <= 0.2 else rN if rV <= 0.2 else (rN + rV) / 1.2
        rV2 = max(r["corte_acero"], r["pryout"])
        r["_interaccion_pernos"] = rV2 if rN <= 0.2 else rN if rV2 <= 0.2 else (rN + rV2) / 1.2
        r["_t_req"] = t_req
        r["_caso"] = rx["caso"] if abs(My) >= abs(Mx) else ry["caso"]
        r["_T"] = Tmax
        r["_V_perno"] = V / n_v
        return r

    def resistencia_momento(self, P, Vx, Vy, sismo, direccion, t_placa):
        """Mc (N·mm) en una dirección para esta carga axial: el mayor momento con la placa (aplastamiento y espesor
        disponible) y los pernos en tracción cumpliendo (bisección). Para la interacción biaxial 4-69."""
        def ok(M):
            r = self.evaluar(P, Vx, Vy, M if direccion == "y" else 0.0, M if direccion == "x" else 0.0, sismo)
            if r["placa_chica"] or r["_t_req"] > t_placa + 1e-6:
                return False
            return max(r["aplastamiento"], r["traccion_acero"], r["arranque_traccion"], r["extraccion"],
                       r.get("desprendimiento_lateral", 0.0)) <= 1.0
        if not ok(0.0):
            return 0.0
        hi = max(abs(P), TONF) * max(self.N, self.B)
        while ok(hi) and hi < 1e13:
            hi *= 2
        lo = 0.0
        for _ in range(40):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if ok(mid) else (lo, mid)
        return lo


# ------------------------------------------------------------------------------------------- diseño de un apoyo
ETIQUETAS = {
    "aplastamiento": "Aplastamiento del hormigón (DG1 4.3.1, 4.3.7)",
    "espesor": "Espesor de la placa (DG1 4-15a, 4-51a, 4-52a, 4-62a)",
    "biaxial": "Flexión biaxial (DG1 4-69)",
    "traccion_acero": "Perno: acero en tracción (DG1 4-23)",
    "arranque_traccion": "Arranque del hormigón en tracción (ACI 17.6.2)",
    "extraccion": "Extracción del perno (DG1 4-25)",
    "desprendimiento_lateral": "Desprendimiento lateral (ACI 17.6.4)",
    "corte_acero": "Perno: acero en corte (ACI 17.7.1)",
    "arranque_corte": "Arranque del hormigón por corte hacia el borde (ACI 17.7.2)",
    "pryout": "Pryout (ACI 17.7.3)",
    "interaccion": "Interacción tracción-corte (ACI 17.8)",
    "placa_en_apoyo": "La placa cabe en el pedestal o fundación (50 mm libres al borde)",
    "largo_anclaje": "El anclaje cabe en el alto del hormigón (hef + 75 mm)",
}


def disenar_apoyo(cargas: list[tuple[str, list[float], bool]], col: dict, par: ParametrosPlaca, da_nombre: str, hef: float) -> dict:
    c = _Conexion(col, par, da_nombre, hef)
    peor: dict = {}
    t_req, t_combo, caso_t = 0.0, None, None

    cargas_de: dict = {}

    def registrar(clave, razon, combo, extra=None):
        if clave not in peor or razon > peor[clave]["razon"]:
            peor[clave] = {"razon": razon, "combo": combo, **(extra or {})}
            if combo in cargas_de:
                peor[clave]["cargas"] = cargas_de[combo]

    evals = []
    for combo, (P, Vx, Vy, Mx, My), sismo in cargas:
        cargas_de[combo] = a_tonf([P, Vx, Vy, Mx, My])
        r = c.evaluar(P, Vx, Vy, Mx, My, sismo)
        evals.append((combo, (P, Vx, Vy, Mx, My), sismo))
        if r["_t_req"] > t_req:
            t_req, t_combo, caso_t = r["_t_req"], combo, r["_caso"]
        registrar("aplastamiento", 9.9 if r["placa_chica"] else r["aplastamiento"], combo, {"caso": r["_caso"]})
        registrar("traccion_acero", r["traccion_acero"], combo, {"T_kN": r["_T"] / 1000})
        registrar("arranque_traccion", r["arranque_traccion"], combo)
        registrar("extraccion", r["extraccion"], combo)
        if "desprendimiento_lateral" in r:
            registrar("desprendimiento_lateral", r["desprendimiento_lateral"], combo)
        registrar("corte_acero", r["corte_acero"], combo, {"V_kN": r["_V_perno"] / 1000})
        registrar("arranque_corte", r["arranque_corte"], combo)
        registrar("pryout", r["pryout"], combo)
        registrar("interaccion", r["interaccion"], combo)
        registrar("_interaccion_pernos", r["_interaccion_pernos"], combo)
    t_std = par.t or next((t for t in ESPESORES if t >= t_req), math.ceil(t_req))
    peor["espesor"] = {"razon": (t_req / t_std) ** 2 if t_std else 9.9, "combo": t_combo, "t_req": round(t_req, 1), "caso": caso_t,
                       **({"cargas": cargas_de[t_combo]} if t_combo in cargas_de else {})}
    # flexión biaxial (4-69): combinaciones con momento importante en las dos direcciones
    for combo, (P, Vx, Vy, Mx, My), sismo in evals:
        if abs(Mx) > 1e3 and abs(My) > 1e3 and min(abs(Mx), abs(My)) > 0.05 * max(abs(Mx), abs(My)):
            Mcx = c.resistencia_momento(P, Vx, Vy, sismo, "x", t_std)
            Mcy = c.resistencia_momento(P, Vx, Vy, sismo, "y", t_std)
            val = ((abs(My) / Mcx) ** 2 if Mcx > 0 else 9.9) + ((abs(Mx) / Mcy) ** 2 if Mcy > 0 else 9.9)
            registrar("biaxial", min(val, 9.9), combo, {"Mcx_kNm": Mcx / 1e6, "Mcy_kNm": Mcy / 1e6})
    internas = {k: peor.pop(k) for k in list(peor) if k.startswith("_")}
    g = c.g
    peor["placa_en_apoyo"] = {"razon": max((g["N"] + 2 * BORDE_APOYO) / g["Px_apoyo"], (g["B"] + 2 * BORDE_APOYO) / g["Py_apoyo"]),
                              "combo": "", "caso": f"hormigón {g['Px_apoyo']:.0f} × {g['Py_apoyo']:.0f} mm"}
    peor["largo_anclaje"] = {"razon": (hef + RECUB_ANCLAJE) / max(par.pedestal_alto, 1.0), "combo": "",
                             "caso": f"alto del hormigón {par.pedestal_alto:.0f} mm"}
    return {"_internas": internas,
            "geometria": {**{k: g[k] for k in ("N", "B", "e_b", "c_col", "sx", "sy", "Px", "Py", "n", "hueco", "golilla",
                                               "golilla_t", "N_min", "B_min", "N_max", "B_max", "borde_placa", "Px_apoyo", "Py_apoyo",
                                               "borde_pernos")},
                          "pernos": g["pernos"], "alto": par.pedestal_alto, "mortero": par.mortero,
                          "t": t_std, "t_req": round(t_req, 1), "da": c.da, "perno": da_nombre, "hef": hef, "grado": par.grado,
                          "h_ef_usado": round(c.h_usado, 0), "fp_max": round(c.fp_max, 2), "m": round(c.m, 1),
                          "n_voladizo": round(c.nn, 1), "x_traccion": round(c.x_tx, 1)},
            "verificaciones": peor, "FU": max((v["razon"] for v in peor.values()), default=0.0),
            "resistencias": {"phiNsa_kN": c.phiNsa / 1000, "phiVsa_kN": c.phiVsa / 1000, "phiNpn_kN": c.phiNpn / 1000,
                             "phiNcb_grupo_kN": c.phiNcb_todos / 1000, "phiVcp_kN": c.phiVcp / 1000,
                             "phiVcb_x_kN": 0.70 * c.vcb["x"][0] / 1000, "phiVcb_y_kN": 0.70 * c.vcb["y"][0] / 1000,
                             "phiNsb_kN": c.phiNsb / 1000 if c.phiNsb else None, "fp_max_MPa": c.fp_max}}


NO_DIMENSIONA = ("arranque_corte", "interaccion", "aplastamiento", "espesor", "biaxial", "placa_en_apoyo", "largo_anclaje")


def _fu_pernos(r: dict) -> float:
    vals = [v["razon"] for k, v in r["verificaciones"].items() if k not in NO_DIMENSIONA]
    vals += [v["razon"] for v in r.get("_internas", {}).values()]
    return max(vals, default=0.0)


def disenar(apoyo_cargas: list[tuple[str, list[float], bool]], col: dict, par: ParametrosPlaca) -> dict:
    """Diseño de la placa de un apoyo. Con diámetro o hef automáticos: el menor perno y el menor largo con que cumplen
    las verificaciones de los pernos que dependen de ellos; si la placa queda chica (aplastamiento o biaxial) y su
    tamaño es automático, se agranda de a 50 mm. El corte hacia el borde depende del pedestal: si no cumple, se avisa."""
    diametros = [par.diametro] if par.diametro in PERNOS else ORDEN_AUTO
    h_max = hef_maximo(par)
    hefs = [par.hef] if par.hef else ([h for h in HEF_AUTO if h <= h_max] or [HEF_AUTO[0]])
    par_i = par
    r = None
    for _ in range(12):
        elegido, mejor = None, None
        for da in diametros:
            for hef in hefs:
                ri = disenar_apoyo(apoyo_cargas, col, par_i, da, hef)
                if mejor is None or _fu_pernos(ri) < _fu_pernos(mejor) - 0.02:
                    mejor = ri
                if _fu_pernos(ri) <= 1.0:
                    elegido = ri
                    break
            if elegido:
                break
        r = elegido or mejor
        ap = r["verificaciones"].get("aplastamiento", {}).get("razon", 0)
        bi = r["verificaciones"].get("biaxial", {}).get("razon", 0)
        g = r["geometria"]
        if (ap <= 1.0 and bi <= 1.0) or (par.N and par.B) or g["N"] + 50 > g["N_max"] or g["B"] + 50 > g["B_max"]:
            break
        par_i = ParametrosPlaca(**{**asdict(par_i), "N": g["N"] + 50, "B": g["B"] + 50})
    sug = []
    v = r["verificaciones"]
    if v.get("arranque_corte", {}).get("razon", 0) > 1 or (v.get("interaccion", {}).get("razon", 0) > 1 and
                                                           v.get("arranque_corte", {}).get("razon", 0) > 0.5):
        sug.append("El corte hacia el borde del pedestal no cumple: agranda el pedestal (más distancia al borde), considera "
                   "el roce (si el caso lo permite), una llave de corte o refuerzo de anclaje (ACI 17.5.2.1, DG1 4.4).")
    if v.get("aplastamiento", {}).get("razon", 0) > 1:
        sug.append("El aplastamiento del hormigón no cumple: agranda la placa o el pedestal, o sube f'c.")
    if v.get("arranque_traccion", {}).get("razon", 0) > 1:
        sug.append("El arranque del hormigón en tracción no cumple: más largo de anclaje (hef), más separación entre pernos o "
                   "un pedestal mayor; o refuerzo de anclaje (ACI 17.5.2.1, DG1 4.4).")
    g = r["geometria"]
    if v.get("placa_en_apoyo", {}).get("razon", 0) > 1:
        sug.append(f"La placa {g['N']:.0f} × {g['B']:.0f} mm no cabe en el hormigón {g['Px_apoyo']:.0f} × {g['Py_apoyo']:.0f} mm con "
                   f"{BORDE_APOYO:.0f} mm libres a cada lado: agranda el pedestal (dado) bajo el pilar, o usa pernos más chicos "
                   "o 2 pernos en el ancho disponible.")
    if v.get("largo_anclaje", {}).get("razon", 0) > 1:
        sug.append(f"El anclaje no cabe en el alto del hormigón ({g['alto']:.0f} mm): aumenta el alto del pedestal o usa un "
                   "hef menor con más pernos (DG1 4.5.3: el perno no debe pasar del fondo del pedestal a la zapata).")
    if g["borde_pernos"] < 6 * g["da"]:
        sug.append(f"Pernos a {g['borde_pernos']:.0f} mm del borde del hormigón: se recomienda ≥ 6 da = {6 * g['da']:.0f} mm "
                   "(ACI 17.9.2).")
    if g["da"] < 19.0:
        sug.append(f"Pernos de {g['perno']} (menos de 3/4\"): DG1 4.5.3 recomienda 3/4\" F1554 Gr.36 siempre que sea posible, "
                   "por robustez en obra (golpes, doblado y aplome durante el montaje).")
    if v.get("biaxial", {}).get("razon", 0) > 1:
        sug.append("La flexión biaxial no cumple (DG1 4-69): agranda la placa o los pernos.")
    return {**{k: x for k, x in r.items() if k != "_internas"}, "cumple": r["FU"] <= 1.0, "sugerencias": sug}


# ------------------------------------------------------------------------------------------- combinaciones
CLAVES = ("P", "Vx", "Vy", "Mx", "My")


def a_tonf(v: list[float]) -> dict:
    """[P, Vx, Vy, Mx, My] en N y N·mm → dict en tonf y tonf·m."""
    return {k: round(x / TONF / (1000 if k[0] == "M" else 1), 4) for k, x in zip(CLAVES, v)}


def reaccion(casos: dict, caso: str, es_3d: bool) -> list[float] | None:
    """Reacción de un caso como [P, Vx, Vy, Mx, My] en tonf y tonf·m (P compresión +)."""
    r = casos.get(caso)
    if r is None:
        return None
    return [r[2], r[0], r[1], r[3], r[4]] if es_3d else [r[1], r[0], 0.0, 0.0, r[2]]


def desglose(casos: dict, terminos: list[tuple[str, float]], es_3d: bool) -> list[dict]:
    """Aporte de cada caso de carga (factor × reacción) a una combinación, en tonf y tonf·m."""
    out = []
    for caso, fac in terminos:
        v = reaccion(casos, caso, es_3d)
        if v:
            out.append({"caso": caso, "factor": fac, **{k: round(x * fac, 4) for k, x in zip(CLAVES, v)}})
    return out


def terminos_combos(combos: dict, es_3d: bool) -> dict:
    """{nombre de la combinación (como en combinar): [(caso, factor)]}."""
    out = {}
    combinar({}, combos, es_3d, out)
    return out


def combinar(casos: dict, combos: dict, es_3d: bool, terminos: dict | None = None) -> list[tuple[str, list[float], bool]]:
    """Cargas del apoyo [P, Vx, Vy, Mx, My] (N, N·mm) por combinación; las con E se expanden en ±EX ±0,3EY ±0,3EZ
    (y ±0,3EX ±EY) como en las fundaciones. P es compresión (+): la reacción vertical hacia arriba del apoyo.
    Si se pasa terminos (dict), se llena con los casos y factores de cada combinación."""
    def vec(caso, f):
        r = casos.get(caso)
        if r is None:
            return None
        if es_3d:                                   # [Rx, Ry, Rz, Mx, My, Mz]
            return [r[2] * f, r[0] * f, r[1] * f, r[3] * f, r[4] * f]
        return [r[1] * f, r[0] * f, 0.0, 0.0, r[2] * f]       # 2D: [Rx, Rz, M en el plano]
    out = []
    for nombre, fac in combos.items():
        fe = fac.get("E", 0.0)
        base = [0.0] * 5
        for caso, f in fac.items():
            if caso == "E":
                continue
            v = vec(caso, f)
            if v:
                base = [a + b for a, b in zip(base, v)]
        fijos = [(caso, f) for caso, f in fac.items() if caso != "E"]
        if not fe:
            out.append((nombre, base, False))
            if terminos is not None:
                terminos[nombre] = fijos
            continue
        dirs = (("EX", "EY"),) if not es_3d else (("EX", "EY"), ("EY", "EX"))
        for d1, d2 in dirs:
            for s1 in (1, -1):
                for s2 in ((1, -1) if es_3d else (0,)):
                    for sz in (1, -1):
                        v = list(base)
                        for caso, f in ((d1, fe * s1), (d2, 0.3 * fe * s2), ("EZ", 0.3 * fe * sz)):
                            w = vec(caso, f) if f else None
                            if w:
                                v = [a + b for a, b in zip(v, w)]
                        etq = f"{'+' if s1 > 0 else '−'}{d1}" + (f" {'+' if s2 > 0 else '−'}0,3{d2}" if s2 else "") + \
                              f" {'+' if sz > 0 else '−'}0,3EZ"
                        out.append((f"{nombre} [{etq}]", v, True))
                        if terminos is not None:
                            terminos[f"{nombre} [{etq}]"] = fijos + [(cs, f) for cs, f in ((d1, fe * s1), (d2, 0.3 * fe * s2),
                                                                                         ("EZ", 0.3 * fe * sz)) if f]
    return [(n_, [v[0] * TONF, v[1] * TONF, v[2] * TONF, v[3] * TONF * 1000, v[4] * TONF * 1000], s) for n_, v, s in out]


def envolvente(cargas: list[tuple[str, list[float], bool]]) -> dict:
    """Demandas máximas del apoyo (tonf, tonf·m) para la tabla."""
    if not cargas:
        return {}
    P = [c[1][0] / TONF for c in cargas]
    V = [math.hypot(c[1][1], c[1][2]) / TONF for c in cargas]
    M = [max(abs(c[1][3]), abs(c[1][4])) / TONF / 1000 for c in cargas]
    return {"P_comp": max(max(P), 0.0), "P_trac": max(-min(P), 0.0), "V": max(V), "M": max(M)}


def parametros(d: dict | None) -> ParametrosPlaca:
    """Parámetros desde el formulario, convertidos al tipo de cada campo (ValueError si un valor no sirve)."""
    base = ParametrosPlaca()
    out = {}
    for k, v in (d or {}).items():
        if k not in ParametrosPlaca.__dataclass_fields__ or v in (None, ""):
            continue
        tipo = type(getattr(base, k))
        if tipo is bool:
            v = v if isinstance(v, bool) else str(v).lower() in ("true", "1", "si", "sí")
        elif tipo in (int, float):
            v = tipo(float(v))
            if v < 0:
                raise ValueError(f"{k} no puede ser negativo")
        else:
            v = str(v)
        out[k] = v
    return ParametrosPlaca(**out)


def a_dict(p: ParametrosPlaca) -> dict:
    return asdict(p)
