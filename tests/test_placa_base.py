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
    assert len(cargas) == 1 + 16 and sum(1 for c in cargas if c[2]) == 16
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
    r = cli.post(f"/api/proyectos/{pid}/placas/eje/{nombre}", json={"parametros": {"fc": 25}, "agrupar": "pilar"})
    assert r.status_code == 200, r.text
    res = r.json()
    assert len(res["placas"]) == len(d["pilares"])
    p = res["placas"][0]
    assert p["tipo"].startswith("PB-") and p["geometria"]["t"] > 0 and p["verificaciones"]
    assert cli.get(f"/api/proyectos/{pid}/placas/eje/{nombre}").json()["guardado"]["placas"]
    assert cli.post(f"/api/proyectos/{pid}/placas/eje/{nombre}", json={"parametros": {"fc": "x"}}).status_code == 400
