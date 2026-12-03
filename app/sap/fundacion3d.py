"""Fundación 3D: todas las fundaciones del modelo 3D (corridas, aisladas, vigas) como un emparrillado de vigas
horizontales unidas en sus cruces, sobre suelo de Winkler que solo trabaja en compresión. Cada nudo tiene 3 grados
de libertad: asentamiento w (+ arriba) y giros θx, θy. Cada tramo tiene flexión en su plano vertical (E·I de la
sección pedestal + zapata) y torsión (G·J); el suelo da un resorte vertical ks·B·trib y uno al giro transversal
ks·B³/12·trib (la zapata resiste el vuelco en su ancho). Las cargas son las 6 componentes de reacción de cada apoyo
del modelo 3D: Rz, los momentos y las fuerzas horizontales aplicadas a la altura del pedestal + zapata sobre el sello.

Resultados con el mismo formato que el análisis por eje (fundacion.analizar_fundacion), una entrada por fundación, más
el resumen del conjunto: deslizamiento con la fuerza horizontal total y el roce de todas las fundaciones.
"""

from __future__ import annotations

import dataclasses
import math

import numpy as np
import scipy.sparse as sps
import scipy.sparse.linalg as sla

from .fundacion import ASD, G_ACC, ParametrosFundacion, _expandir, disenar_seccion, empuje_pasivo, estabilidad


def _seccion(pf: ParametrosFundacion) -> dict:
    bp, hp, B, hz = pf.b_pedestal, pf.h_pedestal, pf.b_zapata, pf.h_zapata
    A1, A2 = bp * hp, B * hz
    yc = (A1 * hp / 2 + A2 * (hp + hz / 2)) / (A1 + A2)
    I = bp * hp ** 3 / 12 + A1 * (yc - hp / 2) ** 2 + B * hz ** 3 / 12 + A2 * (hp + hz / 2 - yc) ** 2

    def j_rect(a, b):                                     # Saint-Venant de un rectángulo a × b
        a, b = max(a, b), min(a, b)
        return a * b ** 3 * (1 / 3 - 0.21 * b / a * (1 - b ** 4 / (12 * a ** 4))) if b > 0 else 0.0
    J = j_rect(bp, hp) + j_rect(B, hz)
    Ec = 4700 * math.sqrt(pf.fc) * 1000 / G_ACC
    # suelo sobre la zapata: todo el ancho B en la altura Df − h_zapata, menos lo que ocupa el pedestal (sin pedestal,
    # el ancho completo)
    d_s = max(pf.profundidad - hz, 0)
    peso = pf.gamma_hormigon * (A1 + A2) + pf.gamma_suelo * max(B * d_s - bp * min(hp, d_s), 0)
    return {"I": I, "J": J, "EI": Ec * I, "GJ": Ec / (2 * 1.2) * J, "yc": yc, "Ht": hp + hz, "peso": peso,
            "kv": pf.ks * 1000 * B, "kr": pf.ks * 1000 * B ** 3 / 12}


def zapata_rigida(N: float, eu: float, en: float, L: float, B: float, n: int = 40):
    """Zapata rígida rectangular L × B sobre suelo sin tracción, con la carga vertical N (tonf, hacia abajo) en
    (eu, en) respecto de su centro (u: largo, n: ancho). Devuelve (fracción del área en compresión, q máx. tonf/m²),
    o None si no hay equilibrio (N ≤ 0: se levanta; resultante fuera de la planta: vuelca). Presión plana
    q = a + b·u + c·n en las celdas comprimidas, iterando hasta que no cambian."""
    if N <= 1e-9 or abs(eu) >= L / 2 or abs(en) >= B / 2:
        return None
    du, dn = L / n, B / n
    U, V = np.meshgrid((np.arange(n) + 0.5) * du - L / 2, (np.arange(n) + 0.5) * dn - B / 2, indexing="ij")
    U, V = U.ravel(), V.ravel()
    dA = du * dn
    rhs = np.array([N, N * eu, N * en])
    X = np.vstack([np.ones(U.size), U, V])                           # 3 × celdas

    def resid(c_):
        q_ = np.maximum(c_ @ X, 0.0)
        return X @ q_ * dA - rhs, q_
    # Newton (el jacobiano son las celdas comprimidas) con búsqueda lineal: converge también con flexión biaxial
    coef = np.linalg.solve(X @ X.T * dA, rhs)
    r_, q = resid(coef)
    for _ in range(200):
        if np.linalg.norm(r_) <= 1e-9 * N:
            break
        act = q > 0
        if act.sum() < 3:
            return None
        Xa = X[:, act]
        try:
            paso_ = np.linalg.solve(Xa @ Xa.T * dA, -r_)
        except np.linalg.LinAlgError:
            return None
        t_ = 1.0
        while t_ > 1e-4:
            r2, q2 = resid(coef + t_ * paso_)
            if np.linalg.norm(r2) < np.linalg.norm(r_):
                break
            t_ /= 2
        else:
            return None
        coef, r_, q = coef + t_ * paso_, r2, q2
    else:
        return None
    act = q > 0
    return float(act.mean()), float(np.max(q))


def _una_dir(caso: str, v: list) -> list:
    """Reacción de un caso lateral con solo las componentes de su dirección (W±X, EX: Rx, My; W±Y, EY: Ry, Mx)."""
    import re as _re
    m = _re.match(r"^(?:W[+-]|E)([XY])", str(caso))
    if not m or len(v) < 6:
        return v
    v = list(v)
    if m.group(1) == "X":
        v[1], v[3] = 0.0, 0.0
    else:
        v[0], v[4] = 0.0, 0.0
    return v


