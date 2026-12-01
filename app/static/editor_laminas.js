// Editor de láminas (pestaña 10): la hoja A1 a escala real con sus vistas, para moverlas, cambiar su escala y ver si caben.
// Coordenadas en mm de papel (0..841 × 0..594), las mismas con que el servidor arma el PDF.

const SVGNS = "http://www.w3.org/2000/svg";
const ESCALAS = [1, 2, 5, 10, 20, 25, 50, 75, 100, 125, 150, 200, 250, 300, 400, 500];
const sv = (tag, at = {}) => { const e = document.createElementNS(SVGNS, tag); for (const [k, v] of Object.entries(at)) e.setAttribute(k, v); return e; };

let E = null;            // estado del editor abierto

/** Abre el editor de la lámina i. ctx: { i, cfg(), guardar(), api, P, h, toast, generar(i), alCerrar() } */
export async function abrir(ctx) {
  cerrar(false);
  const raiz = document.getElementById("pifc-editor");
  E = { ...ctx, raiz, sel: null, datos: null, vb: null, tPoll: null, previas: {}, version: Date.now() };
  raiz.classList.remove("oculto");
  document.body.classList.add("sin-scroll");
  armarInterfaz();
  await recargar(true);
  await E.api("POST", E.P(`/ifc/lamina/${E.i}/preparar`)).catch(() => {});
  seguir();
}

export function cerrar(avisar = true) {
  if (!E) return;
  clearTimeout(E.tPoll);
  E.raiz.classList.add("oculto");
  E.raiz.replaceChildren();
  document.body.classList.remove("sin-scroll");
  document.removeEventListener("keydown", teclado);
  const cb = E.alCerrar;
  E = null;
  if (avisar && cb) cb();
}

const lam = () => E.cfg().laminas[E.i];

// ------------------------------------------------------------------ interfaz
function armarInterfaz() {
  const { h } = E;
  const la = lam();
  E.svg = sv("svg", { class: "ev-lienzo", viewBox: "0 0 841 594" });
  E.capaFondo = sv("g"); E.capaVistas = sv("g"); E.capaAvisos = sv("g");
  E.svg.append(sv("rect", { x: -2000, y: -2000, width: 5000, height: 5000, class: "ev-mesa" }), E.capaFondo, E.capaVistas, E.capaAvisos);
  E.lista = h("div", { class: "ev-lista" });
  E.props = h("div", { class: "ev-props" });
  E.indic = h("span", { class: "ev-indic" });
  E.estadoTxt = h("span", { class: "ev-estado tenue" });
  E.raiz.replaceChildren(
    h("div", { class: "ev-barra" },
      h("strong", {}, `Editor de lámina ${la.numero || E.i + 1} · ${la.titulo || ""}`), E.indic, E.estadoTxt,
      h("span", { class: "ev-acciones" },
        h("button", { class: "sec", title: "Vuelve a acomodar todas las vistas automáticamente", onclick: () => intentarE(acomodoAuto) }, "Acomodo automático"),
        h("button", { class: "sec", title: "Ver la hoja completa (tecla F)", onclick: () => encuadrar() }, "Ver hoja completa"),
        h("button", { class: "pri", onclick: () => intentarE(async () => { await E.guardar(); E.generar(E.i); E.toast("Generando la lámina…"); }) }, "▶ Generar PDF de esta lámina"),
        h("button", { class: "sec", onclick: () => cerrar(true) }, "✕ Cerrar"))),
    h("div", { class: "ev-cuerpo" },
      h("div", { class: "ev-izq" }, h("div", { class: "ev-tit" }, "Vistas de la lámina"), E.lista,
        h("p", { class: "tenue" }, "Arrastra las vistas sobre la hoja. Rueda: zoom; arrastrar el fondo: mover la hoja; flechas: mover la vista elegida 1 mm (Mayús: 10 mm); doble clic: abrir la vista a tamaño real.")),
      h("div", { class: "ev-centro" }, E.svg),
      h("div", { class: "ev-der" }, h("div", { class: "ev-tit" }, "Propiedades"), E.props)));
  E.vb = [0, 0, 841, 594];
  eventosLienzo();
  document.addEventListener("keydown", teclado);
  requestAnimationFrame(() => encuadrar());
}

