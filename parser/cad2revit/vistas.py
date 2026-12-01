"""Vistas dentro de un mismo plano.

Es común que un DWG traiga la planta, las fachadas y los cortes dibujados lado a lado en el mismo
espacio modelo. Aquí se separan en "vistas" (grupos de dibujo separados por espacio vacío) y se
sugiere cuál es la planta y cuáles son elevaciones. El usuario confirma en la app.

Una vista se identifica por su caja [x0, y0, x1, y1] en metros, que se guarda en proyecto.yaml.
"""
from __future__ import annotations

import math
import re

from . import aberturas as aberturas_mod
from . import cortes as cortes_mod
from .dxf_reader import DibujoCAD
from .niveles import cota_en_texto
from .muros import largo_pareado_por_capa

SEPARACION = 3.0          # m de vacío que separan dos vistas
LARGO_IGNORADO = 80.0     # líneas más largas (marcos de lámina, calles) no unen vistas
MAX_VISTAS = 12
MARCA_NIVEL = re.compile(r"(?i)nivel|npt|level")   # bloques de cota de nivel (ArchiCAD: "Cota de Nivel_3")


def _celda(x: float, y: float, g: float) -> tuple[int, int]:
    return (math.floor(x / g), math.floor(y / g))


BANDA_MIN = 0.5          # m: ancho mínimo de una banda vacía entre dos vistas
CRUCES_MAX = 2           # líneas que pueden cruzar esa banda (línea de suelo, un eje largo)


def _cortes_xy(segs: list, minimo: int = 8, cruces: int = CRUCES_MAX) -> list[list]:
    """Corte recursivo en X/Y: separa el dibujo por bandas casi vacías (como se separan
    las vistas de una lámina). Banda: >= BANDA_MIN de ancho y <= CRUCES_MAX líneas cruzándola.
    Una banda vacía separa siempre; una cruzada por líneas (línea de suelo, un eje) solo si a ambos
    lados queda dibujo propio (>= `minimo` líneas que no la cruzan): así no se parte un rectángulo."""
    pendientes, hojas = [segs], []
    while pendientes:
        grupo = pendientes.pop()
        bandas = []
        for eje in (0, 1):
            lo = min(min(s.a[eje], s.b[eje]) for s in grupo)
            hi = max(max(s.a[eje], s.b[eje]) for s in grupo)
            if hi - lo < 2 * BANDA_MIN:
                continue
            paso = max(0.1, (hi - lo) / 4000)
            n = int((hi - lo) / paso) + 1
            delta = [0] * (n + 2)                      # cobertura por diferencias (rápido)
            for s in grupo:
                a, b = sorted((s.a[eje], s.b[eje]))
                delta[int((a - lo) / paso)] += 1
                delta[int((b - lo) / paso) + 1] -= 1
            cob, acc = [], 0
            for i in range(n):
                acc += delta[i]
                cob.append(acc)
            i = 0
            while i < n:
                if cob[i] <= cruces:
                    j = i
                    while j < n and cob[j] <= cruces:
                        j += 1
                    if i > 0 and j < n and (j - i) * paso >= BANDA_MIN:
                        bandas.append(((max(cob[i:j]) == 0, (j - i) * paso), eje,
                                       lo + i * paso, lo + j * paso))
                    i = j
                else:
                    i += 1
        partido = False
        for (vacia, _), eje, b0, b1 in sorted(bandas, reverse=True):
            corte = (b0 + b1) / 2
            lados = ([], [])
            for s in grupo:
                lados[int((s.a[eje] + s.b[eje]) / 2 > corte)].append(s)
            if not (lados[0] and lados[1]):
                continue
            if not vacia:
                propios = [sum(1 for s in l if max(s.a[eje], s.b[eje]) < b0 or min(s.a[eje], s.b[eje]) > b1)
                           for l in lados]
                if min(propios) < minimo:
                    continue
            pendientes.extend(lados)
            partido = True
            break
        if not partido:
            hojas.append(grupo)
    return hojas


