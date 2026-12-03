"""Placas base y pernos de anclaje: comparación con los ejemplos resueltos de la AISC Design Guide 1, 3.ª ed."""
import math

import pytest

from app.sap import placa_base as PB

IN, KIP, KSI = 25.4, 4448.22, 6.89476


def test_ejemplo_4_7_11_momento_grande():
    """DG1 ej. 4.7-11 (2.ª iteración): W12×96, Pu = 376 kips, Mu = 3600 kip-in, placa 24 × 22 in, borde 2,75 in, A2 = A1,
    pernos 1" F1554 Gr.36: fp(max) = 2,21 ksi, Y = 8,60 in, Tu = 42,0 kips (21,0 por perno), tp = 1,92 in, x = 3,35 in."""
    col = {"forma": "I", "d": 12.7 * IN, "bf": 12.2 * IN, "tf": 0.9 * IN}
    par = PB.ParametrosPlaca(fc=4 * KSI, fy_placa=50 * KSI, N=24 * IN, B=22 * IN, borde_perno=2.75 * IN,
                             pedestal_x=24 * IN, pedestal_y=22 * IN, diametro="1\"", hef=18 * IN, mortero=0)
    c = PB._Conexion(col, par, "1\"", 18 * IN)
    assert c.fp_max / KSI == pytest.approx(2.21, abs=0.01)
    assert c.f_x / IN == pytest.approx(9.25, abs=0.01) and c.x_tx / IN == pytest.approx(3.35, abs=0.01)
    P, M = 376 * KIP, 3600 * KIP * IN
    r = PB._direccion(P, M, c.N, c.B, c.f_x, c.fp_max, c.l, c.x_tx, par.fy_placa)
    assert r["caso"] == "momento grande"
    assert r["T"] / KIP == pytest.approx(42.0, rel=0.03)
    assert r["t"] / IN == pytest.approx(1.92, abs=0.01)
    T, _, _ = c.fuerzas_pernos(P, 0.0, M)
    assert max(T) / KIP == pytest.approx(21.0, rel=0.03)
    assert c.phiNsa / KIP == pytest.approx(26.4, abs=0.1)          # tabla 4-1
    assert c.phiNpn / KIP == pytest.approx(33.6, abs=0.1)          # tabla 4-2, f'c = 4 ksi


def test_compresion_y_traccion():
    """Solo compresión: espesor por l = máx(m, n, λn'); levantamiento: pernos en tracción con el reparto 4-67."""
    col = PB.dims_columna({"forma": "I", "d": 0.30, "bf": 0.20, "tf": 0.012})
    T = PB.TONF
    r = PB.disenar([("C", [100 * T, 0, 0, 0, 0], False)], col, PB.ParametrosPlaca())
    v = r["verificaciones"]
    assert r["cumple"] and v["traccion_acero"]["razon"] == 0 and 0 < v["espesor"]["razon"] <= 1
    r2 = PB.disenar([("L", [-15 * T, 0, 0, 0, 0], False)], col, PB.ParametrosPlaca(pedestal_x=900, pedestal_y=900))
    assert r2["verificaciones"]["traccion_acero"]["T_kN"] == pytest.approx(15 * T / 4 / 1000, rel=1e-6)   # 4 pernos
    assert r2["cumple"]