async function intentarE(fn) { try { return await fn(); } catch (e) { E?.toast(e.message, true); } }

async function recargar(fondo = false) {
  E.datos = await E.api("GET", E.P(`/ifc/lamina/${E.i}/editor`));
  if (fondo) {
    E.capaFondo.replaceChildren(sv("image", { href: E.P(`/ifc/lamina/${E.i}/fondo.svg`) + `?t=${Date.now()}`, x: 0, y: 0, width: 841, height: 594 }));
    const u = E.datos.hoja.util;
    E.capaFondo.append(sv("rect", { x: u[0], y: u[1], width: u[2] - u[0], height: u[3] - u[1], class: "ev-util" }));
  }
  pintar();
}

// tamaño y posición vigentes de cada vista (la previa local manda mientras el servidor redibuja)
function geo(v) {
  const p = E.previas[v.k];
  if (p) return p;
  return { x: v.x ?? E.datos.hoja.util[0], y: v.y ?? E.datos.hoja.util[1], w: v.ancho_mm ?? 60, h: v.alto_mm ?? 40, pendiente: !v.listo };
}

function pintar() {
  const { h } = E;
  const d = E.datos;
  E.capaVistas.replaceChildren();
  for (const v of d.vistas) {
    const g = geo(v);
    const grupo = sv("g", { class: "ev-vista" + (E.sel === v.k ? " sel" : "") + (g.pendiente ? " pendiente" : ""), transform: `translate(${g.x} ${g.y})` });
    grupo.dataset.k = v.k;
    if (v.listo) {
      const esc = g.escalaVieja || v.escala;          // durante el redibujo se muestra la versión anterior, estirada
      grupo.append(sv("image", { href: E.P(`/ifc/lamina/${E.i}/vista/${v.k}.svg`) + `?escala=${esc}&v=${E.version}`, width: g.w, height: g.h,
        preserveAspectRatio: "none", class: g.pendiente ? "ev-img-previa" : "" }));
    }
    grupo.append(sv("rect", { width: g.w, height: g.h, class: "ev-borde" }));
    if (g.pendiente) {
      const t = sv("text", { x: g.w / 2, y: g.h / 2, class: "ev-pend" }); t.textContent = v.listo ? "redibujando…" : "dibujando…";
      grupo.append(t);
    }
    E.capaVistas.append(grupo);
  }
  revisar();
  // lista de vistas
  E.lista.replaceChildren(...d.vistas.map(v => h("div", { class: "ev-item" + (E.sel === v.k ? " sel" : "") + (v.aviso ? " aviso" : ""),
      onclick: () => elegir(v.k) },
    h("span", { class: "ev-num" }, String(v.k + 1)),
    h("span", { class: "ev-nom" }, v.nombre),
    h("span", { class: "ev-esc" }, v.sin_escala ? "S/E" : `1:${v.escala}`),
    !v.listo || E.previas[v.k] ? h("span", { class: "ev-mini tenue" }, "…") : null)));
  propiedades();
}

