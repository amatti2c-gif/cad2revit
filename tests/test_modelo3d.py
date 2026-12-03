"""Modelo 3D (pestaña 6, modo 3D): malla, cargas, análisis y diseño de un galpón chico con pilares, vigas y muros."""

import sys

import numpy as np
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from sap.eje_cargas import ParametrosCargas  # noqa: E402
from sap.modelo3d import analizar3d, cargas3d, mallar3d  # noqa: E402

DIMS = {"d": 0.2, "bf": 0.1, "t": 0.004}


def galpon(con_muros=True):
    pil = []
    for i, (x, y) in enumerate([(0, 0), (6, 0), (6, 4), (0, 4)]):
        pil.append({"id": f"P{i}", "seccion": "200x100x4", "material": "acero", "p0": [x, y, 0], "p1": [x, y, 3],
                    "giro": 0, "dims": DIMS})
    vig = []
    esq = [(0, 0), (6, 0), (6, 4), (0, 4)]
    for i in range(4):
        a, b = esq[i], esq[(i + 1) % 4]
        vig.append({"id": f"V{i}", "seccion": "200x100x4", "material": "acero", "tipo": "viga", "costanera": False,
                    "p0": [a[0], a[1], 3], "p1": [b[0], b[1], 3], "giro": 0, "dims": DIMS})
    vig.append({"id": "C1", "seccion": "C", "material": "acero", "tipo": "viga", "costanera": True,
                "p0": [0, 2, 3], "p1": [6, 2, 3], "giro": 0, "dims": DIMS})
    muros = []
    if con_muros:
        muros.append({"id": "M1", "tipo": "Marco plataforma", "material": "madera", "a": [0, 0], "b": [6, 0], "largo": 6,
                      "z0": 0, "espesor": 0.12, "nucleo": 0.09, "perfil": [[0, 3], [6, 3]],
                      "vanos": [{"t0": 2, "t1": 3, "z0": 0, "z1": 2.1, "puerta": True}]})
        muros.append({"id": "M2", "tipo": "Marco plataforma", "material": "madera", "a": [6, 0], "b": [6, 4], "largo": 4,
                      "z0": 0, "espesor": 0.12, "nucleo": 0.09, "perfil": [[0, 3], [4, 3]], "vanos": []})
    return {"tipo_archivo": "cad2revit-modelo-3d", "nombre": "galpón", "pilares": pil, "vigas": vig, "muros": muros}


def test_malla_3d():
    mod = mallar3d(galpon(), malla=0.5)
    assert mod.areas and mod.barras
    assert "C1" in mod.excluidos_auto
    # los nudos de los muros comparten los de pilares y vigas en sus bordes
    for nombre, ns, _ in mod.areas:
        assert all(n in mod.nudos for n in ns)
    assert not mod.sin_apoyo


def test_analisis_3d_marco():
    mod = mallar3d(galpon(False))
    c = cargas3d(mod, ParametrosCargas())
    r = analizar3d(mod, c, ParametrosCargas())
    assert r["acero"] and r["masa_participante"]["X"] > 0.85 and r["masa_participante"]["Y"] > 0.85
    # equilibrio vertical en D: la reacción suma el peso
    d = next(x for x in r["casos"] if x["caso"] == "DEAD")
    assert d["Rz"] > 0
    assert all(a["razon"] >= 0 for a in r["acero"])


def test_analisis_3d_con_muros():
    mod = mallar3d(galpon())
    c = cargas3d(mod, ParametrosCargas())
    r = analizar3d(mod, c, ParametrosCargas())
    assert r["madera"], "debe verificar los muros"
    assert all(m["FU"] >= 0 for m in r["madera"])
    # los muros rigidizan: el periodo fundamental baja respecto al marco solo
    r0 = analizar3d(mallar3d(galpon(False)), cargas3d(mallar3d(galpon(False)), ParametrosCargas()), ParametrosCargas())
    assert r["periodos"][0] < r0["periodos"][0]


def _portico(con_longitudinal=True):
    """Pórticos con la viga inclinada 2,5 cm al lado de los pilares y 5 cm sobre su cabeza (como en Revit), tubos
    circulares sin espesor y vigas «300x100x3» con dimensiones de familia que no calzan con el nombre."""
    pil, vig = [], []
    for i, x in enumerate((0.0, 3.0, 6.0)):
        pil.append({"id": f"A{i}", "seccion": "PILAR CIRCULAR D240mm", "p0": [x, 0, 0.2], "p1": [x, 0, 2.6065], "dims": {}})
        pil.append({"id": f"B{i}", "seccion": "PILAR CIRCULAR D140mm", "p0": [x, -3.334, 0.2], "p1": [x, -3.334, 3.085], "dims": {}})
        vig.append({"id": f"T{i}", "seccion": "300x100x3", "tipo": "viga", "p0": [x + 0.025, 0, 2.655], "p1": [x + 0.025, -9.975, 4.09],
                    "giro": 90, "dims": {"d": 0.05, "bf": 0.15, "t": 0.003}})
    if con_longitudinal:
        vig.append({"id": "L1", "seccion": "300x100x3", "tipo": "viga", "p0": [0, 0.026, 2.655], "p1": [6, 0.026, 2.655], "dims": {}})
        vig.append({"id": "L2", "seccion": "300x100x3", "tipo": "viga", "p0": [0, -3.31, 3.135], "p1": [6, -3.31, 3.135], "dims": {}})
    return {"pilares": pil, "vigas": vig, "muros": []}


def test_uniones_con_excentricidad():
    mod = mallar3d(_portico())
    assert not mod.sin_apoyo
    assert mod.secciones["PILAR_CIRCULAR_D240mm"]["forma"] == "Pipe"
    # en la familia d 50 < b 150 (escala ½): el nombre va como ancho × alto → alto 100, ancho 300; con giro 90°, los 300
    # mm quedan verticales (como la viga de la pérgola, de 15 cm de alto en Revit)
    assert mod.secciones["300x100x3"] == {"forma": "Box", "material": "ACERO", "d": 0.1, "bf": 0.3, "t": 0.003}
    r = analizar3d(mod, cargas3d(mod, ParametrosCargas()), ParametrosCargas())
    assert r["acero"]


def test_mecanismo_explicado():
    import pytest
    from sap.modelo3d import ModeloInestable
    mod = mallar3d(_portico(False))
    with pytest.raises(ModeloInestable, match="dirección X"):
        analizar3d(mod, cargas3d(mod, ParametrosCargas()), ParametrosCargas())


def test_apoyos_y_uniones_editados():
    base = mallar3d(_portico())
    n, p = next((n, p) for n, p in base.nudos.items() if base.apoyos.get(n) == "rotula")
    clave = ",".join(f"{c:.4f}" for c in p)
    mod = mallar3d(_portico(), opciones={"apoyos_nudo": {clave: "empotrado"}, "uniones": {"T1": {"i": "rotula"}}})
    m = next(k for k, q in mod.nudos.items() if q == p)
    assert mod.apoyos[m] == "empotrado"
    assert any(v[0] or v[1] for f, v in mod.liberaciones.items() if mod.origen[f] == "T1")
    libre = mallar3d(_portico(), opciones={"apoyos_nudo": {clave: "libre"}})
    assert all(q != p for k, q in libre.nudos.items() if k in libre.apoyos)


def test_envolvente_viento_en_equilibrio():
    """Techo y cerramiento de Revit (sin rigidez): reciben peso, Lr y viento y los llevan a la barra más cercana;
    las reacciones equilibran exactamente lo aplicado."""
    d = _portico()
    d["superficies"] = [{"id": "R1", "categoria": "Cubiertas", "tipo": "Zinc", "triangulos": [
        [[0, 0, 2.75], [6, 0, 2.75], [6, -3.334, 3.22]], [[0, 0, 2.75], [6, -3.334, 3.22], [0, -3.334, 3.22]]]},
        {"id": "P1", "categoria": "Modelos genéricos", "tipo": "Panel", "triangulos": [
            [[0, -3.334, 0.2], [6, -3.334, 0.2], [6, -3.334, 3.1]], [[0, -3.334, 0.2], [6, -3.334, 3.1], [0, -3.334, 3.1]]]}]
    mod = mallar3d(d)
    assert sorted(s["tipo"] for s in mod.superficies) == ["muro", "techo"]
    c = cargas3d(mod, ParametrosCargas())
    assert c.barras_pt and "W+Y_Z+" in c.patrones and "W+Y_Z-" in c.patrones
    r = analizar3d(mod, c, ParametrosCargas())
    import math as _m
    largo = {f: _m.dist(mod.nudos[a], mod.nudos[b]) for f, a, b, _ in mod.barras}
    for cs in r["casos"]:
        ap = c.envolvente["por_barra"].get(cs["caso"])
        if ap:                                     # envolvente + viento en las barras que quedan sin cubrir
            fy = ap["Fy"] + sum(w[2][1] * largo[w[0]] for w in c.barras if w[1] == cs["caso"])
            fz = ap["Fz"] + sum(w[2][2] * largo[w[0]] for w in c.barras if w[1] == cs["caso"])
            assert abs(cs["Ry"] + fy) < 1e-3 and abs(cs["Rz"] + fz) < 1e-3
    # el techo de Revit reemplaza al ancho tributario: su peso es 30 kgf/m² × área y el del panel 15 kgf/m² × área
    pc = ParametrosCargas()
    peso = -sum(f[3][2] for f in c.barras_pt if f[1] == "DEAD")
    esperado = pc.peso_techo * c.envolvente["area_techo"] + pc.peso_cerramiento * c.envolvente["area_cerramientos"]
    assert abs(peso - esperado) < 1e-6 and abs(c.envolvente["area_cerramientos"] - 6 * 2.9) < 0.01
    assert not [b for b in c.barras if b[1] == "DEAD"], "con techo de Revit no se usa el ancho tributario"