def analizar_emparrillado(lineas: list[dict], combos_lrfd: dict, patrones: dict, pf_base: ParametrosFundacion,
                          avance=None, direcciones: str = "100/30") -> dict:
    """lineas: [{nombre, dir (ux, uy), A (x, y) o eje/coord, x0, x1, geometria, apoyos [{nudo, t, casos 6 comp.}]}]."""
    def paso(pct, etapa, hasta=None):
        if avance:
            avance(round(pct), etapa, round(hasta if hasta is not None else pct))
    paso(2, "Armando el emparrillado de fundaciones")
    if pf_base.una_direccion:
        # una dirección de análisis a la vez: el viento W±X y el sismo EX solo cargan en X (Rx y My) y W±Y, EY solo en
        # Y (Ry y Mx); las componentes transversales que traen del modelo 3D no se suman. La vertical (levantamiento)
        # y el torsor se mantienen
        lineas = [dict(l_, apoyos=[dict(a_, casos={c_: _una_dir(c_, v_) for c_, v_ in a_["casos"].items()})
                                   for a_ in l_["apoyos"]]) for l_ in lineas]
    L_ = []
    for l_ in lineas:
        u = np.array(l_.get("dir") or (1.0, 0.0), float)
        u /= np.linalg.norm(u)
        A = np.array(l_["A"], float) if l_.get("A") is not None else (np.array([0.0, l_["coord"]]) if l_["eje"] == "X" else np.array([l_["coord"], 0.0]))
        ts = [a["t"] for a in l_["apoyos"]]
        pf = dataclasses.replace(pf_base, **(l_.get("geometria") or {}))
        x0 = l_.get("x0") if l_.get("x0") is not None else min(ts) - pf.voladizo
        x1 = l_.get("x1") if l_.get("x1") is not None else max(ts) + pf.voladizo
        if ts:
            x0, x1 = min(x0, min(ts) - 0.05), max(x1, max(ts) + 0.05)
        L_.append({"l": l_, "u": u, "n": np.array([-u[1], u[0]]), "A": A, "x0": x0, "x1": x1, "pf": pf, "sec": _seccion(pf),
                   "puntos": set(ts)})
    # cruces y encuentros (T, L, +): un nudo común; los extremos que llegan a otra fundación a menos de su medio ancho
    # se unen a ella
    uniones = []
    for i in range(len(L_)):
        for j in range(i + 1, len(L_)):
            a, b = L_[i], L_[j]
            M = np.array([a["u"], -b["u"]]).T
            if abs(np.linalg.det(M)) < 1e-6:
                # alineadas (una a continuación de la otra, p. ej. viga de fundación entre dos zapatas): se unen donde el
                # extremo de una cae sobre la otra o a menos de medio ancho de su extremo
                tol = max(a["pf"].b_zapata, b["pf"].b_zapata) / 2 + 0.05
                if abs(float((b["A"] - a["A"]) @ a["n"])) > tol:
                    continue
                # dos zapatas aisladas en fila solo se unen si se tocan (separadas son fundaciones independientes)
                tol_l = 0.02 if a["l"].get("aislada") and b["l"].get("aislada") else tol
                for (x, y, ex, otra) in ((a, b, (b["x0"], b["x1"]), "b"), (b, a, (a["x0"], a["x1"]), "a")):
                    for rr in ex:
                        P = y["A"] + y["u"] * rr
                        ss = float((P - x["A"]) @ x["u"])
                        if x["x0"] - tol_l <= ss <= x["x1"] + tol_l:
                            ss = min(max(ss, x["x0"]), x["x1"])
                            x["puntos"].add(float(ss))
                            y["puntos"].add(float(rr))
                            ix, iy = (i, j) if x is a else (j, i)
                            uniones.append((ix, float(ss), iy, float(rr)))
                continue
            s, r = np.linalg.solve(M, b["A"] - a["A"])
            holg = 0.02 if a["l"].get("aislada") and b["l"].get("aislada") else 0.05   # dos aisladas: solo si se tocan
            tol_a = b["pf"].b_zapata / 2 + holg
            tol_b = a["pf"].b_zapata / 2 + holg
            if a["x0"] - tol_a <= s <= a["x1"] + tol_a and b["x0"] - tol_b <= r <= b["x1"] + tol_b:
                s, r = min(max(s, a["x0"]), a["x1"]), min(max(r, b["x0"]), b["x1"])
                a["puntos"].add(float(s))
                b["puntos"].add(float(r))
                uniones.append((i, float(s), j, float(r)))
    # nudos de cada fundación: malla de pf.dx más los apoyos y los cruces
    gid = {}
    coords = []
    for i, e in enumerate(L_):
        n_el = max(int(math.ceil((e["x1"] - e["x0"]) / e["pf"].dx)), 2)
        malla = np.linspace(e["x0"], e["x1"], n_el + 1)
        paso_m = (e["x1"] - e["x0"]) / n_el
        # puntos especiales (apoyos, uniones) a menos de 3 cm entre sí son el mismo nudo: un elemento de largo casi nulo
        # tiene rigidez EI/L³ enorme y su corte numérico no tiene sentido (llegaba a miles de tonf)
        esp = []
        for p_ in sorted(e["puntos"]):
            if not esp or p_ - esp[-1] > 0.03:
                esp.append(p_)
        malla = [x for x in malla if all(abs(x - p) > 0.25 * paso_m for p in esp)]
        e["t"] = np.array(sorted(set(np.round(np.concatenate([malla, esp]), 6))))
        e["ids"] = []
        for t in e["t"]:
            k = len(coords)
            coords.append(e["A"] + e["u"] * t)
            e["ids"].append(k)
            gid[(i, round(float(t), 6))] = k
    # unir los nudos de los cruces
    padre = list(range(len(coords)))

    def raiz(k):
        while padre[k] != k:
            padre[k] = padre[padre[k]]
            k = padre[k]
        return k
    # cada nudo: de qué elemento y en qué t está (para no fundir dos puntos distintos de un mismo elemento)
    donde = {}
    for i_e, e in enumerate(L_):
        for t_, k in zip(e["t"], e["ids"]):
            donde[k] = {i_e: [float(t_)]}
    for i, s, j, r in uniones:
        ka = raiz(L_[i]["ids"][int(np.argmin(np.abs(L_[i]["t"] - s)))])
        kb = raiz(L_[j]["ids"][int(np.argmin(np.abs(L_[j]["t"] - r)))])
        if ka == kb:
            continue
        # uniones en cadena (el extremo de un tramo y una viga que llegan cerca de otro tramo) podían fundir dos puntos
        # del MISMO elemento separados unos cm: quedaba un bucle de largo casi nulo con cortes de miles de tonf. Esa
        # unión no se hace (la conexión ya existe por la otra)
        if any(abs(ta - tb) > 0.03 for e_ in set(donde[ka]) & set(donde[kb]) for ta in donde[ka][e_] for tb in donde[kb][e_]):
            continue
        padre[kb] = ka
        for e_, ts_ in donde.pop(kb).items():
            donde[ka].setdefault(e_, []).extend(ts_)
    unicos = sorted({raiz(k) for k in range(len(coords))})
    num = {k: n for n, k in enumerate(unicos)}
    for e in L_:
        e["ids"] = [num[raiz(k)] for k in e["ids"]]
    nn = len(unicos)
    ndof = 3 * nn
    # rigidez de las vigas y resortes del suelo
    filas, cols, vals = [], [], []
    kv_n = np.zeros(nn)
    kr_n = {}                                              # nudo → [(kr, ux, uy)]
    peso_n = np.zeros(nn)
    for e in L_:
        ux, uy = e["u"]
        sec = e["sec"]
        t = e["t"]
        trib = np.zeros(len(t))
        trib[:-1] += np.diff(t) / 2
        trib[1:] += np.diff(t) / 2
        e["trib"] = trib
        e["viga"] = e["l"].get("clase") == "viga"
        # zapata aislada: el pedestal es un dado b_pedestal × b_pedestal (no corre a todo el largo) y el suelo cubre
        # B × L menos el dado; su peso se reparte en los nudos según su largo tributario
        peso_l = sec["peso"]
        if e["l"].get("aislada") and trib.sum() > 1e-9:
            pf_ = e["pf"]
            Lz = trib.sum()
            hp_ = pf_.h_pedestal if pf_.h_pedestal >= 0.02 else 0.0
            d_s = max(pf_.profundidad - pf_.h_zapata, 0)
            W = (pf_.gamma_hormigon * (pf_.b_zapata * Lz * pf_.h_zapata + pf_.b_pedestal ** 2 * hp_)
                 + pf_.gamma_suelo * max(pf_.b_zapata * Lz * d_s - pf_.b_pedestal ** 2 * min(hp_, d_s), 0))
            peso_l = W / Lz
        e["peso_l"] = peso_l
        for k, nid in enumerate(e["ids"]):
            kv_n[nid] += sec["kv"] * trib[k]
            kr_n.setdefault(nid, []).append((sec["kr"] * trib[k], ux, uy))
            peso_n[nid] += peso_l * trib[k]
        for k in range(len(t) - 1):
            L = t[k + 1] - t[k]
            if L < 1e-6:
                continue
            EI, GJ = sec["EI"], sec["GJ"]
            kb = EI / L ** 3 * np.array([[12, 6 * L, -12, 6 * L], [6 * L, 4 * L * L, -6 * L, 2 * L * L],
                                         [-12, -6 * L, 12, -6 * L], [6 * L, 2 * L * L, -6 * L, 4 * L * L]])
            Tb = np.zeros((4, 6))                          # (w, φ) por nudo; φ = dw/ds = uy·θx − ux·θy
            Tb[0, 0] = Tb[2, 3] = 1
            Tb[1, 1], Tb[1, 2], Tb[3, 4], Tb[3, 5] = uy, -ux, uy, -ux
            Tt = np.zeros((2, 6))                          # torsión: θt = ux·θx + uy·θy
            Tt[0, 1], Tt[0, 2], Tt[1, 4], Tt[1, 5] = ux, uy, ux, uy
            ke = Tb.T @ kb @ Tb + Tt.T @ (GJ / L * np.array([[1, -1], [-1, 1]])) @ Tt
            dofs = [3 * e["ids"][k] + q for q in range(3)] + [3 * e["ids"][k + 1] + q for q in range(3)]
            for a_ in range(6):
                for b_ in range(6):
                    if ke[a_, b_]:
                        filas.append(dofs[a_]); cols.append(dofs[b_]); vals.append(ke[a_, b_])
    K_vigas = sps.csr_matrix((vals, (filas, cols)), shape=(ndof, ndof))
    # resortes al giro transversal (en coordenadas globales): kr·n⊗n en (θx, θy), con n = eje de la fundación
    Kr = sps.lil_matrix((ndof, ndof))
    for nid, lst in kr_n.items():
        for kr, ux, uy in lst:
            Kr[3 * nid + 1, 3 * nid + 1] += kr * ux * ux
            Kr[3 * nid + 1, 3 * nid + 2] += kr * ux * uy
            Kr[3 * nid + 2, 3 * nid + 1] += kr * ux * uy
            Kr[3 * nid + 2, 3 * nid + 2] += kr * uy * uy
    Kr = Kr.tocsr()
    # apoyos → nudos. Las cargas del modelo de la estructura se llevan al SELLO de fundación: la fuerza horizontal
    # del apoyo actúa a la cota de la base del pilar (z del apoyo) y su brazo hasta el sello es z_apoyo − z_sello (si
    # el pilar llega sobre un dado o pedestal, el brazo es mayor que el alto de la fundación); sin cotas de Revit,
    # el alto de la fundación (pedestal + zapata)
    for i, e in enumerate(L_):
        Ht = e["sec"]["Ht"]
        z_sello = e["l"].get("z_sello")
        for a in e["l"]["apoyos"]:
            a["_nid"] = e["ids"][int(np.argmin(np.abs(e["t"] - a["t"])))]
            z_ap = (a.get("xyz") or [None, None, None])[2]
            a["_Ht"] = max(float(z_ap) - float(z_sello), Ht) if (z_sello is not None and z_ap is not None) else Ht
    vientos = sorted({c for e in L_ for a in e["l"]["apoyos"] for c in a["casos"] if patrones.get(c) == "WIND"})

    def cargas(fac, h_linea=None):
        """F (fuerzas en los nudos) y H (fuerza horizontal total). h_linea: si se da (array n_lineas × 2), la fuerza
        horizontal que llega a cada fundación (para el deslizamiento de cada sistema por separado)."""
        F = np.zeros(ndof)
        F[0::3] = -fac.get("DEAD", 0.0) * peso_n
        H = np.zeros(2)
        for i_l, e in enumerate(L_):
            for a in e["l"]["apoyos"]:
                r = np.zeros(6)
                for c, f in fac.items():
                    v = a["casos"].get(c)
                    if v is not None:
                        r += f * np.array(v)
                nid, Ht = a["_nid"], a["_Ht"]
                F[3 * nid] += -r[2]
                F[3 * nid + 1] += -r[3] + Ht * r[1]             # fuerza −Ry a Ht sobre el sello → Mx = Ht·Ry
                F[3 * nid + 2] += -r[4] - Ht * r[0]             # fuerza −Rx a Ht → My = −Ht·Rx
                H += -r[:2]
                if h_linea is not None:
                    h_linea[i_l] += -r[:2]
        return F, H

    def resolver_sub(nodos, F):
        """Suelo solo en compresión (iterando los resortes activos) para los nudos de UN sistema de fundación. None si
        no hay equilibrio (se levanta entero o vuelca)."""
        dofs = np.array([3 * n + k for n in nodos for k in range(3)])
        Kv_s, Kr_s, F_s, kv_s = K_vigas[dofs][:, dofs], Kr[dofs][:, dofs], F[dofs], kv_n[nodos]
        m = len(nodos)
        activo = np.ones(m, bool)
        for _ in range(40):
            kv = np.where(activo, kv_s, 0.0)
            Ks = sps.diags(np.repeat(kv, 3) * np.tile([1.0, 0, 0], m))
            act3 = np.repeat(activo, 3).astype(float)
            K = Kv_s + Ks + sps.diags(act3) @ Kr_s @ sps.diags(act3)
            try:
                with np.errstate(all="raise"):
                    d = sla.spsolve(K.tocsc(), F_s)
            except Exception:                                        # noqa: BLE001
                return None
            if not np.all(np.isfinite(d)):
                return None
            w = d[0::3]
            nuevo = w < 0                                     # compresión: el suelo empuja hacia arriba
            if np.array_equal(nuevo, activo):
                break
            activo = nuevo
            if not activo.any():
                return None
        # equilibrio vertical: la suma de las reacciones del suelo debe igualar la carga
        qv = np.where(activo, -kv_s * d[0::3], 0.0)
        if abs(qv.sum() - (-F_s[0::3].sum())) > 1e-3 * max(abs(F_s[0::3]).sum(), 1.0):
            return None
        return dofs, d, activo, qv

    nodos_sis: dict = {}

    def resolver(F):
        """Cada sistema de fundación (elementos unidos entre sí) se resuelve por separado: una zapata aislada que se
        levanta o vuelca no deja sin equilibrio a las demás. «fallan»: índices de los elementos sin equilibrio."""
        if not nodos_sis:
            for raiz_s, miembros in sistemas_v.items():
                nodos_sis[raiz_s] = sorted({nid for i_ in miembros for nid in L_[i_]["ids"]})
        d = np.zeros(ndof)
        activo = np.zeros(nn, bool)
        qv = np.zeros(nn)
        fallan = set()
        for raiz_s, miembros in sistemas_v.items():
            r = resolver_sub(nodos_sis[raiz_s], F)
            if r is None:
                fallan.update(miembros)
                continue
            dofs, d_s, act_s, qv_s = r
            d[dofs] = d_s
            activo[nodos_sis[raiz_s]] = act_s
            qv[nodos_sis[raiz_s]] = qv_s
        if len(fallan) == len(L_):
            return None
        return {"d": d, "activo": activo, "qv": qv, "fallan": fallan}

    def esfuerzos(e, d):
        """Momento flector (+ tracción abajo), corte y torsión en los nudos de la fundación e."""
        ux, uy = e["u"]
        t = e["t"]
        M = []
        V = [0.0]
        T = [0.0]
        EI, GJ = e["sec"]["EI"], e["sec"]["GJ"]
        for k in range(len(t) - 1):
            L = t[k + 1] - t[k]
            if L < 0.02:                                       # tramo de nudo: no es corte de la viga
                continue
            i1, i2 = e["ids"][k], e["ids"][k + 1]
            if i1 == i2:
                continue
            w1, w2 = d[3 * i1], d[3 * i2]
            f1 = uy * d[3 * i1 + 1] - ux * d[3 * i1 + 2]
            f2 = uy * d[3 * i2 + 1] - ux * d[3 * i2 + 2]
            kb = EI / L ** 3 * np.array([[12, 6 * L, -12, 6 * L], [6 * L, 4 * L * L, -6 * L, 2 * L * L],
                                         [-12, -6 * L, 12, -6 * L], [6 * L, 2 * L * L, -6 * L, 4 * L * L]])
            q = kb @ np.array([w1, f1, w2, f2])                # fuerzas en los extremos (V1, M1, V2, M2)
            M += [-q[1], q[3]]                                  # flector interno (+ tracción abajo) en los extremos
            V.append(abs(q[0]))
            tt = GJ / L * ((ux * d[3 * i2 + 1] + uy * d[3 * i2 + 2]) - (ux * d[3 * i1 + 1] + uy * d[3 * i1 + 2]))
            T.append(abs(tt))
        return np.array(M or [0.0]), np.array(V), np.array(T)

    # ---- volcamiento: por sistema de fundación (elementos unidos), alrededor del borde de su huella en planta ----
    padre_v = list(range(len(L_)))

    def raiz_v(k):
        while padre_v[k] != k:
            padre_v[k] = padre_v[padre_v[k]]
            k = padre_v[k]
        return k
    for i_, _, j_, _ in uniones:
        padre_v[raiz_v(j_)] = raiz_v(i_)
    sistemas_v: dict = {}
    for i_ in range(len(L_)):
        sistemas_v.setdefault(raiz_v(i_), []).append(i_)
    pos_n = np.zeros((nn, 2))
    for e in L_:
        for t_, nid in zip(e["t"], e["ids"]):
            pos_n[nid] = e["A"] + e["u"] * t_

    def volcamiento(fac, F, miembros):
        """FS = M estabilizante / M volcante del sistema, alrededor de un borde de su huella en planta, en el sello.
        La carga vertical de cada nudo entra NETA (carga del pilar − levantamiento + peso propio y suelo sobre la
        zapata): estabiliza si va hacia abajo y vuelca si el nudo queda traccionado; vuelcan además la fuerza horizontal
        (a la cota de la base del pilar, brazo hasta el sello) y los momentos de base. Es el FS = N·B/2 / (M + H·h)
        usual de una zapata. Se prueba el
        vuelco hacia la dirección de la fuerza horizontal y cada 15° (los momentos de base o los levantamientos
        excéntricos pueden volcar en otra dirección); manda el menor FS."""
        H = np.zeros(2)
        for i_ in miembros:
            for a in L_[i_]["l"]["apoyos"]:
                for c, f in fac.items():
                    v = a["casos"].get(c)
                    if v is not None:
                        H += -f * np.array(v[:2])
        Hm = float(np.linalg.norm(H))
        if Hm < 1e-6:
            return None
        nodos = sorted({nid for i_ in miembros for nid in L_[i_]["ids"]})
        esquinas = [e_["A"] + e_["u"] * x_ + e_["n"] * sg * e_["pf"].b_zapata / 2
                    for e_ in (L_[i_] for i_ in miembros) for x_ in (e_["x0"], e_["x1"]) for sg in (1, -1)]
        if pf_base.una_direccion:                           # una dirección de análisis a la vez: ±X, ±Y
            dirs = [np.array(v_, float) for v_ in ((1, 0), (-1, 0), (0, 1), (0, -1))]
        else:
            dirs = [H / Hm] + [np.array([math.cos(a_), math.sin(a_)]) for a_ in np.radians(np.arange(0, 360, 15))]
        mejor = None
        for h in dirs:
            borde = max(float(p_ @ h) for p_ in esquinas)
            est = volc = 0.0
            for nid in nodos:
                s_ = float(pos_n[nid] @ h) - borde               # ≤ 0: detrás del borde de vuelco
                fz = F[3 * nid]                                 # < 0: hacia abajo
                c_v = s_ * fz                                   # > 0 estabiliza (peso detrás del borde)
                c_m = float(F[3 * nid + 1] * h[1] - F[3 * nid + 2] * h[0])   # momentos (incluye H a la altura del apoyo)
                for c_ in (c_v, c_m):
                    if c_ >= 0:
                        est += c_
                    else:
                        volc -= c_
            if volc > 1e-9 and (mejor is None or est / volc < mejor[0]):
                mejor = (est / volc, est, volc)
        return mejor

    # ---- servicio ----
    solas = {m[0] for m in sistemas_v.values() if len(m) == 1 and L_[m[0]]["l"].get("aislada")}
    q_ev = pf_base.q_adm_eventual or 1.33 * pf_base.q_adm
    # sismo: EX y EY (antes solo EX); con EZ solo si el análisis 3D lo incluyó; direcciones según el análisis
    sismo_v = {"dirs": ("EX", "EY"), "direcciones": direcciones,
               "vertical": any("EZ" in a["casos"] for e in L_ for a in e["l"]["apoyos"])}
    lista_srv = _expandir(ASD, vientos, sismo_v)
    srv = {i: [] for i in range(len(L_))}
    glob_srv = []
    for k_s, (nombre, fac, ev) in enumerate(lista_srv):
        paso(5 + 50 * k_s / len(lista_srv), f"Suelo: combinación de servicio {k_s + 1} de {len(lista_srv)}")
        h_l = np.zeros((len(L_), 2))
        F, H = cargas(fac, h_l)
        r = resolver(F)
        if r is None:
            for i in srv:
                srv[i].append({"combo": nombre, "estable": False, "eventual": ev})
            glob_srv.append({"combo": nombre, "estable": False})
            continue
        d, act, qv, fallan = r["d"], r["activo"], r["qv"], r["fallan"]
        N_tot = float(qv.sum())
        H_tot = float(np.linalg.norm(H))
        # deslizamiento: solo en combinaciones con cargas horizontales (viento o sismo horizontal); con solo cargas
        # verticales no aplica (no hay fuerza que deslice)
        lateral = any(k.startswith("W") or k in ("EX", "EY") for k in fac)
        fs = pf_base.roce * N_tot / H_tot if lateral and H_tot > 1e-6 else None
        g_ = {"combo": nombre, "estable": not fallan, "N": N_tot, "H": H_tot, "FS_deslizamiento": fs, "lateral": lateral}
        if fallan:                                            # el conjunto no se verifica si alguna fundación no tiene equilibrio
            g_ = {"combo": nombre, "estable": False, "fallan": len(fallan)}
        glob_srv.append(g_)
        # deslizamiento de CADA sistema de fundación (elementos unidos entre sí): su fuerza horizontal contra el roce
        # de su propia carga en el suelo. Una zapata aislada suelta resiste sola su corte; un emparrillado de
        # fundaciones unidas, como un todo
        desl = {}
        for raiz_s, miembros in sistemas_v.items():
            nod = sorted({n for i_ in miembros for n in L_[i_]["ids"]})
            N_s = float(qv[nod].sum())
            hv = h_l[miembros].sum(axis=0)
            H_s = float(np.linalg.norm(hv))
            Pp_s = 0.0
            if lateral and H_s > 1e-6:
                hu = hv / H_s
                for i_ in miembros:
                    e_ = L_[i_]
                    Pp_s += empuje_pasivo(e_["pf"], e_["x1"] - e_["x0"], abs(float(hu @ e_["u"])), abs(float(hu @ e_["n"])),
                                          bool(e_["l"].get("aislada")))
            fs_s = (pf_base.roce * N_s + Pp_s) / H_s if lateral and H_s > 1e-6 else None
            for i_ in miembros:
                desl[i_] = (H_s, fs_s, Pp_s if lateral else None)
        fs_v = {}
        if lateral:
            for raiz_s, miembros in sistemas_v.items():
                if miembros[0] in fallan:
                    continue
                rv = volcamiento(fac, F, miembros)
                for i_ in miembros:
                    fs_v[i_] = rv
        for i, e in enumerate(L_):
            if i in fallan:
                srv[i].append({"combo": nombre, "estable": False, "eventual": ev})
                continue
            B = e["pf"].b_zapata
            ids = e["ids"]
            q_med = np.array([max(-d[3 * n], 0.0) * pf_base.ks * 1000 if act[n] else 0.0 for n in ids])   # tonf/m², media en el ancho
            th = np.array([e["u"][0] * d[3 * n + 1] + e["u"][1] * d[3 * n + 2] for n in ids])
            q_borde = np.where(act[ids], q_med + pf_base.ks * 1000 * B / 2 * np.abs(th), 0.0)   # + vuelco transversal
            largo_c = float(np.sum(e["trib"][act[ids]]))
            Ln = e["x1"] - e["x0"]
            qmax = float(np.max(q_borde))
            pct_c = largo_c / Ln
            if i in solas:
                # zapata aislada sola: rígida, sin tracción en las DOS direcciones (el resorte transversal del
                # emparrillado es lineal y no ve que se despega el borde a lo ancho): resultante de las cargas
                c0 = e["A"] + e["u"] * (e["x0"] + e["x1"]) / 2
                Fz = np.array([F[3 * n] for n in ids])
                P_ = np.array([pos_n[n] - c0 for n in ids])
                Mx = float(sum(F[3 * n + 1] for n in ids) + P_[:, 1] @ Fz)
                My = float(sum(F[3 * n + 2] for n in ids) - P_[:, 0] @ Fz)
                N_ = float(-Fz.sum())
                eu_ = float(np.array([My / N_, -Mx / N_]) @ e["u"]) if N_ > 1e-9 else 0.0
                en_ = float(np.array([My / N_, -Mx / N_]) @ e["n"]) if N_ > 1e-9 else 0.0
                if pf_base.una_direccion:
                    # cada eje por separado (la excentricidad del otro eje no se suma): manda el peor
                    r1, r2 = zapata_rigida(N_, eu_, 0.0, Ln, B), zapata_rigida(N_, 0.0, en_, Ln, B)
                    rz = None if r1 is None or r2 is None else (min(r1[0], r2[0]), max(r1[1], r2[1]))
                else:
                    rz = zapata_rigida(N_, eu_, en_, Ln, B)
                if rz is None:
                    srv[i].append({"combo": nombre, "estable": False, "eventual": ev})
                    continue
                pct_c, qmax = rz
            srv[i].append({"combo": nombre, "estable": True, "eventual": ev, "q_max": qmax,
                           "q_adm": q_ev if ev else pf_base.q_adm, "FU_presion": qmax / (q_ev if ev else pf_base.q_adm),
                           "pct_compresion": pct_c, "N": float(np.sum(q_med * B * e["trib"])), "H": desl[i][0],
                           "FS_deslizamiento": desl[i][1], "Pp": desl[i][2], "lateral": lateral, "q": [float(v) for v in q_med],
                           "FS_volcamiento": (fs_v.get(i) or (None,))[0],
                           "M_estabilizante": (fs_v.get(i) or (None, None))[1], "M_volcante": (fs_v.get(i) or (None, None, None))[2],
                           "asentamiento_max_mm": float(-np.min(d[[3 * n for n in ids]]) * 1000)})
    # ---- estados de carga puros (sin mayorar): suelo lineal (sin despegue) para ver el aporte de cada estado; un
    # valor negativo es levantamiento (succión) de ese estado solo ----
    extra = {i: [] for i in range(len(L_))}
    casos_puros = ["DEAD"] + sorted({c for e in L_ for a in e["l"]["apoyos"] for c in a["casos"] if c != "DEAD"},
                                    key=lambda c: (["LR", "WIND", "QUAKE"].index(patrones.get(c)) if patrones.get(c) in ("LR", "WIND", "QUAKE") else 0, c))
    for c_p in casos_puros:
        F, _ = cargas({c_p: 1.0})
        try:
            K = K_vigas + sps.diags(np.repeat(kv_n, 3) * np.tile([1.0, 0, 0], nn)) + Kr
            d_p = sla.spsolve(K.tocsc(), F)
        except Exception:                                         # noqa: BLE001
            continue
        if not np.all(np.isfinite(d_p)):
            continue
        nombre_p = "D (peso propio y permanentes)" if c_p == "DEAD" else c_p
        for i, e in enumerate(L_):
            extra[i].append({"grupo": "Estado de carga puro", "nombre": nombre_p,
                             "q": [float(-d_p[3 * n] * pf_base.ks * 1000) for n in e["ids"]]})
    # ---- resistencia ----
    lista_lrfd = _expandir(combos_lrfd, vientos, sismo_v)
    peor = {i: {"Mpos": (0.0, ""), "Mneg": (0.0, ""), "V": (0.0, ""), "qu": (0.0, ""), "H": (0.0, ""), "P_apoyo": {}, "T": (0.0, "")}
            for i in range(len(L_))}
    for k_l, (nombre, fac, _) in enumerate(lista_lrfd):
        paso(55 + 40 * k_l / len(lista_lrfd), f"Hormigón: combinación mayorada {k_l + 1} de {len(lista_lrfd)}")
        F, H = cargas(fac)
        r = resolver(F)
        if r is None:
            continue
        d, act, qv, fallan = r["d"], r["activo"], r["qv"], r["fallan"]
        for i, e in enumerate(L_):
            if i in fallan:                                   # sin equilibrio con esta combinación (se avisa en servicio)
                continue
            extra[i].append({"grupo": "Resistencia (LRFD, mayorada)", "nombre": nombre,
                             "q": [float(max(-d[3 * n], 0.0) * pf_base.ks * 1000) if act[n] else 0.0 for n in e["ids"]]})
            pz = peor[i]
            M, V, T = esfuerzos(e, d)
            B = e["pf"].b_zapata
            th = np.array([e["u"][0] * d[3 * n + 1] + e["u"][1] * d[3 * n + 2] for n in e["ids"]])
            q_med = np.array([max(-d[3 * n], 0) * pf_base.ks * 1000 for n in e["ids"]])
            qu = float(np.max(q_med + pf_base.ks * 1000 * B / 2 * np.abs(th) * act[e["ids"]]))
            Hl = sum(abs(sum(f * a["casos"][c][0] * e["u"][0] + f * a["casos"][c][1] * e["u"][1]
                             for c, f in fac.items() if c in a["casos"])) for a in e["l"]["apoyos"])
            for clave, val in (("Mpos", float(np.max(M))), ("Mneg", float(-np.min(M))), ("V", float(np.max(V))), ("qu", qu),
                               ("H", Hl), ("T", float(np.max(T)))):
                if val > pz[clave][0]:
                    pz[clave] = (val, nombre)
            for a in e["l"]["apoyos"]:
                rz = sum(f * a["casos"][c][2] for c, f in fac.items() if c in a["casos"])
                if rz > pz["P_apoyo"].get(a["nudo"], (0.0, ""))[0]:
                    pz["P_apoyo"][a["nudo"]] = (rz, nombre)
    paso(96, "Diseño de las zapatas y pedestales")
    salida = []
    ok_g = [g for g in glob_srv if g["estable"]]
    fs_glob = min((g["FS_deslizamiento"] for g in ok_g if g["FS_deslizamiento"]), default=None)
    for i, e in enumerate(L_):
        pf = e["pf"]
        apoyos = [{"x": a["t"], "nudo": a["nudo"], "pilar": a.get("pilar"), "muro": a.get("muro"), "tipo": a.get("tipo")}
                  for a in e["l"]["apoyos"]]
        Ln = e["x1"] - e["x0"]
        viga, zapata, muro = disenar_seccion(pf, Ln, peor[i], apoyos, aislada=bool(e["l"].get("aislada")))
        if e["viga"]:
            # viga de fundación: solo hormigón armado (flexión, corte y armadura mínima); sin suelo ni pedestal
            zapata = [{**z, "verificacion": z["verificacion"].replace("de la zapata", "de la viga de fundación")}
                      for z in zapata if not z["verificacion"].startswith("Ala de la zapata")]
            muro = []
        if peor[i]["T"][0] > 1e-6:
            viga.append({"verificacion": "Torsión de la viga de fundación (referencia; emparrillado 3D)", "Vu_tonf": None,
                         "Mu_tonfm": peor[i]["T"][0], "combo": peor[i]["T"][1], "phiMn_tonfm": None, "razon": None, "minimo": "—",
                         "notas": ["Tu máximo por el giro transversal y los cruces; verificar según ACI 318-19 cap. 9.5.4 si es relevante"]})
        ok = [s for s in srv[i] if s["estable"]]
        sec = e["sec"]
        salida.append({
            "x": [float(v) for v in e["t"]], "L": Ln, "x0": e["x0"], "x1": e["x1"], "EI": sec["EI"], "peso_propio_tonf_m": sec["peso"],
            "seccion": {"b_pedestal": pf.b_pedestal, "h_pedestal": pf.h_pedestal, "b_zapata": pf.b_zapata, "h_zapata": pf.h_zapata,
                        "I_m4": sec["I"], "J_m4": sec["J"], "yc_m": sec["yc"], "profundidad": pf.profundidad},
            "apoyos": apoyos, "servicio": srv[i],
            "resumen_suelo": {
                **estabilidad(srv[i], pf_base),
                "FU_presion_max": max((s["FU_presion"] for s in ok), default=0.0),
                "combo_presion": max(ok, key=lambda s: s["FU_presion"])["combo"] if ok else "",
                "FS_desliz_min": min((s["FS_deslizamiento"] for s in ok if s.get("FS_deslizamiento")), default=None),
                "inestables": [s["combo"] for s in srv[i] if not s["estable"]],
                "q_adm": pf_base.q_adm, "q_adm_eventual": q_ev, "fs_desliz_exigido": pf_base.fs_deslizamiento,
                "nota_deslizamiento": "Emparrillado 3D: el deslizamiento se verifica para cada sistema de fundación (los "
                                      "elementos unidos entre sí; una zapata aislada sola): su fuerza horizontal contra el roce "
                                      "de su propia carga en el suelo (con el peso del suelo) más el empuje pasivo "
                                      f"(Rankine, φ {pf_base.phi_suelo:g}°, {100 * pf_base.fraccion_pasivo:g} % de Kp, solo bajo el "
                                      "terreno, sin efecto sísmico en el suelo)",
            },
            "viga": viga, "zapata": zapata, "pedestal": muro, "viga_fundacion": e["viga"], "presiones_extra": extra[i],
        })
    # sistemas de fundación: los elementos unidos entre sí (cruces, encuentros, continuidad) son UNA fundación
    padre_l = list(range(len(L_)))

    def raiz_l(k):
        while padre_l[k] != k:
            padre_l[k] = padre_l[padre_l[k]]
            k = padre_l[k]
        return k
    for i_, _, j_, _ in uniones:
        padre_l[raiz_l(j_)] = raiz_l(i_)
    for i, l_ in enumerate(lineas):
        l_["sistema"] = raiz_l(i)
    return {"lineas": salida, "fundaciones": agrupar(lineas, salida, pf_base, fs_glob),
            "conjunto": {"servicio": glob_srv, "FS_desliz_min": fs_glob, "nudos": nn, "cruces": len(uniones)}}