def detectar(dib: DibujoCAD, es_abertura=None, patron_nivel: str | None = None,
             patron_muros: re.Pattern | None = None, det: dict | None = None, cruces: int = CRUCES_MAX,
             separacion: float = SEPARACION) -> list[dict]:
    """Lista de vistas, de mayor a menor. Si el plano tiene una sola vista, devuelve una sola.
    cruces y separacion: más tolerantes para separar las vistas dentro de una lámina (ver subvistas)."""
    g = separacion
    segs = [s for s in dib.segmentos if math.dist(s.a, s.b) <= LARGO_IGNORADO]
    if not segs:
        return []
    # 1) bandas vacías (vistas alineadas en filas/columnas, aunque estén a menos de 1 m)
    region_de = {}
    for r, hoja in enumerate(_cortes_xy(segs, cruces=cruces)):
        for s in hoja:
            region_de[id(s)] = r
    padre: dict[tuple[int, int], tuple[int, int]] = {}

    def raiz(c):
        while padre[c] != c:
            padre[c] = padre[padre[c]]
            c = padre[c]
        return c

    def unir(a, b):
        ra, rb = raiz(a), raiz(b)
        if ra != rb:
            padre[rb] = ra

    celda_seg = []
    for s in segs:
        r = region_de[id(s)]
        n = min(2000, max(1, int(math.dist(s.a, s.b) / (g / 2))))
        celdas = {(r,) + _celda(s.a[0] + (s.b[0] - s.a[0]) * k / n, s.a[1] + (s.b[1] - s.a[1]) * k / n, g)
                  for k in range(n + 1)}
        for c in celdas:
            padre.setdefault(c, c)
        primera = next(iter(celdas))
        for c in celdas:
            unir(primera, c)
        celda_seg.append(primera)
    for (r, cx, cy) in list(padre):
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                v = (r, cx + dx, cy + dy)
                if v in padre:
                    unir((r, cx, cy), v)

    grupos: dict[tuple[int, int], dict] = {}
    for s, c in zip(segs, celda_seg):
        r = raiz(c)
        gr = grupos.setdefault(r, {"segs": [], "ins": [], "txt": [], "arc": []})
        gr["segs"].append(s)

    # textos y bloques: a la vista cuya caja los contiene (o la más cercana a menos de una celda)
    cajas_gr = {}
    for clave, gr in grupos.items():
        xs = [q[0] for s in gr["segs"] for q in (s.a, s.b)]
        ys = [q[1] for s in gr["segs"] for q in (s.a, s.b)]
        cajas_gr[clave] = (min(xs), min(ys), max(xs), max(ys))

    def grupo_de(p):
        mejor = None
        for clave, (x0, y0, x1, y1) in cajas_gr.items():
            d = math.hypot(max(x0 - p[0], 0, p[0] - x1), max(y0 - p[1], 0, p[1] - y1))
            if d <= g and (mejor is None or d < mejor[0]):
                mejor = (d, clave)
        return grupos[mejor[1]] if mejor else None

    for i in dib.inserciones:
        gr = grupo_de(i.punto)
        if gr is not None:
            gr["ins"].append(i)
    for t in dib.textos:
        gr = grupo_de(t.punto)
        if gr is not None:
            gr["txt"].append(t)
    for a in dib.arcos:
        gr = grupo_de(a.centro)
        if gr is not None:
            gr["arc"].append(a)

    det = det or {"espesor_min": 0.05, "espesor_max": 0.40, "largo_min": 0.20}
    rx_nivel = re.compile(patron_nivel) if patron_nivel else None
    vistas = []
    for gr in grupos.values():
        total = sum(math.dist(s.a, s.b) for s in gr["segs"])
        textos_nivel = sum(1 for t in gr["txt"] if rx_nivel and cota_en_texto(t.texto, rx_nivel) is not None)
        chico = (len(gr["segs"]) < 8 or total < 5) and not textos_nivel   # rótulo, norte… salvo que tenga título
        xs = [p[0] for s in gr["segs"] for p in (s.a, s.b)]
        ys = [p[1] for s in gr["segs"] for p in (s.a, s.b)]
        caja = [round(float(min(xs)), 2), round(float(min(ys)), 2), round(float(max(xs)), 2), round(float(max(ys)), 2)]
        ancho, alto = caja[2] - caja[0], caja[3] - caja[1]
        # fachada / corte: línea de suelo (horizontal casi de lado a lado, abajo) o marcas de nivel
        suelo = any(abs(s.b[1] - s.a[1]) <= 0.01 * max(abs(s.b[0] - s.a[0]), 1e-9)
                    and abs(s.b[0] - s.a[0]) >= 0.85 * ancho
                    and min(s.a[1], s.b[1]) <= caja[1] + 0.2 * alto for s in gr["segs"]) if ancho > 0 else False
        marcas = textos_nivel + sum(1 for i in gr["ins"] if MARCA_NIVEL.search(i.nombre))
        de_muros = [s for s in gr["segs"] if patron_muros and patron_muros.search(s.capa)] or gr["segs"]
        muros_m = sum(p for p, _ in largo_pareado_por_capa(de_muros, det).values()) / 2
        aberturas = sum(1 for i in gr["ins"] if es_abertura and es_abertura(i))
        # sin bloques: arcos de abatimiento de puertas y rótulos de medidas de ventana
        aberturas += len(aberturas_mod.puertas_de_arcos(gr["arc"])) + len(aberturas_mod.rotulos_ventana(gr["txt"]))
        vistas.append({"caja": caja, "ancho": round(caja[2] - caja[0], 1), "alto": round(caja[3] - caja[1], 1),
                       "lineas": len(gr["segs"]), "muros_m": round(float(muros_m), 1), "aberturas": aberturas,
                       "textos_nivel": textos_nivel, "marcas_nivel": marcas, "linea_suelo": suelo,
                       "bloques": sum(1 for i in gr["ins"] if not MARCA_NIVEL.search(i.nombre)), "chico": chico})
    for k, (tipo, letra, texto) in cortes_mod.titulos(dib, [v["caja"] for v in vistas]).items():
        vistas[k].update(titulo=texto, tipo_titulo=tipo, letra=letra)
    vistas = [v for v in vistas if not v.pop("chico") or v.get("titulo")]
    vistas.sort(key=lambda v: -(v["ancho"] * v["alto"] + v["lineas"]))
    vistas = vistas[:MAX_VISTAS]
    _sugerir(vistas)
    for k, v in enumerate(vistas):
        v["k"] = k
    return vistas