def test_combinar_sismo_y_corte_hacia_el_borde():
    """Las combinaciones con E se expanden (±EX ±0,3EY ±0,3EZ); un pedestal chico avisa por el corte hacia el borde."""
    casos = {"DEAD": [0, 0, 5, 0, 0, 0], "EX": [2, 0, 1, 0, 0, 0], "EY": [0, 1.5, 0.5, 0, 0, 0], "EZ": [0, 0, 1, 0, 0, 0]}
    cargas = PB.combinar(casos, {"1,4D": {"DEAD": 1.4}, "1,2D+1,4E": {"DEAD": 1.2, "E": 1.4}}, True)
    # 100/30 con vertical: (EX + 0,3EY + 0,3EZ), (0,3EX + EY + 0,3EZ) y (0,3EX + 0,3EY + EZ), 8 signos cada una
    assert len(cargas) == 1 + 24 and sum(1 for c in cargas if c[2]) == 24
    # NCh433: direcciones independientes y sin sismo vertical: ±EX, ±EY
    sin_v = {k: v for k, v in casos.items() if k != "EZ"}
    c2 = PB.combinar(sin_v, {"1,2D+1,4E": {"DEAD": 1.2, "E": 1.4}}, True, direcciones="independientes")
    assert [c[0] for c in c2] == ["1,2D+1,4E [+EX]", "1,2D+1,4E [−EX]", "1,2D+1,4E [+EY]", "1,2D+1,4E [−EY]"]
    assert abs(c2[2][1][2] - 1.4 * 1.5 * 9806.65) < 1e-6
    col = PB.dims_columna({"forma": "Box", "d": 0.15, "bf": 0.15, "t": 0.005})
    r = PB.disenar(cargas, col, PB.ParametrosPlaca(pedestal_x=420, pedestal_y=420))
    assert r["verificaciones"]["arranque_corte"]["razon"] > 0 and isinstance(r["sugerencias"], list)
    assert r["geometria"]["n"] == 4 and r["geometria"]["perno"] in PB.PERNOS


def test_endpoints_placas(tmp_path, monkeypatch):
    """Pestaña 7: fuentes, pilares con sus demandas y diseño de las placas con el eje analizado de la pestaña 6."""
    import io
    import json
    monkeypatch.setenv("CAD2REVIT_DATOS", str(tmp_path))
    from fastapi.testclient import TestClient
    from app.servidor import app
    from tests.test_sap_pynite import EJE
    cli = TestClient(app)
    pid = cli.post("/api/proyectos", json={"nombre": "prueba placas"}).json()["id"]
    arch = {"archivo": ("eje.sap.json", io.BytesIO(json.dumps(EJE).encode()), "application/json")}
    nombre = cli.post(f"/api/proyectos/{pid}/sap", files=arch).json()["nombre"]
    fu = cli.get(f"/api/proyectos/{pid}/placas").json()
    assert fu and not fu[0]["analizado"]
    assert cli.get(f"/api/proyectos/{pid}/placas/eje/{nombre}").status_code == 409
    r = cli.post(f"/api/proyectos/{pid}/sap/{nombre}/analizar", json={"parametros": {"cargas": {"modos": 6}}, "opciones": {}})
    assert r.status_code == 200, r.text
    d = cli.get(f"/api/proyectos/{pid}/placas/eje/{nombre}").json()
    assert d["pilares"] and d["combos"] > 0 and d["guardado"] is None
    r = cli.post(f"/api/proyectos/{pid}/placas/eje/{nombre}", json={"parametros": {"fc": 25}})
    assert r.status_code == 200, r.text
    res = r.json()
    # siempre una sola placa por sección de pilar, con todos sus pilares
    assert len(res["placas"]) == len({p["seccion"] for p in d["pilares"]})
    assert sum(len(p["pilares"]) for p in res["placas"]) == len(d["pilares"])
    assert [p["tipo"] for p in res["placas"]] == [f"PB-{i + 1}" for i in range(len(res["placas"]))]
    # condición crítica: combinación, pilar y cargas, y el aporte de cada caso suma la carga mayorada
    for p in res["placas"]:
        c = p["critica"]
        assert c["combinacion"] and c["pilar"] and c["desglose"]
        for k in ("P", "Vx", "Vy", "Mx", "My"):
            assert abs(sum(x[k] for x in c["desglose"]) - c["cargas"][k]) < 1e-3, (k, c)
        assert c["razon"] == max(v["razon"] for v in p["verificaciones"].values() if v.get("cargas"))
    p = res["placas"][0]
    assert p["tipo"].startswith("PB-") and p["geometria"]["t"] > 0 and p["verificaciones"]
    assert cli.get(f"/api/proyectos/{pid}/placas/eje/{nombre}").json()["guardado"]["placas"]
    assert cli.post(f"/api/proyectos/{pid}/placas/eje/{nombre}", json={"parametros": {"fc": "x"}}).status_code == 400


