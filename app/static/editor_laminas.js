// Editor de láminas (pestaña «Planos IFC»): la hoja A1 a escala real con sus vistas, para moverlas, recortarlas, cambiar su escala,
// alinearlas y agregar vistas desde el navegador de proyecto. Coordenadas en mm de papel (0..841 × 0..594), las mismas
// con que el servidor arma el PDF.

const SVGNS = "http://www.w3.org/2000/svg";
const ESCALAS = [1, 2, 5, 10, 20, 25, 50, 75, 100, 125, 150, 200, 250, 300, 400, 500];
const ESC_PRINCIPAL = [50, 75, 100, 125, 150, 200, 250, 300];
const ESC_DETALLE = [5, 10, 20, 25];
const ESC_3D = [100, 125, 150, 200, 250, 300];
const SEPARACION = 8;                                     // mm libres entre vistas al acomodar
const sv = (tag, at = {}) => { const e = document.createElementNS(SVGNS, tag); for (const [k, v] of Object.entries(at)) e.setAttribute(k, v); return e; };

let E = null;            // estado del editor abierto

/** Abre el editor de la lámina i. ctx: { i, cfg(), info(), armaduras(), guardar(), api, P, h, toast, generar(i), alCerrar() } */
export async function abrir(ctx) {
  cerrar(false);
  const raiz = document.getElementById("pifc-editor");
  E = { ...ctx, raiz, sel: null, datos: null, vb: null, tPoll: null, previas: {}, version: Date.now(), reacomodar: null,
    panel: (ctx.cfg().laminas[ctx.i]?.vistas || []).length ? "lamina" : "nav" };
  raiz.classList.remove("oculto");
  document.body.classList.add("sin-scroll");
  armarInterfaz();
  await recargar(true);
  await preparar();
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
async function intentarE(fn) { try { return await fn(); } catch (e) { E?.toast(e.message, true); } }
async function preparar() { await E.api("POST", E.P(`/ifc/lamina/${E.i}/preparar`)).catch(() => {}); seguir(); }

// ------------------------------------------------------------------ interfaz
function armarInterfaz() {
  const { h } = E;
  const la = lam();
  E.svg = sv("svg", { class: "ev-lienzo", viewBox: "0 0 841 594" });
  E.capaFondo = sv("g"); E.capaVistas = sv("g"); E.capaAvisos = sv("g"); E.capaGuias = sv("g"); E.capaRecorte = sv("g");
  E.svg.append(sv("rect", { x: -2000, y: -2000, width: 5000, height: 5000, class: "ev-mesa" }), E.capaFondo, E.capaVistas,
    E.capaAvisos, E.capaGuias, E.capaRecorte);
  E.izq = h("div", { class: "ev-izq" });
  E.props = h("div", { class: "ev-props" });
  E.indic = h("span", { class: "ev-indic" });
  E.estadoTxt = h("span", { class: "ev-estado tenue" });
  E.raiz.replaceChildren(
    h("div", { class: "ev-barra" },
      h("strong", {}, `Editor de lámina ${la.numero || E.i + 1} · ${la.titulo || ""}`), E.indic, E.estadoTxt,
      h("span", { class: "ev-acciones" },
        h("button", { class: "pri", title: "Elige las escalas normalizadas más grandes con que caben todas las vistas y las acomoda",
          onclick: () => intentarE(optimizar) }, "✦ Optimizar lámina"),
        h("button", { class: "sec", title: "Vuelve a acomodar las vistas (sin cambiar escalas)", onclick: () => intentarE(acomodoAuto) }, "Acomodo automático"),
        h("button", { class: "sec", title: "Ver la hoja completa (tecla F)", onclick: () => encuadrar() }, "Ver hoja completa"),
        h("button", { class: "sec", onclick: () => intentarE(async () => { await E.guardar(); E.generar(E.i); E.toast("Generando la lámina…"); }) }, "▶ Generar PDF"),
        h("button", { class: "sec", onclick: () => cerrar(true) }, "✕ Cerrar"))),
    h("div", { class: "ev-cuerpo" }, E.izq,
      h("div", { class: "ev-centro" }, E.svg),
      h("div", { class: "ev-der" }, h("div", { class: "ev-tit" }, "Propiedades"), E.props)));
  E.vb = [0, 0, 841, 594];
  eventosLienzo();
  document.addEventListener("keydown", teclado);
  requestAnimationFrame(() => encuadrar());
}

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
// región del modelo visible dentro de la caja de la vista (coordenadas de la vista)
function regionModelo(v) {
  const g = geo(v);
  if (!v.bloque || E.previas[v.k]) return null;
  const b = v.bloque;
  const r = [Math.max(0, b[0]), Math.max(0, b[1]), Math.min(g.w, b[2]), Math.min(g.h, b[3])];
  return r[2] - r[0] > 1 && r[3] - r[1] > 1 ? r : null;
}

function pintar() {
  const d = E.datos;
  E.capaVistas.replaceChildren();
  for (const v of d.vistas) {
    const g = geo(v);
    const grupo = sv("g", { class: "ev-vista" + (E.sel === v.k ? " sel" : "") + (g.pendiente ? " pendiente" : ""), transform: `translate(${g.x} ${g.y})` });
    grupo.dataset.k = v.k;
    if (v.listo) {
      const esc = g.escalaVieja || v.escala;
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
  pintarRecorte();
  panelIzq();
  propiedades();
}

// ------------------------------------------------------------------ panel izquierdo: vistas de la lámina / navegador
function panelIzq() {
  const { h } = E;
  const pest = (id, txt) => h("button", { class: "ev-pest" + (E.panel === id ? " activa" : ""), onclick: () => { E.panel = id; panelIzq(); } }, txt);
  const cuerpo = E.panel === "lamina" ? listaLamina() : navegador();
  E.izq.replaceChildren(h("div", { class: "ev-pests" }, pest("lamina", `En la lámina (${E.datos?.vistas?.length ?? 0})`),
    pest("nav", "+ Agregar vistas")), cuerpo);
}

function listaLamina() {
  const { h } = E;
  return h("div", {},
    ...E.datos.vistas.map(v => h("div", { class: "ev-item" + (E.sel === v.k ? " sel" : "") + (v.aviso ? " aviso" : ""), onclick: () => elegir(v.k) },
      h("span", { class: "ev-num" }, String(v.k + 1)),
      h("span", { class: "ev-nom" }, v.nombre, v.en_otras?.length ? h("span", { class: "ev-mini tenue" }, ` · también en ${v.en_otras.join(", ")}`) : null),
      h("span", { class: "ev-esc" }, v.sin_escala ? "S/E" : `1:${v.escala}`),
      h("button", { class: "ev-x", title: "Quitar la vista de la lámina (tecla Supr)", onclick: ev => { ev.stopPropagation(); intentarE(() => quitar(v)); } }, "✕"))),
    E.datos.vistas.length ? null : h("p", { class: "tenue" }, "Sin vistas: agrégalas en «+ Agregar vistas»."),
    h("p", { class: "tenue" }, "Arrastra las vistas sobre la hoja (Alt: sin ajuste a guías). Rueda: zoom; arrastrar el fondo: mover la hoja; " +
      "flechas: mover 1 mm (Mayús: 10 mm); doble clic: ver a tamaño real. Con la vista elegida, las manijas naranjas recortan la región del modelo."));
}

// vistas posibles del modelo, agrupadas por estructura (como el navegador de proyecto de Revit)
function catalogo() {
  const inf = E.info() || {}, out = [];
  const zonas = inf.zonas || [];
  const dentro = (e, z) => {
    const xs = [e.a[0], e.b[0]], ys = [e.a[1], e.b[1]];
    return Math.max(...xs) >= z.x0 - 1 && Math.min(...xs) <= z.x1 + 1 && Math.max(...ys) >= z.y0 - 1 && Math.min(...ys) <= z.y1 + 1;
  };
  const dir = { S: "SUR", N: "NORTE", E: "ESTE", O: "OESTE" };
  for (const z of zonas) {
    const zn = z.nombre, g = { titulo: zn, grupos: [] };
    g.grupos.push(["Plantas", (inf.niveles || []).map(n => ({ tipo: "planta", zona: zn, nivel: n.nombre, nombre: `PLANTA ${n.nombre} ${zn}`, escala: 100 }))]);
    g.grupos.push(["Elevaciones", ["S", "E", "N", "O"].map(d => ({ tipo: "elevacion", zona: zn, direccion: d, nombre: `ELEVACIÓN ${dir[d]} ${zn}`, escala: 100 }))]);
    const tags = [...new Set((inf.ejes || []).filter(e => dentro(e, z)).map(e => e.tag))];
    g.grupos.push(["Cortes por eje", tags.map(t => ({ tipo: "corte", zona: zn, eje: t, nombre: `CORTE EJE ${t} ${zn}`, escala: 100 }))]);
    const esq = { SO: "SUROESTE", SE: "SURESTE", NE: "NORESTE", NO: "NOROESTE" };
    g.grupos.push(["Vistas 3D", Object.entries(esq).map(([d, t]) => ({ tipo: "3d", zona: zn, ...(d === "SO" ? {} : { direccion: d }),
      nombre: d === "SO" ? `VISTA 3D ${zn}` : `VISTA 3D ${t} ${zn}`, escala: 200 }))]);
    const cams = (inf.camaras || []).filter(c => (c.nombre || "").endsWith(zn));
    if (cams.length) g.grupos.push(["Cámaras de Bonsai", cams.map(c => ({ tipo: "bonsai", camara: c.nombre, nombre: c.nombre,
      escala: +String(c.escala || "1:100").split(":").pop() || 100 }))]);
    const det = (inf.detalle || []).filter(d => d.zona === zn);
    if (det.length) g.grupos.push(["Detalles", det.flatMap(d => [
      { tipo: "detalle_seccion", elemento: d.guid, nombre: `DETALLE ${d.nombre} (SECCIÓN)`.toUpperCase(), escala: 10 },
      { tipo: "detalle_planta", elemento: d.guid, nombre: `DETALLE ${d.nombre} (PLANTA)`.toUpperCase(), escala: 10 }])]);
    out.push(g);
  }
  const arm = E.armaduras() || [];
  if (arm.length) out.push({ titulo: "Armaduras de fundación (pestaña «Fundaciones»)", grupos: [["Secciones", arm.map(a => ({ tipo: "armadura",
    fuente: a.fuente, elemento: a.elemento, nombre: `DETALLE ARMADURAS ${a.nombre.split(" · ").pop()}`.toUpperCase(), escala: 10 }))]] });
  return out;
}

function navegador() {
  const { h } = E;
  const cfg = E.cfg(), fuera = ["escala", "pos", "recorte", "opciones", "nombre"];
  const clave = v => JSON.stringify(Object.fromEntries(Object.entries(v).filter(([k]) => !fuera.includes(k)).sort()));
  const usadas = new Map();
  (cfg.laminas || []).forEach((la, j) => (la.vistas || []).forEach(v => { const k = clave(v); if (!usadas.has(k)) usadas.set(k, []); usadas.get(k).push(j); }));
  const cat = catalogo();
  if (!cat.length) return h("p", { class: "tenue" }, "Sube un IFC para ver sus vistas.");
  return h("div", { class: "ev-nav" },
    aMedida(),
    h("p", { class: "tenue" }, "O elige una vista ya armada: arrástrala a la hoja o usa «+». ✓: ya está en esta lámina."),
    ...cat.map((z, zi) => h("details", { open: zi === 0 || null }, h("summary", {}, z.titulo),
      ...z.grupos.filter(([, vs]) => vs.length).map(([t, vs]) => h("details", { class: "ev-sub" }, h("summary", {}, `${t} (${vs.length})`),
        ...vs.map(v => {
          const en = usadas.get(clave(v)) || [];
          const aqui = en.includes(E.i), otras = en.filter(j => j !== E.i).map(j => cfg.laminas[j].numero || j + 1);
          const it = h("div", { class: "ev-navit", draggable: "true", title: "Arrastra a la hoja" },
            h("span", { class: "ev-nom" }, (aqui ? "✓ " : "") + v.nombre, otras.length ? h("span", { class: "ev-mini tenue" }, ` · en ${otras.join(", ")}`) : null),
            h("button", { class: "ev-mas", title: "Agregar en un espacio libre", onclick: () => intentarE(() => agregar(v)) }, "+"));
          it.addEventListener("dragstart", ev => { ev.dataTransfer.setData("application/x-vista", JSON.stringify(v)); ev.dataTransfer.effectAllowed = "copy"; });
          return it;
        }))))));
}

// ------------------------------------------------------------------ parámetros de una vista (agregar a medida y editar)
const DIRS_ELEV = [["S", "Sur (mirando al norte)"], ["N", "Norte (mirando al sur)"], ["E", "Este (mirando al oeste)"], ["O", "Oeste (mirando al este)"]];
const DIRS_3D = [["SO", "suroeste"], ["SE", "sureste"], ["NE", "noreste"], ["NO", "noroeste"]];
const TIPOS = [["planta", "Planta de nivel"], ["elevacion", "Elevación"], ["corte", "Corte por eje (pórtico)"], ["3d", "Vista 3D"],
  ["detalle_planta", "Detalle en planta"], ["detalle_seccion", "Detalle en sección"], ["armadura", "Armaduras de fundación"], ["bonsai", "Cámara de Bonsai"]];

// campos de los parámetros de la vista v (se modifican en v); cambio() tras cada cambio
function camposVista(v, cambio) {
  const { h } = E;
  const inf = E.info() || {};
  const sel = (et, k, ops, def) => h("label", {}, et, h("select", { onchange: ev => { v[k] = ev.target.value; cambio(k); } },
    ...ops.map(([x, t]) => h("option", { value: x, selected: String(v[k] ?? def ?? "") === String(x) }, t))));
  const num = (et, k, ph) => h("label", {}, et, h("input", { type: "number", step: "any", style: "width:70px", placeholder: ph, value: v[k] ?? "",
    onchange: ev => { if (ev.target.value === "") delete v[k]; else v[k] = +ev.target.value; cambio(k); } }));
  const zonas = (inf.zonas || []).map(z => [z.nombre, z.nombre]);
  const c = [];
  if (["planta", "elevacion", "corte", "3d"].includes(v.tipo) && zonas.length) c.push(sel("Estructura", "zona", zonas, zonas[0][0]));
  if (v.tipo === "planta") {
    c.push(sel("Nivel", "nivel", (inf.niveles || []).map(n => [n.nombre, `${n.nombre} (${n.z >= 0 ? "+" : ""}${n.z.toFixed(2)})`])));
    c.push(num("Corte sobre el nivel (m)", "corte", "1.0"), num("Profundidad visible (m)", "profundidad", "hasta abajo"));
  }
  if (v.tipo === "elevacion") c.push(sel("Lado", "direccion", DIRS_ELEV, "S"));
  if (v.tipo === "corte") {
    const tags = [...new Set((inf.ejes || []).map(x => x.tag))];
    c.push(sel("Eje", "eje", tags.map(t => [t, t])), sel("Sentido", "sentido", [["+", "normal"], ["-", "invertido"]], "+"),
      num("Profundidad visible (m)", "profundidad", "3.0"));
  }
  if (v.tipo === "3d") {
    const libre = v.azimut != null && v.elevacion != null;
    c.push(h("label", {}, "Desde", h("select", { onchange: ev => {
      if (ev.target.value === "libre") return;
      v.direccion = ev.target.value; delete v.azimut; delete v.elevacion; cambio("direccion"); } },
      ...(libre ? [h("option", { value: "libre", selected: true }, `girada (${(+v.azimut).toFixed(0)}°, ${(+v.elevacion).toFixed(0)}°)`)] : []),
      ...DIRS_3D.map(([x, t]) => h("option", { value: x, selected: !libre && (v.direccion || "SO") === x }, t)))));
  }
  if (v.tipo.startsWith("detalle")) {
    c.push(sel("Elemento", "elemento", (inf.detalle || []).map(d => [d.guid,
      `${d.zona ? d.zona + " · " : ""}${d.clase.replace("Ifc", "")}: ${d.nombre}`])));
    c.push(num("Margen (m)", "margen", "0.25"));
    if (v.tipo === "detalle_seccion") c.push(sel("Corte paralelo a", "direccion", [["X", "X"], ["Y", "Y"]], "X"));
  }
  if (v.tipo === "armadura") c.push((E.armaduras() || []).length ? sel("Sección", "fuente", E.armaduras().map(a => [a.fuente, a.nombre]))
    : h("p", { class: "tenue" }, "No hay fundaciones analizadas."));
  if (v.tipo === "bonsai") c.push(sel("Cámara", "camara", (inf.camaras || []).map(k => [k.nombre, k.nombre])));
  if (["planta", "elevacion", "corte", "3d"].includes(v.tipo)) c.push(num("Margen alrededor (m)", "margen", "2.0"));
  return c;
}

// completa los valores por defecto de los selects (los que se ven elegidos) y el nombre automático
function completarVista(v) {
  const inf = E.info() || {};
  const z0 = (inf.zonas || [])[0]?.nombre;
  if (["planta", "elevacion", "corte", "3d"].includes(v.tipo) && !v.zona && z0) v.zona = z0;
  if (v.tipo === "planta" && !v.nivel) v.nivel = (inf.niveles || [])[0]?.nombre;
  if (v.tipo === "elevacion" && !v.direccion) v.direccion = "S";
  if (v.tipo === "corte" && !v.eje) v.eje = (inf.ejes || [])[0]?.tag;
  if (v.tipo.startsWith("detalle") && !v.elemento) v.elemento = (inf.detalle || [])[0]?.guid;
  if (v.tipo === "armadura" && !v.fuente) { const a = (E.armaduras() || [])[0]; if (a) { v.fuente = a.fuente; v.elemento = a.elemento; } }
  if (v.tipo === "bonsai" && !v.camara) v.camara = (inf.camaras || [])[0]?.nombre;
  if (v.tipo === "armadura") { const a = (E.armaduras() || []).find(x => x.fuente === v.fuente); if (a) v.elemento = a.elemento; }
  if (!E.nuevaNombreFijo) v.nombre = nombreAuto(v);
  if (!E.nuevaEscalaFija) v.escala = v.tipo.startsWith("detalle") || v.tipo === "armadura" ? 10 : v.tipo === "3d" ? 200 : 100;
  return v;
}

// nombre automático de una vista según lo que muestra
function nombreAuto(v) {
  const inf = E.info() || {};
  const dir = { S: "SUR", N: "NORTE", E: "ESTE", O: "OESTE" }, esq = { SE: "SURESTE", NE: "NORESTE", NO: "NOROESTE" };
  const det = (inf.detalle || []).find(d => d.guid === v.elemento);
  const zn = v.zona ? ` ${v.zona}` : "";
  const auto = {
    planta: `PLANTA ${v.nivel || ""}${zn}`, elevacion: `ELEVACIÓN ${dir[v.direccion] || ""}${zn}`, corte: `CORTE EJE ${v.eje || ""}${zn}`,
    "3d": `VISTA 3D ${esq[v.direccion] ? esq[v.direccion] + " " : ""}${(v.zona || "").trim()}`,
    detalle_planta: `DETALLE ${det?.nombre || ""} (PLANTA)`, detalle_seccion: `DETALLE ${det?.nombre || ""} (SECCIÓN)`,
    armadura: `DETALLE ARMADURAS ${((E.armaduras() || []).find(a => a.fuente === v.fuente)?.nombre || "").split(" · ").pop()}`,
    bonsai: v.camara || "" }[v.tipo];
  return (auto || "").trim().toUpperCase();
}

// formulario «Vista a medida»: cualquier tipo con sus parámetros, directo a la hoja
function aMedida() {
  const { h } = E;
  const inf = E.info() || {};
  if (!E.nueva) { E.nueva = completarVista({ tipo: "planta" }); E.nuevaNombreFijo = false; E.nuevaEscalaFija = false; }
  const v = E.nueva;
  const tipos = TIPOS.filter(([t]) => t !== "bonsai" || (inf.camaras || []).length).filter(([t]) => t !== "armadura" || (E.armaduras() || []).length);
  const rehacer = () => { completarVista(v); panelIzq(); };
  const caja = h("details", { class: "ev-medida", open: true }, h("summary", {}, "Vista a medida"),
    h("div", { class: "ev-form" },
      h("label", {}, "Tipo", h("select", { onchange: ev => {
        E.nueva = completarVista({ tipo: ev.target.value }); E.nuevaNombreFijo = false; E.nuevaEscalaFija = false; panelIzq(); } },
        ...tipos.map(([t, txt]) => h("option", { value: t, selected: v.tipo === t }, txt)))),
      ...camposVista(v, rehacer),
      h("label", {}, "Nombre", h("input", { value: v.nombre || "", onchange: ev => { v.nombre = ev.target.value.trim(); E.nuevaNombreFijo = !!v.nombre; if (!v.nombre) rehacer(); } })),
      h("label", {}, "Escala 1:", h("select", { onchange: ev => { v.escala = +ev.target.value; E.nuevaEscalaFija = true; } },
        ...[...new Set([...ESCALAS, v.escala])].sort((a, b) => a - b).map(s => h("option", { value: s, selected: s === v.escala }, String(s))))),
      h("button", { class: "pri", title: "Se dibuja en un espacio libre de la hoja; luego puedes moverla, recortarla o cambiar su escala",
        onclick: () => intentarE(async () => {
          const nueva = Object.fromEntries(Object.entries(v).filter(([, x]) => x !== undefined && x !== ""));
          await agregar(nueva); E.nueva = null; E.panel = "lamina"; panelIzq(); }) }, "+ Agregar a la hoja")));
  return caja;
}

async function agregar(v, pos = null) {
  const vistas = lam().vistas = lam().vistas || [];
  await fijarTodas();
  const nueva = { ...v };
  if (pos) nueva.pos = { x: Math.round(pos.x), y: Math.round(pos.y) };
  vistas.push(nueva);
  await E.guardar();
  E.sel = vistas.length - 1;
  await recargar();
  await preparar();
  E.reacomodar = "nueva";                            // al terminar de dibujarse, si choca con algo, se lleva a un espacio libre
  E.toast(`Vista agregada: ${v.nombre}`);
}

async function quitar(v) {
  if (!confirm(`¿Quitar «${v.nombre}» de la lámina?`)) return;
  await fijarTodas();
  lam().vistas.splice(v.k, 1);
  E.previas = {};
  E.sel = null;
  await E.guardar();
  await recargar();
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
  const enNotas = d.hoja.notas.reduce((s, n) => s + (n[2] - n[0]) * (n[3] - n[1]), 0);   // las notas no son área para vistas
  const pct = Math.round(100 * area / ((u[2] - u[0]) * (u[3] - u[1]) - enNotas));
  E.indic.replaceChildren(`Ocupación ${pct} %`, avisos ? E.h("span", { class: "ev-mal" }, ` · ${avisos} aviso${avisos > 1 ? "s" : ""}`) : E.h("span", { class: "ev-bien" }, " · todo cabe"));
}

// ------------------------------------------------------------------ propiedades de la vista elegida
function elegir(k) { E.sel = k; pintar(); }

function escalaQueCabeSola(v) {
  const g = geo(v), u = E.datos.hoja.util, rm = regionModelo(v);
  for (const s of [...new Set([...ESCALAS, v.escala])].sort((a, b) => a - b)) {
    const t = tamanoA(v, s, g, rm);
    if (t.w <= u[2] - u[0] && t.h <= u[3] - u[1]) return s;
  }
  return null;
}

function propiedades() {
  const { h } = E;
  const v = E.datos.vistas.find(x => x.k === E.sel);
  if (!v) { E.props.replaceChildren(h("p", { class: "tenue" }, "Elige una vista en la hoja o en la lista.")); return; }
  const g = geo(v);
  const opciones = [...new Set([...ESCALAS, v.escala])].sort((a, b) => a - b);
  const sugerida = v.listo && !E.previas[v.k] ? escalaQueCabeSola(v) : null;
  const num = (et, val, fn) => h("label", {}, et, h("input", { type: "number", step: "1", value: Math.round(val * 10) / 10,
    onchange: ev => fn(+ev.target.value) }));
  const recortable = v.tipo !== "armadura" && v.bloque;
  E.props.replaceChildren(...[
    h("div", { class: "ev-pnom" }, `${v.k + 1}. ${v.nombre}`),
    h("label", {}, "Nombre", h("input", { value: v.nombre || "", style: "width:160px",
      onchange: ev => intentarE(() => renombrar(v, ev.target.value)) })),
    h("label", {}, "Escala 1:", h("select", { onchange: ev => intentarE(() => cambiarEscala(v, +ev.target.value)) },
      ...opciones.map(s => h("option", { value: s, selected: s === v.escala }, String(s))))),
    v.sin_escala ? h("p", { class: "tenue" }, "Vista 3D: en la lámina va «sin escala», pero la escala define su tamaño.") : null,
    h("div", { class: "ev-fila" }, num("X (mm)", g.x, x => mover(v, x, g.y)), num("Y (mm)", g.y, y => mover(v, g.x, y))),
    ...(() => {
      const cv = lam().vistas[v.k];
      if (!cv || cv.tipo === "armadura") return [];
      const auto = nombreAuto(cv), propio = (cv.nombre || "").trim().toUpperCase() !== auto;
      const cs = camposVista(cv, () => intentarE(async () => {
        if (!propio) { cv.nombre = nombreAuto(cv); v.nombre = cv.nombre; }       // el nombre automático sigue a la vista
        await redibujar(v); panelIzq(); propiedades();
      }));
      const girar = cv.tipo === "3d" ? h("button", { class: "pri", title: "Gira el modelo con el mouse y usa esa orientación en la lámina",
        onclick: () => intentarE(() => girar3d(v)) }, "⟳ Girar la vista 3D") : null;
      return cs.length ? [h("div", { class: "ev-sub-t" }, "Qué muestra la vista"), h("div", { class: "ev-form" }, ...cs, girar)] : [];
    })(),
    h("p", { class: "tenue" }, `Tamaño en el papel: ${g.w.toFixed(0)} × ${g.h.toFixed(0)} mm`),
    sugerida ? h("p", { class: "tenue" }, `Sola en la hoja cabe hasta 1:${sugerida}.`) : null,
    v.aviso ? h("p", { class: "ev-mal" }, "⚠ " + v.aviso) : (v.listo ? h("p", { class: "ev-bien" }, "✓ Cabe sin tocar nada") : null),
    recortable ? h("div", { class: "ev-sub-t" }, "Recorte de la vista") : null,
    recortable ? h("p", { class: "tenue" }, v.recorte ? "Recortada: arrastra las manijas naranjas para ajustar." :
      "Arrastra las manijas naranjas para dejar solo la parte del modelo que interesa.") : null,
    recortable && v.recorte ? h("button", { class: "sec", onclick: () => intentarE(() => fijarRecorte(v, null)) }, "Quitar recorte") : null,
    h("div", { class: "ev-fila" },
      h("button", { class: "sec", onclick: () => window.open(E.P(`/ifc/lamina/${E.i}/vista/${v.k}.svg?escala=${v.escala}`), "_blank") }, "Ver a tamaño real"),
      h("button", { class: "sec", onclick: () => intentarE(() => aEspacioLibre(v)) }, "Llevar a un espacio libre"),
      h("button", { class: "sec", onclick: () => intentarE(() => quitar(v)) }, "Quitar de la lámina"))].filter(Boolean));
}

// ------------------------------------------------------------------ cambios (se guardan en la configuración)
async function fijarTodas() {
  // al primer cambio se fijan las posiciones de todas las vistas dibujadas tal como se ven
  for (const v of E.datos?.vistas || []) {
    const cv = lam().vistas[v.k];
    if (cv && !cv.pos && v.x != null) cv.pos = { x: +v.x.toFixed(1), y: +v.y.toFixed(1) };
  }
}

async function mover(v, x, y, guardar = true) {
  x = Math.round(x * 100) / 100; y = Math.round(y * 100) / 100;      // 0,01 mm: los ejes calzados quedan exactos
  if (E.previas[v.k]) Object.assign(E.previas[v.k], { x, y });
  v.x = x; v.y = y;
  await fijarTodas();
  lam().vistas[v.k].pos = { x, y };
  pintar();
  if (guardar) await E.guardar();
}

// visor para girar una vista 3D: el modelo en proyección paralela, como sale en el plano
async function girar3d(v) {
  const { h } = E;
  const cv = lam().vistas[v.k];
  const inf = E.info() || {};
  const m = await import("./orbita3d.js");
  const zona = (inf.zonas || []).find(z => z.nombre === cv.zona) || null;
  const iEst = (inf.estructuras || []).findIndex(z => z.nombre === cv.zona);
  const lienzo = h("div", { class: "ev-orb-lienzo" });
  const az = h("input", { type: "number", step: "1", style: "width:70px" }), el = h("input", { type: "number", step: "1", style: "width:70px" });
  let visor = null;
  const cerrar = () => { visor?.cerrar(); capa.remove(); };
  const fijar = () => visor?.fijar(+az.value || 0, Math.max(-85, Math.min(85, +el.value || 0)));
  az.onchange = fijar; el.onchange = fijar;
  const esquina = (t, a) => h("button", { class: "sec", onclick: () => { az.value = a; el.value = 29.5; fijar(); } }, t);
  const capa = h("div", { class: "ev-orb" },
    h("div", { class: "ev-orb-caja" },
      h("div", { class: "ev-orb-barra" }, h("strong", {}, `Girar: ${v.nombre}`),
        h("span", { class: "tenue" }, "Arrastra para girar; así se verá en la lámina (sin perspectiva).")),
      lienzo,
      h("div", { class: "ev-orb-barra" },
        h("label", {}, "Azimut (°) ", az), h("label", {}, "Elevación (°) ", el),
        esquina("SO", 225), esquina("SE", 315), esquina("NE", 45), esquina("NO", 135),
        h("button", { class: "sec", onclick: () => { el.value = 0; fijar(); } }, "Horizontal"),
        h("span", { style: "flex:1" }),
        h("button", { class: "sec", onclick: cerrar }, "Cancelar"),
        h("button", { class: "pri", onclick: () => intentarE(async () => {
          const d = visor.leer();
          cv.azimut = d.az; cv.elevacion = Math.max(-85, Math.min(85, d.el)); delete cv.direccion;
          cerrar();
          await redibujar(v); panelIzq(); propiedades();
          E.toast("Vista 3D girada: se está dibujando");
        }) }, "Usar esta orientación"))));
  E.raiz.append(capa);
  visor = await m.abrir(lienzo, { url: E.P("/ifc/malla"), zona, estructura: iEst >= 0 ? iEst : null, estructuraDe: inf.estructura_de || {},
    v: cv, alCambiar: d => { az.value = d.az; el.value = d.el; } });
}

async function redibujar(v) {
  // cambió un parámetro (nivel, corte, eje, lado…): se vuelve a dibujar en el mismo lugar
  await E.guardar();
  E.previas[v.k] = { ...geo(v), pendiente: true, escalaVieja: v.escala };
  pintar();
  await preparar();
}

async function renombrar(v, nombre) {
  lam().vistas[v.k].nombre = nombre.trim() || v.nombre;
  v.nombre = lam().vistas[v.k].nombre;
  await E.guardar();
  E.previas[v.k] = { ...geo(v), pendiente: true, escalaVieja: v.escala };
  pintar();
  await preparar();
}

// tamaño estimado a otra escala: la región del modelo cambia con la escala; burbujas, cotas y título no
function tamanoA(v, s, g = geo(v), rm = regionModelo(v)) {
  const f = v.escala / s;
  if (!rm) return { w: g.w * f, h: g.h * f };
  const mw = rm[2] - rm[0], mh = rm[3] - rm[1];
  return { w: g.w - mw + mw * f, h: g.h - mh + mh * f };
}

async function cambiarEscala(v, s) {
  if (s === v.escala) return;
  const g = geo(v), t = tamanoA(v, s, g);
  await fijarTodas();
  // previa inmediata (la imagen estirada) mientras el servidor la redibuja con textos del tamaño correcto
  E.previas[v.k] = { x: g.x, y: g.y, w: t.w, h: t.h, pendiente: true, escalaVieja: E.previas[v.k]?.escalaVieja || v.escala };
  lam().vistas[v.k].escala = s;
  lam().vistas[v.k].pos = { x: g.x, y: g.y };
  v.escala = s;
  pintar();
  await E.guardar();
  await preparar();
}

function libreParaVista(v, w, h, otras) {
  const u = E.datos.hoja.util;
  for (let y = u[1]; y + h <= u[3]; y += 5)
    for (let x = u[0]; x + w <= u[2]; x += 5)
      if (!otras.some(o => cruza([x - SEPARACION / 2, y - SEPARACION / 2, x + w + SEPARACION / 2, y + h + SEPARACION / 2], o))) return { x, y };
  return null;
}

async function aEspacioLibre(v) {
  const g = geo(v);
  const otras = E.datos.vistas.filter(o => o.k !== v.k).map(o => { const r = rectV(o); return [r[0] - SEPARACION / 2, r[1] - SEPARACION / 2, r[2] + SEPARACION / 2, r[3] + SEPARACION / 2]; })
    .concat(E.datos.hoja.notas, [E.datos.hoja.rotulo]);
  const p = libreParaVista(v, g.w, g.h, otras);
  if (!p) { E.toast("No hay un espacio donde quepa a esta escala: prueba una escala menor", true); return; }
  await mover(v, p.x, p.y);
}

// acomodo: de mayor a menor área, cada vista en el primer espacio libre (de arriba a la izquierda)
function empacar(tams) {
  const orden = tams.map((t, i) => ({ ...t, i })).sort((a, b) => b.w * b.h - a.w * a.h);
  const ocup = [...E.datos.hoja.notas, E.datos.hoja.rotulo];
  const pos = [];
  for (const t of orden) {
    const p = libreParaVista(null, t.w, t.h, ocup);
    if (!p) return null;
    pos[t.i] = p;
    ocup.push([p.x - SEPARACION / 2, p.y - SEPARACION / 2, p.x + t.w + SEPARACION / 2, p.y + t.h + SEPARACION / 2]);
  }
  return pos;
}

async function acomodoAuto() {
  const vs = E.datos.vistas;
  const pos = empacar(vs.map(v => { const g = geo(v); return { w: g.w, h: g.h }; }));
  if (!pos) { E.toast("A estas escalas las vistas no caben juntas: usa «Optimizar lámina» o achica alguna escala", true); return; }
  for (const v of vs) { const p = pos[v.k]; v.x = p.x; v.y = p.y; lam().vistas[v.k].pos = { x: p.x, y: p.y }; if (E.previas[v.k]) Object.assign(E.previas[v.k], p); }
  await E.guardar();
  pintar();
}

const grupoEscala = v => v.sin_escala || v.tipo === "3d" ? "3d" : (String(v.tipo).startsWith("detalle") || v.tipo === "armadura") ? "detalle" : "principal";

async function optimizar() {
  const vs = E.datos.vistas.filter(v => v.listo);
  if (!vs.length) { E.toast("Espera a que las vistas terminen de dibujarse", true); return; }
  const hay = g => vs.some(v => grupoEscala(v) === g);
  const listas = { principal: hay("principal") ? ESC_PRINCIPAL : [null], detalle: hay("detalle") ? ESC_DETALLE : [null], "3d": hay("3d") ? ESC_3D : [null] };
  let mejor = null;
  // prioridad: escala de las vistas principales (la más grande posible), luego detalles, luego 3D
  buscar: for (const sp of listas.principal) for (const sd of listas.detalle) for (const s3 of listas["3d"]) {
    const esc = { principal: sp, detalle: sd, "3d": s3 };
    const tams = vs.map(v => tamanoA(v, esc[grupoEscala(v)]));
    const pos = empacar(tams);
    if (pos) { mejor = { esc, pos, tams }; break buscar; }
  }
  if (!mejor) { E.toast("Ni a las escalas más chicas caben todas las vistas: quita o recorta alguna", true); return; }
  const txt = Object.entries(mejor.esc).filter(([, s]) => s).map(([g, s]) => `${{ principal: "plantas, elevaciones y cortes", detalle: "detalles", "3d": "3D" }[g]} 1:${s}`).join(" · ");
  if (!confirm(`Optimizar la lámina: ${txt}. Se cambian escalas y posiciones de todas las vistas. ¿Seguir?`)) return;
  await fijarTodas();
  vs.forEach((v, n) => {
    const s = mejor.esc[grupoEscala(v)], p = mejor.pos[n], t = mejor.tams[n];
    if (s !== v.escala) {
      E.previas[v.k] = { x: p.x, y: p.y, w: t.w, h: t.h, pendiente: true, escalaVieja: E.previas[v.k]?.escalaVieja || v.escala };
      lam().vistas[v.k].escala = s;
      v.escala = s;
    } else if (E.previas[v.k]) Object.assign(E.previas[v.k], p);
    v.x = p.x; v.y = p.y;
    lam().vistas[v.k].pos = { x: p.x, y: p.y };
  });
  pintar();
  await E.guardar();
  E.reacomodar = "todo";                     // al terminar el redibujo se vuelve a acomodar con los tamaños reales
  await preparar();
}

// ------------------------------------------------------------------ recorte con manijas
function pintarRecorte() {
  E.capaRecorte.replaceChildren();
  if (!E.datos) return;
  const v = E.datos.vistas.find(x => x.k === E.sel);
  if (!v || v.tipo === "armadura") return;
  const rm = regionModelo(v);
  if (!rm) return;
  const g = geo(v), r = E.recorteVivo || [g.x + rm[0], g.y + rm[1], g.x + rm[2], g.y + rm[3]];
  E.capaRecorte.append(sv("rect", { x: r[0], y: r[1], width: r[2] - r[0], height: r[3] - r[1], class: "ev-crop" }));
  const t = Math.max(1.6, E.vb[2] / 260);
  const manijas = { n: [(r[0] + r[2]) / 2, r[1]], s: [(r[0] + r[2]) / 2, r[3]], o: [r[0], (r[1] + r[3]) / 2], e: [r[2], (r[1] + r[3]) / 2],
    no: [r[0], r[1]], ne: [r[2], r[1]], so: [r[0], r[3]], se: [r[2], r[3]] };
  for (const [k, [x, y]] of Object.entries(manijas)) {
    const m = sv("rect", { x: x - t, y: y - t, width: 2 * t, height: 2 * t, class: `ev-manija m-${k}` });
    m.dataset.manija = k;
    E.capaRecorte.append(m);
  }
}

async function fijarRecorte(v, nuevo) {
  const cv = lam().vistas[v.k];
  if (nuevo) cv.recorte = nuevo.map(x => Math.round(x * 10000) / 10000);
  else delete cv.recorte;
  E.previas[v.k] = { ...geo(v), pendiente: true, escalaVieja: v.escala };
  await fijarTodas();
  await E.guardar();
  pintar();
  await preparar();
}

// rectángulo de recorte (en la hoja) → fracciones de la región ORIGINAL de la cámara
function fraccionesDe(v, r) {
  const g = geo(v), b = v.bloque, f = v.recorte || [0, 0, 1, 1];
  const bx0 = g.x + b[0], by0 = g.y + b[1], bw = b[2] - b[0], bh = b[3] - b[1];
  const t = [(r[0] - bx0) / bw, (r[1] - by0) / bh, (r[2] - bx0) / bw, (r[3] - by0) / bh];
  const fw = f[2] - f[0], fh = f[3] - f[1];
  return [f[0] + t[0] * fw, f[1] + t[1] * fh, f[0] + t[2] * fw, f[1] + t[3] * fh];
}

// ------------------------------------------------------------------ guías de alineación al arrastrar
function lineasDe(v, x, y) {
  const g = geo(v), rm = regionModelo(v);
  const xs = [x, x + g.w / 2, x + g.w], ys = [y, y + g.h / 2, y + g.h];
  if (rm) { xs.push(x + rm[0], x + rm[2], x + (rm[0] + rm[2]) / 2); ys.push(y + rm[1], y + rm[3], y + (rm[1] + rm[3]) / 2); }
  return { xs, ys };
}
// referencias de una vista para calzar: en x sus ejes verticales; en y los ejes horizontales (plantas) y los niveles
// (elevaciones y cortes: NIVEL TERRENO, NIVEL PILARES…)
function referencias(ejes, dir) {
  if (!ejes) return [];
  if (dir === "v") return ejes.v || [];
  return (ejes.h || []).map(([t, c]) => [`eje ${t}`, c]).concat((ejes.n || []).map(([t, c]) => [t, c]));
}

// alineación por ejes o niveles con el mismo nombre (eje 1 de la planta con el eje 1 de la elevación; NIVEL PILARES de una
// elevación con el de otra): manda sobre los bordes
function ajusteEjes(v, x, y, tol) {
  const mios = v.ejes, res = { dx: null, dy: null, lx: [], ly: [] };
  if (!mios || E.previas[v.k]) return res;
  for (const [dir, d, pos] of [["v", "dx", "lx"], ["h", "dy", "ly"]]) {
    const yo = new Map(referencias(mios, dir).map(([t, c]) => [t, c]));
    if (!yo.size) continue;
    for (const o of E.datos.vistas) {
      if (o.k === v.k || !o.ejes || E.previas[o.k] || o.escala !== v.escala) continue;
      const go = geo(o), base = dir === "v" ? go.x : go.y, mi = dir === "v" ? x : y;
      const comunes = referencias(o.ejes, dir).filter(([t]) => yo.has(t));
      if (!comunes.length) continue;
      // desplazamiento que calza cada eje común; se toma el más cercano y se marcan todos los que quedan calzados
      const despl = comunes.map(([t, c]) => [t, base + c - (mi + yo.get(t)), base + c]);
      const [, mejor] = despl.reduce((a, b) => (Math.abs(b[1]) < Math.abs(a[1]) ? b : a));
      if (Math.abs(mejor) < tol && (res[d] === null || Math.abs(mejor) < Math.abs(res[d]))) {
        res[d] = mejor;
        res[pos] = despl.filter(([, dd]) => Math.abs(dd - mejor) < 0.3).map(([t, , c]) => [t, c]);
      }
    }
  }
  return res;
}

function ajustarAGuias(v, x, y, libre) {
  E.capaGuias.replaceChildren();
  if (libre) return { x, y };
  const tol = Math.max(1.2, E.vb[2] / 180);
  const ej = ajusteEjes(v, x, y, Math.max(6, tol * 3));
  for (const [t, c] of ej.lx) {
    E.capaGuias.append(sv("line", { x1: c, y1: 0, x2: c, y2: 594, class: "ev-guia ev-guia-eje" }));
    const tx = sv("text", { x: c + 1, y: E.vb[1] + 6, class: "ev-guia-txt" }); tx.textContent = `eje ${t}`; E.capaGuias.append(tx);
  }
  for (const [t, c] of ej.ly) {
    E.capaGuias.append(sv("line", { x1: 0, y1: c, x2: 841, y2: c, class: "ev-guia ev-guia-eje" }));
    const tx = sv("text", { x: E.vb[0] + 2, y: c - 1, class: "ev-guia-txt" }); tx.textContent = t; E.capaGuias.append(tx);
  }
  if (ej.dx !== null) x += ej.dx;
  if (ej.dy !== null) y += ej.dy;
  const mias = lineasDe(v, x, y);
  let dx = null, dy = null, gx = null, gy = null;
  for (const o of E.datos.vistas) {
    if (o.k === v.k) continue;
    const go = geo(o), sus = lineasDe(o, go.x, go.y);
    for (const a of mias.xs) for (const b of sus.xs) if (Math.abs(b - a) < tol && (dx === null || Math.abs(b - a) < Math.abs(dx))) { dx = b - a; gx = b; }
    for (const a of mias.ys) for (const b of sus.ys) if (Math.abs(b - a) < tol && (dy === null || Math.abs(b - a) < Math.abs(dy))) { dy = b - a; gy = b; }
  }
  if (ej.dx !== null) dx = gx = null;                   // ya calzada por ejes: no se mueve por bordes
  if (ej.dy !== null) dy = gy = null;
  if (gx !== null) E.capaGuias.append(sv("line", { x1: gx, y1: 0, x2: gx, y2: 594, class: "ev-guia" }));
  if (gy !== null) E.capaGuias.append(sv("line", { x1: 0, y1: gy, x2: 841, y2: gy, class: "ev-guia" }));
  return { x: x + (dx || 0), y: y + (dy || 0) };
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
    const re = E.reacomodar;
    E.reacomodar = null;
    if (re === "todo") {
      const pos = empacar(a.vistas.map(v => ({ w: v.ancho_mm ?? 60, h: v.alto_mm ?? 40 })));
      if (pos) {
        for (const v of a.vistas) { v.x = pos[v.k].x; v.y = pos[v.k].y; lam().vistas[v.k].pos = { x: v.x, y: v.y }; }
        await E.guardar();
      }
    } else if (re === "nueva" && E.sel != null) {
      const v = a.vistas.find(x => x.k === E.sel);
      if (v) { pintar(); if (v.aviso) await aEspacioLibre(v); }
    }
    pintar();
  };
  E.tPoll = setTimeout(paso, 800);
}

// ------------------------------------------------------------------ zoom, desplazamiento, arrastre y soltar
function aPapel(ev) {
  const p = E.svg.createSVGPoint(); p.x = ev.clientX; p.y = ev.clientY;
  return p.matrixTransform(E.svg.getScreenCTM().inverse());
}
function ponerVB() { E.svg.setAttribute("viewBox", E.vb.map(x => x.toFixed(2)).join(" ")); pintarRecorte(); }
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
    const p = aPapel(ev);
    const man = ev.target.dataset?.manija;
    if (man) {
      const v = E.datos.vistas.find(x => x.k === E.sel), g = geo(v), rm = regionModelo(v);
      arr = { tipo: "recorte", v, man, r0: [g.x + rm[0], g.y + rm[1], g.x + rm[2], g.y + rm[3]], p0: p };
    } else {
      const gr = ev.target.closest(".ev-vista");
      if (gr) {
        const v = E.datos.vistas.find(x => x.k === +gr.dataset.k);
        E.sel = v.k;
        const q = geo(v);
        arr = { tipo: "vista", v, dx: p.x - q.x, dy: p.y - q.y, g: gr, movio: false };
        pintarSel();
      } else arr = { tipo: "pan", x0: ev.clientX, y0: ev.clientY, vb0: [...E.vb] };
    }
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
    if (arr.tipo === "recorte") {
      const r = [...arr.r0], dx = p.x - arr.p0.x, dy = p.y - arr.p0.y;
      if (arr.man.includes("o")) r[0] = Math.min(r[0] + dx, r[2] - 5);
      if (arr.man.includes("e")) r[2] = Math.max(r[2] + dx, r[0] + 5);
      if (arr.man.includes("n")) r[1] = Math.min(r[1] + dy, r[3] - 5);
      if (arr.man.includes("s")) r[3] = Math.max(r[3] + dy, r[1] + 5);
      E.recorteVivo = r;
      pintarRecorte();
      return;
    }
    let x = Math.round((p.x - arr.dx) * 2) / 2, y = Math.round((p.y - arr.dy) * 2) / 2;
    ({ x, y } = ajustarAGuias(arr.v, x, y, ev.altKey));
    arr.movio = true;
    arr.v.x = x; arr.v.y = y;
    if (E.previas[arr.v.k]) Object.assign(E.previas[arr.v.k], { x, y });
    arr.g.setAttribute("transform", `translate(${x} ${y})`);
    revisar();
    pintarRecorte();
  });
  const soltar = ev => {
    if (!arr) return;
    const a = arr; arr = null;
    E.capaGuias.replaceChildren();
    try { svg.releasePointerCapture(ev.pointerId); } catch {}
    if (a.tipo === "recorte") {
      const r = E.recorteVivo; E.recorteVivo = null;
      if (r) intentarE(() => fijarRecorte(a.v, fraccionesDe(a.v, r)));
    } else if (a.tipo === "vista") {
      if (a.movio) intentarE(() => mover(a.v, a.v.x, a.v.y));
      else pintar();
    }
  };
  svg.addEventListener("pointerup", soltar);
  svg.addEventListener("pointercancel", soltar);
  svg.addEventListener("dblclick", ev => {
    const g = ev.target.closest(".ev-vista");
    if (g) {
      const v = E.datos.vistas.find(x => x.k === +g.dataset.k);
      window.open(E.P(`/ifc/lamina/${E.i}/vista/${g.dataset.k}.svg?escala=${v?.escala || ""}`), "_blank");
    }
  });
  // soltar una vista arrastrada desde el navegador de proyecto
  svg.addEventListener("dragover", ev => { if (ev.dataTransfer.types.includes("application/x-vista")) { ev.preventDefault(); ev.dataTransfer.dropEffect = "copy"; } });
  svg.addEventListener("drop", ev => {
    const txt = ev.dataTransfer.getData("application/x-vista");
    if (!txt) return;
    ev.preventDefault();
    const p = aPapel(ev);
    intentarE(() => agregar(JSON.parse(txt), { x: p.x, y: p.y }));
  });
}

function pintarSel() {
  for (const g of E.capaVistas.children) g.classList.toggle("sel", +g.dataset.k === E.sel);
  pintarRecorte();
  propiedades();
  if (E.panel === "lamina") panelIzq();
}

function teclado(ev) {
  if (!E || ["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement?.tagName)) return;
  if (ev.key === "Escape") { cerrar(true); return; }
  if (ev.key === "f" || ev.key === "F") { encuadrar(); return; }
  const v = E.datos?.vistas.find(x => x.k === E.sel);
  if (!v) return;
  if (ev.key === "Delete") { intentarE(() => quitar(v)); return; }
  const p = ev.shiftKey ? 10 : 1, g = geo(v);
  const d = { ArrowLeft: [-p, 0], ArrowRight: [p, 0], ArrowUp: [0, -p], ArrowDown: [0, p] }[ev.key];
  if (!d) return;
  ev.preventDefault();
  intentarE(() => mover(v, g.x + d[0], g.y + d[1]));
}
