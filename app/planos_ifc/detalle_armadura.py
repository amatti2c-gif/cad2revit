# -*- coding: utf-8 -*-
"""Detalle de armaduras de una sección de fundación (pedestal + zapata o viga de fundación) para las láminas, en SVG
vectorial (mm de papel) con el estilo de los planos: hormigón, estribos, barras con su marca y línea guía, cotas en cm,
niveles de terreno y sello, emplantillado y título con escala. Los datos son los de la pestaña «Fundaciones» (geometría y
ArmadurasFundacion del modelo de cálculo)."""

from __future__ import annotations

from xml.sax.saxutils import escape

TXT = 2.2

ESTILO = """
.hor{fill:#efefef;stroke:#000;stroke-width:0.35}
.empl{fill:#f7f7f7;stroke:#000;stroke-width:0.18}
.est{fill:none;stroke:#000;stroke-width:0.5;stroke-linejoin:round}
.barra{fill:#000;stroke:none}
.long{stroke:#000;stroke-width:0.5}
.fina{stroke:#000;stroke-width:0.13;fill:none}
.terreno{stroke:#000;stroke-width:0.25;stroke-dasharray:4 1.2 0.6 1.2;fill:none}
.suelo{stroke:#000;stroke-width:0.13}
.cota{stroke:#000;stroke-width:0.13}
.tick{stroke:#000;stroke-width:0.35}
.caja{fill:#fff;stroke:#000;stroke-width:0.13}
text{font-family:Arial,Helvetica,sans-serif;fill:#000}
text.t{font-size:2.2px}
text.tit{font-size:3.5px;font-weight:bold}
text.esc{font-size:2.2px}
"""


class _Lienzo:
    def __init__(self):
        self.el: list[str] = []
        self.xs: list[float] = []
        self.ys: list[float] = []

    def _bb(self, *pts):
        for x, y in pts:
            self.xs.append(x)
            self.ys.append(y)

    def linea(self, x0, y0, x1, y1, c="fina"):
        self._bb((x0, y0), (x1, y1))
        self.el.append(f'<line x1="{x0:.3f}" y1="{y0:.3f}" x2="{x1:.3f}" y2="{y1:.3f}" class="{c}"/>')

    def poli(self, pts, c, cerrado=True):
        self._bb(*pts)
        tag = "polygon" if cerrado else "polyline"
        self.el.append(f'<{tag} points="{" ".join(f"{x:.3f},{y:.3f}" for x, y in pts)}" class="{c}"/>')

    def circulo(self, x, y, r, c="barra"):
        self._bb((x - r, y - r), (x + r, y + r))
        self.el.append(f'<circle cx="{x:.3f}" cy="{y:.3f}" r="{r:.3f}" class="{c}"/>')

    def texto(self, x, y, s, ancla="start", c="t", rot=0, tam=None):
        w = len(s) * (tam or TXT) * 0.6
        x0 = x - (w if ancla == "end" else w / 2 if ancla == "middle" else 0)
        if rot:
            self._bb((x - TXT, y - w / 2), (x + 1, y + w / 2))
        else:
            self._bb((x0, y - (tam or TXT)), (x0 + w, y + 1))
        st = f' style="font-size:{tam}px"' if tam else ""
        tr = f' transform="rotate({rot} {x:.3f} {y:.3f})"' if rot else ""
        self.el.append(f'<text x="{x:.3f}" y="{y:.3f}" class="{c}" text-anchor="{ancla}"{st}{tr}>{escape(s)}</text>')

    def rect_texto(self, x, y, s):
        """Texto con recuadro blanco (marca de barra)."""
        w = len(s) * TXT * 0.6 + 1.6
        self._bb((x - 0.8, y - TXT - 0.7), (x + w, y + 0.9))
        self.el.append(f'<rect x="{x - 0.8:.3f}" y="{y - TXT - 0.7:.3f}" width="{w:.3f}" height="{TXT + 1.6:.3f}" class="caja"/>')
        self.texto(x, y, s)
        return w

    def cota_h(self, xa, xb, y, txt):
        self.linea(xa, y, xb, y, "cota")
        for x in (xa, xb):
            self.linea(x, y - 1.2, x, y + 1.2, "cota")
            self.linea(x - 0.8, y + 0.8, x + 0.8, y - 0.8, "tick")
        self.texto((xa + xb) / 2, y - 0.8, txt, "middle")

    def cota_v(self, x, ya, yb, txt):
        self.linea(x, ya, x, yb, "cota")
        for y in (ya, yb):
            self.linea(x - 1.2, y, x + 1.2, y, "cota")
            self.linea(x - 0.8, y + 0.8, x + 0.8, y - 0.8, "tick")
        self.texto(x - 0.8, (ya + yb) / 2, txt, "middle", rot=-90)


def _cm(m: float) -> str:
    return f"{m * 100:.0f}" if abs(m * 100 - round(m * 100)) < 0.05 else f"{m * 100:.1f}"


