# -*- coding: utf-8 -*-
"""Título de vista al estilo de Revit: burbuja con el número de la vista (se numera al armar la lámina), nombre de la vista
sobre una línea y la escala debajo («1 : 100»)."""

from __future__ import annotations

from xml.sax.saxutils import escape

MARCA_NUMERO = "{{N}}"          # lamina.componer la cambia por el número de la vista en la lámina


def escala_txt(escala: str | int) -> str:
    n = str(escala).split(":")[-1].strip()
    return f"1 : {n}"


def titulo_vista(x: float, y: float, titulo: str, escala: str | int | None) -> str:
    """Fragmento SVG; (x, y) es la esquina izquierda de la línea base del título."""
    r = 4.2
    cx, cy = x + r, y - 1.6
    ancho = max(len(titulo) * 5.0 * 0.56 + 6, 45)
    t = [f'<circle cx="{cx:.3f}" cy="{cy:.3f}" r="{r}" style="fill:#fff;stroke:#000;stroke-width:0.3"/>',
         f'<text x="{cx:.3f}" y="{cy + 1.6:.3f}" font-size="4.4" text-anchor="middle" '
         f'style="font-family:Arial,Helvetica,sans-serif;font-size:4.4px;fill:#000">{MARCA_NUMERO}</text>',
         f'<line x1="{cx + r:.3f}" y1="{y + 1.4:.3f}" x2="{x + 2 * r + 3 + ancho:.3f}" y2="{y + 1.4:.3f}" style="stroke:#000;stroke-width:0.3"/>',
         f'<text x="{x + 2 * r + 3:.3f}" y="{y:.3f}" font-size="5" text-anchor="start" '
         f'style="font-family:Arial,Helvetica,sans-serif;font-size:5px;fill:#000">{escape(titulo)}</text>']
    if escala:
        t.append(f'<text x="{x + 2 * r + 5:.3f}" y="{y + 6.6:.3f}" font-size="3.2" text-anchor="start" class="escala-vista" '
                 f'style="font-family:Arial,Helvetica,sans-serif;font-size:3.2px;fill:#000">{escala_txt(escala)}</text>')
    return '<g class="titulo-vista">' + "".join(t) + "</g>"