// ------------------------------------------------------------------ avisos y ocupación
function rectV(v) { const g = geo(v); return [g.x, g.y, g.x + g.w, g.y + g.h]; }
const cruza = (a, b, tol = 0.5) => a[0] + tol < b[2] && b[0] + tol < a[2] && a[1] + tol < b[3] && b[1] + tol < a[3];
function revisar() {
  const d = E.datos, u = d.hoja.util;
  E.capaAvisos.replaceChildren();
  let area = 0, avisos = 0;
  for (const v of d.vistas) {
    const r = rectV(v), m = [];
    if (r[0] < u[0] - 0.5 || r[1] < u[1] - 0.5 || r[2] > u[2] + 0.5 || r[3] > u[3] + 0.5) m.push("se sale de la zona útil");
    if (cruza(r, d.hoja.rotulo)) m.push("tapa el rótulo");
    if (d.hoja.notas.some(n => cruza(r, n))) m.push("tapa las notas");
    const otras = d.vistas.filter(o => o.k !== v.k && cruza(r, rectV(o))).map(o => o.k + 1);
    if (otras.length) m.push(`se superpone con la vista ${otras.join(", ")}`);
    v.aviso = m.join("; ");
    if (m.length) {
      avisos++;
      E.capaAvisos.append(sv("rect", { x: r[0], y: r[1], width: r[2] - r[0], height: r[3] - r[1], class: "ev-alerta" }));
    }
    area += Math.max(0, Math.min(r[2], u[2]) - Math.max(r[0], u[0])) * Math.max(0, Math.min(r[3], u[3]) - Math.max(r[1], u[1]));
  }
  const pct = Math.round(100 * area / ((u[2] - u[0]) * (u[3] - u[1])));
  E.indic.replaceChildren(`Ocupación ${pct} %`, avisos ? E.h("span", { class: "ev-mal" }, ` · ${avisos} aviso${avisos > 1 ? "s" : ""}`) : E.h("span", { class: "ev-bien" }, " · todo cabe"));
}

// ------------------------------------------------------------------ propiedades de la vista elegida
function elegir(k) { E.sel = k; pintar(); }

function propiedades() {
  const { h } = E;
  const v = E.datos.vistas.find(x => x.k === E.sel);
  if (!v) { E.props.replaceChildren(h("p", { class: "tenue" }, "Elige una vista en la hoja o en la lista.")); return; }
  const g = geo(v), u = E.datos.hoja.util;
  const opciones = [...new Set([...ESCALAS, v.escala])].sort((a, b) => a - b);
  // escala más grande con la que la vista cabe sola en la zona útil
  let sugerida = null;
  if (v.listo && !E.previas[v.k]) {
    for (const s of opciones) {
      const f = v.escala / s;
      if (g.w * f <= u[2] - u[0] && g.h * f <= u[3] - u[1]) { sugerida = s; break; }
    }
  }
  const num = (et, val, fn) => h("label", {}, et, h("input", { type: "number", step: "1", value: Math.round(val * 10) / 10,
    onchange: ev => fn(+ev.target.value) }));
  E.props.replaceChildren(...[
    h("div", { class: "ev-pnom" }, `${v.k + 1}. ${v.nombre}`),
    h("label", {}, "Escala 1:", h("select", { onchange: ev => intentarE(() => cambiarEscala(v, +ev.target.value)) },
      ...opciones.map(s => h("option", { value: s, selected: s === v.escala }, String(s))))),
    v.sin_escala ? h("p", { class: "tenue" }, "Vista 3D: en la lámina va «sin escala», pero la escala define su tamaño.") : null,
    h("div", { class: "ev-fila" }, num("X (mm)", g.x, x => mover(v, x, g.y)), num("Y (mm)", g.y, y => mover(v, g.x, y))),
    h("p", { class: "tenue" }, `Tamaño en el papel: ${g.w.toFixed(0)} × ${g.h.toFixed(0)} mm`),
    sugerida ? h("p", { class: "tenue" }, `Sola en la hoja cabe hasta 1:${sugerida}.`) : null,
    v.aviso ? h("p", { class: "ev-mal" }, "⚠ " + v.aviso) : (v.listo ? h("p", { class: "ev-bien" }, "✓ Cabe sin tocar nada") : null),
    h("div", { class: "ev-fila" },
      h("button", { class: "sec", onclick: () => window.open(E.P(`/ifc/lamina/${E.i}/vista/${v.k}.svg?escala=${v.escala}`), "_blank") }, "Ver a tamaño real"),
      h("button", { class: "sec", onclick: () => intentarE(() => centrar(v)) }, "Llevar a un espacio libre"))].filter(Boolean));
}