def test_viento_en_barras_sin_cerramiento():
    """Pilar suelto Ø240 de 2,4 m: w = qz·G·Cf·D (Cf 1,2 en tubos) en la dirección del viento; la viga paralela al
    viento no recibe nada."""
    from sap.eje_cargas import q_viento
    d = {"pilares": [{"id": "P", "seccion": "PILAR CIRCULAR D240mm", "p0": [0, 0, 0], "p1": [0, 0, 2.4], "dims": {"t": 0.003}}],
         "vigas": [{"id": "V", "seccion": "300x100x3", "tipo": "viga", "p0": [0, 0, 2.4], "p1": [4, 0, 2.4], "dims": {}}],
         "muros": []}
    pc = ParametrosCargas()
    mod = mallar3d(d, apoyo_pilares="empotrado")
    c = cargas3d(mod, pc)
    pil = next(f for f, r in mod.roles.items() if r == "pilar")
    w1 = [x for x in c.barras if x[0] == pil and x[1] == "W+X"]
    esperado = q_viento(pc, 1.2) * pc.g_rafaga * 1.2 * 0.24
    assert len(w1) == 1 and abs(w1[0][2][0] - esperado) < 1e-9 and abs(w1[0][2][1]) < 1e-12
    viga = [f for f, r in mod.roles.items() if r != "pilar"]
    assert not [x for x in c.barras if x[0] in viga and x[1] == "W+X"]          # paralela al viento X
    assert [x for x in c.barras if x[0] in viga and x[1] == "W+Y"]               # normal al viento Y


def test_estructura_sin_cubierta():
    """Sin cubierta: sin peso de techo, sin Lr y sin succión de techo; queda el viento sobre las barras."""
    pc = ParametrosCargas(sin_cubierta=True)
    mod = mallar3d(_portico())
    c = cargas3d(mod, pc)
    assert not [b for b in c.barras if b[1] in ("DEAD", "LR")]
    w = [b for b in c.barras if b[1] == "W+X"]
    # sin succión de techo: solo viento lateral en barras (los pilares unidos con 25 mm de excentricidad quedan apenas
    # inclinados y dan una componente vertical despreciable)
    assert w and all(abs(b[2][2]) < 1e-4 for b in w)
    con = cargas3d(mallar3d(_portico()), ParametrosCargas())
    assert [b for b in con.barras if b[1] == "LR"]


def test_fundaciones_del_modelo_3d():
    """Los apoyos se agrupan en líneas (dos filas de pilares → dos fundaciones corridas en X); en cada línea las
    reacciones verticales suman lo del modelo y la fundación se analiza con el mismo cálculo del eje."""
    import json
    from sap.fundacion import ParametrosFundacion, analizar_fundacion
    from sap.modelo3d import apoyos_de_linea, lineas_fundacion
    mod = mallar3d(_portico())
    c = cargas3d(mod, ParametrosCargas())
    r = json.loads(json.dumps(analizar3d(mod, c, ParametrosCargas()), default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o)))
    ls = lineas_fundacion(r["apoyos"])
    assert [len(l_["apoyos"]) for l_ in ls] == [3, 3] and all(l_["eje"] == "X" for l_ in ls)
    rz = sum(a["casos"]["DEAD"][1] for l_ in ls for a in apoyos_de_linea(l_))
    assert abs(rz - next(x for x in r["casos"] if x["caso"] == "DEAD")["Rz"]) < 1e-6
    # sin sismo vertical por defecto (NCh433 5.8.2): no hay EZ
    assert all("EX" in a["casos"] and "EZ" not in a["casos"] and "EY" not in a["casos"] for a in apoyos_de_linea(ls[0]))
    f = analizar_fundacion(apoyos_de_linea(ls[0]), r["combos_lrfd"], r["patrones"], ParametrosFundacion())
    assert f["servicio"] and f["viga"] and f["resumen_suelo"]["FU_presion_max"] > 0


def _fundaciones_revit(y_filas, x0=-0.2, x1=6.2, tramos=2):
    """Zapatas corridas 60×25 cm en tramos (como se modelan por vano en Revit) con sobrecimiento 20×75 cm encima."""
    els = []
    paso = (x1 - x0) / tramos
    for k, y in enumerate(y_filas):
        for i in range(tramos):
            a, b = x0 + i * paso, x0 + (i + 1) * paso
            els.append({"id": f"Z{k}{i}", "clase": "zapata_corrida", "tipo": "Zapata 60", "a": [a, y], "b": [b, y], "largo": paso,
                        "ancho": 0.6, "z_inf": -0.80, "z_sup": -0.55})
        els.append({"id": f"S{k}", "clase": "muro", "tipo": "Sobrecimiento 20", "a": [x0, y], "b": [x1, y], "largo": x1 - x0,
                    "ancho": 0.2, "z_inf": -0.55, "z_sup": 0.20})
    return {"tipo_archivo": "cad2revit-fundaciones", "niveles": [{"nombre": "NIVEL TERRENO NATURAL", "z": 0.0}], "elementos": els}


def test_fundaciones_con_geometria_de_revit():
    import json
    from sap.fundacion import ParametrosFundacion, analizar_fundacion
    from sap.modelo3d import apoyos_de_linea, lineas_desde_revit
    import dataclasses
    mod = mallar3d(_portico())
    r = json.loads(json.dumps(analizar3d(mod, cargas3d(mod, ParametrosCargas()), ParametrosCargas()),
                              default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o)))
    ls, avisos = lineas_desde_revit(r["apoyos"], _fundaciones_revit([0.0, -3.334]), r["origen_xy"])
    assert len(ls) == 2 and not avisos, avisos
    for l_ in ls:
        g = l_["geometria"]
        assert abs(l_["x1"] - 6.4) < 1e-6 and len(l_["apoyos"]) == 3          # los dos tramos se juntaron
        assert abs(g["b_zapata"] - 0.6) < 1e-9 and abs(g["h_zapata"] - 0.25) < 1e-9
        assert abs(g["b_pedestal"] - 0.2) < 1e-9 and abs(g["h_pedestal"] - 0.75) < 1e-9 and abs(g["profundidad"] - 0.8) < 1e-9
        f = analizar_fundacion(apoyos_de_linea(l_), r["combos_lrfd"], r["patrones"], dataclasses.replace(ParametrosFundacion(), **g),
                               x0=l_["x0"], x1=l_["x1"])
        assert abs(f["L"] - 6.4) < 1e-6
    # una fila sin fundación en Revit: sus apoyos van a una línea automática, con aviso
    ls2, av2 = lineas_desde_revit(r["apoyos"], _fundaciones_revit([0.0]), r["origen_xy"])
    assert len(ls2) == 2 and any("no caen" in a for a in av2) and ls2[1]["nombre"].endswith("(automática)")