def _sugerir(vistas: list[dict]) -> None:
    """Un plano describe UN edificio: se sugiere UNA sola planta; las demás vistas son cortes, fachadas,
    la planta de techo o repeticiones de la planta (amoblada, con cotas…) y no generan estructura.

    - Fachada / corte: tiene título de corte o elevación, o una línea de suelo (horizontal de lado a lado, abajo).
      Las marcas de nivel no bastan: las plantas también las llevan.
    - Planta: la que no es fachada y tiene más puertas/ventanas, bloques (muebles, artefactos) y caras de muro.
    - Planta de techo: título de techo, o del mismo tamaño que la planta (± aleros) y casi sin bloques.
    - Planta repetida: mismo tamaño que la planta y con bloques (otra versión de la misma planta).
    """
    if not vistas:
        return

    def es_elevacion(v):
        t = v.get("tipo_titulo")
        return t in ("corte", "fachada") or (t is None and v["linea_suelo"])

    def puntaje(v):
        base = v["aberturas"] * 10 + v["bloques"] * 2 + v["muros_m"]
        t = v.get("tipo_titulo")
        if t in ("techo", "corte", "fachada") or es_elevacion(v):
            return base * 0.01
        return base * 3 + 1 if t == "planta" else base

    planta = max(vistas, key=puntaje)
    pw, ph = planta["ancho"], planta["alto"]
    mayor = max(pw, ph)

    def parecida(v):           # mismo tamaño que la planta, admitiendo aleros
        return abs(v["ancho"] - pw) <= 0.25 * pw + 2.5 and abs(v["alto"] - ph) <= 0.35 * ph + 2.5

    techo = next((v for v in vistas if v.get("tipo_titulo") == "techo"), None)
    if techo is None:
        candidatas = [v for v in vistas if v is not planta and not es_elevacion(v) and parecida(v)
                      and v["bloques"] <= 0.3 * max(planta["bloques"], 1) + 2 and v["aberturas"] == 0]
        techo = min(candidatas, key=lambda v: v["bloques"], default=None)
    for v in vistas:
        t = v.get("tipo_titulo")
        if v is planta:
            v["sugerido"], v["tipo"] = "planta", "planta"
        elif v is techo:
            v["sugerido"], v["tipo"] = "techo", "planta de techo"
        elif es_elevacion(v):
            v["tipo"] = {"corte": f"corte {v.get('letra') or ''}".strip(), "fachada": "fachada"}.get(t, "fachada o corte")
            # demasiado chica para ser una fachada o corte del edificio: detalle
            v["sugerido"] = "elevacion" if max(v["ancho"], v["alto"]) >= 0.2 * mayor else "no"
            if v["sugerido"] == "no":
                v["tipo"] = "detalle"
        else:
            v["sugerido"] = "no"
            v["tipo"] = "planta repetida" if parecida(v) else (
                {"planta": "otra planta"}.get(t) or "otro dibujo")


