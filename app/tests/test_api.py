"""Pruebas de la API web con un directorio de datos temporal."""
from __future__ import annotations

import re

import yaml

import base64
import importlib
import sys
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


@pytest.fixture()
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("CAD2REVIT_DATOS", str(tmp_path))
    for v in ("APP_USERNAME", "APP_PASSWORD", "RAILWAY_ENVIRONMENT", "RAILWAY_ENVIRONMENT_NAME",
              "RAILWAY_PROJECT_ID", "CAD2REVIT_EXIGIR_CLAVE"):
        monkeypatch.delenv(v, raising=False)
    import app.servidor as srv
    importlib.reload(srv)
    return TestClient(srv.app)


def _crear(c, ejemplo=True):
    r = c.post("/api/proyectos", json={"nombre": "Casa Ñuñoa", "con_ejemplo": ejemplo})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_flujo_completo(cliente):
    pid = _crear(cliente)
    assert pid == "casa-nunoa"
    assert cliente.get("/").status_code == 200

    planos = cliente.get(f"/api/proyectos/{pid}/planos").json()
    assert {p["nombre"] for p in planos} == {"planta_n1.dxf", "planta_n2.dxf", "elevacion_norte.dxf"}
    assert "A-MURO-HA" in next(p for p in planos if p["nombre"] == "planta_n1.dxf")["capas"]

    ent = cliente.get(f"/api/proyectos/{pid}/entradas").json()
    assert ent["errores"] == []
    assert "../planos/planta_n1.dxf" in ent["archivos"]["proyecto.yaml"]
    assert 'nombre: "Casa Ñuñoa"' in ent["archivos"]["proyecto.yaml"]

    r1 = cliente.post(f"/api/proyectos/{pid}/corridas", json={"notas": "primera"}).json()
    assert r1["ok"] and r1["conteos"]["muros"] == 10 and r1["lod"] == 300

    # Iteración: bajar a LOD 200 -> aberturas pasan a huecos, desaparecen las vigas
    nd = ent["archivos"]["nivel_detalle.yaml"].replace("preset: 300", "preset: 200")
    assert cliente.put(f"/api/proyectos/{pid}/entradas/nivel_detalle.yaml", json={"texto": nd}).json()["errores"] == []
    r2 = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    assert r2["n"] == 2 and r2["lod"] == 200 and r2["conteos"]["vigas"] == 0

    cmp = cliente.get(f"/api/proyectos/{pid}/corridas/1/comparar/2").json()
    assert "nivel_detalle.yaml" in cmp["diferencias"]
    assert cmp["conteos"]["vigas"] == [2, 0]

    det = cliente.get(f"/api/proyectos/{pid}/corridas/2").json()
    assert det["modelo"]["aberturas"][0]["modo"] == "hueco"
    assert det["plantas"] == {"N1": "planta_n1.dxf", "N2": "planta_n2.dxf"}

    assert cliente.put(f"/api/proyectos/{pid}/corridas/2/notas", json={"notas": "ok huecos"}).json()["notas"] == "ok huecos"
    assert cliente.get(f"/api/proyectos/{pid}/corridas/1/modelo.json").status_code == 200

    # Restaurar lineamientos de la corrida 1
    cliente.post(f"/api/proyectos/{pid}/corridas/1/restaurar")
    assert "preset: 300" in cliente.get(f"/api/proyectos/{pid}/entradas").json()["archivos"]["nivel_detalle.yaml"]

    geo = cliente.get(f"/api/proyectos/{pid}/planos/planta_n1.dxf/geometria").json()
    assert len(geo["segmentos"]) > 20

    assert [c["n"] for c in cliente.get(f"/api/proyectos/{pid}/corridas").json()] == [2, 1]


def test_lineamientos_comunes(cliente):
    a = _crear(cliente)
    r = cliente.post("/api/proyectos", json={"nombre": "Otro", "con_ejemplo": True}).json()["id"]
    texto = cliente.get(f"/api/proyectos/{a}/entradas").json()["archivos"]["nivel_detalle.yaml"]
    cliente.put(f"/api/proyectos/{a}/entradas/nivel_detalle.yaml", json={"texto": texto.replace("preset: 300", "preset: 200")})
    # el cambio hecho desde un proyecto vale para todos
    assert "preset: 200" in cliente.get(f"/api/proyectos/{r}/entradas").json()["archivos"]["nivel_detalle.yaml"]
    assert cliente.post(f"/api/proyectos/{r}/corridas", json={}).json()["lod"] == 200
    # proyecto.yaml es propio de cada proyecto
    py = cliente.get(f"/api/proyectos/{a}/entradas").json()["archivos"]["proyecto.yaml"]
    assert "lineamientos/materialidades.yaml" in py


def test_legos(cliente):
    pid = _crear(cliente)
    cat = cliente.get("/api/catalogo").json()
    nombres = [m["nombre"] for m in cat["muros"]]
    madera = next(m for m in cat["muros"] if m["entramado"])
    assert madera["clase_entramado"] == "Madera" and madera["espesor_total"] == 0.106
    lg = cliente.get(f"/api/proyectos/{pid}/legos").json()
    assert lg["capas_muro"] == ["A-MURO-HA", "A-TABIQUE"]
    metalcon = next(n for n in nombres if n.startswith("TB-10"))
    r = cliente.put(f"/api/proyectos/{pid}/legos", json={"muros": {"A-TABIQUE": metalcon}}).json()
    assert r["errores"] == []
    assert cliente.get(f"/api/proyectos/{pid}/legos").json()["muros"] == {"A-TABIQUE": metalcon}
    corrida = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    assert corrida["ok"] and corrida["conteos"]["piezas_entramado"] == 0
    # volver a madera: se reemplaza el bloque, no se duplica
    cliente.put(f"/api/proyectos/{pid}/legos", json={"muros": {"A-TABIQUE": madera["nombre"]}})
    py = cliente.get(f"/api/proyectos/{pid}/entradas").json()["archivos"]["proyecto.yaml"]
    assert py.count("legos:") == 1 and py.count("# Legos elegidos") == 1
    assert cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()["conteos"]["piezas_entramado"] > 0


def test_editor_de_legos(cliente):
    pid = _crear(cliente)
    cat = cliente.get("/api/catalogo").json()
    madera = next(m for m in cat["muros"] if m["entramado"])
    # duplicar con otra sección (2x4) y separación 60
    nuevo = {"nombre": "TM-12 Tabique madera 2x4", "estructural": False,
             "capas": [{"funcion": c["funcion"], "material": c["material"], "espesor": c["espesor"]} for c in madera["capas"]],
             "entramado": dict(madera["entramado"], pie_derecho={"b": 0.05, "h": 0.1}, separacion_pies_derechos=0.6)}
    nuevo["capas"][1]["espesor"] = 0.1
    assert cliente.post("/api/catalogo/muros", json=nuevo).status_code == 201
    assert cliente.post("/api/catalogo/muros", json=nuevo).status_code == 409          # nombre repetido
    mat_txt = cliente.get(f"/api/proyectos/{pid}/entradas").json()["archivos"]["materialidades.yaml"]
    assert "TM-12 Tabique madera 2x4" in mat_txt and "# ====" in mat_txt               # conserva comentarios
    # usarlo en el proyecto, renombrarlo y comprobar que el proyecto sigue la referencia
    cliente.put(f"/api/proyectos/{pid}/legos", json={"muros": {"A-TABIQUE": "TM-12 Tabique madera 2x4"}})
    nuevo2 = dict(nuevo, nombre="TM-12b Tabique 2x4")
    assert cliente.put("/api/catalogo/muros/TM-12 Tabique madera 2x4", json=nuevo2).status_code == 200
    assert cliente.get(f"/api/proyectos/{pid}/legos").json()["muros"]["A-TABIQUE"] == "TM-12b Tabique 2x4"
    corrida = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    assert corrida["ok"], corrida
    # no se puede borrar mientras se usa
    r = cliente.delete("/api/catalogo/muros/TM-12b Tabique 2x4")
    assert r.status_code == 409 and pid in r.json()["detail"]
    # lego inválido (material inexistente) se rechaza sin tocar el archivo
    malo = dict(nuevo, nombre="Malo", capas=[{"funcion": "estructura", "material": "Kriptonita", "espesor": 0.1}])
    r = cliente.post("/api/catalogo/muros", json=malo)
    assert r.status_code == 400 and "Kriptonita" in r.json()["detail"]
    # material nuevo
    assert cliente.post("/api/materiales", json={"nombre": "OSB 11 mm", "clase": "Madera", "color": [200, 160, 100]}).status_code == 201
    assert any(m["nombre"] == "OSB 11 mm" for m in cliente.get("/api/materiales").json())