// ------------------------------------------------------------------ cambios (se guardan en la configuración)
async function fijarTodas() {
  // al primer cambio se fijan las posiciones de todas las vistas dibujadas tal como se ven
  for (const v of E.datos.vistas) {
    const cv = lam().vistas[v.k];
    if (!cv.pos && v.x != null) cv.pos = { x: +v.x.toFixed(1), y: +v.y.toFixed(1) };
  }
}

async function mover(v, x, y, guardar = true) {
  const g = geo(v);
  x = Math.round(x * 2) / 2; y = Math.round(y * 2) / 2;
  if (E.previas[v.k]) Object.assign(E.previas[v.k], { x, y });
  v.x = x; v.y = y;
  await fijarTodas();
  lam().vistas[v.k].pos = { x, y };
  pintar();
  if (guardar) await E.guardar();
  return g;
}

async function cambiarEscala(v, s) {
  if (s === v.escala) return;
  const g = geo(v), f = v.escala / s;
  await fijarTodas();
  // previa inmediata (la imagen estirada) mientras el servidor la redibuja con textos del tamaño correcto
  E.previas[v.k] = { x: g.x, y: g.y, w: g.w * f, h: g.h * f, pendiente: true, escalaVieja: E.previas[v.k]?.escalaVieja || v.escala };
  lam().vistas[v.k].escala = s;
  lam().vistas[v.k].pos = { x: g.x, y: g.y };
  v.escala = s;
  pintar();
  await E.guardar();
  await E.api("POST", E.P(`/ifc/lamina/${E.i}/preparar`));
  seguir();
}

async function centrar(v) {
  const g = geo(v), u = E.datos.hoja.util;
  // primer hueco libre (barrido cada 5 mm), sin contar la propia vista
  const otras = E.datos.vistas.filter(o => o.k !== v.k).map(rectV).concat(E.datos.hoja.notas);
  for (let y = u[1]; y + g.h <= u[3]; y += 5)
    for (let x = u[0]; x + g.w <= u[2]; x += 5)
      if (!otras.some(o => cruza([x - 4, y - 4, x + g.w + 4, y + g.h + 4], o)) && !cruza([x, y, x + g.w, y + g.h], E.datos.hoja.rotulo))
        return mover(v, x, y);
  E.toast("No hay un hueco donde quepa a esta escala: prueba una escala menor", true);
}

async function acomodoAuto() {
  if (!confirm("¿Acomodar todas las vistas automáticamente? Se pierden las posiciones elegidas a mano.")) return;
  for (const cv of lam().vistas) delete cv.pos;
  E.previas = {};
  await E.guardar();
  await recargar();
}

// ------------------------------------------------------------------ seguimiento del redibujo en el servidor
function seguir() {
  clearTimeout(E?.tPoll);
  const paso = async () => {
    if (!E) return;
    const a = (await E.api("GET", E.P(`/ifc/lamina/${E.i}/editor`)).catch(() => null)) || E.datos;
    const av = a.avance;
    E.estadoTxt.textContent = av && !av.listo ? `${av.etapa}…` : (av?.error ? `Error: ${av.error}` : "");
    if (av && av.listo === false) { E.tPoll = setTimeout(paso, 1500); return; }
    E.previas = {};
    E.version = Date.now();
    E.datos = a;
    pintar();
  };
  E.tPoll = setTimeout(paso, 800);
}

// ------------------------------------------------------------------ zoom, desplazamiento y arrastre
function aPapel(ev) {
  const p = E.svg.createSVGPoint(); p.x = ev.clientX; p.y = ev.clientY;
  return p.matrixTransform(E.svg.getScreenCTM().inverse());
}
function ponerVB() { E.svg.setAttribute("viewBox", E.vb.map(x => x.toFixed(2)).join(" ")); }
function encuadrar() {
  if (!E) return;
  const r = E.svg.getBoundingClientRect(), m = 12;
  const k = Math.max((841 + 2 * m) / (r.width || 1), (594 + 2 * m) / (r.height || 1));
  const w = r.width * k, hh = r.height * k;
  E.vb = [(841 - w) / 2, (594 - hh) / 2, w, hh];
  ponerVB();
}