def recortar(dib: DibujoCAD, cajas: list[list[float]], margen: float = 0.5) -> DibujoCAD:
    """Solo lo que cae dentro de alguna de las cajas (vistas elegidas del plano)."""
    if not cajas:
        return dib

    def dentro(p):
        return any(c[0] - margen <= p[0] <= c[2] + margen and c[1] - margen <= p[1] <= c[3] + margen for c in cajas)

    return DibujoCAD(
        archivo=dib.archivo, factor=dib.factor,
        segmentos=[s for s in dib.segmentos if dentro(((s.a[0] + s.b[0]) / 2, (s.a[1] + s.b[1]) / 2))],
        polilineas_cerradas=[(p, capa) for p, capa in dib.polilineas_cerradas if p and dentro(p[0])],
        inserciones=[i for i in dib.inserciones if dentro(i.punto)],
        textos=[t for t in dib.textos if dentro(t.punto)],
        arcos=[a for a in dib.arcos if dentro(a.centro)],
    )


def sin_marco(segs: list, vueltas: int = 3) -> list:
    """Quita el marco de una lámina (también doble, y aunque esté hecho de tramos): las líneas que van sobre el borde
    exterior del dibujo. Sin el marco, la planta, las elevaciones y los cortes de la lámina quedan separados."""
    for _ in range(vueltas):
        if not segs:
            return segs
        x0 = min(min(s.a[0], s.b[0]) for s in segs)
        x1 = max(max(s.a[0], s.b[0]) for s in segs)
        y0 = min(min(s.a[1], s.b[1]) for s in segs)
        y1 = max(max(s.a[1], s.b[1]) for s in segs)
        tx, ty = 0.004 * (x1 - x0), 0.004 * (y1 - y0)

        def borde(s):
            return ((abs(s.a[0] - x0) < tx and abs(s.b[0] - x0) < tx) or (abs(s.a[0] - x1) < tx and abs(s.b[0] - x1) < tx)
                    or (abs(s.a[1] - y0) < ty and abs(s.b[1] - y0) < ty) or (abs(s.a[1] - y1) < ty and abs(s.b[1] - y1) < ty))
        nuevos = [s for s in segs if not borde(s)]
        if len(nuevos) == len(segs):
            break
        segs = nuevos
    return segs


def subvistas(dib: DibujoCAD, caja: list[float], es_abertura=None, patron_nivel=None, patron_muros=None,
              det: dict | None = None) -> list[dict]:
    """Vistas dentro de una lámina (una caja del plano que trae planta, elevaciones y cortes juntos): se quita el marco
    y se separan con más tolerancia (símbolos de corte del terreno o la línea del rótulo pueden cruzar el espacio entre
    vistas). Las cajas quedan en las coordenadas del plano."""
    sub = recortar(dib, [caja], margen=0.01)
    sub.segmentos = sin_marco(sub.segmentos)
    utiles = lambda vs: [v for v in vs if v.get("sugerido") != "no"]  # noqa: E731
    vs = detectar(sub, es_abertura, patron_nivel, patron_muros, det)
    if len(utiles(vs)) < 2:
        # vistas muy juntas (símbolos de corte del terreno o la línea del rótulo cruzan el espacio entre ellas)
        vs = detectar(sub, es_abertura, patron_nivel, patron_muros, det, cruces=5, separacion=1.0)
    W, H = caja[2] - caja[0], caja[3] - caja[1]
    for v in vs:
        c = v["caja"]
        tit = (v.get("titulo") or "").upper()
        al_borde = c[0] - caja[0] < 0.08 * W or caja[2] - c[2] < 0.08 * W
        if "CONTENIDO" in tit or (al_borde and c[2] - c[0] < 0.18 * W and c[3] - c[1] > 0.4 * H):
            v.update(sugerido="no", tipo="rótulo de la lámina")     # columna del rótulo: no es dibujo del edificio
    return vs


def planta_de_lamina(subs: list[dict]) -> dict | None:
    """La planta de arquitectura de una lámina: la titulada «PLANTA…» (no de cubierta ni de emplazamiento) o, si no
    hay título, la planta con más muros."""
    cand = [v for v in subs if str(v.get("tipo", "")).startswith(("planta", "otra planta")) and v.get("tipo") != "planta de techo"
            and v.get("sugerido") != "techo"]
    if not cand:
        return None

    def puntaje(v):
        t = (v.get("titulo") or "").upper()
        titulo = 2 if ("PLANTA" in t and not any(x in t for x in ("CUBIERTA", "TECHO", "EMPLAZAMIENTO", "UBICACI"))) else 0
        return (titulo, v.get("muros_m", 0), v["ancho"] * v["alto"])
    return max(cand, key=puntaje)


