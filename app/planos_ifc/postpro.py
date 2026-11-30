import re, sys
from xml.dom.minidom import parse
ESTILO = """
path{fill:none;stroke:#000;stroke-width:0.13;stroke-linecap:round;stroke-linejoin:round}
g.projection path{stroke-width:0.13}
g.cut path, path.cut{stroke-width:0.35;fill:#d9d9d9}
"""
def postprocesar(src, dst, margen=6.0):
    dom = parse(src); svg = dom.documentElement
    xs, ys = [], []
    for p in dom.getElementsByTagName('path'):
        nums = list(map(float, re.findall(r'-?\d+(?:\.\d+)?(?:e-?\d+)?', p.getAttribute('d'))))
        xs += nums[0::2]; ys += nums[1::2]
    for l in dom.getElementsByTagName('line'):
        xs += [float(l.getAttribute('x1')), float(l.getAttribute('x2'))]; ys += [float(l.getAttribute('y1')), float(l.getAttribute('y2'))]
    for c in dom.getElementsByTagName('circle'):
        r = float(c.getAttribute('r')); xs += [float(c.getAttribute('cx')) - r, float(c.getAttribute('cx')) + r]; ys += [float(c.getAttribute('cy')) - r, float(c.getAttribute('cy')) + r]
    for t in dom.getElementsByTagName('text'):
        n = len(''.join(x.data for x in t.childNodes if x.nodeType == 3)); h = float(t.getAttribute('font-size') or 2.5)
        x = float(t.getAttribute('x')); a = t.getAttribute('text-anchor'); w = n * h * 0.62
        xs += [x - (w if a == 'end' else w / 2 if a == 'middle' else 0), x + (0 if a == 'end' else w / 2 if a == 'middle' else w)]
        ys += [float(t.getAttribute('y')) - h, float(t.getAttribute('y')) + 1]
    x0, x1, y0, y1 = min(xs) - margen, max(xs) + margen, min(ys) - margen, max(ys) + margen
    svg.setAttribute('viewBox', '%.3f %.3f %.3f %.3f' % (x0, y0, x1 - x0, y1 - y0))
    svg.setAttribute('width', '%.3fmm' % (x1 - x0)); svg.setAttribute('height', '%.3fmm' % (y1 - y0))
    st = dom.createElement('style'); st.appendChild(dom.createCDATASection(ESTILO))
    defs = dom.getElementsByTagName('defs')
    (defs[0] if defs else svg).appendChild(st)
    open(dst, 'w', encoding='utf-8').write(dom.toxml())
    return x1 - x0, y1 - y0
if __name__ == '__main__':
    print(postprocesar(sys.argv[1], sys.argv[2]))