def test_placa_en_el_hormigon_y_predimension(tmp_path, monkeypatch):
    """El hormigón bajo el pilar sale de la fundación del eje (pestaña 8) o de lo que escribe el usuario; la placa
    debe caber con 50 mm libres y el anclaje en el alto; la disposición sigue la tabla 4-3 de DG1."""
    import io
    import json
    monkeypatch.setenv("CAD2REVIT_DATOS", str(tmp_path))
    from fastapi.testclient import TestClient
    from app.servidor import app
    from tests.test_sap_pynite import EJE
    cli = TestClient(app)
    pid = cli.post("/api/proyectos", json={"nombre": "prueba placas 2"}).json()["id"]
    arch = {"archivo": ("eje.sap.json", io.BytesIO(json.dumps(EJE).encode()), "application/json")}
    nombre = cli.post(f"/api/proyectos/{pid}/sap", files=arch).json()["nombre"]
    assert cli.post(f"/api/proyectos/{pid}/sap/{nombre}/analizar", json={"parametros": {"cargas": {"modos": 6}}, "opciones": {}}).status_code == 200
    r = cli.post(f"/api/proyectos/{pid}/sap/{nombre}/fundacion", json={"parametros": {}})
    assert r.status_code == 200, r.text
    u = f"/api/proyectos/{pid}/placas/eje/{nombre}"
    d = cli.get(u).json()
    assert d["con_fundacion"]
    p0 = d["pilares"][0]
    hc = p0["hormigon"]
    assert hc["origen"] in ("pedestal", "fundación corrida") and hc["Py"] > 0 and hc["alto"] > 0
    # predimensionamiento: 3/4" → perforación 1 5/16", 50 mm libres al borde de la placa
    pr = cli.post(u + "/predimension", json={"parametros": {}, "nudo": p0["nudo"], "seleccion": [p0["nudo"]],
                                            "hormigon": {p0["nudo"]: {"Px": 900, "Py": 900, "alto": 700}}}).json()
    g = pr["geometria"]
    assert pr["hormigon"]["editado"] and g["Px_apoyo"] == 900 and g["alto"] == 700
    assert abs(g["hueco"] - 33.3) < 0.1 and g["e_b"] >= g["hueco"] / 2 + 50 and g["N_max"] == 800
    assert g["hef"] <= 700 - 75
    # con todos los pilares de la sección manda el hormigón más chico
    todos = cli.post(u + "/predimension", json={"parametros": {}, "nudo": p0["nudo"],
                                               "hormigon": {p0["nudo"]: {"Px": 900, "Py": 900, "alto": 700}}}).json()
    if todos["n_pilares"] > 1:
        assert todos["hormigon"]["Px"] < 900
    # diseño con el hormigón cambiado para ese pilar (solo él marcado): la placa cabe
    res = cli.post(u, json={"parametros": {}, "seleccion": [p0["nudo"]], "hormigon": {p0["nudo"]: {"Px": 900, "Py": 900, "alto": 700}}}).json()
    p = res["placas"][0]
    assert p["hormigon"]["Px"] == 900 and p["verificaciones"]["placa_en_apoyo"]["razon"] <= 1
    assert p["verificaciones"]["largo_anclaje"]["razon"] <= 1
    # un pedestal angosto: la placa no cabe y se avisa
    res = cli.post(u, json={"parametros": {}, "seleccion": [p0["nudo"]], "hormigon": {p0["nudo"]: {"Px": 250, "Py": 250}}}).json()
    p = res["placas"][0]
    assert p["verificaciones"]["placa_en_apoyo"]["razon"] > 1 and not p["cumple"] and p["sugerencias"]


def test_hormigon_del_grupo():
    """La placa única de una sección se diseña con el hormigón más chico de sus pilares, medida por medida."""
    from app.servidor import _hormigon_grupo
    g = _hormigon_grupo([("N1", {"Px": 600, "Py": 400, "alto": 700, "desc": "dado"}),
                         ("N2", {"Px": 500, "Py": 900, "alto": 800, "desc": "pedestal"}),
                         ("N3", {"Px": 0, "Py": 0, "alto": 600, "desc": "parámetros"})])
    assert (g["Px"], g["Py"], g["alto"]) == (500, 400, 600) and g["variado"]
    assert "N1" in g["desc"] and "N2" in g["desc"] and "N3" in g["desc"]
    uno = _hormigon_grupo([("N1", {"Px": 600, "Py": 400, "alto": 700, "desc": "dado"})])
    assert uno["desc"] == "dado"