def test_emparrillado_3d_de_fundaciones():
    """Sin cruces, el emparrillado da la misma flexión, corte y carga en el suelo que el análisis por eje; con zapatas
    transversales queda unido (cruces) y en equilibrio."""
    import dataclasses
    import json
    from sap.fundacion import ParametrosFundacion, analizar_fundacion
    from sap.fundacion3d import analizar_emparrillado
    from sap.modelo3d import apoyos_de_linea, lineas_desde_revit
    mod = mallar3d(_portico())
    r = json.loads(json.dumps(analizar3d(mod, cargas3d(mod, ParametrosCargas()), ParametrosCargas()),
                              default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o)))
    ls, _ = lineas_desde_revit(r["apoyos"], _fundaciones_revit([0.0, -3.334]), r["origen_xy"])
    e = analizar_emparrillado(ls, r["combos_lrfd"], r["patrones"], ParametrosFundacion(una_direccion=False))
    for l_, x in zip(ls, e["lineas"]):
        f2 = analizar_fundacion(apoyos_de_linea(l_), r["combos_lrfd"], r["patrones"],
                                dataclasses.replace(ParametrosFundacion(), **l_["geometria"]), x0=l_["x0"], x1=l_["x1"])
        for a, b in zip(x["viga"][:3], f2["viga"][:3]):
            va = a.get("Mu_tonfm") if a.get("Mu_tonfm") is not None else a["Vu_tonf"]
            vb = b.get("Mu_tonfm") if b.get("Mu_tonfm") is not None else b["Vu_tonf"]
            assert abs(va - vb) < 1e-6 * max(1, abs(vb)), (a["verificacion"], va, vb)
        nd3 = next(s for s in x["servicio"] if s["combo"] == "D")["N"]
        nd2 = next(s for s in f2["servicio"] if s["combo"] == "D")["N"]
        assert abs(nd3 - nd2) < 1e-6
    f = _fundaciones_revit([0.0, -3.334])
    for k, xx in enumerate((0.0, 6.0)):
        f["elementos"].append({"id": f"T{k}", "clase": "zapata_corrida", "tipo": "Z", "a": [xx, 0.3], "b": [xx, -3.634],
                               "largo": 3.93, "ancho": 0.6, "z_inf": -0.8, "z_sup": -0.55})
    ls, _ = lineas_desde_revit(r["apoyos"], f, r["origen_xy"])
    e = analizar_emparrillado(ls, r["combos_lrfd"], r["patrones"], ParametrosFundacion())
    assert e["conjunto"]["cruces"] == 4
    n_lineas = sum(next(s for s in x["servicio"] if s["combo"] == "D")["N"] for x in e["lineas"])
    assert abs(n_lineas - next(g for g in e["conjunto"]["servicio"] if g["combo"] == "D")["N"]) < 1e-6


def test_cimiento_en_anillo():
    """Un cimiento en anillo (losa de fundación con hueco) se modela por su línea media; los dados sobre él no son
    fundaciones y el radier lleno no se modela."""
    import math
    from sap.modelo3d import _desplazar, preparar_fundaciones_revit
    eje = [(10 * math.cos(t), 5 * math.sin(t)) for t in [2 * math.pi * k / 16 for k in range(16)]]
    ext, inte = _desplazar(eje, -0.15), _desplazar(eje, 0.15)
    fund = {"elementos": [
        {"id": "C", "clase": "losa", "tipo": "Cimiento", "a": [-10, 0], "b": [10, 0], "largo": 20.3, "ancho": 10.3, "z_inf": -0.3, "z_sup": 0.0,
         "contornos": [[[x, y, 0] for x, y in ext], [[x, y, 0] for x, y in inte]]},
        {"id": "R", "clase": "losa", "tipo": "Radier", "a": [-9.8, 0], "b": [9.8, 0], "largo": 19.6, "ancho": 9.6, "z_inf": 0.0, "z_sup": 0.15,
         "contornos": [[[x, y, 0] for x, y in inte]]},
        {"id": "D", "clase": "zapata", "tipo": "Dado", "a": [9.9, 0], "b": [10.1, 0], "largo": 0.2, "ancho": 0.2, "z_inf": 0.0, "z_sup": 0.2}]}
    els, avisos, extra = preparar_fundaciones_revit(fund)
    assert len(extra["anillos"]) == 1 and abs(extra["anillos"][0]["ancho"] - 0.3) < 0.01
    assert len([e for e in els if e.get("anillo") == "C"]) == 16
    assert [d["id"] for d in extra["dados"]] == ["D"] and [r["id"] for r in extra["radieres"]] == ["R"]


def test_pilares_con_material_hormigon():
    """Un pilar «PILAR CIRCULAR D240mm» con material hormigón en Revit se modela como acero (con aviso); uno de hormigón
    de verdad (sección sin espesor) queda fuera, también con aviso."""
    d = _portico()
    d["pilares"][0]["material"] = "hormigon"
    d["pilares"].append({"id": "HA", "seccion": "30x30", "material": "hormigon", "p0": [9, 0, 0.2], "p1": [9, 0, 3], "dims": {}})
    mod = mallar3d(d)
    origenes = {mod.origen[b[0]] for b in mod.barras}
    assert d["pilares"][0]["id"] in origenes and "HA" not in origenes
    assert any("sección de acero" in a for a in mod.avisos) and any("no se modelan" in a for a in mod.avisos)


def test_nudo_de_convergencia():
    """Vigas radiales que en Revit terminan cerca del centro pero no en el mismo punto: se unen en un nudo común."""
    import math as m_
    pil = [{"id": f"P{i}", "seccion": "200x100x4", "p0": [6 * m_.cos(a), 6 * m_.sin(a), 0], "p1": [6 * m_.cos(a), 6 * m_.sin(a), 3], "dims": {}}
           for i, a in enumerate([2 * m_.pi * k / 6 for k in range(6)])]
    vig = []
    for i, a in enumerate([2 * m_.pi * k / 6 for k in range(6)]):
        off = 0.05 * m_.cos(3 * a + 1)                                    # cada una termina 2–5 cm distinta del centro
        vig.append({"id": f"R{i}", "seccion": "200x100x4", "tipo": "viga", "p0": [6 * m_.cos(a), 6 * m_.sin(a), 3],
                    "p1": [off, -off, 4], "dims": {}})
    mod = mallar3d({"pilares": pil, "vigas": vig, "muros": []})
    assert len(mod.nudos_convergencia) == 1 and mod.nudos_convergencia[0]["n"] == 6
    # cada viga conserva su eje de Revit; su extremo se une al nudo central con un enlace rígido corto (≤ 5 cm)
    c = np.array(mod.nudos_convergencia[0]["p"])
    hub = min(mod.nudos, key=lambda n: np.linalg.norm(np.array(mod.nudos[n]) - c))
    assert np.linalg.norm(np.array(mod.nudos[hub]) - c) < 0.02
    # las 6 vigas llegan al nudo central: directo (desfase ≤ 3 cm) o por un enlace rígido corto
    def llega(i):
        ns = {n for b in mod.barras if mod.origen[b[0]] == f"R{i}" for n in b[1:3]}
        if hub in ns:
            return True
        return any(mod.roles[b[0]] == "enlace" and hub in b[1:3] and (set(b[1:3]) & ns) for b in mod.barras)
    assert all(llega(i) for i in range(6))
    enl = [b for b in mod.barras if mod.roles[b[0]] == "enlace" and hub in b[1:3]]
    assert all(m_.dist(mod.nudos[b[1]], mod.nudos[b[2]]) <= 0.06 for b in enl)
    assert any("no terminan en el mismo punto" in a for a in mod.avisos)
    analizar3d(mod, cargas3d(mod, ParametrosCargas()), ParametrosCargas())


def test_fundacion_en_anillo_como_una_sola():
    """Los tramos de un cimiento en anillo se informan como UNA fundación: largo total, % de área en compresión de toda
    la fundación y posiciones de los apoyos a lo largo del recorrido."""
    import json
    import math as m_
    from sap.fundacion import ParametrosFundacion
    from sap.fundacion3d import analizar_emparrillado
    from sap.modelo3d import _desplazar, lineas_desde_revit
    ang = [2 * m_.pi * k / 8 for k in range(8)]
    eje = [(6 * m_.cos(a), 6 * m_.sin(a)) for a in ang]
    pil = [{"id": f"P{i}", "seccion": "PILAR CIRCULAR D140mm", "p0": [x, y, 0.0], "p1": [x, y, 3], "dims": {"t": 0.003}} for i, (x, y) in enumerate(eje)]
    vig = [{"id": f"V{i}", "seccion": "200x100x4", "tipo": "viga", "p0": [*eje[i], 3], "p1": [*eje[(i + 1) % 8], 3], "dims": {}} for i in range(8)]
    mod = mallar3d({"pilares": pil, "vigas": vig, "muros": []}, apoyo_pilares="empotrado")
    r = json.loads(json.dumps(analizar3d(mod, cargas3d(mod, ParametrosCargas()), ParametrosCargas()),
                              default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o)))
    ox, oy = r["origen_xy"]
    ext, inte = _desplazar(eje, -0.15), _desplazar(eje, 0.15)
    fund = {"elementos": [{"id": "C", "clase": "losa", "tipo": "Cimiento", "a": [-6, 0], "b": [6, 0], "largo": 12.3, "ancho": 12.3,
                           "z_inf": -0.3, "z_sup": 0.0, "contornos": [[[x, y, 0] for x, y in ext], [[x, y, 0] for x, y in inte]]}]}
    ls, _ = lineas_desde_revit(r["apoyos"], fund, (ox, oy))
    e = analizar_emparrillado(ls, r["combos_lrfd"], r["patrones"], ParametrosFundacion())
    assert len(e["fundaciones"]) == 1
    f = e["fundaciones"][0]
    assert f["n_tramos"] == 8 and abs(f["L"] - sum(x["L"] for x in e["lineas"])) < 1e-9 and len(f["apoyos"]) == 8
    xs = sorted(a["x"] for a in f["apoyos"])
    assert xs[-1] - xs[0] > 0.7 * f["L"]                       # posiciones a lo largo de toda la fundación
    assert 0 < f["resumen_suelo"]["pct_compresion_min"] <= 1