def test_proyecto_yaml_protegido_y_reparado(cliente, tmp_path):
    pid = _crear(cliente)
    # no se puede guardar sin niveles ni vacío
    assert cliente.put(f"/api/proyectos/{pid}/entradas/proyecto.yaml", json={"texto": ""}).status_code == 400
    assert cliente.put(f"/api/proyectos/{pid}/entradas/materialidades.yaml", json={"texto": ""}).status_code == 400
    # un archivo dañado (como el reportado) se repara solo y conserva los legos
    py = tmp_path / "proyectos" / pid / "entradas" / "proyecto.yaml"
    py.write_text("materialidades: ../../../lineamientos/materialidades.yaml\n\n"
                  "legos:\n  muros:\n    A-TABIQUE: TB-10 Tabique metalcon 10\n", encoding="utf-8")
    texto = cliente.get(f"/api/proyectos/{pid}/entradas").json()["archivos"]["proyecto.yaml"]
    assert "niveles:" in texto and "A-TABIQUE: TB-10 Tabique metalcon 10" in texto
    assert cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()["ok"]


def test_marcos_api(cliente):
    pid = _crear(cliente)
    cat = cliente.get("/api/catalogo").json()
    assert {m["sistema"] for m in cat["marcos"]} == {"momento", "arriostrado_x"}
    lg = cliente.get(f"/api/proyectos/{pid}/legos").json()
    assert lg["capas_marco"] == ["S-MARCO-ARRIOSTRADO", "S-MARCO-MOMENTO"]
    # nuevo lego: marco arriostrado con diagonales de tubo
    nuevo = {"nombre": "MA-2 Arriostrado tubo", "sistema": "arriostrado_x", "material": "Acero estructural A270ES",
             "vano_maximo": 5,
             "columna": {"perfil": "W8X31", "forma": "W", "b": 0.2, "h": 0.2, "familia": "W-Wide Flange-Column"},
             "viga": {"perfil": "W310X21", "forma": "W", "b": 0.101, "h": 0.303, "familia": "M_W Shapes"},
             "diagonal": {"perfil": "", "forma": "tubo", "b": 0.1, "h": 0.1, "familia": ""}}
    assert cliente.post("/api/catalogo/marcos", json=nuevo).status_code == 201
    cliente.put(f"/api/proyectos/{pid}/legos", json={"muros": {}, "marcos": {"S-MARCO-MOMENTO": "MA-2 Arriostrado tubo"}})
    assert cliente.get(f"/api/proyectos/{pid}/legos").json()["marcos"] == {"S-MARCO-MOMENTO": "MA-2 Arriostrado tubo"}
    r = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    assert r["ok"] and r["conteos"]["marcos"] == 4         # los dibujados (el tramo 2:A-B es tabiquería: sin marco)
    modelo = cliente.get(f"/api/proyectos/{pid}/corridas/{r['n']}").json()["modelo"]
    norte = next(f for f in modelo["marcos"] if f["capa_cad"] == "S-MARCO-MOMENTO" and f["nivel"] == "N1")
    assert norte["vanos"] == 2 and len(norte["diagonales"]) == 4 and norte["perfiles"]["diagonal"]["forma"] == "tubo"
    # en uso: no se elimina; sin diagonal: inválido
    assert cliente.delete("/api/catalogo/marcos/MA-2 Arriostrado tubo").status_code == 409
    malo = dict(nuevo, nombre="Malo"); malo.pop("diagonal")
    assert cliente.post("/api/catalogo/marcos", json=malo).status_code == 400


def test_tramos_api(cliente):
    pid = _crear(cliente)
    r = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    modelo = cliente.get(f"/api/proyectos/{pid}/corridas/{r['n']}").json()["modelo"]
    assert {t["id"] for t in modelo["tramos"]} >= {"2:A-B", "A:1-2"}
    # cambiar un tramo a arriostrado y otro solo en N2
    assert cliente.put(f"/api/proyectos/{pid}/tramos",
                       json={"elecciones": {"2:A-B": "arriostrado", "A:1-2@N2": "momento", "B:1-2": "auto"}}).json()["errores"] == []
    assert cliente.get(f"/api/proyectos/{pid}/tramos").json()["elecciones"] == {"2:A-B": "arriostrado", "A:1-2@N2": "momento"}
    # convive con la selección de legos sin pisarse
    cliente.put(f"/api/proyectos/{pid}/legos", json={"muros": {"A-TABIQUE": "TB-10 Tabique metalcon 10"}})
    assert cliente.get(f"/api/proyectos/{pid}/tramos").json()["elecciones"]["2:A-B"] == "arriostrado"
    r2 = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    m2 = cliente.get(f"/api/proyectos/{pid}/corridas/{r2['n']}").json()["modelo"]
    t = {x["id"]: x for x in m2["tramos"]}
    assert t["2:A-B"]["niveles"]["N1"]["final"] == "arriostrado"
    assert t["A:1-2"]["niveles"]["N2"]["final"] == "momento" and t["A:1-2"]["niveles"]["N1"]["final"] == "muro"
    assert cliente.put(f"/api/proyectos/{pid}/tramos", json={"elecciones": {"x": "acero"}}).status_code == 400


def test_subir_dwg_con_convertidor(cliente, tmp_path, monkeypatch):
    """Con un convertidor (simulado) el DWG queda como DXF de trabajo + original guardado."""
    import app.servidor as srv
    pid = _crear(cliente, ejemplo=False)
    ejemplo = tmp_path / "fuente"
    from generar_ejemplo import generar
    generar(ejemplo)

    def convertir_falso(origen, destino):
        destino.write_bytes((ejemplo / "planta_n1.dxf").read_bytes())
    monkeypatch.setattr(srv, "_convertir_dwg", convertir_falso)
    r = cliente.post(f"/api/proyectos/{pid}/planos", files=[("archivos", ("Planta Piso 1.dwg", b"AC1032..."))])
    assert r.status_code == 201 and r.json()["guardados"] == ["Planta Piso 1.dxf"]
    planos = cliente.get(f"/api/proyectos/{pid}/planos").json()
    p = next(x for x in planos if x["nombre"] == "Planta Piso 1.dxf")
    assert p["desde_dwg"] == "Planta Piso 1.dwg" and "A-MURO-HA" in p["capas"]
    base = tmp_path / "proyectos" / pid / "planos"
    assert (base / "originales" / "Planta Piso 1.dwg").exists()
    assert list((base / ".cad2revit").glob("Planta Piso 1.dxf.*.geo.json.gz"))      # formato interno
    # borrar el plano borra también el original y el formato interno
    assert cliente.delete(f"/api/proyectos/{pid}/planos/Planta Piso 1.dxf").status_code == 204
    assert not (base / "originales" / "Planta Piso 1.dwg").exists()
    assert not list((base / ".cad2revit").glob("Planta Piso 1.dxf.*"))


def test_subir_planos_propios_quita_ejemplos_y_asigna(cliente, tmp_path):
    pid = _crear(cliente)                      # proyecto con los 3 planos de ejemplo
    fuente = tmp_path / "fuente"
    from generar_ejemplo import generar
    generar(fuente)
    archivos = [("archivos", ("Mi Planta 1.dxf", (fuente / "planta_n1.dxf").read_bytes())),
                ("archivos", ("Mi Planta 2.dxf", (fuente / "planta_n2.dxf").read_bytes())),
                ("archivos", ("Mi Corte.dxf", (fuente / "elevacion_norte.dxf").read_bytes()))]
    r = cliente.post(f"/api/proyectos/{pid}/planos", files=archivos).json()
    assert sorted(r["ejemplos_quitados"]) == sorted(["planta_n1.dxf", "planta_n2.dxf", "elevacion_norte.dxf"])
    assert r["asignados"] == {"Mi Corte.dxf": "elevacion", "Mi Planta 1.dxf": "planta:N1", "Mi Planta 2.dxf": "planta:N2"}
    planos = {p["nombre"]: p for p in cliente.get(f"/api/proyectos/{pid}/planos").json()}
    assert set(planos) == {"Mi Planta 1.dxf", "Mi Planta 2.dxf", "Mi Corte.dxf"}
    r = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    assert r["ok"] and r["conteos"]["muros"] > 0 and not r.get("planos_sin_usar")