def agrupar(lineas: list[dict], salida: list[dict], pf_base: ParametrosFundacion, fs_glob) -> list[dict]:
    """Resultados por FUNDACIÓN (un elemento de Revit, p. ej. un cimiento en anillo con todos sus tramos; o una línea
    automática): presiones y % de área en compresión de la fundación completa, deslizamiento del conjunto y, en el
    hormigón, la peor verificación de sus tramos. Mismo formato que una línea, con las x a lo largo de su recorrido."""
    grupos: dict = {}
    for i, l_ in enumerate(lineas):
        clave = l_.get("sistema")
        clave = f"S{clave}" if clave is not None else str(l_.get("grupo") or (l_.get("ids") or [f"L{i}"])[0])
        grupos.setdefault(clave, []).append(i)
    out = []
    for g, idx in grupos.items():
        # recorrido: primero los tramos de cada cimiento continuo (anillo) en su orden a lo largo de él; después los demás
        # elementos (vigas de fundación, zapatas). Así el diagrama de presiones del anillo es continuo
        idx.sort(key=lambda i: (0 if lineas[i].get("orden") else 1, str(lineas[i].get("grupo") or ""), lineas[i].get("orden") or 0, i))
        rs = [salida[i] for i in idx]

        def extremos(i, r_):
            u = np.array(lineas[i].get("dir") or (1.0, 0.0), float)
            u /= np.linalg.norm(u) or 1.0
            A = np.array(lineas[i].get("A") if lineas[i].get("A") is not None else (0.0, 0.0), float)
            return A + u * r_["x0"], A + u * r_["x1"]
        x, q_off, apoyos, off = [], [], [], 0.0
        tramos = []
        fin_prev = None
        for i, r in zip(idx, rs):
            x += [off + (v - r["x0"]) for v in r["x"]]
            apoyos += [{**a, "x": off + (a["x"] - r["x0"])} for a in r["apoyos"]]
            ini, fin = extremos(i, r)
            l_i = lineas[i]
            tramos.append({"x0": off, "x1": off + r["L"],
                           "continuo": bool(fin_prev is not None and float(np.linalg.norm(ini - fin_prev)) <= 0.10),
                           "nombre": (f"tramo {l_i.get('orden')}" if l_i.get("orden") else
                                      ("viga " if l_i.get("clase") == "viga" else "") + str((l_i.get("ids") or [i])[0]))})
            fin_prev = fin
            off += r["L"]
        L = off
        servicio = []
        for k in range(len(rs[0]["servicio"])):
            cs = [r["servicio"][k] for r in rs]
            nombre, ev = cs[0]["combo"], cs[0]["eventual"]
            if not all(c["estable"] for c in cs):
                servicio.append({"combo": nombre, "estable": False, "eventual": ev})
                continue
            qmax = max(c["q_max"] for c in cs)
            q_adm = cs[0]["q_adm"]
            servicio.append({"combo": nombre, "estable": True, "eventual": ev, "q_max": qmax, "q_adm": q_adm, "FU_presion": qmax / q_adm,
                             "pct_compresion": min(sum(c["pct_compresion"] * r["L"] for c, r in zip(cs, rs)) / L, 1.0),
                             "N": sum(c["N"] for c in cs), "H": cs[0]["H"], "FS_deslizamiento": cs[0]["FS_deslizamiento"], "Pp": cs[0].get("Pp"),
                             "lateral": cs[0].get("lateral", True), "FS_volcamiento": cs[0].get("FS_volcamiento"),
                             "M_estabilizante": cs[0].get("M_estabilizante"), "M_volcante": cs[0].get("M_volcante"),
                             "q": [v for c in cs for v in c["q"]],
                             "asentamiento_max_mm": max(c["asentamiento_max_mm"] for c in cs)})

        presiones_extra = []
        if all(r_.get("presiones_extra") for r_ in rs):
            for k in range(min(len(r_["presiones_extra"]) for r_ in rs)):
                p0 = rs[0]["presiones_extra"][k]
                presiones_extra.append({"grupo": p0["grupo"], "nombre": p0["nombre"],
                                        "q": [v for r_ in rs for v in r_["presiones_extra"][k]["q"]]})
        offs = {}
        acum = 0.0
        for n_t, r in zip(idx, rs):
            offs[n_t] = acum - r["x0"]
            acum += r["L"]

        def peor(clave):
            """La peor verificación de cada tipo entre los tramos (por nombre), indicando el tramo."""
            import re as _re
            mejor = {}
            for n_t, r in zip(idx, rs):
                for v in r[clave]:
                    nom = v["verificacion"]
                    if nom.startswith("Pedestal como muro: carga axial"):
                        # posición a lo largo de toda la fundación (no la del tramo)
                        nom2 = _re.sub(r"x = (-?\d+(?:\.\d+)?) m", lambda m_: f"x = {float(m_.group(1)) + offs[n_t]:.2f} m", nom)
                        mejor[(nom2, n_t)] = {**v, "verificacion": nom2}
                        continue
                    if nom not in mejor or (v.get("razon") or 0) > (mejor[nom].get("razon") or 0):
                        quien = (f"viga de fundación {lineas[n_t]['ids'][0]}" if lineas[n_t].get("clase") == "viga" else
                                 f"tramo {lineas[n_t].get('orden')}" if lineas[n_t].get("orden") else f"elemento {(lineas[n_t].get('ids') or [n_t + 1])[0]}")
                        mejor[nom] = {**v, "notas": list(v.get("notas") or []) + ([quien] if len(rs) > 1 else [])}
            return list(mejor.values())
        ok = [s for s in servicio if s["estable"]]
        r0 = rs[0]
        grupo_id = str(lineas[idx[0]].get("grupo") or g) if len({str(lineas[i].get("grupo")) for i in idx}) == 1 else g
        out.append({
            "grupo": grupo_id, "lineas": idx, "x": x, "tramos": tramos, "presiones_extra": presiones_extra, "L": L, "x0": 0.0, "x1": L, "EI": r0["EI"], "peso_propio_tonf_m": r0["peso_propio_tonf_m"],
            "seccion": r0["seccion"], "apoyos": apoyos, "servicio": servicio,
            "resumen_suelo": {
                **estabilidad(servicio, pf_base),
                "FU_presion_max": max((s["FU_presion"] for s in ok), default=0.0),
                "combo_presion": max(ok, key=lambda s: s["FU_presion"])["combo"] if ok else "",
                "FS_desliz_min": min((s["FS_deslizamiento"] for s in ok if s.get("FS_deslizamiento")), default=None),
                "inestables": [s["combo"] for s in servicio if not s["estable"]],
                "q_adm": r0["resumen_suelo"]["q_adm"], "q_adm_eventual": r0["resumen_suelo"]["q_adm_eventual"],
                "fs_desliz_exigido": pf_base.fs_deslizamiento,
                "nota_deslizamiento": r0["resumen_suelo"]["nota_deslizamiento"] + (
                    f". {'Losa de fundación' if all(lineas[i].get('losa') for i in idx) else 'Sistema de fundación'} de {len(rs)} elementos unidos, analizado como un todo: presión máxima y área en "
                    "compresión de toda la fundación; hormigón: la peor verificación de sus tramos" if len(rs) > 1 else ""),
            },
            "viga": peor("viga"), "zapata": peor("zapata"), "pedestal": peor("pedestal"), "n_tramos": len(rs),
        })
    return out