function eventosLienzo() {
  const svg = E.svg;
  new ResizeObserver(() => { if (E) encuadrar(); }).observe(svg);
  svg.addEventListener("wheel", ev => {
    ev.preventDefault();
    const p = aPapel(ev), f = ev.deltaY > 0 ? 1.15 : 1 / 1.15;
    const [x, y, w, hh] = E.vb;
    if (w * f < 20 || w * f > 4000) return;
    E.vb = [p.x - (p.x - x) * f, p.y - (p.y - y) * f, w * f, hh * f];
    ponerVB();
  }, { passive: false });
  let arr = null;
  svg.addEventListener("pointerdown", ev => {
    const g = ev.target.closest(".ev-vista");
    const p = aPapel(ev);
    if (g) {
      const v = E.datos.vistas.find(x => x.k === +g.dataset.k);
      E.sel = v.k;
      const q = geo(v);
      arr = { tipo: "vista", v, dx: p.x - q.x, dy: p.y - q.y, g, movio: false };
      pintarSel();
    } else arr = { tipo: "pan", x0: ev.clientX, y0: ev.clientY, vb0: [...E.vb] };
    svg.setPointerCapture(ev.pointerId);
  });
  svg.addEventListener("pointermove", ev => {
    if (!arr) return;
    if (arr.tipo === "pan") {
      const r = svg.getBoundingClientRect(), k = E.vb[2] / r.width;
      E.vb = [arr.vb0[0] - (ev.clientX - arr.x0) * k, arr.vb0[1] - (ev.clientY - arr.y0) * k, arr.vb0[2], arr.vb0[3]];
      ponerVB();
      return;
    }
    const p = aPapel(ev);
    const x = Math.round((p.x - arr.dx) * 2) / 2, y = Math.round((p.y - arr.dy) * 2) / 2;
    arr.movio = true;
    arr.v.x = x; arr.v.y = y;
    if (E.previas[arr.v.k]) Object.assign(E.previas[arr.v.k], { x, y });
    arr.g.setAttribute("transform", `translate(${x} ${y})`);
    revisar();
  });
  const soltar = ev => {
    if (!arr) return;
    const a = arr; arr = null;
    try { svg.releasePointerCapture(ev.pointerId); } catch {}
    if (a.tipo === "vista") {
      if (a.movio) intentarE(() => mover(a.v, a.v.x, a.v.y));
      else pintar();
    }
  };
  svg.addEventListener("pointerup", soltar);
  svg.addEventListener("pointercancel", soltar);
  svg.addEventListener("dblclick", ev => {
    const g = ev.target.closest(".ev-vista");
    if (g) window.open(E.P(`/ifc/lamina/${E.i}/vista/${g.dataset.k}.svg`), "_blank");
  });
}

function pintarSel() {
  for (const g of E.capaVistas.children) g.classList.toggle("sel", +g.dataset.k === E.sel);
  propiedades();
  for (const it of E.lista.children) it.classList.toggle("sel", [...E.lista.children].indexOf(it) === E.sel);
}

function teclado(ev) {
  if (!E || ["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement?.tagName)) return;
  if (ev.key === "Escape") { cerrar(true); return; }
  if (ev.key === "f" || ev.key === "F") { encuadrar(); return; }
  const v = E.datos?.vistas.find(x => x.k === E.sel);
  if (!v) return;
  const p = ev.shiftKey ? 10 : 1, g = geo(v);
  const d = { ArrowLeft: [-p, 0], ArrowRight: [p, 0], ArrowUp: [0, -p], ArrowDown: [0, p] }[ev.key];
  if (!d) return;
  ev.preventDefault();
  intentarE(() => mover(v, g.x + d[0], g.y + d[1]));
}