def test_distribucion_de_planos(cliente, tmp_path):
    pid = _crear(cliente)
    planos = {p["nombre"]: p for p in cliente.get(f"/api/proyectos/{pid}/planos").json()}
    assert planos["planta_n1.dxf"]["uso"] == "planta:N1" and planos["elevacion_norte.dxf"]["uso"] == "elevacion"
    assert planos["elevacion_norte.dxf"]["parece_elevacion"] and not planos["planta_n1.dxf"]["parece_elevacion"]
    # un plano nuevo subido queda sin usar y la corrida lo avisa
    base = tmp_path / "proyectos" / pid / "planos"
    (base / "mi_planta.dxf").write_bytes((base / "planta_n2.dxf").read_bytes())
    r = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    assert r["planos_sin_usar"] == ["mi_planta.dxf"]
    # asignarlo: un solo nivel con mi planta, sin elevación
    r = cliente.put(f"/api/proyectos/{pid}/distribucion", json={
        "niveles": [{"nombre": "P1", "cota": 0}, {"nombre": "Techo", "cota": 3.1}],
        "usos": {"mi_planta.dxf": "planta:P1", "planta_n1.dxf": "no", "elevacion_norte.dxf": "no"}}).json()
    assert r["errores"] == []
    dist = cliente.get(f"/api/proyectos/{pid}/distribucion").json()
    assert dist["usos"] == {"mi_planta.dxf": "planta:P1"} and [n["nombre"] for n in dist["niveles"]] == ["P1", "Techo"]
    c = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    assert c["ok"] and c["conteos"]["niveles"] == 2 and "mi_planta.dxf" not in c["planos_sin_usar"]
    py = cliente.get(f"/api/proyectos/{pid}/entradas").json()["archivos"]["proyecto.yaml"]
    assert "Una planta por nivel" in py                  # se conservan los comentarios
    # dos plantas para el mismo nivel: error claro
    r = cliente.put(f"/api/proyectos/{pid}/distribucion", json={
        "niveles": [{"nombre": "P1", "cota": 0}], "usos": {"mi_planta.dxf": "planta:P1", "planta_n1.dxf": "planta:P1"}})
    assert r.status_code == 400 and "dos plantas" in r.json()["detail"]


def test_capas_del_plano(cliente):
    pid = _crear(cliente)
    c = cliente.get(f"/api/proyectos/{pid}/capas").json()
    assert "A-TABIQUE" in c["capas_plano"]
    cat = {x["clave"]: x for x in c["categorias"]}
    assert cat["muros"]["usadas"] == ["A-MURO-HA", "A-TABIQUE"] and cat["muros"]["elegidas"] is None
    # por geometría: las capas de muros tienen líneas paralelas; la de recintos no
    sug = {x["capa"] for x in cat["muros"]["sugeridas"]}
    assert "A-MURO-HA" in sug and "A-RECINTO" not in sug and "A-EJES" not in sug
    # elegir solo el hormigón como muro y una capa de ejes que no existe -> ejes desde muros
    cliente.put(f"/api/proyectos/{pid}/capas", json={"categoria": "muros", "capas": ["A-MURO-HA"]})
    cliente.put(f"/api/proyectos/{pid}/capas", json={"categoria": "ejes", "capas": ["A-RECINTO"]})
    cat = {x["clave"]: x for x in cliente.get(f"/api/proyectos/{pid}/capas").json()["categorias"]}
    assert cat["muros"]["usadas"] == ["A-MURO-HA"] and cat["muros"]["elegidas"] == ["A-MURO-HA"]
    r = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    assert r["ok"] and r["conteos"]["muros"] == 8
    # volver a la regla general
    cliente.put(f"/api/proyectos/{pid}/capas", json={"categoria": "muros", "capas": None})
    cliente.put(f"/api/proyectos/{pid}/capas", json={"categoria": "ejes", "capas": []})
    py = cliente.get(f"/api/proyectos/{pid}/entradas").json()["archivos"]["proyecto.yaml"]
    assert "\ncapas:" not in py
    assert cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()["conteos"]["muros"] == 10


def test_errores_de_lineamientos(cliente):
    pid = _crear(cliente)
    r = cliente.put(f"/api/proyectos/{pid}/entradas/materialidades.yaml", json={"texto": "a: [1, 2"})
    assert r.status_code == 400 and "línea" in r.json()["detail"]

    ent = cliente.get(f"/api/proyectos/{pid}/entradas").json()["archivos"]["materialidades.yaml"]
    malo = ent.replace("material: Hormigón armado H30,     espesor: 0.20", "material: Adobe, espesor: 0.20")
    r = cliente.put(f"/api/proyectos/{pid}/entradas/materialidades.yaml", json={"texto": malo}).json()
    assert any("Adobe" in e for e in r["errores"])
    corrida = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    assert not corrida["ok"] and "Adobe" in corrida["error"]

    assert cliente.put(f"/api/proyectos/{pid}/entradas/otro.yaml", json={"texto": "x: 1"}).status_code == 404


def test_planos_y_seguridad(cliente):
    pid = _crear(cliente, ejemplo=False)
    corrida = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    assert not corrida["ok"] and "No se encuentran" in corrida["error"]

    import app.servidor as srv
    if not srv._convertidor_dwg():
        r = cliente.post(f"/api/proyectos/{pid}/planos", files=[("archivos", ("plano.dwg", b"x"))])
        assert r.status_code == 400 and "DXF" in r.json()["detail"]
    assert cliente.post(f"/api/proyectos/{pid}/planos", files=[("archivos", ("plano.pdf", b"x"))]).status_code == 400
    r = cliente.post(f"/api/proyectos/{pid}/planos", files=[("archivos", ("../x.dxf", b"x"))])
    assert r.status_code == 201 and r.json()["guardados"] == ["x.dxf"]   # se descarta la ruta
    assert cliente.get("/api/proyectos/..%2F..%2Fetc/planos").status_code in (400, 404)