def test_aplastamiento_con_momento_grande():
    """Con momento grande la razón de aplastamiento es la de la ec. 4-59: menor que 1 mientras la placa alcance y
    creciente con el momento."""
    from app.sap import placa_base as PB
    col = {"forma": "I", "d": 300.0, "bf": 300.0, "tf": 15.0}
    par = PB.ParametrosPlaca(N=500, B=500, pedestal_x=900, pedestal_y=900, pedestal_alto=800, diametro="1\"", hef=300)
    razones = []
    for M in (60e6, 120e6, 180e6):
        r = PB.disenar_apoyo([("C", [200e3, 0, 0, 0, M], False)], col, par, "1\"", 300)
        v = r["verificaciones"]["aplastamiento"]
        assert v["caso"] == "momento grande"
        razones.append(v["razon"])
    assert 0 < razones[0] < razones[1] < razones[2] < 1


def test_pernos_chicos():
    """3/8", 1/2", M10 y M12: área de tracción, tuerca pesada (F = 1,5 d + 1/8") y aviso de DG1 (3/4" recomendado)."""
    from app.sap import placa_base as PB
    for n in ('3/8"', '1/2"', "M10", "M12"):
        assert n in PB.PERNOS
    assert abs(PB._abrg(15.9, None) / PB.IN2 - 0.671) < 0.01          # la fórmula reproduce la tabla 4-2 en 5/8"
    assert abs(PB._abrg(12.7, None) / PB.IN2 - 0.467) < 0.01
    col = {"forma": "Pipe", "d": 150.0, "bf": 150.0, "tf": 5.0}
    r = PB.disenar([("C", [20e3, 2e3, 0, 0, 0], False)], col, PB.ParametrosPlaca(diametro="M12", pedestal_x=600, pedestal_y=600))
    assert r["geometria"]["perno"] == "M12" and abs(r["resistencias"]["phiNsa_kN"] - 0.75 * 84.3 * 400 / 1000) < 0.1
    assert any("3/4" in x for x in r["sugerencias"])


def test_parametros_por_seccion(tmp_path, monkeypatch):
    """Cada sección de pilar (cada placa) se diseña con sus propios parámetros; las demás con los generales."""
    import io
    import json
    monkeypatch.setenv("CAD2REVIT_DATOS", str(tmp_path))
    from fastapi.testclient import TestClient
    from app.servidor import app
    from tests.test_sap_pynite import EJE
    cli = TestClient(app)
    pid = cli.post("/api/proyectos", json={"nombre": "prueba placas 3"}).json()["id"]
    arch = {"archivo": ("eje.sap.json", io.BytesIO(json.dumps(EJE).encode()), "application/json")}
    nombre = cli.post(f"/api/proyectos/{pid}/sap", files=arch).json()["nombre"]
    assert cli.post(f"/api/proyectos/{pid}/sap/{nombre}/analizar", json={"parametros": {"cargas": {"modos": 6}}, "opciones": {}}).status_code == 200
    u = f"/api/proyectos/{pid}/placas/eje/{nombre}"
    secs = sorted({p["seccion"] for p in cli.get(u).json()["pilares"]})
    s0 = secs[0]
    res = cli.post(u, json={"parametros": {"n_pernos": 4}, "parametros_seccion": {s0: {"n_pernos": 6, "diametro": "1\"", "t": 25}}}).json()
    p0 = next(p for p in res["placas"] if p["seccion"] == s0)
    assert p0["geometria"]["n"] == 6 and p0["geometria"]["perno"] == '1"' and p0["geometria"]["t"] == 25
    assert p0["parametros"]["n_pernos"] == 6
    for p in res["placas"]:
        if p["seccion"] != s0:
            assert p["geometria"]["n"] == 4
    guardado = cli.get(u).json()["guardado"]
    assert guardado["parametros_seccion"][s0]["diametro"] == '1"'