def test_sistema_zapatas_y_vigas_como_un_todo():
    """Zapatas aisladas unidas por vigas de fundación: forman un sistema que se verifica como un todo sobre el suelo;
    las vigas se diseñan solo como vigas de hormigón armado (sin ala ni pedestal)."""
    import json
    from sap.fundacion import ParametrosFundacion
    from sap.fundacion3d import analizar_emparrillado
    from sap.modelo3d import lineas_desde_revit
    d = _portico()
    mod = mallar3d(d, apoyo_pilares="empotrado")
    r = json.loads(json.dumps(analizar3d(mod, cargas3d(mod, ParametrosCargas()), ParametrosCargas()),
                              default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o)))
    els = []
    for c in d["pilares"]:
        x, y = c["p0"][0], c["p0"][1]
        els.append({"id": f"Z{c['id']}", "clase": "zapata", "tipo": "Zapata 100", "a": [x - 0.5, y], "b": [x + 0.5, y], "largo": 1.0,
                    "ancho": 1.0, "z_inf": -0.8, "z_sup": -0.4})
    for k, y in enumerate((0.0, -3.334)):
        for i, (x0, x1) in enumerate(((0.5, 2.5), (3.5, 5.5))):
            els.append({"id": f"VF{k}{i}", "clase": "viga", "tipo": "Viga fundación 20x40", "a": [x0, y], "b": [x1, y], "largo": 2.0,
                        "ancho": 0.2, "z_inf": -0.8, "z_sup": -0.4})
    fund = {"elementos": els, "niveles": [{"nombre": "Terreno", "z": 0.0}]}
    ls, _ = lineas_desde_revit(r["apoyos"], fund, r["origen_xy"])
    e = analizar_emparrillado(ls, r["combos_lrfd"], r["patrones"], ParametrosFundacion())
    # zapatas + vigas unidas = UN sistema de fundación por fila (las vigas van solo en X: 2 filas independientes)
    assert len(e["fundaciones"]) == 2 and all(len(f["lineas"]) == 5 for f in e["fundaciones"])
    assert all(f["resumen_suelo"]["FU_presion_max"] > 0 for f in e["fundaciones"])
    # cada viga de fundación se diseña solo como viga de hormigón armado (sin ala ni pedestal), pero apoya en el suelo
    for i, l_ in zip(range(len(ls)), e["lineas"]):
        if ls[i]["clase"] == "viga":
            assert l_["pedestal"] == [] and not any(v["verificacion"].startswith("Ala") for v in l_["zapata"])
            assert l_["resumen_suelo"] is not None
    # toda la carga de servicio D baja al suelo por el sistema
    n_f = sum(next(s for s in f["servicio"] if s["combo"] == "D")["N"] for f in e["fundaciones"])
    n_tot = next(g for g in e["conjunto"]["servicio"] if g["combo"] == "D")["N"]
    assert abs(n_f - n_tot) < 1e-6 * max(1, n_tot)


def test_agregar_y_eliminar_elementos_de_fundacion():
    """Edición de la app sobre la geometría de Revit: eliminar una viga separa el sistema; agregar una viga en Y une
    las dos filas en un solo sistema."""
    import json
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.servidor import _editar_fund
    from sap.fundacion import ParametrosFundacion
    from sap.fundacion3d import analizar_emparrillado
    from sap.modelo3d import lineas_desde_revit
    d = _portico()
    mod = mallar3d(d, apoyo_pilares="empotrado")
    r = json.loads(json.dumps(analizar3d(mod, cargas3d(mod, ParametrosCargas()), ParametrosCargas()),
                              default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o)))
    els = []
    for c in d["pilares"]:
        x, y = c["p0"][0], c["p0"][1]
        els.append({"id": f"Z{c['id']}", "clase": "zapata", "tipo": "Zapata 100", "a": [x - 0.5, y], "b": [x + 0.5, y], "largo": 1.0,
                    "ancho": 1.0, "z_inf": -0.8, "z_sup": -0.4})
    for k, y in enumerate((0.0, -3.334)):
        for i, (x0, x1) in enumerate(((0.5, 2.5), (3.5, 5.5))):
            els.append({"id": f"VF{k}{i}", "clase": "viga", "tipo": "Viga fundación 20x40", "a": [x0, y], "b": [x1, y], "largo": 2.0,
                        "ancho": 0.2, "z_inf": -0.8, "z_sup": -0.4})
    fund0 = {"elementos": els, "niveles": [{"nombre": "Terreno", "z": 0.0}]}

    def n_sistemas(edicion):
        fund, av = _editar_fund(fund0, edicion)
        ls, _ = lineas_desde_revit(r["apoyos"], fund, r["origen_xy"])
        return len(analizar_emparrillado(ls, r["combos_lrfd"], r["patrones"], ParametrosFundacion())["fundaciones"]), av

    assert n_sistemas(None)[0] == 2
    n, av = n_sistemas({"eliminados": ["VF00"]})
    assert n == 3 and "eliminado" in av[0]
    x0 = d["pilares"][0]["p0"][0]
    nuevo = {"id": "APP-1", "clase": "viga", "a": [x0, -0.5], "b": [x0, -2.834], "ancho": 0.2, "z_inf": -0.8, "z_sup": -0.4}
    n, av = n_sistemas({"agregados": [nuevo]})
    assert n == 1 and "agregado" in av[0]
    # un elemento agregado mal definido se ignora
    assert len(_editar_fund(fund0, {"agregados": [{**nuevo, "ancho": -1}]})[0]["elementos"]) == len(els)


def test_cimiento_en_grilla_losa_con_huecos():
    """Cimientos en grilla dibujados en Revit como UNA losa con un hueco por paño: se modelan todas las bandas por su
    línea media (no solo el hueco mayor), unidas en una sola fundación; un paño sin hueco es losa llena y se avisa."""
    from sap.modelo3d import preparar_fundaciones_revit
    w, ax, ay, nx, ny = 0.5, 3.0, 2.5, 4, 3
    X, Y = nx * ax + (nx + 1) * w, ny * ay + (ny + 1) * w
    ext = [[0, 0, 0], [X, 0, 0], [X, Y, 0], [0, Y, 0]]
    huecos = [[[w + i * (ax + w), w + j * (ay + w), 0], [w + i * (ax + w), w + j * (ay + w) + ay, 0],
               [w + i * (ax + w) + ax, w + j * (ay + w) + ay, 0], [w + i * (ax + w) + ax, w + j * (ay + w), 0]]
              for i in range(nx) for j in range(ny)]

    def losa(hs):
        return {"elementos": [{"id": "L1", "clase": "losa", "tipo": "CIMIENTO", "a": [0, Y / 2], "b": [X, Y / 2], "largo": X,
                               "ancho": Y, "z_inf": -0.5, "z_sup": 0.0, "contornos": [ext] + hs}]}
    els, av, ex = preparar_fundaciones_revit(losa(huecos))
    assert len(els) == 9 and all(abs(e["ancho"] - 0.5) < 1e-6 and e["anillo"] == "L1" for e in els)
    horiz = sorted(round(e["a"][1], 3) for e in els if abs(e["a"][1] - e["b"][1]) < 1e-6)
    assert horiz == [0.25, 3.25, 6.25, 9.25]
    assert all(abs(abs(e["b"][0] - e["a"][0]) - (X - w)) < 1e-6 for e in els if abs(e["a"][1] - e["b"][1]) < 1e-6)
    assert len(ex["anillos"][0]["huecos"]) == 12 and "grilla" in av[0]
    # un paño lleno (sin hueco): sigue siendo grilla, avisando la zona de losa llena
    els2, av2, _ = preparar_fundaciones_revit(losa(huecos[1:]))
    assert els2 and "losa llena" in av2[0]
    # losa con una sola abertura chica: radier, no anillo
    _, av3, ex3 = preparar_fundaciones_revit(losa([[[5, 4, 0], [5, 5, 0], [6, 5, 0], [6, 4, 0]]]))
    assert not ex3["anillos"] and ex3["radieres"]