def seccion(fp: dict, titulo: str = "", escala: int = 10, elemento: str = "zapata", marcas: bool = True) -> dict:
    """Sección transversal con armaduras. fp: b_pedestal, h_pedestal, b_zapata, h_zapata, profundidad, recubrimiento (m) y
    armaduras (ArmadurasFundacion). Devuelve {svg, ancho_mm, alto_mm, escala, info} como una vista dibujada del IFC."""
    a = fp.get("armaduras") or {}
    k = 1000.0 / escala                                     # mm de papel por metro
    bp, hp = float(fp.get("b_pedestal", 0.2)), float(fp.get("h_pedestal", 0.6))
    B, hz = float(fp.get("b_zapata", 0.6)), float(fp.get("h_zapata", 0.25))
    Df, rec = float(fp.get("profundidad", 0.8)), float(fp.get("recubrimiento", 0.05))
    sin_ped = hp < 0.02
    if sin_ped:
        hp, bp = 0.0, B
    Ht = hz + hp
    n_c = 0 if sin_ped else int(a.get("ped_barras_por_cara", 3))
    dP, eP, sP = float(a.get("ped_diametro_mm", 10)), float(a.get("ped_estribo_diametro_mm", 8)), float(a.get("ped_estribo_separacion_cm", 20))
    nS, nI = int(a.get("fun_barras_superiores", 4)), int(a.get("fun_barras_inferiores", 4))
    dF, eF, sF = float(a.get("fun_diametro_mm", 10)), float(a.get("fun_estribo_diametro_mm", 8)), float(a.get("fun_estribo_separacion_cm", 20))
    fondo = bool(a.get("ped_estribo_hasta_fondo", True))
    L = _Lienzo()
    X = lambda x: x * k                                     # noqa: E731  (x desde el eje, m)
    Y = lambda y: -y * k                                    # noqa: E731  (y desde el sello hacia arriba, m)
    # --- emplantillado y suelo bajo el sello
    e_pl = 0.05
    L.poli([(X(-B / 2 - 0.05), Y(0)), (X(B / 2 + 0.05), Y(0)), (X(B / 2 + 0.05), Y(-e_pl)), (X(-B / 2 - 0.05), Y(-e_pl))], "empl")
    for i in range(int((B + 0.06) / 0.05)):
        x = -B / 2 + 0.01 + i * 0.05
        L.linea(X(x), Y(-e_pl), X(x - 0.04), Y(-e_pl - 0.04), "suelo")
    # --- hormigón
    L.poli([(X(-bp / 2), Y(Ht)), (X(bp / 2), Y(Ht)), (X(bp / 2), Y(hz)), (X(B / 2), Y(hz)), (X(B / 2), Y(0)),
            (X(-B / 2), Y(0)), (X(-B / 2), Y(hz)), (X(-bp / 2), Y(hz))], "hor")
    # --- terreno natural
    xt = B / 2 + 0.25
    L.linea(X(-xt), Y(Df), X(-bp / 2 - 0.02), Y(Df), "terreno")
    L.linea(X(bp / 2 + 0.02), Y(Df), max(X(B / 2) + 8, X(bp / 2 + 0.02) + 4), Y(Df), "terreno")
    # --- estribos (con ganchos a 135°)
    def estribo(x0, y0, x1, y1, d_mm):
        r = d_mm / 1000 / 2
        L.poli([(X(x0 + r), Y(y0 + r)), (X(x1 - r), Y(y0 + r)), (X(x1 - r), Y(y1 - r)), (X(x0 + r), Y(y1 - r))], "est")
        g = 0.06
        L.poli([(X(x0 + r), Y(y1 - r - 0.02)), (X(x0 + r + g * 0.7), Y(y1 - r - 0.02 - g * 0.7))], "est", cerrado=False)
        L.poli([(X(x0 + r + 0.02), Y(y1 - r)), (X(x0 + r + 0.02 + g * 0.7), Y(y1 - r - g * 0.7))], "est", cerrado=False)
    estribo(-B / 2 + rec, rec, B / 2 - rec, hz - rec, eF)
    if not sin_ped:
        y_ini = rec if fondo else hz - rec
        estribo(-bp / 2 + rec, y_ini, bp / 2 - rec, Ht - rec, eP)
    # --- barras
    rP, rF = max(dP / 2000, 0.6 / k), max(dF / 2000, 0.6 / k)
    xs_ped = []
    ys_ped = []
    if n_c:
        xa, xb = -bp / 2 + rec + eP / 1000 + dP / 2000, bp / 2 - rec - eP / 1000 - dP / 2000
        ya, yb = Ht - rec - eP / 1000 - dP / 2000, hz + rec
        for i in range(n_c):
            y = ya - (ya - yb) * (i / (n_c - 1) if n_c > 1 else 0)
            ys_ped.append(y)
            for x in (xa, xb):
                L.circulo(X(x), Y(y), rP * k)
        xs_ped = [xa, xb]
    capas = []
    for n, y in ((nS, hz - rec - eF / 1000 - dF / 2000), (nI, rec + eF / 1000 + dF / 2000)):
        xa, xb = -B / 2 + rec + eF / 1000 + dF / 2000, B / 2 - rec - eF / 1000 - dF / 2000
        pts = [((xa + (xb - xa) * i / (n - 1)) if n > 1 else 0.0, y) for i in range(n)]
        for x, yy in pts:
            L.circulo(X(x), Y(yy), rF * k)
        capas.append(pts)
    # --- marcas de barras (línea guía hasta un recuadro a la derecha)
    xm = X(B / 2) + 14
    filas = []
    if not sin_ped:
        filas.append((Y(Ht - 0.04), (X(xs_ped[1]) if xs_ped else X(bp / 2)), Y(ys_ped[0]) if ys_ped else Y(Ht - 0.1),
                      f"{max(4 * n_c - 4, n_c * 2)}φ{dP:g} pedestal ({n_c} por cara)"))
        filas.append((Y(hz + hp / 2), X(bp / 2 - rec), Y(hz + hp / 2), f"E φ{eP:g}@{sP:g} pedestal"))
    filas.append((Y(hz) - 0.5, X(capas[0][-1][0]) if capas[0] else X(B / 2), Y(capas[0][-1][1]) if capas[0] else Y(hz),
                  f"{nS}φ{dF:g} sup. {elemento}"))
    filas.append((Y(hz / 2), X(B / 2 - rec), Y(hz / 2), f"E φ{eF:g}@{sF:g} {elemento}"))
    filas.append((Y(0) + 4, X(capas[1][-1][0]) if capas[1] else X(B / 2), Y(capas[1][-1][1]) if capas[1] else Y(0),
                  f"{nI}φ{dF:g} inf. {elemento}"))
    if marcas:
        ult = None
        for ym, px, py, txt in sorted(filas, key=lambda f: f[0]):
            if ult is not None and ym - ult < TXT + 2.6:
                ym = ult + TXT + 2.6
            ult = ym
            L.linea(px, py, xm - 1.5, ym - TXT * 0.35, "fina")
            L.circulo(px, py, 0.45)
            L.rect_texto(xm, ym, txt)
    # --- cotas (cm)
    yc = Y(-e_pl - 0.04) + 6
    parcial = not sin_ped and bp < B - 0.01
    if parcial:
        L.cota_h(X(-B / 2), X(-bp / 2), yc, _cm((B - bp) / 2))
        L.cota_h(X(-bp / 2), X(bp / 2), yc, _cm(bp))
        L.cota_h(X(bp / 2), X(B / 2), yc, _cm((B - bp) / 2))
    L.cota_h(X(-B / 2), X(B / 2), yc + (5 if parcial else 0), _cm(B))
    if not sin_ped:
        L.cota_h(X(-bp / 2), X(bp / 2), Y(Ht) - 6, _cm(bp))
    xv = X(-B / 2) - 8
    L.cota_v(xv, Y(0), Y(hz), _cm(hz))
    if not sin_ped:
        L.cota_v(xv, Y(hz), Y(Ht), _cm(hp))
    L.cota_v(xv - 6, Y(0), Y(Df), _cm(Df))
    # --- niveles
    for y, txt in ((Df, "N.T.N. ±0.00"), (0.0, f"S.F. -{Df:.2f}")):
        xn = X(-xt) - 30
        L.linea(xn, Y(y), X(-xt) - 2, Y(y), "fina")
        L.poli([(xn + 2.5, Y(y)), (xn + 1.3, Y(y) - 1.6), (xn + 3.7, Y(y) - 1.6)], "hor")
        L.texto(xn + 5, Y(y) - 0.8, txt, "start")
    L.texto(X(-B / 2) + 1.5, Y(0) - 1.5, f"REC. {rec * 100:.0f} cm", "start", tam=1.8)
    # --- título y escala
    x0, y1 = min(L.xs), max(L.ys)
    if titulo:
        from .titulos import titulo_vista
        yt = y1 + 12
        L._bb((x0, yt - 6), (x0 + max(len(titulo) * 2.8 + 14, 53), yt + 8))
        L.el.append(titulo_vista(x0, yt, titulo, escala))
    m = 4.0
    x0, y0, x1, y1 = min(L.xs) - m, min(L.ys) - m, max(L.xs) + m, max(L.ys) + m
    w, h = x1 - x0, y1 - y0
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:.3f}mm" height="{h:.3f}mm" viewBox="{x0:.3f} {y0:.3f} {w:.3f} {h:.3f}">'
           f"<style>{ESTILO}</style>" + "".join(L.el) + "</svg>")
    return {"svg": svg, "ancho_mm": w, "alto_mm": h, "escala": f"1:{escala}",
            "info": {"barras": nS + nI + 2 * n_c, "pedestal": not sin_ped}}