def _cliente_con(tmp_path, monkeypatch, **env):
    monkeypatch.setenv("CAD2REVIT_DATOS", str(tmp_path))
    for v in ("APP_USERNAME", "APP_PASSWORD", "RAILWAY_ENVIRONMENT", "RAILWAY_ENVIRONMENT_NAME",
              "RAILWAY_PROJECT_ID", "CAD2REVIT_EXIGIR_CLAVE"):
        monkeypatch.delenv(v, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    import app.servidor as srv
    importlib.reload(srv)
    return TestClient(srv.app)


def _basic(usuario, clave):
    return {"Authorization": "Basic " + base64.b64encode(f"{usuario}:{clave}".encode()).decode()}


def test_clave(tmp_path, monkeypatch):
    c = _cliente_con(tmp_path, monkeypatch, APP_USERNAME="arquitecto", APP_PASSWORD="Ñandú-2026")
    assert c.get("/api/proyectos").status_code == 401
    assert c.get("/salud").status_code == 200
    assert c.get("/api/proyectos", headers=_basic("arquitecto", "Ñandú-2026")).status_code == 200
    assert c.get("/api/proyectos", headers=_basic("otro", "Ñandú-2026")).status_code == 401
    assert c.get("/api/proyectos", headers=_basic("arquitecto", "x")).status_code == 401


def test_railway_sin_credenciales_bloquea(tmp_path, monkeypatch):
    c = _cliente_con(tmp_path, monkeypatch, RAILWAY_ENVIRONMENT="production")
    assert c.get("/").status_code == 503
    assert c.get("/salud").status_code == 200


def test_local_sin_credenciales_abierto(tmp_path, monkeypatch):
    assert _cliente_con(tmp_path, monkeypatch).get("/api/proyectos").status_code == 200


def test_pagina_con_scripts_versionados(cliente):
    r = cliente.get("/")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    m = re.search(r'src="v/(\w+)/app.js"', r.text)
    assert m and 'href="v/' + m.group(1) + '/estilos.css"' in r.text
    js = cliente.get(f"/v/{m.group(1)}/app.js")
    assert js.status_code == 200 and "immutable" in js.headers["cache-control"]
    assert cliente.get(f"/v/{m.group(1)}/vista3d.js").status_code == 200        # import relativo
    assert cliente.get("/v/vieja/app.js").headers["cache-control"] == "no-store"
    assert cliente.get("/v/x/..%2Fservidor.py").status_code in (400, 404)


def _plano_combinado(origen_planta, origen_fachada, destino, dx=80.0):
    """Planta y fachada dibujadas lado a lado en el mismo DXF (como suele venir de ArchiCAD)."""
    import ezdxf
    from ezdxf.addons import Importer
    doc = ezdxf.readfile(origen_planta)
    fach = ezdxf.readfile(origen_fachada)
    imp = Importer(fach, doc)
    antes = set(e.dxf.handle for e in doc.modelspace())
    imp.import_modelspace()
    imp.finalize()
    for e in doc.modelspace():
        if e.dxf.handle not in antes:
            e.translate(dx, 0, 0)
    doc.saveas(destino)


def test_plano_con_planta_y_fachada(cliente, tmp_path):
    pid = _crear(cliente)
    base = tmp_path / "proyectos" / pid / "planos"
    _plano_combinado(base / "planta_n1.dxf", base / "elevacion_norte.dxf", tmp_path / "Todo junto.dxf")
    r = cliente.post(f"/api/proyectos/{pid}/planos",
                     files=[("archivos", ("Todo junto.dxf", (tmp_path / "Todo junto.dxf").read_bytes()))]).json()
    assert r["asignados"]["Todo junto.dxf"].startswith("planta:N1")
    plano = cliente.get(f"/api/proyectos/{pid}/planos").json()[0]
    assert plano["uso"] == "vistas" and len(plano["vistas"]) == 2
    v = {x["sugerido"]: x for x in plano["vistas"]}
    assert v["planta"]["uso"] == "planta:N1" and v["elevacion"]["uso"] == "elevacion"
    assert v["planta"]["caja"][2] < v["elevacion"]["caja"][0]          # la fachada está a la derecha
    r1 = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    assert r1["ok"] and not r1.get("planos_sin_usar")
    muros_vista = r1["conteos"]["muros"]
    # usar el plano completo como planta: la fachada agrega "muros" falsos
    d = cliente.get(f"/api/proyectos/{pid}/distribucion").json()
    cliente.put(f"/api/proyectos/{pid}/distribucion", json={"niveles": d["niveles"], "usos": {"Todo junto.dxf": "planta:N1"}})
    # …pero un plano con varias vistas es UN edificio: la app vuelve a dejar solo la planta
    assert cliente.get(f"/api/proyectos/{pid}/planos").json()[0]["uso"] == "vistas"
    r2 = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    assert r2["conteos"]["muros"] == muros_vista
    # volver a elegir por vista desde la app
    k_pl, k_el = v["planta"]["k"], v["elevacion"]["k"]
    r = cliente.put(f"/api/proyectos/{pid}/distribucion", json={"niveles": d["niveles"], "usos": {
        f"Todo junto.dxf#{k_pl}": "planta:N1", f"Todo junto.dxf#{k_el}": "no"}})
    assert r.status_code == 200, r.text
    vistas = {x["k"]: x["uso"] for x in cliente.get(f"/api/proyectos/{pid}/planos").json()[0]["vistas"]}
    assert vistas == {k_pl: "planta:N1", k_el: "no"}
    assert cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()["conteos"]["muros"] == muros_vista


def test_descargar_plano(cliente):
    pid = _crear(cliente)
    r = cliente.get(f"/api/proyectos/{pid}/planos/planta_n1.dxf/archivo")
    assert r.status_code == 200 and r.content.startswith(b"  0") and "planta_n1.dxf" in r.headers["content-disposition"]
    assert cliente.get(f"/api/proyectos/{pid}/planos/no.dxf/archivo").status_code == 404


def test_vistas_obsoletas_se_reasignan(cliente, tmp_path):
    pid = _crear(cliente)
    base = tmp_path / "proyectos" / pid / "planos"
    _plano_combinado(base / "planta_n1.dxf", base / "elevacion_norte.dxf", tmp_path / "Todo junto.dxf")
    cliente.post(f"/api/proyectos/{pid}/planos",
                 files=[("archivos", ("Todo junto.dxf", (tmp_path / "Todo junto.dxf").read_bytes()))])
    muros_bien = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()["conteos"]["muros"]
    # simular lo que dejó una versión anterior: planta = una caja que junta planta y fachada, marcada como revisada
    py = tmp_path / "proyectos" / pid / "entradas" / "proyecto.yaml"
    datos = yaml.safe_load(py.read_text(encoding="utf-8"))
    datos["plantas"] = [{"nivel": "N1", "archivo": "../planos/Todo junto.dxf", "zonas": [[-5, -5, 100, 20]]}]
    datos["elevaciones"], datos["techo"], datos["vistas_revisadas"] = [], None, ["Todo junto.dxf"]
    py.write_text(yaml.safe_dump(datos, allow_unicode=True, sort_keys=False), encoding="utf-8")
    r = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    assert r["conteos"]["muros"] == muros_bien
    modelo = cliente.get(f"/api/proyectos/{pid}/corridas/{r['n']}").json()["modelo"]
    assert any("versión anterior" in a for a in modelo["advertencias"])
    vistas = cliente.get(f"/api/proyectos/{pid}/planos").json()[0]["vistas"]
    assert sorted(v["uso"] for v in vistas) == ["elevacion", "planta:N1"]


def test_lineamientos_antiguos_se_completan(tmp_path, monkeypatch):
    """Lineamientos copiados antes de que existieran los legos de marco: se agregan sin tocar lo editado."""
    import yaml as _y
    import app.servidor as srv
    datos = tmp_path / "datos"
    lin = datos / "lineamientos"
    lin.mkdir(parents=True)
    for a in srv.LINEAMIENTOS:
        (lin / a).write_text((srv.RAIZ / "entradas" / a).read_text(encoding="utf-8"), encoding="utf-8")
    mat = _y.safe_load((lin / "materialidades.yaml").read_text(encoding="utf-8"))
    for k in ("tipos_marco", "reglas_marco", "tipo_marco_por_defecto"):
        mat.pop(k, None)
    mat["materiales"] = [m for m in mat["materiales"] if "Acero" not in m["nombre"]]
    mat["tipos_muro"][0]["nombre_editado_por_usuario"] = True
    (lin / "materialidades.yaml").write_text(_y.safe_dump(mat, allow_unicode=True, sort_keys=False), encoding="utf-8")
    monkeypatch.setenv("CAD2REVIT_DATOS", str(datos))
    srv._COMPLETADOS.clear()
    srv._lineamientos()
    nuevo = _y.safe_load((lin / "materialidades.yaml").read_text(encoding="utf-8"))
    assert {t["nombre"].split()[0] for t in nuevo["tipos_marco"]} >= {"MM-1", "MA-1"}
    assert any("Acero" in m["nombre"] for m in nuevo["materiales"])
    assert nuevo["tipos_muro"][0]["nombre_editado_por_usuario"] is True
    from cad2revit.config import _validar_materialidades
    assert _validar_materialidades(nuevo) == []


def test_ediciones_api(cliente):
    pid = _crear(cliente)
    r = cliente.put(f"/api/proyectos/{pid}/ediciones", json={
        "ejes": {"3": None, "C": {"inicio": [-1, 4], "fin": [11, 4]}},
        "muros": [{"nivel": "N1", "inicio": [0.1, 4], "fin": [6, 4], "tipo": "TB-10 Tabique metalcon 10", "estructural": False}]})
    assert r.status_code == 200 and r.json()["errores"] == []
    assert cliente.get(f"/api/proyectos/{pid}/ediciones").json()["ejes"]["3"] is None
    c = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    m = cliente.get(f"/api/proyectos/{pid}/corridas/{c['n']}").json()["modelo"]
    assert "C" in {e["nombre"] for e in m["ejes"]} and "3" not in {e["nombre"] for e in m["ejes"]}
    assert any(w["id"] == "N1-D001" for w in m["muros"])
    # convive con los tramos y se puede vaciar
    cliente.put(f"/api/proyectos/{pid}/tramos", json={"elecciones": {"C:1-2": "tabique"}})
    assert cliente.get(f"/api/proyectos/{pid}/ediciones").json()["muros"]
    cliente.put(f"/api/proyectos/{pid}/ediciones", json={"ejes": {}, "muros": []})
    assert cliente.get(f"/api/proyectos/{pid}/ediciones").json() == {"ejes": {}, "muros": [], "quitar": [], "marcos": [], "editar": [], "buhardilla": False, "cotas": {}}
    assert cliente.put(f"/api/proyectos/{pid}/ediciones", json={"muros": [{"nivel": "N9", "inicio": [0, 0], "fin": [1, 0]}]}).status_code == 400


def test_quitar_muro_del_plano(cliente):
    pid = _crear(cliente)
    c = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    m = cliente.get(f"/api/proyectos/{pid}/corridas/{c['n']}").json()["modelo"]
    tab = next(w for w in m["muros"] if w["nivel"] == "N1" and w["capa_cad"] == "A-TABIQUE")
    n_ab = sum(1 for a in m["aberturas"] if a["muro"] == tab["id"])
    r = cliente.put(f"/api/proyectos/{pid}/ediciones", json={"quitar": [
        {"nivel": "N1", "inicio": tab["inicio"], "fin": tab["fin"], "id": tab["id"]}]})
    assert r.status_code == 200
    c2 = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    m2 = cliente.get(f"/api/proyectos/{pid}/corridas/{c2['n']}").json()["modelo"]
    assert len(m2["muros"]) == len(m["muros"]) - 1 and not any(w["id"] == tab["id"] for w in m2["muros"])
    assert len(m2["aberturas"]) == len(m["aberturas"]) - n_ab            # sus vanos se van con él
    assert any("Muros quitados" in a for a in m2["advertencias"])
    # si en su lugar se dibuja otro muro (u otro lego), las puertas y ventanas pasan a ese muro
    if n_ab:
        r = cliente.put(f"/api/proyectos/{pid}/ediciones", json={
            "quitar": [{"nivel": "N1", "inicio": tab["inicio"], "fin": tab["fin"], "id": tab["id"]}],
            "muros": [{"nivel": "N1", "inicio": tab["inicio"], "fin": tab["fin"], "tipo": tab["tipo"]}]})
        assert r.status_code == 200, r.text
        c3 = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
        m3 = cliente.get(f"/api/proyectos/{pid}/corridas/{c3['n']}").json()["modelo"]
        nuevo = next(w["id"] for w in m3["muros"] if w["capa_cad"] == "dibujado en la app")
        assert len(m3["aberturas"]) == len(m["aberturas"])
        assert sum(1 for a in m3["aberturas"] if a["muro"] == nuevo) == n_ab


def test_proyecto_danado_se_recupera_de_la_ultima_corrida(cliente, tmp_path):
    pid = _crear(cliente)
    cliente.put(f"/api/proyectos/{pid}/tramos", json={"elecciones": {"2:A-B": "arriostrado"}})
    assert cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()["ok"]
    d = tmp_path / "proyectos" / pid
    py = d / "entradas" / "proyecto.yaml"
    bueno = py.read_text(encoding="utf-8")
    # 1) archivo vacío (leído justo mientras otra consulta lo escribía): se recupera de la corrida, no de la plantilla
    py.write_text("", encoding="utf-8")
    assert cliente.get(f"/api/proyectos/{pid}/tramos").json()["elecciones"] == {"2:A-B": "arriostrado"}
    assert py.read_text(encoding="utf-8") == bueno
    # 2) proyecto que una versión anterior «reparó» con la plantilla (planos de ejemplo que no existen)
    plantilla = bueno.replace("../planos/planta_n1.dxf", "../planos/no_existe_n1.dxf")
    py.write_text(plantilla, encoding="utf-8")
    (d / "reparado.txt").write_text("x", encoding="utf-8")
    assert cliente.get(f"/api/proyectos/{pid}/planos").status_code == 200
    assert "no_existe_n1.dxf" not in py.read_text(encoding="utf-8")
    assert cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()["ok"]
    assert list((d / "entradas").glob("proyecto.dañado-*.yaml"))


def test_dibujar_marcos(cliente):
    pid = _crear(cliente)
    r = cliente.put(f"/api/proyectos/{pid}/ediciones", json={"marcos": [
        {"nivel": "N1", "inicio": [0.1, 4.0], "fin": [9.9, 4.0], "tipo": "MM-1 Marco de momento acero"},
        {"nivel": "N2", "inicio": [0.1, 4.0], "fin": [9.9, 4.0], "tipo": "MA-1 Marco arriostrado en cruz acero"}]})
    assert r.status_code == 200, r.text
    c = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    assert c["ok"], c
    m = cliente.get(f"/api/proyectos/{pid}/corridas/{c['n']}").json()["modelo"]
    dib = [f for f in m["marcos"] if f["origen"].startswith("dibujado en la app")]
    assert {(f["nivel"], f["sistema"]) for f in dib} == {("N1", "momento"), ("N2", "arriostrado_x")}
    n1 = next(f for f in dib if f["nivel"] == "N1")
    assert n1["vanos"] == 2 and len(n1["columnas"]) == 3 and n1["origen"] == "dibujado en la app #1"
    assert cliente.put(f"/api/proyectos/{pid}/ediciones", json={"marcos": [{"nivel": "N1", "inicio": [0, 0], "fin": [1, 0]}]}).status_code == 400


def test_marco_dibujado_reemplaza_al_del_tramo(cliente):
    pid = _crear(cliente)
    cliente.put(f"/api/proyectos/{pid}/tramos", json={"elecciones": {"2:A-B": "momento"}})
    c = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    m = cliente.get(f"/api/proyectos/{pid}/corridas/{c['n']}").json()["modelo"]
    t = next(x for x in m["tramos"] if x["id"] == "2:A-B")
    assert [f for f in m["marcos"] if f["origen"] == "tramo 2:A-B" and f["nivel"] == "N1"]
    cliente.put(f"/api/proyectos/{pid}/ediciones", json={"marcos": [
        {"nivel": "N1", "inicio": t["inicio"], "fin": t["fin"], "tipo": "MA-1 Marco arriostrado en cruz acero"}]})
    c = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    m = cliente.get(f"/api/proyectos/{pid}/corridas/{c['n']}").json()["modelo"]
    n1 = [f for f in m["marcos"] if f["nivel"] == "N1" and (f["origen"] == "tramo 2:A-B" or f["origen"].startswith("dibujado"))]
    assert [f["origen"] for f in n1] == ["dibujado en la app #1"]          # un solo marco: el dibujado
    assert [f for f in m["marcos"] if f["origen"] == "tramo 2:A-B" and f["nivel"] == "N2"]   # en N2 sigue el del tramo


def test_ejes_fijados_no_cambian_al_cambiar_capas(cliente):
    """Plano sin capa de ejes (se generan desde los muros): tras editar la estructuración, cambiar las capas
    de muros no renombra ni mueve los ejes, y las elecciones de tramos siguen calzando."""
    pid = _crear(cliente)
    cliente.put(f"/api/proyectos/{pid}/capas", json={"categoria": "ejes", "capas": ["NO-EXISTE"]})
    c = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    m = cliente.get(f"/api/proyectos/{pid}/corridas/{c['n']}").json()["modelo"]
    ejes0 = {e["nombre"]: (e["inicio"], e["fin"]) for e in m["ejes"]}
    tramo = m["tramos"][0]["id"]
    cliente.put(f"/api/proyectos/{pid}/tramos", json={"elecciones": {tramo: "momento"}})          # fija los ejes
    cliente.put(f"/api/proyectos/{pid}/capas", json={"categoria": "muros", "capas": ["A-MURO-HA"]})  # sin tabiques
    c2 = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    m2 = cliente.get(f"/api/proyectos/{pid}/corridas/{c2['n']}").json()["modelo"]
    assert {e["nombre"]: (e["inicio"], e["fin"]) for e in m2["ejes"]} == ejes0
    assert next(t for t in m2["tramos"] if t["id"] == tramo)["niveles"]["N1"]["eleccion"] == "momento"
    # regenerar: vuelven a salir desde los muros (sin el eje del tabique)
    cliente.post(f"/api/proyectos/{pid}/ejes/regenerar")
    c3 = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    m3 = cliente.get(f"/api/proyectos/{pid}/corridas/{c3['n']}").json()["modelo"]
    assert len(m3["ejes"]) < len(m2["ejes"])


def test_editar_muro_del_plano(cliente):
    pid = _crear(cliente)
    c = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    m = cliente.get(f"/api/proyectos/{pid}/corridas/{c['n']}").json()["modelo"]
    w = next(x for x in m["muros"] if x["nivel"] == "N1" and x["estructural"])
    madera = "TM-11 Tabique madera 2x3 bruto + yeso cartón"
    cliente.put(f"/api/proyectos/{pid}/ediciones", json={"editar": [
        {"nivel": "N1", "inicio": w["inicio"], "fin": w["fin"], "id": w["id"], "tipo": madera, "estructural": False}]})
    c2 = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    assert c2["ok"]
    m2 = cliente.get(f"/api/proyectos/{pid}/corridas/{c2['n']}").json()["modelo"]
    w2 = next(x for x in m2["muros"] if x["id"] == w["id"])
    assert w2["tipo"] == madera and not w2["estructural"] and w2["editado"]
    assert any(e["muro"] == w["id"] for e in m2["entramados"])            # el tabique de madera con su entramado


def test_ejes_y_niveles_ordenados(cliente):
    """Modelo básico: solo niveles y ejes, ordenados, con alcance para que Revit no toque nada más."""
    pid = _crear(cliente)
    c = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    r = cliente.get(f"/api/proyectos/{pid}/corridas/{c['n']}/ejes-niveles.json")
    assert r.status_code == 200 and "ejes-niveles.json" in r.headers["content-disposition"]
    b = r.json()
    assert b["alcance"] == ["niveles", "ejes"] and b["muros"] == [] and b["aberturas"] == []
    cotas = [x["cota"] for x in b["niveles"]]
    assert cotas == sorted(cotas) and "altura_hasta_siguiente" in b["niveles"][0]
    vert = [e for e in b["ejes"] if e["orientacion"] == "vertical"]
    hor = [e for e in b["ejes"] if e["orientacion"] == "horizontal"]
    assert b["ejes"][:len(vert)] == vert                                  # primero los verticales
    assert [e["x"] for e in vert] == sorted(e["x"] for e in vert)
    assert [e["y"] for e in hor] == sorted(e["y"] for e in hor)
    assert all(e["inicio"][1] <= e["fin"][1] for e in vert) and all(e["inicio"][0] <= e["fin"][0] for e in hor)
    import jsonschema
    jsonschema.validate(b, json.loads((Path(__file__).parents[2] / "schema" / "modelo.schema.json").read_text(encoding="utf-8")))


def test_aberturas_json(cliente):
    """Puertas y ventanas para abrir sus vanos en Revit: posición en el eje de su muro, medidas y orden."""
    pid = _crear(cliente)
    c = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    m = cliente.get(f"/api/proyectos/{pid}/corridas/{c['n']}").json()["modelo"]
    r = cliente.get(f"/api/proyectos/{pid}/corridas/{c['n']}/aberturas.json")
    assert r.status_code == 200 and "aberturas.json" in r.headers["content-disposition"]
    b = r.json()
    assert b["tipo_archivo"] == "cad2revit-aberturas" and b["unidades"] == "m" and len(b["origen_sugerido"]) == 2
    assert len(b["aberturas"]) == len(m["aberturas"]) and b["aberturas"]
    muros = {w["id"]: w for w in m["muros"]}
    for a in b["aberturas"]:
        assert {"id", "categoria", "nivel", "cota_nivel", "eje", "centro", "ancho", "alto", "antepecho", "direccion_muro"} <= set(a)
        w = muros[a["muro"]]
        (x1, y1), (x2, y2) = w["inicio"], w["fin"]
        L = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
        d = abs((a["centro"][0] - x1) * (y2 - y1) - (a["centro"][1] - y1) * (x2 - x1)) / L
        assert d < 0.01                                                       # sobre el eje de su muro
    cotas = [a["cota_nivel"] for a in b["aberturas"]]
    assert cotas == sorted(cotas)


def test_cotas_de_ejes(cliente):
    """Cotas cerradas: los ejes quedan en su cota exacta, los muros y aberturas los siguen tramo a tramo, y las
    ediciones hechas sobre el modelo reajustado se guardan en las coordenadas del plano (ida y vuelta exacta)."""
    pid = _crear(cliente)
    c = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    m = cliente.get(f"/api/proyectos/{pid}/corridas/{c['n']}").json()["modelo"]
    vert = sorted(((e["inicio"][0] + e["fin"][0]) / 2, e["nombre"]) for e in m["ejes"]
                  if abs(e["inicio"][0] - e["fin"][0]) < 1e-6)
    assert len(vert) >= 3
    x0 = vert[0][0]
    cotas = {n: round(x - x0, 3) for x, n in vert}
    medio = vert[1][1]
    cotas[medio] = round(cotas[medio] + 0.10, 3)                 # mover un eje 10 cm con las cotas
    r = cliente.put(f"/api/proyectos/{pid}/ediciones", json={"cotas": {"verticales": cotas}})
    assert r.status_code == 200, r.text
    c2 = cliente.post(f"/api/proyectos/{pid}/corridas", json={}).json()
    assert c2["ok"], c2
    m2 = cliente.get(f"/api/proyectos/{pid}/corridas/{c2['n']}").json()["modelo"]
    pos = {e["nombre"]: (e["inicio"][0] + e["fin"][0]) / 2 for e in m2["ejes"] if abs(e["inicio"][0] - e["fin"][0]) < 1e-6}
    base = pos[vert[0][1]]
    for n, v in cotas.items():
        assert abs(pos[n] - base - v) < 1e-3, (n, pos[n] - base, v)
    assert len(m2["aberturas"]) == len(m["aberturas"])
    # muros sobre el eje movido: siguen sobre él
    sobre = [w for w in m2["muros"] if abs(w["inicio"][0] - pos[medio]) < 1e-3 and abs(w["fin"][0] - pos[medio]) < 1e-3]
    assert sobre
    # ida y vuelta de una edición: lo que se lee (reajustado) y se vuelve a guardar no se corre
    ed = cliente.get(f"/api/proyectos/{pid}/ediciones").json()
    x = pos[medio]
    ed["muros"] = [{"nivel": "N1", "inicio": [x, 1.0], "fin": [x, 2.0], "tipo": None, "estructural": False}]
    assert cliente.put(f"/api/proyectos/{pid}/ediciones", json=ed).status_code == 200
    for _ in range(2):
        ed2 = cliente.get(f"/api/proyectos/{pid}/ediciones").json()
        assert abs(ed2["muros"][0]["inicio"][0] - x) < 1e-3
        assert cliente.put(f"/api/proyectos/{pid}/ediciones", json=ed2).status_code == 200
    # quitar las cotas
    cliente.put(f"/api/proyectos/{pid}/ediciones", json={"cotas": {}})
    assert cliente.get(f"/api/proyectos/{pid}/ediciones").json()["cotas"] == {}


def _esperar_ifc(cliente, pid, segundos=120):
    import time
    t = time.time()
    while time.time() - t < segundos:
        e = cliente.get(f"/api/proyectos/{pid}/ifc").json()
        if (e.get("avance") or {}).get("listo"):
            return e
        time.sleep(0.3)
    raise AssertionError("el proceso del IFC no terminó")


def test_planos_ifc(cliente, tmp_path):
    """Pestaña 10: subir un IFC (en mm, se convierte a m), propuesta de láminas, vista previa, lámina A1 y PDF."""
    pytest.importorskip("ifcopenshell")
    pytest.importorskip("cairosvg")
    from app.ifc_ejemplo import crear_ifc_ejemplo
    pid = _crear(cliente, ejemplo=False)
    ruta = crear_ifc_ejemplo(str(tmp_path / "ej.ifc"))
    assert cliente.post(f"/api/proyectos/{pid}/ifc", files={"archivo": ("x.txt", b"hola")}).status_code == 422
    assert cliente.post(f"/api/proyectos/{pid}/ifc", files={"archivo": ("malo.ifc", b"hola")}).status_code == 422
    r = cliente.post(f"/api/proyectos/{pid}/ifc", files={"archivo": ("ej.ifc", open(ruta, "rb").read())})
    assert r.status_code == 200, r.text
    e = _esperar_ifc(cliente, pid)
    assert not e["avance"].get("error"), e["avance"]
    inf = e["info"]
    assert [n["z"] for n in inf["niveles"]] == [0.0, 3.0, 6.0]               # convertido a metros
    assert {x["tag"] for x in inf["ejes"]} >= {"1", "4", "A", "C"}
    assert any(d["clase"] == "IfcFooting" for d in inf["detalle"])
    # diagnóstico según la guía de modelado: el ejemplo llega al nivel 2 (le faltan placas; los dibujos de Bonsai son opcionales)
    dg = inf["diagnostico"]
    assert dg["nivel"] == 2 and dg["nombre"] == "Recomendado" and dg["para_siguiente"] == ["3.6"]   # faltan placas base
    assert dg["origen"]["programas"] and not dg["origen"]["revit"]
    rev = {r["punto"]: r for r in dg["revisiones"]}
    assert rev["1.2"]["detalle"].startswith("Unidades del archivo: milímetros")
    assert rev["2.2"]["estado"] == "aviso" and rev["2.2"]["ejemplos"] == ["Nivel 1"]          # nombre de nivel genérico
    assert rev["2.6"]["estado"] == rev["2.10"]["estado"] == rev["2.11"]["estado"] == "ok"
    assert rev["3.1"]["estado"] == "info" and not rev["3.1"]["requerido"]
    assert cliente.post(f"/api/proyectos/{pid}/ifc/diagnostico").json()["nivel"] == 2
    # vista preliminar: una estructura independiente y su malla liviana
    assert [z["nombre"] for z in inf["estructuras"]] == ["ESTRUCTURA"] and inf["estructuras"][0]["n"] > 50
    assert e["avance"]["etapa"].startswith("Modelo leído: 1 estructura")
    m = cliente.get(f"/api/proyectos/{pid}/ifc/malla")
    assert m.status_code == 200 and m.content[:4] == b"MALL"
    cfg = cliente.get(f"/api/proyectos/{pid}/ifc/config").json()
    assert cfg["laminas"] and all(la["vistas"] for la in cfg["laminas"])
    # vista previa de un detalle de zapata en sección
    zap = next(d for d in inf["detalle"] if d["clase"] == "IfcFooting")
    r = cliente.post(f"/api/proyectos/{pid}/ifc/vista", json={"vista": {"tipo": "detalle_seccion", "elemento": zap["guid"], "nombre": "DET"}})
    assert r.status_code == 200 and r.content[:4] == b"\x89PNG"
    r = cliente.post(f"/api/proyectos/{pid}/ifc/vista", json={"vista": {"tipo": "corte", "eje": "NO EXISTE"}})
    assert r.status_code == 422
    # una lámina con planta, corte por eje y 3D
    cfg["laminas"] = [{"numero": "E-101", "titulo": "ESTRUCTURA", "vistas": [
        {"tipo": "planta", "nivel": "Nivel 1", "nombre": "PLANTA NIVEL 1"},
        {"tipo": "corte", "eje": "B", "nombre": "CORTE EJE B", "opciones": {"etiquetas": False}},
        {"tipo": "3d", "nombre": "VISTA 3D", "escala": 200}]}]
    cfg["rotulo"]["proyecto"] = "PRUEBA"
    assert cliente.put(f"/api/proyectos/{pid}/ifc/config", json=cfg).status_code == 200
    assert cliente.post(f"/api/proyectos/{pid}/ifc/generar", json={}).status_code == 202
    e = _esperar_ifc(cliente, pid)
    assert not e["avance"].get("error"), e["avance"]
    assert e["laminas_generadas"] == ["lamina_00"] and e["pdf"]
    svg = cliente.get(f"/api/proyectos/{pid}/ifc/lamina/0.svg").text
    assert "PLANTA NIVEL 1" in svg and "E-101" in svg and "NOTAS GENERALES" in svg
    assert cliente.get(f"/api/proyectos/{pid}/ifc/lamina/0.png").content[:4] == b"\x89PNG"
    pdf = cliente.get(f"/api/proyectos/{pid}/ifc/planos.pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    # quitar la lámina borra lo generado
    cfg["laminas"] = []
    cliente.put(f"/api/proyectos/{pid}/ifc/config", json=cfg)
    assert cliente.get(f"/api/proyectos/{pid}/ifc").json()["laminas_generadas"] == []


def test_planos_ifc_detalle_armaduras_y_rotulo(cliente):
    """Detalle de armaduras desde los datos de la pestaña «Fundaciones» y lámina con el rótulo de la oficina (logo, firma, notas)."""
    pytest.importorskip("cairosvg")
    from app.planos_ifc import detalle_armadura, lamina
    from app.planos_ifc.titulos import MARCA_NUMERO
    fp = {"b_pedestal": 0.25, "h_pedestal": 0.6, "b_zapata": 0.6, "h_zapata": 0.3, "profundidad": 0.8,
          "armaduras": {"ped_barras_por_cara": 3, "fun_barras_superiores": 3, "fun_barras_inferiores": 4, "fun_diametro_mm": 12}}
    v = detalle_armadura.seccion(fp, "DETALLE VIGA DE FUNDACIÓN", 10, "viga")
    assert "8φ10 pedestal" in v["svg"] and "3φ12 sup. viga" in v["svg"] and "4φ12 inf. viga" in v["svg"]
    assert "1 : 10" in v["svg"] and MARCA_NUMERO in v["svg"]
    sin_ped = detalle_armadura.seccion({**fp, "h_pedestal": 0}, "ZAPATA", 10)
    assert "pedestal" not in sin_ped["svg"].split("<text")[-1] and not sin_ped["info"]["pedestal"]
    png = b"\x89PNG\r\n\x1a\n" + base64.b64decode(
        "AAAADUlIRFIAAAABAAAAAQgGAAAAHxXEiQAAAA1JREFUeJxjYGBg+A8AAQQBAHAgOM8AAAAASUVORK5CYII=")
    svg, inf = lamina.componer([v, v], {"proyecto": "P", "titulo": "FUNDACIONES", "numero": "L1", "notas_extra": "Verificar en terreno."},
                               {"nombre": "AMATT", "logo": png, "firma": png, "direccion": "Calle 1"})
    assert ">1<" in svg and ">2<" in svg and MARCA_NUMERO not in svg            # vistas numeradas
    assert "NOTAS GENERALES PARA ESTRUCTURAS METÁLICAS" in svg and "NOTA 1:" in svg and "Dirección: Calle 1" in svg
    assert svg.count("data:image/png;base64") == 2 and inf["escala"] == "1 : 10"
    # la API: lista de secciones de la pestaña «Fundaciones» (vacía en un proyecto nuevo) y error claro sin sección
    pid = _crear(cliente, ejemplo=False)
    assert cliente.get(f"/api/proyectos/{pid}/ifc/armaduras").json() == []
    r = cliente.post(f"/api/proyectos/{pid}/ifc/vista", json={"vista": {"tipo": "armadura", "fuente": "m3d|no-existe#0"}})
    assert r.status_code in (404, 422)
    assert cliente.put("/api/empresa", json={"nombre": "X", "direccion": "D", "telefono": "T", "correo": "C"}).json()["correo"] == "C"


def test_planos_ifc_editor_laminas(cliente, tmp_path):
    """Editor de láminas: estado de la hoja, dibujo de las vistas que faltan, posiciones fijas que respeta el PDF."""
    pytest.importorskip("ifcopenshell")
    pytest.importorskip("cairosvg")
    from app.ifc_ejemplo import crear_ifc_ejemplo
    pid = _crear(cliente, ejemplo=False)
    ruta = crear_ifc_ejemplo(str(tmp_path / "ej.ifc"))
    cliente.post(f"/api/proyectos/{pid}/ifc", files={"archivo": ("ej.ifc", open(ruta, "rb").read())})
    _esperar_ifc(cliente, pid)
    cfg = cliente.get(f"/api/proyectos/{pid}/ifc/config").json()
    cfg["laminas"] = [{"numero": "E-101", "titulo": "PRUEBA", "vistas": [
        {"tipo": "planta", "nivel": "Nivel 1", "nombre": "PLANTA NIVEL 1"}, {"tipo": "3d", "nombre": "VISTA 3D", "escala": 200}]}]
    cliente.put(f"/api/proyectos/{pid}/ifc/config", json=cfg)
    ed = cliente.get(f"/api/proyectos/{pid}/ifc/lamina/0/editor").json()
    assert ed["hoja"]["W"] == 841 and len(ed["hoja"]["util"]) == 4 and not any(v["listo"] for v in ed["vistas"])
    assert cliente.post(f"/api/proyectos/{pid}/ifc/lamina/0/preparar").status_code == 202
    import time
    for _ in range(200):
        ed = cliente.get(f"/api/proyectos/{pid}/ifc/lamina/0/editor").json()
        if (ed.get("avance") or {}).get("listo"):
            break
        time.sleep(0.3)
    assert all(v["listo"] and v["ancho_mm"] > 0 and v["x"] is not None for v in ed["vistas"]), ed["vistas"]
    assert ed["vistas"][0]["escala"] == 100 and ed["vistas"][1]["sin_escala"]
    svg = cliente.get(f"/api/proyectos/{pid}/ifc/lamina/0/vista/0.svg").text
    assert "PLANTA NIVEL 1" in svg and "{{N}}" not in svg
    assert "E-101" in cliente.get(f"/api/proyectos/{pid}/ifc/lamina/0/fondo.svg").text
    assert cliente.get(f"/api/proyectos/{pid}/ifc/lamina/0/vista/9.svg").status_code == 404
    alto0, bloque0 = ed["vistas"][0]["alto_mm"], ed["vistas"][0]["bloque"]
    # ejes de la planta en el papel (para alinear vistas por ejes en el editor): 1..4 en x, A..C en y, en orden
    ej = ed["vistas"][0]["ejes"]
    assert [t for t, _ in ej["v"]] == ["1", "2", "3", "4"] and [t for t, _ in ej["h"]][0] in ("A", "C")
    xs = [x for _, x in ej["v"]]
    assert xs == sorted(xs) and abs((xs[1] - xs[0]) - 50.0) < 0.5            # 5 m a 1:100 = 50 mm
    assert bloque0 and bloque0[2] > bloque0[0]
    # recorte (mitad de arriba de la región del modelo): la vista queda más baja, con su nueva región
    cfg["laminas"][0]["vistas"][0]["recorte"] = [0, 0, 1, 0.5]
    cliente.put(f"/api/proyectos/{pid}/ifc/config", json=cfg)
    cliente.post(f"/api/proyectos/{pid}/ifc/lamina/0/preparar")
    for _ in range(200):
        ed = cliente.get(f"/api/proyectos/{pid}/ifc/lamina/0/editor").json()
        if (ed.get("avance") or {}).get("listo") and ed["vistas"][0]["listo"]:
            break
        time.sleep(0.3)
    assert ed["vistas"][0]["recorte"] == [0, 0, 1, 0.5] and ed["vistas"][0]["alto_mm"] < alto0 - 10
    assert ed["vistas"][1]["en_otras"] == []
    # posiciones elegidas en el editor: el PDF las respeta tal cual
    cfg["laminas"][0]["vistas"][0]["pos"] = {"x": 40.0, "y": 300.0}
    cfg["laminas"][0]["vistas"][1]["pos"] = {"x": 400.0, "y": 50.0}
    cliente.put(f"/api/proyectos/{pid}/ifc/config", json=cfg)
    ed = cliente.get(f"/api/proyectos/{pid}/ifc/lamina/0/editor").json()
    assert [(v["x"], v["y"], v["guardada"]) for v in ed["vistas"]] == [(40.0, 300.0, True), (400.0, 50.0, True)]
    assert all(v["listo"] for v in ed["vistas"])                     # la posición no cambia el dibujo (sigue en caché)
    cliente.post(f"/api/proyectos/{pid}/ifc/generar", json={})
    _esperar_ifc(cliente, pid)
    hoja = cliente.get(f"/api/proyectos/{pid}/ifc/lamina/0.svg").text
    assert 'x="40.000" y="300.000"' in hoja and 'x="400.000" y="50.000"' in hoja


def test_planos_ifc_niveles_para_calzar(tmp_path):
    """Elevaciones y cortes informan la altura de cada nivel en el papel (el editor calza elevaciones por niveles)."""
    pytest.importorskip("ifcopenshell")
    from app.ifc_ejemplo import crear_ifc_ejemplo
    from app.planos_ifc import motor
    ruta = crear_ifc_ejemplo(str(tmp_path / "ej.ifc"))
    motor.a_metros(ruta)
    el = motor.dibujar(ruta, {"tipo": "elevacion", "direccion": "S", "nombre": "ELEV SUR"}, {})
    niv = dict(el["ejes"]["n"])
    assert set(niv) == {"Fundaciones", "Nivel 1", "Cubierta"}
    assert niv["Cubierta"] < niv["Nivel 1"] < niv["Fundaciones"] and abs((niv["Fundaciones"] - niv["Nivel 1"]) - 30.0) < 0.5
    assert [t for t, _ in el["ejes"]["v"]] == ["1", "2", "3", "4"]
    planta = motor.dibujar(ruta, {"tipo": "planta", "nivel": "Nivel 1", "nombre": "P"}, {})
    assert planta["ejes"]["n"] == []                                   # en planta los niveles no sirven para calzar


def test_subir_plano_con_nombre_raro(cliente, tmp_path):
    """Nombres con #, paréntesis, tildes o símbolos se limpian al subir en vez de rechazarse."""
    import ezdxf
    pid = _crear(cliente, ejemplo=False)
    doc = ezdxf.new()
    doc.modelspace().add_line((0, 0), (5000, 0), dxfattribs={"layer": "A-MURO"})
    doc.saveas(tmp_path / "p.dxf")
    contenido = (tmp_path / "p.dxf").read_bytes()
    for raro, limpio in (("#Cabello - Calculista (1).dxf", "Cabello - Calculista 1.dxf"),
                         ("Planta N°2, ampliación.DXF", "Planta N2 ampliacion.dxf")):
        r = cliente.post(f"/api/proyectos/{pid}/planos", files=[("archivos", (raro, contenido))])
        assert r.status_code == 201, r.text
        assert r.json()["guardados"] == [limpio]
    assert cliente.post(f"/api/proyectos/{pid}/planos", files=[("archivos", ("#().pdf", contenido))]).status_code == 400


def _dxf_lamina(ruta):
    """Lámina con marco doble en tramos, planta y elevación dibujadas al doble (cotas muestran la mitad) y rótulo."""
    import ezdxf
    doc = ezdxf.new(); doc.header["$INSUNITS"] = 6
    ms = doc.modelspace()
    # marco en tramos (doble)
    for o in (0, 1):
        x0, y0, x1, y1 = o, o, 84 - o, 59 - o
        for a, b in (((x0, y0), (50, y0)), ((50, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (30, y1)), ((30, y1), (x0, y1)), ((x0, y1), (x0, y0))):
            ms.add_line(a, b, dxfattribs={"layer": "MARCO"})
    # planta (dibujada al doble): muros de 0,4 de espesor, 40 x 20
    for off in (0, 0.4):
        x0, y0, x1, y1 = 5 + off, 5 + off, 45 - off, 25 - off
        ms.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], close=True, dxfattribs={"layer": "A-MURO"})
    ms.add_text("PLANTA DE ARQUITECTURA", dxfattribs={"layer": "TEXTO", "height": 0.8}).set_placement((5, 3))
    for k, (a, b) in enumerate((((5, 2), (45, 2)), ((5, 2), (25, 2)), ((47, 5), (47, 25)))):
        d = ms.add_linear_dim(base=(a[0], a[1] - 0.5 * k) if a[1] == b[1] else (a[0] - 0.5 * k, a[1]), p1=a, p2=b,
                              angle=0 if a[1] == b[1] else 90, text=f"{abs((b[0]-a[0]) or (b[1]-a[1])) / 2:.2f}".replace(".", ","))
        d.render()
    # elevación: suelo, muros y techo, más arriba en la lámina
    ms.add_line((3, 33), (47, 33), dxfattribs={"layer": "SUELO"})
    for x in (5, 45):
        ms.add_line((x, 33), (x, 38.4), dxfattribs={"layer": "A-MURO"})
    ms.add_line((4, 38.4), (25, 43), dxfattribs={"layer": "TECHO"}); ms.add_line((25, 43), (46, 38.4), dxfattribs={"layer": "TECHO"})
    ms.add_text("ELEVACION NORTE", dxfattribs={"layer": "TEXTO", "height": 0.8}).set_placement((5, 30.5))
    ms.add_text("NPT +2.70", dxfattribs={"layer": "NIVEL", "height": 0.5}).set_placement((47, 38.4))
    # rótulo
    for y in (5, 15, 25, 35, 45):
        ms.add_line((72, y), (82, y), dxfattribs={"layer": "ROTULO"})
    ms.add_line((72, 2), (72, 57), dxfattribs={"layer": "ROTULO"})
    ms.add_text("CONTENIDO: PLANTA Y ELEVACION", dxfattribs={"layer": "ROTULO", "height": 0.6}).set_placement((73, 50))
    doc.saveas(ruta)



def test_lamina_planta_y_elevaciones_a_escala(cliente, tmp_path):
    """Una lámina con planta y elevación juntas: se separa en sus vistas, se lee la escala de sus cotas (dibujo al doble)
    y el modelo se construye a tamaño real con la planta (muros) y la elevación (alturas)."""
    pid = _crear(cliente, ejemplo=False)
    ruta = tmp_path / "lamina.dxf"
    _dxf_lamina(str(ruta))
    assert cliente.post(f"/api/proyectos/{pid}/planos", files=[("archivos", ("Lámina (1).dxf", ruta.read_bytes()))]).status_code == 201
    pl = next(p for p in cliente.get(f"/api/proyectos/{pid}/planos").json() if p["nombre"] == "Lamina 1.dxf")
    assert pl["escala"] == 0.5
    dist = cliente.get(f"/api/proyectos/{pid}/distribucion").json()
    n1 = dist["niveles"][0]["nombre"]
    usos = {k: "no" for k in dist["usos"]}
    usos["Lamina 1.dxf"] = f"lamina:{n1}"
    r = cliente.put(f"/api/proyectos/{pid}/distribucion", json={"niveles": dist["niveles"], "usos": usos})
    assert r.status_code == 200, r.text
    py = yaml.safe_load(cliente.get(f"/api/proyectos/{pid}/entradas").json()["archivos"]["proyecto.yaml"])
    planta = py["plantas"][0]
    assert planta["lamina"] == "plano" and planta["escala"] == 0.5 and len(planta["zonas"]) == 1
    assert [e["escala"] for e in py["elevaciones"]] == [0.5] and all(e["lamina"] == "plano" for e in py["elevaciones"])
    assert cliente.get(f"/api/proyectos/{pid}/distribucion").json()["usos"]["Lamina 1.dxf"] == f"lamina:{n1}"
    corr = cliente.post(f"/api/proyectos/{pid}/corridas", json={"notas": "lámina"}).json()
    assert corr["ok"], corr
    modelo = cliente.get(f"/api/proyectos/{pid}/corridas/{corr['n']}/modelo.json").json()
    xs = [p[0] for m in modelo["muros"] for p in (m.get("inicio"), m.get("fin")) if p]
    ys = [p[1] for m in modelo["muros"] for p in (m.get("inicio"), m.get("fin")) if p]
    assert modelo["muros"] and 19 < max(xs) - min(xs) < 21 and 9 < max(ys) - min(ys) < 11      # 20 × 10 m reales