def test_memoria_con_modelo_3d():
    """La memoria de cálculo admite modelos 3D (análisis, acero y fundaciones), y la fundación se puede quitar."""
    import io
    import json
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from docx import Document
    from app.memoria import generar_memoria, observaciones, opciones_por_defecto
    from sap.fundacion import ParametrosFundacion
    from sap.fundacion3d import analizar_emparrillado
    from sap.modelo3d import lineas_fundacion
    mod = mallar3d(_portico(), apoyo_pilares="empotrado")
    r = json.loads(json.dumps(analizar3d(mod, cargas3d(mod, ParametrosCargas()), ParametrosCargas()),
                              default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o)))
    ls = lineas_fundacion(r["apoyos"])
    emp = analizar_emparrillado(ls, r["combos_lrfd"], r["patrones"], ParametrosFundacion())
    fun = json.loads(json.dumps({"fundaciones": [{"nombre": f"Fundación {k + 1}", "resultado": {kk: v for kk, v in fg.items() if kk != "lineas"}}
                                                 for k, fg in enumerate(emp["fundaciones"])]},
                                default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o)))
    m = {"nombre": "3d-PORTICO.modelo3d_A.json", "resultado": r, "ajustes": {}, "fundacion": fun}

    def titulos(modelo):
        d = Document(io.BytesIO(generar_memoria("p", [], [], {}, {}, [], [modelo])))
        return [p.text for p in d.paragraphs if p.style.name.startswith("Heading")]
    t = titulos(m)
    assert any("Diseño de elementos de acero" in x for x in t) and any("Fundaciones del Modelo 3D PORTICO A" in x for x in t)
    assert not any("Fundaciones" in x for x in titulos({**m, "fundacion": None}))
    assert isinstance(observaciones([], [], opciones_por_defecto()["capitulos"], [m]), list)
    # figuras del modelo 3D para la memoria (PNG)
    from app import figuras as F
    fun_l = json.loads(json.dumps({"lineas": [{**{k: v for k, v in l_.items() if k in ("A", "dir", "geometria")}, "resultado": rr}
                                              for l_, rr in zip(ls, emp["lineas"])],
                                   "fundaciones": [{"lineas": fg["lineas"], "resultado": fg} for fg in emp["fundaciones"]]},
                                  default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o)))
    for png in (F.modelo_3d(r), F.diseno_3d(r), F.modo_3d(r, "X"), F.modo_3d(r, "Y"), F.planta_fundaciones_3d(fun_l)):
        assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 5000


def test_techo_por_ancho_tributario():
    """La cubierta carga las vigas de techo según su espaciamiento: vigas en y = 0, 1 y 3 m bajo un techo de 3 m de
    ancho → anchos tributarios 0,5, 1,5 y 1,0 m (17 %, 50 % y 33 % del peso)."""
    pil, vig = [], []
    for k, y in enumerate((0.0, 1.0, 3.0)):
        for i, x in enumerate((0.0, 6.0)):
            pil.append({"id": f"P{k}{i}", "seccion": "PILAR CIRCULAR D140mm", "p0": [x, y, 0.0], "p1": [x, y, 3.0], "dims": {}})
        vig.append({"id": f"V{k}", "seccion": "100x100x3", "tipo": "viga", "p0": [0.0, y, 3.0], "p1": [6.0, y, 3.0], "dims": {}})
    z = 3.08
    d = {"pilares": pil, "vigas": vig, "muros": [], "superficies": [{"id": "R1", "categoria": "Roofs", "tipo": "Zinc", "triangulos": [
        [[0, 0, z], [6, 0, z], [6, 3, z]], [[0, 0, z], [6, 3, z], [0, 3, z]]]}]}
    mod = mallar3d(d)
    c = cargas3d(mod, ParametrosCargas())
    tot = {}
    for f_, pat, _, F in c.barras_pt:
        if pat == "DEAD":
            tot[mod.origen[f_]] = tot.get(mod.origen[f_], 0.0) - F[2]
    s = sum(tot.values())
    assert abs(s - ParametrosCargas().peso_techo * 18) < 1e-6 * max(s, 1)
    for v, esperado in (("V0", 0.5 / 3), ("V1", 1.5 / 3), ("V2", 1.0 / 3)):
        assert abs(tot[v] / s - esperado) < 0.03, (v, tot[v] / s)


def test_simetrizar_diferencias_de_modelacion():
    """Estructura simétrica con diferencias de 1 a 2 cm entre elementos simétricos (Revit): se igualan; con un pilar sin
    simétrico, se avisa cuál."""
    from sap.modelo3d import _simetrizar
    els = []
    for x, dx in ((0.0, 0.0), (6.0, 0.015)):
        els.append({"id": f"P{x}", "_pilar": True, "p0": (x + dx, 0.0, 0.0), "p1": (x + dx, 0.0, 3.0)})
        els.append({"id": f"Q{x}", "_pilar": True, "p0": (x, 4.0, 0.0), "p1": (x, 4.0 + dx, 3.0)})
    els.append({"id": "V1", "tipo": "viga", "p0": (0.0, 0.0, 3.0), "p1": (6.02, 0.0, 3.0)})
    els.append({"id": "V2", "tipo": "viga", "p0": (0.0, 4.0, 3.0), "p1": (6.0, 4.01, 3.0)})
    av = _simetrizar(els)
    assert av and "simétrica" in av[0]
    P = {e["id"]: e for e in els}
    assert abs((P["P0.0"]["p0"][0] + P["P6.0"]["p0"][0]) - 2 * 3.0075) < 1e-9 or abs(P["P0.0"]["p0"][0] + P["P6.0"]["p0"][0] - 6.015) < 0.02
    # simetría exacta respecto del eje hallado
    c = (P["P0.0"]["p0"][0] + P["P6.0"]["p0"][0]) / 2
    assert abs((P["V1"]["p0"][0] + P["V1"]["p1"][0]) / 2 - c) < 1e-9
    # un pilar más, sin simétrico: aviso con su id
    els2 = [dict(e) for e in els] + [{"id": "P99", "_pilar": True, "p0": (1.0, 2.0, 0.0), "p1": (1.0, 2.0, 3.0)}]
    els2 += [{"id": f"X{i}", "_pilar": True, "p0": (i, 8.0, 0.0), "p1": (i, 8.0, 3.0)} for i in (0.0, 6.0)]
    av2 = _simetrizar(els2)
    assert any("P99" in a for a in av2)


def test_corte_en_los_dos_ejes():
    """Un cajón ancho y bajo (100 alto × 350 ancho × 3): el corte en el plano del ancho lo resisten las paredes de
    350 mm (φVny mucho mayor que φVn de las almas de 100 mm); un 100x100x3 tiene la misma capacidad en ambos."""
    from sap.diseno_acero import Perfil
    from sap.modelo3d import _capacidades3d, _razon_biaxial
    ancho = Perfil("Box", 0.10, 0.35, 0.0, 0.0, 0.003)
    cap = _capacidades3d(ancho, ancho.props(), 5.0, 5.0, 5.0, 27000.0)
    assert cap["phiVny"] > 2 * cap["phiVn"]          # paredes de 350 × 3 esbeltas al corte: Cv ≈ 0,59 (G4)
    cuad = Perfil("Box", 0.10, 0.10, 0.0, 0.0, 0.003)
    c2 = _capacidades3d(cuad, cuad.props(), 1.0, 1.0, 1.0, 27000.0)
    assert abs(c2["phiVny"] - c2["phiVn"]) < 1e-6 * c2["phiVn"]
    # el mismo corte lateral: el perfil ancho tiene una razón mucho menor que el 100x100x3
    r_ancho = _razon_biaxial(0.0, 0.0, 0.0, 7.5, cap, Vy=7.5, Vz=0.0)["corte"]
    r_cuad = _razon_biaxial(0.0, 0.0, 0.0, 7.5, c2, Vy=7.5, Vz=0.0)["corte"]
    assert r_ancho < r_cuad / 2


def test_sin_pedestal():
    """Alto de pedestal 0: no hay pedestal; ni su verificación como muro ni sus armaduras; el corte, con los estribos
    de la zapata; la memoria no habla de pedestal."""
    import dataclasses
    from sap.fundacion import ParametrosFundacion, disenar_seccion
    pf = dataclasses.replace(ParametrosFundacion(), h_pedestal=0.0, b_zapata=0.36, h_zapata=0.25)
    peor = {"Mpos": (0.5, "C1"), "Mneg": (0.4, "C1"), "V": (1.0, "C1"), "qu": (5.0, "C1"), "H": (0.3, "C1"), "P_apoyo": {}}
    viga, zapata, muro = disenar_seccion(pf, 3.0, peor, [])
    assert muro == []
    assert not any("pedestal" in v["verificacion"].lower() for v in viga + zapata)
    assert not any(v["verificacion"].startswith("Ala") for v in zapata)
    assert any("estribos de la zapata" in v["verificacion"] for v in viga)
    # con pedestal, sí está
    viga2, zapata2, muro2 = disenar_seccion(dataclasses.replace(pf, h_pedestal=0.6, b_pedestal=0.2), 3.0, peor, [])
    assert muro2 and any("pedestal" in v["verificacion"] for v in viga2)