def escalar(dib: DibujoCAD, f: float) -> DibujoCAD:
    """El dibujo con todas sus coordenadas multiplicadas por f (láminas a escala: 1:50 en una lámina 1:100 → f = 0.5)."""
    if not f or abs(f - 1) < 1e-9:
        return dib
    P = lambda p: tuple(c * f for c in p)  # noqa: E731
    from dataclasses import replace
    return DibujoCAD(
        archivo=dib.archivo, factor=dib.factor * f,
        segmentos=[replace(s, a=P(s.a), b=P(s.b)) for s in dib.segmentos],
        polilineas_cerradas=[([P(p) for p in pts], capa) for pts, capa in dib.polilineas_cerradas],
        inserciones=[replace(i, punto=P(i.punto), extremos=(P(i.extremos[0]), P(i.extremos[1])) if i.extremos else None,
                             esquinas=[P(p) for p in i.esquinas]) for i in dib.inserciones],
        textos=[replace(t, punto=P(t.punto)) for t in dib.textos],
        arcos=[replace(a, centro=P(a.centro), radio=a.radio * f, p0=P(a.p0), p1=P(a.p1)) for a in dib.arcos],
    )


def escala_de(entrada) -> float:
    """Factor dibujo → realidad guardado con la vista ({archivo, zona, escala}); 1 si no tiene."""
    return float(entrada.get("escala") or 1.0) if isinstance(entrada, dict) else 1.0


def vista(dib: DibujoCAD, entrada) -> DibujoCAD:
    """Lo que el proyecto usa de un plano: recortado a sus vistas y llevado a tamaño real."""
    return escalar(recortar(dib, zonas_de(entrada)), escala_de(entrada))


def zonas_reales(entrada) -> list[list[float]]:
    """Las cajas de la vista en las coordenadas del dibujo a tamaño real (las de vista())."""
    f = escala_de(entrada)
    return [[c * f for c in z] for z in zonas_de(entrada)]


ESCALAS_NORMALES = (1.0, 2.0, 0.5, 4.0, 0.25, 5.0, 0.2, 2.5, 0.4, 10.0, 0.1, 20.0, 0.05)


def cotas_del_plano(ruta: str, factor: float) -> list[tuple[float, float, float, str]]:
    """Cotas (DIMENSION) del plano: (x, y, lo que mide, texto que muestra), en las unidades del dibujo leído."""
    import ezdxf
    try:
        doc = ezdxf.readfile(ruta)
    except Exception:                                            # noqa: BLE001
        return []
    out = []
    for dm in doc.modelspace().query("DIMENSION"):
        try:
            p = dm.dxf.defpoint
            out.append((p[0] * factor, p[1] * factor, abs(float(dm.get_measurement())) * factor, (dm.dxf.get("text") or "").strip()))
        except Exception:                                        # noqa: BLE001
            continue
    return out


def escala_cotas(ruta: str, caja: list[float] | None, factor: float, cotas: list | None = None) -> tuple[float, int]:
    """Escala real de una vista o lámina, comparando lo que miden sus cotas con el número que muestran: en una lámina
    de Revit exportada desde el espacio papel, una vista 1:50 en una lámina 1:100 mide el doble (factor 0,5).
    Devuelve (factor dibujo → realidad, cotas que lo confirman); (1.0, 0) si no hay cotas legibles o no coinciden."""
    if cotas is None:
        cotas = cotas_del_plano(ruta, factor)
    razones = []
    for x, y, med, txt in cotas:
        if caja and not (caja[0] <= x <= caja[2] and caja[1] <= y <= caja[3]):
            continue
        if med < 1e-6 or txt in ("", "<>"):
            continue
        m = re.search(r"\d+(?:[.,]\d+)?", txt.replace(" ", ""))
        if not m:
            continue
        val = float(m.group(0).replace(",", "."))
        # el texto puede estar en m, cm o mm: la lectura más cercana a una escala normal
        cands = [val / med, val / med / 100, val / med / 1000]
        razones.append(min(cands, key=lambda r: min(abs(math.log(max(r, 1e-9) / e)) for e in ESCALAS_NORMALES)))
    if len(razones) < 3:
        return 1.0, 0
    razones.sort()
    med = razones[len(razones) // 2]
    norm = min(ESCALAS_NORMALES, key=lambda e: abs(math.log(med / e)))
    acuerdan = sum(1 for x in razones if abs(x / norm - 1) < 0.04)
    if acuerdan < 0.6 * len(razones):
        return 1.0, 0
    return norm, acuerdan


def archivo_de(entrada) -> str:
    """Las elevaciones pueden ser una ruta o {archivo, zona}."""
    return entrada["archivo"] if isinstance(entrada, dict) else entrada


def zonas_de(entrada) -> list[list[float]]:
    if not isinstance(entrada, dict):
        return []
    if entrada.get("zonas"):
        return entrada["zonas"]
    return [entrada["zona"]] if entrada.get("zona") else []
