# -*- coding: utf-8 -*-
"""Pestaña «Planos IFC» de un proyecto: guarda el IFC (Bonsai) del proyecto, su configuración de láminas, dibuja las vistas
(con caché) y arma las láminas A1 y el PDF, en segundo plano y con avance."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import traceback
from datetime import date
from pathlib import Path

from . import lamina, motor

AVANCE: dict = {}                     # carpeta del proyecto → {pct, etapa, error, listo}
_CANDADOS: dict = {}

OPCIONES_DEF = {"ejes": True, "cotas": True, "niveles": True, "etiquetas": True, "solo_ejes_con_pilares": False,
                "armaduras": False, "titulo": True}


def carpeta(d: Path) -> Path:
    c = Path(d) / "ifc"
    c.mkdir(exist_ok=True)
    return c


def ruta_ifc(d: Path) -> Path:
    return carpeta(d) / "modelo.ifc"


def _candado(d: Path) -> threading.Lock:
    return _CANDADOS.setdefault(str(d), threading.Lock())


def _escribir(p: Path, texto: str | bytes):
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    (tmp.write_bytes if isinstance(texto, bytes) else lambda t: tmp.write_text(t, encoding="utf-8"))(texto)
    os.replace(tmp, p)


# ------------------------------------------------------------------------------------------- IFC
def guardar_ifc(d: Path, nombre: str, datos: bytes) -> None:
    c = carpeta(d)
    viejos = list(c.glob("modelo.ifc*")) + [c / "info.json"]      # la configuración de láminas se conserva
    for sub in ("vistas", "salida"):
        if (c / sub).is_dir():
            viejos += list((c / sub).iterdir())
    for x in viejos:
        x.unlink(missing_ok=True)
    _escribir(ruta_ifc(d), datos)
    _escribir(c / "origen.json", json.dumps({"nombre": nombre, "bytes": len(datos)}, ensure_ascii=False))
    procesar_en_fondo(d)


def procesar_en_fondo(d: Path) -> None:
    """Lee el IFC (niveles, ejes, zonas, cámaras) y calcula las cajas de los elementos (para detalles y etiquetas)."""
    clave = str(d)

    def tarea():
        try:
            AVANCE[clave] = {"pct": 5, "etapa": "Leyendo el modelo IFC y la geometría de los elementos", "listo": False}
            conv = motor.a_metros(str(ruta_ifc(d)))
            if conv:
                AVANCE[clave] = {"pct": 10, "etapa": "Modelo convertido a metros; leyendo la geometría", "listo": False}
                po = carpeta(d) / "origen.json"
                if po.is_file():
                    _escribir(po, json.dumps({**json.loads(po.read_text(encoding="utf-8")), "unidad_original": conv}, ensure_ascii=False))
            inf = motor.info(str(ruta_ifc(d)), avance=lambda pct, etapa: AVANCE.__setitem__(
                clave, {"pct": pct, "etapa": etapa, "listo": False}), convertido_desde=conv or None)
            _escribir(carpeta(d) / "info.json", json.dumps(inf, ensure_ascii=False))
            pc = carpeta(d) / "config.json"
            nuevas = [z["nombre"] for z in inf.get("estructuras") or []]
            if not pc.is_file():
                _escribir(pc, json.dumps(config_inicial(inf), ensure_ascii=False))
            else:
                # otro modelo (cambian las estructuras): nueva propuesta de láminas, conservando rótulo y anotaciones
                cfg = json.loads(pc.read_text(encoding="utf-8"))
                if cfg.get("estructuras") != nuevas:
                    nueva = config_inicial(inf)
                    nueva["rotulo"] = {**nueva["rotulo"], **(cfg.get("rotulo") or {})}
                    nueva["opciones"] = cfg.get("opciones") or nueva["opciones"]
                    _escribir(pc, json.dumps(nueva, ensure_ascii=False))
            n = len(inf.get("estructuras") or [])
            AVANCE[clave] = {"pct": 100, "etapa": f"Modelo leído: {n} estructura{'s' if n != 1 else ''} independiente{'s' if n != 1 else ''}",
                             "listo": True}
        except Exception as e:                                 # noqa: BLE001
            traceback.print_exc()
            AVANCE[clave] = {"pct": None, "etapa": "", "error": f"No se pudo leer el IFC: {e}", "listo": True}
    threading.Thread(target=tarea, daemon=True).start()


def rediagnosticar(d: Path) -> dict:
    """Vuelve a revisar el modelo ya cargado (por ejemplo, IFC subidos antes de que existiera el diagnóstico)."""
    if not ruta_ifc(d).is_file():
        raise ValueError("Sube primero el modelo IFC")
    c = carpeta(d)
    origen = json.loads((c / "origen.json").read_text(encoding="utf-8")) if (c / "origen.json").is_file() else {}
    diag = motor.diagnostico(str(ruta_ifc(d)), origen.get("unidad_original"))
    pi = c / "info.json"
    if pi.is_file():
        inf = json.loads(pi.read_text(encoding="utf-8"))
        inf["diagnostico"] = diag
        _escribir(pi, json.dumps(inf, ensure_ascii=False))
    return diag


def estado(d: Path) -> dict:
    c = carpeta(d)
    origen = json.loads((c / "origen.json").read_text(encoding="utf-8")) if (c / "origen.json").is_file() else None
    inf = json.loads((c / "info.json").read_text(encoding="utf-8")) if (c / "info.json").is_file() else None
    sal = c / "salida"
    laminas = sorted(x.stem for x in sal.glob("lamina_*.png")) if sal.is_dir() else []
    return {"ifc": origen if ruta_ifc(d).is_file() else None, "info": inf, "avance": AVANCE.get(str(d)),
            "laminas_generadas": laminas, "pdf": (sal / "planos.pdf").is_file() if sal.is_dir() else False}


# ------------------------------------------------------------------------------------------- configuración
def config_inicial(inf: dict) -> dict:
    """Láminas propuestas: con las cámaras de Bonsai (agrupadas por módulo) o, si no hay, plantas y elevaciones por zona."""
    hoy = date.today().strftime("%d-%m-%Y")
    rot = {"proyecto": "", "numero_proyecto": "", "fecha": hoy, "dibujo": "", "reviso": "", "propietario": "", "autoriza": "",
           "revisiones": [{"n": "0", "descripcion": "EMITIDO PARA CONSTRUCCIÓN", "fecha": hoy}],
           "notas_acero": "\n".join(lamina.NOTAS_ACERO), "notas_hormigon": "\n".join(lamina.NOTAS_HORMIGON), "prefijo": "E-"}
    laminas = []
    cams = inf.get("camaras") or []
    niv = inf.get("niveles") or []
    if cams:
        grupos: dict = {}
        for c in cams:
            n = c["nombre"] or ""
            mod = n[n.find("MOD."):].strip() if "MOD." in n else ""
            grupos.setdefault(mod, []).append(c)
        for mod, cs in grupos.items():
            fund = [c for c in cs if "FUNDAC" in (c["nombre"] or "").upper()]
            v3d = [c for c in cs if "3D" in (c["nombre"] or "").upper()]
            resto = [c for c in cs if c not in fund and c not in v3d]
            if fund:
                laminas.append({"titulo": f"FUNDACIONES {mod}".strip(),
                                "vistas": [_v_bonsai(c) for c in fund + v3d]})
            if resto:
                laminas.append({"titulo": f"ESTRUCTURA {mod}".strip(), "vistas": [_v_bonsai(c) for c in resto + v3d]})
    # estructuras sin cámaras de Bonsai (o todas, si el IFC no trae cámaras): plantas, 3D y elevaciones propuestas
    con_camara = {(c["nombre"] or "")[(c["nombre"] or "").find("MOD."):].strip() for c in cams if "MOD." in (c["nombre"] or "")}
    sin_camara = [z for z in inf.get("zonas") or [] if not cams or (con_camara and z["nombre"] not in con_camara)]
    if sin_camara:
        for z in sin_camara:
            zn = z["nombre"]
            vs = []
            if niv:
                vs.append({"tipo": "planta", "zona": zn, "nivel": niv[0]["nombre"], "nombre": f"PLANTA {niv[0]['nombre']} {zn}"})
            vs.append({"tipo": "3d", "zona": zn, "nombre": f"VISTA 3D {zn}", "escala": 200})
            laminas.append({"titulo": f"FUNDACIONES {zn}", "vistas": vs})
            vs = []
            if len(niv) > 1:
                vs.append({"tipo": "planta", "zona": zn, "nivel": niv[-1]["nombre"], "nombre": f"PLANTA {niv[-1]['nombre']} {zn}"})
            vs += [{"tipo": "elevacion", "zona": zn, "direccion": "S", "nombre": f"ELEVACIÓN SUR {zn}"},
                   {"tipo": "elevacion", "zona": zn, "direccion": "E", "nombre": f"ELEVACIÓN ESTE {zn}"}]
            laminas.append({"titulo": f"ESTRUCTURA {zn}", "vistas": vs})
    for k, la in enumerate(laminas, 1):
        la["numero"] = f"{rot['prefijo']}{100 + k}"
    return {"rotulo": rot, "opciones": dict(OPCIONES_DEF), "laminas": laminas,
            "estructuras": [z["nombre"] for z in inf.get("estructuras") or []]}


def _v_bonsai(c: dict) -> dict:
    esc = re.sub(r"[^0-9]", "", (c.get("escala") or "1:100").split(":")[-1]) or "100"
    return {"tipo": "bonsai", "camara": c["nombre"], "nombre": c["nombre"], "escala": int(esc)}


_NOTAS_V1 = {"notas_acero": "ACERO ESTRUCTURAL ASTM A36 / A572 GR.50 (PERFILES TUBULARES ASTM A500 GR.B).",
             "notas_hormigon": "HORMIGÓN G25 (NCh170), EMPLANTILLADO G05 e = 5 cm."}


def leer_config(d: Path) -> dict:
    p = carpeta(d) / "config.json"
    if p.is_file():
        cfg = json.loads(p.read_text(encoding="utf-8"))
        rot = cfg.get("rotulo") or {}
        for k, primera in _NOTAS_V1.items():           # notas tipo de la primera versión, sin editar → las nuevas
            if isinstance(rot.get(k), str) and rot[k].startswith(primera) and len(rot[k].splitlines()) == 5:
                rot[k] = "\n".join(lamina.NOTAS_ACERO if k == "notas_acero" else lamina.NOTAS_HORMIGON)
        return cfg
    inf = estado(d)["info"]
    return config_inicial(inf) if inf else {"rotulo": {}, "opciones": dict(OPCIONES_DEF), "laminas": []}


def guardar_config(d: Path, cfg: dict) -> dict:
    _escribir(carpeta(d) / "config.json", json.dumps(cfg, ensure_ascii=False))
    return cfg


# ------------------------------------------------------------------------------------------- dibujo
def _clave(d: Path, v: dict, op: dict) -> str:
    st = ruta_ifc(d).stat()
    txt = json.dumps([v, op, st.st_size, st.st_mtime, 8], sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(txt.encode()).hexdigest()[:20]


RESOLVER_ARMADURA = None              # (carpeta del proyecto, fuente) → geometría y armaduras de la pestaña «Fundaciones»


def _detalle_armadura(d: Path, v: dict) -> dict:
    from . import detalle_armadura
    if RESOLVER_ARMADURA is None or not v.get("fuente"):
        raise ValueError("Elige la sección de fundación (pestaña «Fundaciones»)")
    try:
        fp = RESOLVER_ARMADURA(d, v["fuente"])
    except (IndexError, KeyError, OSError) as e:
        raise ValueError(f"La sección de fundación ya no existe en la pestaña «Fundaciones» ({e})")
    esc = int(v.get("escala") or 10)
    titulo = v.get("nombre") or "DETALLE DE ARMADURAS"
    op = v.get("opciones") or {}
    return detalle_armadura.seccion(fp, titulo if op.get("titulo", True) else "", esc, v.get("elemento") or "zapata",
                                    marcas=op.get("etiquetas", True))


NO_AFECTAN = ("opciones", "pos")                   # no cambian el dibujo de la vista (la posición es de la lámina)


def _ruta_cache(d: Path, v: dict, opciones: dict | None) -> Path:
    op = {**OPCIONES_DEF, **(opciones or {}), **(v.get("opciones") or {})}
    return carpeta(d) / "vistas" / f"{_clave(d, {k: x for k, x in v.items() if k not in NO_AFECTAN}, op)}.json"


def vista_en_cache(d: Path, v: dict, opciones: dict | None = None) -> dict | None:
    """La vista ya dibujada, sin dibujarla (None si falta). Los detalles de armaduras se calculan al momento."""
    if v.get("tipo") == "armadura":
        try:
            return _detalle_armadura(d, v)
        except ValueError:
            return None
    p = _ruta_cache(d, v, opciones)
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


def dibujar_vista(d: Path, v: dict, opciones: dict | None = None) -> dict:
    """Vista dibujada (con caché en ifc/vistas): {svg, ancho_mm, alto_mm, escala, info}."""
    if v.get("tipo") == "armadura":                       # no usa el IFC: siempre con los datos vigentes de la pestaña «Fundaciones»
        return _detalle_armadura(d, v)
    if not ruta_ifc(d).is_file():
        raise ValueError("Sube primero el modelo IFC")
    op = {**OPCIONES_DEF, **(opciones or {}), **(v.get("opciones") or {})}
    cache = carpeta(d) / "vistas"
    cache.mkdir(exist_ok=True)
    p = _ruta_cache(d, v, opciones)
    if p.is_file():
        return json.loads(p.read_text(encoding="utf-8"))
    r = motor.dibujar(str(ruta_ifc(d)), v, op)
    r = {k: r.get(k) for k in ("svg", "ancho_mm", "alto_mm", "escala", "info", "bloque", "ejes")}
    r["sin_escala"] = v.get("tipo") == "3d" or "3D" in (v.get("nombre") or "").upper()
    _escribir(p, json.dumps(r, ensure_ascii=False))
    return r


def vista_png(d: Path, v: dict, opciones: dict | None = None) -> bytes:
    with _candado(d):
        r = dibujar_vista(d, v, opciones)
    from .titulos import MARCA_NUMERO
    return lamina.a_png(r["svg"].replace(MARCA_NUMERO, "1"), 1400)


def _datos_lamina(cfg: dict, la: dict) -> dict:
    rot = dict(cfg.get("rotulo") or {})
    for k in ("notas_acero", "notas_hormigon"):
        if isinstance(rot.get(k), str):
            rot[k] = [x.strip() for x in rot[k].splitlines() if x.strip()]
    rot["titulo"] = la.get("titulo") or ""
    rot["notas_extra"] = la.get("notas") or ""
    rot["numero"] = la.get("numero") or ""
    if la.get("sin_notas"):
        rot["notas_acero"], rot["notas_hormigon"] = [], []
    if la.get("sin_notas") and not rot["notas_extra"]:
        rot["sin_notas"] = True
    return rot


def generar_en_fondo(d: Path, empresa: dict, indices: list[int] | None = None) -> None:
    clave = str(d)
    if (AVANCE.get(clave) or {}).get("listo") is False:
        raise ValueError("Ya hay una generación en curso")
    cfg = leer_config(d)
    las = cfg.get("laminas") or []
    sel = [i for i in (indices if indices is not None else range(len(las))) if 0 <= i < len(las)]
    if not sel:
        raise ValueError("No hay láminas para generar")
    AVANCE[clave] = {"pct": 0, "etapa": "Preparando", "listo": False}

    def tarea():
        try:
            sal = carpeta(d) / "salida"
            sal.mkdir(exist_ok=True)
            total = sum(len(las[i].get("vistas") or []) for i in sel) + len(sel)
            hecho = 0
            for i in sel:
                la = las[i]
                vs = []
                for v in la.get("vistas") or []:
                    AVANCE[clave] = {"pct": round(100 * hecho / total), "listo": False,
                                     "etapa": f"Lámina {la.get('numero', i + 1)}: dibujando «{v.get('nombre') or v.get('tipo')}»"}
                    with _candado(d):
                        vs.append({**dibujar_vista(d, v, cfg.get("opciones")), "pos": v.get("pos")})
                    hecho += 1
                AVANCE[clave] = {"pct": round(100 * hecho / total), "listo": False, "etapa": f"Lámina {la.get('numero', i + 1)}: armando A1"}
                svg, inf = lamina.componer(vs, _datos_lamina(cfg, la), empresa)
                _escribir(sal / f"lamina_{i:02d}.svg", svg)
                _escribir(sal / f"lamina_{i:02d}.png", lamina.a_png(svg, 2000))
                _escribir(sal / f"lamina_{i:02d}.json", json.dumps({**inf, "numero": la.get("numero"), "titulo": la.get("titulo")},
                                                                  ensure_ascii=False))
                hecho += 1
            AVANCE[clave] = {"pct": 99, "etapa": "Uniendo el PDF", "listo": False}
            # el PDF junta todas las láminas vigentes (en orden), también las generadas antes
            svgs = [p.read_text(encoding="utf-8") for k, p in sorted((int(p.stem.split("_")[1]), p) for p in sal.glob("lamina_*.svg"))
                    if k < len(las)]
            _escribir(sal / "planos.pdf", lamina.a_pdf(svgs))
            AVANCE[clave] = {"pct": 100, "etapa": f"Listo: {len(sel)} lámina(s)", "listo": True}
        except Exception as e:                                 # noqa: BLE001
            traceback.print_exc()
            AVANCE[clave] = {"pct": None, "etapa": "", "error": str(e), "listo": True}
    threading.Thread(target=tarea, daemon=True).start()


# ------------------------------------------------------------------------------------------- editor de láminas
EDITOR: dict = {}                     # carpeta → {pct, etapa, listo, error} del dibujo de las vistas de una lámina


def editor_estado(d: Path, i: int, empresa: dict | None = None) -> dict:
    """Lo que necesita el editor de una lámina: geometría de la hoja y, por vista, su tamaño en el papel (si ya está
    dibujada), su posición (la guardada o la del acomodo automático) y su escala."""
    cfg = leer_config(d)
    las = cfg.get("laminas") or []
    if not 0 <= i < len(las):
        raise ValueError("No existe la lámina")
    la = las[i]
    datos = _datos_lamina(cfg, la)
    geo = lamina.geometria(datos)
    w_notas = geo["w_notas"]
    vs_cfg = la.get("vistas") or []
    hechas = [vista_en_cache(d, v, cfg.get("opciones")) for v in vs_cfg]
    out = []
    listas = [(k, r) for k, r in enumerate(hechas) if r]
    # posiciones: las guardadas; las que faltan, como las pondría la lámina (solo con las vistas ya dibujadas)
    if listas:
        pos, fac = lamina.posiciones([{**r, "pos": vs_cfg[k].get("pos")} for k, r in listas], w_notas, geo["notas"])
        if fac < 1:                          # el acomodo automático las reducía: en el editor van a su escala real
            ocupados, pos = [list(c) for c in geo["notas"]], []
            for _, r in listas:
                x, y = lamina.lugar_libre(ocupados, r["ancho_mm"], r["alto_mm"], geo["util"])
                ocupados.append([x, y, x + r["ancho_mm"], y + r["alto_mm"]])
                pos.append((x, y))
        pos_de = {k: p for (k, _), p in zip(listas, pos)}
    else:
        pos_de, fac = {}, 1.0
    for k, v in enumerate(vs_cfg):
        r = hechas[k]
        out.append({"k": k, "nombre": v.get("nombre") or v.get("tipo"), "tipo": v.get("tipo"), "escala": _escala_de(v, r),
                    "listo": r is not None, "ancho_mm": r["ancho_mm"] if r else None, "alto_mm": r["alto_mm"] if r else None,
                    "x": pos_de[k][0] if k in pos_de else None, "y": pos_de[k][1] if k in pos_de else None,
                    "guardada": bool(v.get("pos")), "sin_escala": bool(r and r.get("sin_escala")),
                    "bloque": (r or {}).get("bloque"), "recorte": v.get("recorte"), "ejes": (r or {}).get("ejes"),
                    "en_otras": [la2.get("numero") for j, la2 in enumerate(las) if j != i
                                 and any(_misma_vista(v, w) for w in la2.get("vistas") or [])]})
    return {"lamina": {"numero": la.get("numero"), "titulo": la.get("titulo")}, "hoja": geo, "vistas": out,
            "factor_auto": fac, "avance": EDITOR.get(f"{d}|{i}")}


def _misma_vista(a: dict, b: dict) -> bool:
    """La misma vista del modelo (sin contar escala, posición, recorte ni anotaciones)."""
    fuera = ("escala", "pos", "recorte", "opciones", "nombre")
    return {k: x for k, x in a.items() if k not in fuera} == {k: x for k, x in b.items() if k not in fuera}


def _escala_de(v: dict, r: dict | None) -> int:
    if v.get("escala"):
        return int(v["escala"])
    if r and r.get("escala"):
        return int(str(r["escala"]).split(":")[-1])
    return 10 if str(v.get("tipo", "")).startswith(("detalle", "armadura")) else 100


def editor_preparar(d: Path, i: int) -> None:
    """Dibuja en segundo plano las vistas de la lámina que aún no están en la caché (para el editor)."""
    clave = f"{d}|{i}"
    if (EDITOR.get(clave) or {}).get("listo") is False:
        return
    cfg = leer_config(d)
    las = cfg.get("laminas") or []
    if not 0 <= i < len(las):
        raise ValueError("No existe la lámina")
    faltan = [v for v in las[i].get("vistas") or [] if vista_en_cache(d, v, cfg.get("opciones")) is None]
    if not faltan:
        EDITOR[clave] = {"pct": 100, "etapa": "Vistas listas", "listo": True}
        return
    EDITOR[clave] = {"pct": 0, "etapa": f"Dibujando {len(faltan)} vista(s)", "listo": False}

    def tarea():
        try:
            for n, v in enumerate(faltan):
                EDITOR[clave] = {"pct": round(100 * n / len(faltan)), "listo": False,
                                 "etapa": f"Dibujando «{v.get('nombre') or v.get('tipo')}» ({n + 1} de {len(faltan)})"}
                with _candado(d):
                    dibujar_vista(d, v, cfg.get("opciones"))
            EDITOR[clave] = {"pct": 100, "etapa": "Vistas listas", "listo": True}
        except Exception as e:                                 # noqa: BLE001
            traceback.print_exc()
            EDITOR[clave] = {"pct": None, "etapa": "", "error": str(e), "listo": True}
    threading.Thread(target=tarea, daemon=True).start()


def editor_vista_svg(d: Path, i: int, k: int, escala: int | None = None) -> str:
    """SVG de una vista de la lámina tal como va en el papel (con su número de vista). escala: la de una versión ya
    dibujada (el editor la muestra mientras el servidor redibuja la vista con la escala nueva)."""
    from .titulos import MARCA_NUMERO
    cfg = leer_config(d)
    v = ((cfg.get("laminas") or [])[i].get("vistas") or [])[k]
    if escala:
        v = {**v, "escala": int(escala)}
    r = vista_en_cache(d, v, cfg.get("opciones"))
    if r is None:
        raise ValueError("La vista aún no está dibujada")
    return r["svg"].replace(MARCA_NUMERO, str(k + 1))


def editor_fondo_svg(d: Path, i: int, empresa: dict) -> str:
    """La hoja sin vistas (marco, rótulo y notas) para el fondo del editor."""
    cfg = leer_config(d)
    la = (cfg.get("laminas") or [])[i]
    svg, _ = lamina.componer([], _datos_lamina(cfg, la), empresa)
    return svg


def lamina_archivo(d: Path, i: int, ext: str) -> Path:
    return carpeta(d) / "salida" / f"lamina_{i:02d}.{ext}"


def limpiar_salida(d: Path, n_laminas: int) -> None:
    """Quita las láminas generadas que ya no existen en la configuración."""
    sal = carpeta(d) / "salida"
    if not sal.is_dir():
        return
    for p in sal.glob("lamina_*.*"):
        try:
            if int(p.stem.split("_")[1]) >= n_laminas:
                p.unlink()
        except ValueError:
            pass