def test_emparrillado_equilibrio_sin_cortes_espurios():
    """Anillo con vigas de fundación que llegan a unos cm de sus esquinas (uniones en cadena, como en el modelo A): los
    esfuerzos deben cumplir el equilibrio (ningún corte mayor que toda la carga) y la suma de las reacciones del suelo
    debe ser la carga aplicada."""
    import json
    import math as m_
    from sap.fundacion import ParametrosFundacion
    from sap.fundacion3d import analizar_emparrillado
    from sap.modelo3d import _desplazar, lineas_desde_revit
    ang = [2 * m_.pi * k / 8 for k in range(8)]
    eje = [(6 * m_.cos(a), 6 * m_.sin(a)) for a in ang]
    pil = [{"id": f"P{i}", "seccion": "PILAR CIRCULAR D140mm", "p0": [x, y, 0.0], "p1": [x, y, 3], "dims": {"t": 0.003}} for i, (x, y) in enumerate(eje)]
    vig = [{"id": f"V{i}", "seccion": "200x100x4", "tipo": "viga", "p0": [*eje[i], 3], "p1": [*eje[(i + 1) % 8], 3], "dims": {}} for i in range(8)]
    mod = mallar3d({"pilares": pil, "vigas": vig, "muros": []}, apoyo_pilares="empotrado")
    r = json.loads(json.dumps(analizar3d(mod, cargas3d(mod, ParametrosCargas()), ParametrosCargas()),
                              default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o)))
    ox, oy = r["origen_xy"]
    ext, inte = _desplazar(eje, -0.18), _desplazar(eje, 0.18)
    els = [{"id": "C", "clase": "losa", "tipo": "Cimiento", "a": [-6, 0], "b": [6, 0], "largo": 12.3, "ancho": 12.3,
            "z_inf": -0.3, "z_sup": 0.0, "contornos": [[[x, y, 0] for x, y in ext], [[x, y, 0] for x, y in inte]]}]
    # vigas de fundación desde unos cm al lado de cada esquina hacia la esquina opuesta del lado (cuerdas interiores)
    for k in (0, 2, 4, 6):
        a, b = np.array(eje[k]), np.array(eje[(k + 2) % 8])
        u = (b - a) / np.linalg.norm(b - a)
        p0, p1 = a + 0.12 * u, b - 0.12 * u
        els.append({"id": f"VF{k}", "clase": "viga", "tipo": "Viga fundación 20x30", "a": p0.tolist(), "b": p1.tolist(),
                    "largo": float(np.linalg.norm(p1 - p0)), "ancho": 0.2, "z_inf": -0.3, "z_sup": 0.0})
    ls, _ = lineas_desde_revit(r["apoyos"], {"elementos": els}, (ox, oy))
    e = analizar_emparrillado(ls, r["combos_lrfd"], r["patrones"], ParametrosFundacion())
    carga = max(abs(g["N"]) for g in e["conjunto"]["servicio"] if g.get("estable"))
    v_max = max(v["Vu_tonf"] for l_ in e["lineas"] for v in l_["viga"] if v["verificacion"].startswith("Corte"))
    m_max = max(v["Mu_tonfm"] for l_ in e["lineas"] for v in l_["viga"] if v["verificacion"].startswith("Flexión"))
    assert v_max < 1.6 * carga and m_max < 1.6 * carga * 12, (v_max, m_max, carga)


def test_volcamiento_del_sistema():
    """FS al volcamiento: solo en combinaciones con cargas horizontales; M estabilizante / M volcante coherentes."""
    import json
    from sap.fundacion import ParametrosFundacion
    from sap.fundacion3d import analizar_emparrillado
    from sap.modelo3d import lineas_fundacion
    mod = mallar3d(_portico(), apoyo_pilares="empotrado")
    r = json.loads(json.dumps(analizar3d(mod, cargas3d(mod, ParametrosCargas()), ParametrosCargas()),
                              default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o)))
    e = analizar_emparrillado(lineas_fundacion(r["apoyos"]), r["combos_lrfd"], r["patrones"], ParametrosFundacion())
    srv = [c for f in e["fundaciones"] for c in f["servicio"] if c.get("estable")]
    assert all(c.get("FS_volcamiento") is None for c in srv if c["combo"] in ("D", "D+Lr"))
    lat = [c for c in srv if c.get("lateral") and c.get("FS_volcamiento")]
    assert lat and all(c["FS_volcamiento"] > 0 and abs(c["FS_volcamiento"] - c["M_estabilizante"] / c["M_volcante"]) < 1e-9 for c in lat)
    assert all(f["resumen_suelo"].get("FS_volc_min") for f in e["fundaciones"])


def test_zapata_aislada_que_se_levanta_no_afecta_a_las_demas():
    """Zapatas aisladas independientes: si una se levanta con el viento, solo ESA queda sin equilibrio en esa
    combinación; las demás se verifican igual (antes el equilibrio era del conjunto y fallaban todas)."""
    from sap.fundacion import ParametrosFundacion
    from sap.fundacion3d import analizar_emparrillado

    def zap(x, rz_w):
        return {"dir": (1.0, 0.0), "eje": "X", "coord": 0.0, "aislada": True, "revit": True, "A": [x, 0.0], "x0": 0.0, "x1": 0.4,
                "geometria": {"b_zapata": 0.4, "h_zapata": 0.25, "b_pedestal": 0.2, "h_pedestal": 0.0, "profundidad": 0.25},
                "apoyos": [{"nudo": f"N{x:.0f}", "t": 0.2, "xyz": [x + 0.2, 0.0, 0.25],
                            "casos": {"DEAD": [0, 0, 0.5, 0, 0, 0], "W": [0, 0, rz_w, 0, 0, 0]}}]}
    ls = [zap(0.0, -0.1), zap(5.0, -1.0)]                 # la segunda: succión de 1 tonf contra 0,5 + 0,1 de peso
    e = analizar_emparrillado(ls, {"1.2D+1.6W": {"DEAD": 1.2, "W": 1.6}}, {"DEAD": "DEAD", "W": "WIND"}, ParametrosFundacion())
    ok, mala = (x["resumen_suelo"] for x in e["lineas"])
    assert "D+W (W)" in mala["inestables"] and "0,6D+W (W)" in mala["inestables"]
    assert not ok["inestables"]
    assert next(s for s in e["lineas"][0]["servicio"] if s["combo"] == "D+W (W)")["estable"]
    assert not next(g for g in e["conjunto"]["servicio"] if g["combo"] == "D+W (W)")["estable"]


def test_viento_techo_paralelo_a_la_cumbrera_por_zonas():
    """NCh432 Tabla 15: con viento paralelo a la cumbrera, el techo (de cualquier pendiente) lleva Cp por zonas según la
    distancia al borde de barlovento (−0,9 hasta h, −0,5 hasta 2h, −0,3 después): las cerchas cerca del borde de
    barlovento reciben más succión que las del otro extremo. Con viento normal a la cumbrera, barlovento/sotavento."""
    pil, vig = [], []
    for x in (0.0, 6.0, 12.0):
        for y in (0.0, 4.0):
            pil.append({"id": f"P{x}{y}", "seccion": "PILAR CIRCULAR D140mm", "p0": [x, y, 0.0], "p1": [x, y, 3.0], "dims": {}})
    for k in range(7):
        x = 2.0 * k
        vig.append({"id": f"A{k}", "seccion": "100x100x3", "tipo": "viga", "p0": [x, 0.0, 3.0], "p1": [x, 2.0, 3.54], "dims": {}})
        vig.append({"id": f"B{k}", "seccion": "100x100x3", "tipo": "viga", "p0": [x, 2.0, 3.54], "p1": [x, 4.0, 3.0], "dims": {}})
    for y, z in ((0.0, 3.0), (2.0, 3.54), (4.0, 3.0)):
        vig.append({"id": f"L{y}", "seccion": "100x100x3", "tipo": "viga", "p0": [0.0, y, z], "p1": [12.0, y, z], "dims": {}})
    tri = lambda a, b, c: [a, b, c]                                                         # noqa: E731
    d = {"pilares": pil, "vigas": vig, "muros": [], "superficies": [{"id": "R1", "categoria": "Roofs", "tipo": "Zinc", "triangulos": [
        tri([0, 0, 3.0], [12, 0, 3.0], [12, 2, 3.54]), tri([0, 0, 3.0], [12, 2, 3.54], [0, 2, 3.54]),
        tri([0, 2, 3.54], [12, 2, 3.54], [12, 4, 3.0]), tri([0, 2, 3.54], [12, 4, 3.0], [0, 4, 3.0])]}]}
    mod = mallar3d(d)
    c = cargas3d(mod, ParametrosCargas())

    def fz(pat, ids):
        return sum(F[2] for f_, p_, _, F in c.barras_pt if p_ == pat and mod.origen.get(f_) in ids)
    borde, lejos = fz("W+X_Z+", {"A0", "B0", "A1", "B1"}), fz("W+X_Z+", {"A5", "B5", "A6", "B6"})
    assert borde > 0 and lejos > 0 and borde > 2 * lejos, (borde, lejos)     # succión (hacia arriba) mayor junto al borde
    assert abs(fz("W-X_Z+", {"A5", "B5", "A6", "B6"}) - borde) < 0.05 * borde   # simétrico con el viento al revés
    # viento normal a la cumbrera: el faldón de barlovento (A) con más succión que el de sotavento (B)
    assert fz("W+Y_Z+", {f"A{k}" for k in range(7)}) > fz("W+Y_Z+", {f"B{k}" for k in range(7)}) > 0


def test_categoria_de_ocupacion_fija_las_importancias():
    """Categoría I (p. ej. bodega agrícola): I sismo 0,6 (NCh433 Tabla 6) e I viento 0,87 (NCh432); el viento baja en
    la misma proporción."""
    from sap.eje_cargas import q_viento
    p1 = ParametrosCargas(categoria="I", importancia_sismo=1.0, importancia_viento=1.0)
    assert (p1.importancia_sismo, p1.importancia_viento) == (0.6, 0.87)
    p2 = ParametrosCargas(categoria="ii")
    assert (p2.categoria, p2.importancia_sismo, p2.importancia_viento) == ("II", 1.0, 1.0)
    assert abs(q_viento(p1, 3.0) / q_viento(p2, 3.0) - 0.87) < 1e-9
    p3 = ParametrosCargas(categoria="", importancia_sismo=0.8)            # manual
    assert p3.importancia_sismo == 0.8


def test_peso_sismico_desglosado_y_validado():
    """El peso sísmico se desglosa (acero por tipo de barra, cubierta, cerramientos, % de Lr) y se valida: la suma cuadra
    con lo cargado y con las reacciones del caso D; el % de Lr entra solo como masa."""
    d = _portico()
    d["superficies"] = [{"id": "R1", "categoria": "Cubiertas", "tipo": "Zinc", "triangulos": [
        [[0, 0, 2.75], [6, 0, 2.75], [6, -3.334, 3.22]], [[0, 0, 2.75], [6, -3.334, 3.22], [0, -3.334, 3.22]]]},
        {"id": "P1", "categoria": "Modelos genéricos", "tipo": "Panel", "triangulos": [
            [[0, -3.334, 0.2], [6, -3.334, 0.2], [6, -3.334, 3.1]], [[0, -3.334, 0.2], [6, -3.334, 3.1], [0, -3.334, 3.1]]]}]
    mod = mallar3d(d)
    r0 = analizar3d(mod, cargas3d(mod, ParametrosCargas()), ParametrosCargas())
    p0 = r0["peso_sismico_detalle"]
    assert all(c["ok"] for c in p0["chequeos"]), p0["chequeos"]
    nombres = " | ".join(x["nombre"] for x in p0["partes"])
    assert "Cubierta de Revit" in nombres and "Cerramientos de Revit" in nombres and "acero: pilares" in nombres
    assert abs(p0["peso_sismico"] - r0["peso_sismico"]) < 1e-9 and p0["en_apoyos"] >= 0
    pc = ParametrosCargas(pct_lr_sismo=25)
    mod = mallar3d(d)
    r1 = analizar3d(mod, cargas3d(mod, pc), pc)
    p1 = r1["peso_sismico_detalle"]
    assert all(c["ok"] for c in p1["chequeos"]), p1["chequeos"]
    assert p1["lr_en_masa"] > 0 and abs(p1["suma_reacciones_D"] - p0["suma_reacciones_D"]) < 1e-9   # Lr: solo masa
    assert r1["peso_sismico"] > r0["peso_sismico"]


def test_opciones_sismo_nch433_vertical_direcciones_y_estatico_un_nivel():
    """NCh433:2026: por defecto sin sismo vertical (5.8.2) y con las direcciones X e Y independientes (5.8.1); el
    100/30 es más exigente; el método estático de un nivel con diafragma usa 0,8·C (6.2.7)."""
    from app.sap.eje_cargas import A0_ZONA, SUELOS_DS61, cmax
    from app.sap.fundacion import variantes_sismo
    def correr(**kw):
        pc = ParametrosCargas(**kw)
        mod = mallar3d(_portico())
        return analizar3d(mod, cargas3d(mod, pc), pc)
    r0 = correr()
    assert r0["combinacion_direcciones"] == "independientes" and not r0["sismo_vertical"]
    assert not any("EZ" in a["casos"] for a in r0["apoyos"]) and all("EY" in a["casos"] for a in r0["apoyos"])
    r1 = correr(combinacion_direcciones="100/30", sismo_vertical=True)
    assert all("EZ" in a["casos"] for a in r1["apoyos"])
    fu = lambda r: max(a["razon"] for a in r["acero"])                       # noqa: E731
    assert fu(r1) >= fu(r0) - 1e-9
    # estático de un nivel: Q0 = 0,8·C·I·P con C de 6.2.3.1 entre A0·S/6g y Cmáx
    pc = ParametrosCargas(un_nivel_diafragma=True)
    r2 = correr(un_nivel_diafragma=True)
    S, _, tp, n, _ = SUELOS_DS61[pc.suelo]
    a0 = A0_ZONA[pc.zona]
    R = r2["sistema"]["R"]
    for k in "XY":
        d = r2["direcciones"][k]
        C = min(max(2.75 * S * a0 / R * (tp / d["T"]) ** n, S * a0 / 6), cmax(R) * S * a0)
        assert abs(d["C_usado"] - 0.8 * C) < 1e-12
        caso = next(c for c in r2["casos"] if c["caso"] == f"E{k}")
        assert abs(caso["corte_basal"] - 0.8 * C * pc.importancia_sismo * r2["peso_sismico"]) < 1e-9
    # reacción horizontal total del sismo estático en X: el corte basal amplificado por la torsión accidental (≥ Q0)
    q0 = next(c for c in r2["casos"] if c["caso"] == "EX")["corte_basal"]
    assert sum(abs(a["casos"]["EX"][0]) for a in r2["apoyos"]) >= q0 * (1 - 1e-6)
    assert r2["metodo_sismo"].startswith("estático")
    # variantes de las fundaciones
    assert len(variantes_sismo(("EX", "EY"), False, "independientes")) == 4
    assert len(variantes_sismo(("EX", "EY"), False, "100/30")) == 8
    assert len(variantes_sismo(("EX",), True)) == 8


def test_volcamiento_zapata_aislada_a_mano():
    """FS al volcamiento de una zapata aislada: peso del hormigón y del suelo sobre B × L (sin pedestal), fuerza
    horizontal a la cota del apoyo con brazo hasta el sello; la carga del pilar entra neta (D − levantamiento)."""
    from app.sap.fundacion import ParametrosFundacion
    from app.sap.fundacion3d import analizar_emparrillado
    pf = ParametrosFundacion(b_zapata=1.0, h_zapata=0.4, profundidad=0.8, b_pedestal=0.2, h_pedestal=0.0)
    from app.sap.fundacion3d import zapata_rigida as _zr
    assert _zr(10, 0.2, 0.0, 1, 1)[0] > _zr(10, 0.2, 0.15, 1, 1)[0]               # biaxial es más severo
    linea = {"dir": (1.0, 0.0), "eje": "X", "coord": 0.0, "A": [0.0, 0.0], "x0": 0.0, "x1": 1.0, "aislada": True,
             "geometria": {"b_zapata": 1.0, "h_zapata": 0.4, "profundidad": 0.8, "b_pedestal": 0.2, "h_pedestal": 0.0},
             "z_sello": -0.5, "nombre": "Z1",
             "apoyos": [{"nudo": "n1", "t": 0.5, "xyz": [0.5, 0.0, 0.3],
                         "casos": {"DEAD": [0, 0, 2.0, 0, 0, 0], "W1": [-0.5, 0, -1.0, 0, 0, 0]}}]}
    emp = analizar_emparrillado([linea], {}, {"W1": "WIND"}, pf)
    s = next(x for x in emp["lineas"][0]["servicio"] if x["combo"].startswith("0,6D+W"))
    W = pf.gamma_hormigon * 1.0 * 1.0 * 0.4 + pf.gamma_suelo * 1.0 * 1.0 * 0.4
    # carga vertical neta del pilar (0,6·D − levantamiento) más el peso propio, con brazo B/2; H con brazo hasta el sello
    est = (0.6 * W + 0.6 * 2.0 - 1.0) * 0.5
    volc = 0.5 * 0.8                                           # H × (z_apoyo − z_sello)
    assert abs(s["M_estabilizante"] - est) < 1e-6 and abs(s["M_volcante"] - volc) < 1e-6
    assert abs(s["FS_volcamiento"] - est / volc) < 1e-6
    # zapata rígida sin tracción: N con excentricidad e = M/N; área comprimida 3·(L/2 − e)/L, q máx. 2N/(3·B·(L/2 − e))
    N = 0.6 * W + 0.6 * 2.0 - 1.0                              # uniaxial: H solo en X
    e = 0.5 * 0.8 / N
    assert abs(s["pct_compresion"] - 3 * (0.5 - e)) < 0.03
    assert abs(s["q_max"] - 2 * N / (3 * 1.0 * (0.5 - e))) / s["q_max"] < 0.03
    assert abs(s["FS_volcamiento"] - 0.5 / e) < 1e-6                  # FS = (L/2)/e: consistente con el área


def test_criterio_nch3171_combinaciones_06d():
    """NCh3171:2010 9.2.1 NOTA: con 0,6D + W y 0,6D + E basta FS al volcamiento > 1,5 o área comprimida ≥ 50 %; con
    D completa, área ≥ 80 % (NCh433 7.2.1) y el FS exigido."""
    from app.sap.fundacion import ParametrosFundacion, estabilidad
    pf = ParametrosFundacion()
    srv = [{"combo": "D", "estable": True, "pct_compresion": 1.0},
           {"combo": "D+W (W-Y)", "estable": True, "pct_compresion": 0.85, "FS_volcamiento": 2.0},
           {"combo": "0,6D+W (W-Y)", "estable": True, "pct_compresion": 0.6, "FS_volcamiento": 0.9}]
    r = estabilidad(srv, pf)
    assert r["pct_compresion_min"] == 0.85 and r["FS_volc_min"] == 2.0               # 0,6D no entra al 80 % ni al FS 1,2
    assert r["combos_06d"]["cumple"] and r["combos_06d"]["peor"]["por"] == "área" and r["cumple_estabilidad"]
    srv[2] = {**srv[2], "pct_compresion": 0.4}
    r = estabilidad(srv, pf)
    assert not r["combos_06d"]["cumple"] and not r["cumple_estabilidad"]
    srv[2] = {**srv[2], "FS_volcamiento": 1.6}
    assert estabilidad(srv, pf)["combos_06d"]["peor"]["por"] == "FS"
    srv[1] = {**srv[1], "pct_compresion": 0.7}
    assert not estabilidad(srv, pf)["cumple_estabilidad"]                              # D+W bajo el 80 %


def test_zapata_rigida_biaxial():
    from app.sap.fundacion3d import zapata_rigida
    assert zapata_rigida(10, 0, 0, 1, 1)[0] == 1.0 and abs(zapata_rigida(10, 0, 0, 1, 1)[1] - 10) < 1e-9
    assert abs(zapata_rigida(10, 1 / 6, 0, 1, 1)[0] - 1.0) < 0.03               # en el borde del núcleo
    assert zapata_rigida(10, 0.3, 0.3, 1, 1)[0] < 0.5                            # biaxial fuera del núcleo
    assert zapata_rigida(10, 0.55, 0, 1, 1) is None and zapata_rigida(-1, 0, 0, 1, 1) is None


def test_zapatas_aisladas_en_fila_no_se_unen():
    """Zapatas aisladas B × L en una misma fila, separadas: fundaciones independientes (antes se unían si la distancia
    era menor que medio ancho B); si se tocan, una sola."""
    import json
    from sap.fundacion import ParametrosFundacion
    from sap.fundacion3d import analizar_emparrillado
    mod = mallar3d(_portico())
    r = json.loads(json.dumps(analizar3d(mod, cargas3d(mod, ParametrosCargas()), ParametrosCargas()),
                              default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o)))
    ap = sorted(r["apoyos"], key=lambda a: (a["xyz"][1], a["xyz"][0]))[:2]
    gap = abs(ap[1]["xyz"][0] - ap[0]["xyz"][0])
    pf = ParametrosFundacion(b_zapata=2 * gap, una_direccion=False)

    def lineas(Lz):
        return [{"dir": (1.0, 0.0), "eje": "X", "coord": a["xyz"][1], "aislada": True, "x0": a["xyz"][0] - Lz / 2,
                 "x1": a["xyz"][0] + Lz / 2, "apoyos": [{**a, "t": a["xyz"][0]}], "nombre": f"Z{i}"} for i, a in enumerate(ap)]
    e = analizar_emparrillado(lineas(0.8 * gap), r["combos_lrfd"], r["patrones"], pf)
    assert len(e["fundaciones"]) == 2
    e = analizar_emparrillado(lineas(1.0 * gap), r["combos_lrfd"], r["patrones"], pf)
    assert len(e["fundaciones"]) == 1


def test_empuje_pasivo_a_mano():
    """Rankine: Kp = tan²(60°) = 3 con φ 30°; zapata 1,0 × 1,0 × 0,4 con sello a 0,8 m y pedestal 0,2 × 0,4 enterrado:
    zapata 1,8·3·(0,8² − 0,4²)/2·1,0 = 1,296; pedestal 1,8·3·(0,4² − 0)/2·0,2 = 0,0864; al 50 %: 0,6912 tonf."""
    import math
    from sap.fundacion import ParametrosFundacion, empuje_pasivo
    pf = ParametrosFundacion(b_zapata=1.0, h_zapata=0.4, profundidad=0.8, b_pedestal=0.2, h_pedestal=0.4,
                             gamma_suelo=1.8, phi_suelo=30.0, fraccion_pasivo=0.5)
    assert abs(empuje_pasivo(pf, 1.0, 1.0, 0.0, True) - 0.6912) < 1e-6
    c = math.sqrt(0.5)                                        # en diagonal: el ancho que empuja es B·c + L·c
    assert abs(empuje_pasivo(pf, 1.0, c, c, True) - 0.6912 * 2 * c) < 1e-6
    # zapata sobre el terreno (Df = hz): sin pedestal enterrado; sin fracción: nada
    assert abs(empuje_pasivo(ParametrosFundacion(b_zapata=1.0, h_zapata=0.4, profundidad=0.4, phi_suelo=30.0, gamma_suelo=1.8,
                                                 fraccion_pasivo=1.0), 1.0, 1.0, 0.0, True) - 1.8 * 3 * 0.16 / 2) < 1e-6
    assert empuje_pasivo(ParametrosFundacion(fraccion_pasivo=0.0), 1.0, 1.0, 0.0, True) == 0.0


def test_dado_de_revit_es_pedestal_de_la_zapata():
    """Pedestal modelado en Revit como otra fundación (dado 0,2 × 0,2 sobre una zapata 0,7 × 0,7): es el pedestal de
    la zapata (b_pedestal 0,2, h_pedestal = alto del dado), no otra zapata aislada."""
    from sap.modelo3d import lineas_desde_revit
    def el(i, tipo, c, lado, zi, zs):
        return {"id": i, "clase": "zapata", "tipo": tipo, "categoria": "Structural Foundations", "material": "hormigon",
                "a": [c[0] - lado / 2, c[1]], "b": [c[0] + lado / 2, c[1]], "largo": lado, "ancho": lado,
                "z_inf": zi, "z_sup": zs, "contornos": []}
    fund = {"niveles": [{"nombre": "NIVEL TERRENO NATURAL", "z": 0.0}], "elementos": [
        el("Z1", "ZAPATA 700x700x250mm", (0, 0), 0.7, -0.4, -0.15), el("P1", "PEDESTAL 200x200x350mm", (0, 0), 0.2, -0.15, 0.2),
        el("Z2", "ZAPATA 700x700x250mm", (3, 0), 0.7, -0.4, -0.15)]}
    ap = [{"nudo": "N1", "xyz": [0.0, 0.0, 0.2], "casos": {}}, {"nudo": "N2", "xyz": [3.0, 0.0, -0.15], "casos": {}}]
    ls, av = lineas_desde_revit(ap, fund, (0.0, 0.0))
    assert len(ls) == 2 and any("pedestal" in a for a in av)
    z1 = next(l for l in ls if "Z1" in l["ids"])
    assert "P1" in z1["ids"] and abs(z1["geometria"]["b_pedestal"] - 0.2) < 1e-9 and abs(z1["geometria"]["h_pedestal"] - 0.35) < 1e-9
    assert abs(z1["geometria"]["profundidad"] - 0.4) < 1e-9
    z2 = next(l for l in ls if "Z2" in l["ids"])
    assert z2["geometria"]["h_pedestal"] == 0.0                     # sin dado: sin pedestal
