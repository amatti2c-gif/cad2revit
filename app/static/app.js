// cad2revit — interfaz web (sin dependencias; el visor 3D carga three.js bajo demanda)
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const h = (tag, attrs = {}, ...hijos) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of hijos.flat()) if (c != null) e.append(c);
  return e;
};
const SVGNS = "http://www.w3.org/2000/svg";
const s = (tag, attrs = {}) => {
  const e = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  return e;
};

const AYUDA = {
  "proyecto.yaml": "SOLO ESTE PROYECTO · Niveles y qué plano DXF corresponde a cada nivel. Copia las rutas desde la pestaña Planos.",
  "materialidades.yaml": "COMÚN A TODOS LOS PROYECTOS · Materiales, tipos de muro/losa/cubierta con sus capas y reglas de asignación por capa CAD y espesor.",
  "estructuracion.yaml": "COMÚN A TODOS LOS PROYECTOS · Sistema estructural, muros estructurales, columnas, vigas, losas, fundaciones y ejes.",
  "nivel_detalle.yaml": "COMÚN A TODOS LOS PROYECTOS · Hasta dónde llega el modelo: preset LOD 100/200/300/350 y ajustes por elemento.",
  "capas_cad.yaml": "COMÚN A TODOS LOS PROYECTOS · Qué capa del CAD es qué cosa y qué bloque corresponde a qué familia de Revit.",
};
const PALETA = ["#2563eb", "#d97706", "#059669", "#db2777", "#7c3aed", "#0891b2", "#65a30d", "#dc2626", "#4b5563"];

const estado = {
  proyecto: null, entradas: {}, archivo: "materialidades.yaml", sucio: new Set(),
  corridas: [], corrida: null, plantas: {}, nivel: null, vista: "2d", cadCache: {}, colores: {},
};

// ------------------------------------------------------------------ API
async function api(metodo, ruta, cuerpo) {
  const op = { method: metodo, headers: {} };
  if (cuerpo instanceof FormData) op.body = cuerpo;
  else if (cuerpo !== undefined) { op.body = JSON.stringify(cuerpo); op.headers["Content-Type"] = "application/json"; }
  const r = await fetch(ruta, op);
  if (r.status === 204) return null;
  const datos = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof datos.detail === "string" ? datos.detail : (datos.detail ? JSON.stringify(datos.detail) : `el servidor respondió ${r.status} ${r.statusText}`.trim()));
  return datos;
}
const P = (resto = "") => `/api/proyectos/${encodeURIComponent(estado.proyecto)}${resto}`;

let tToast;
function toast(msg, error = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (error ? " error" : "");
  clearTimeout(tToast);
  tToast = setTimeout(() => t.classList.add("oculto"), error ? 8000 : 3000);
}
async function intentar(fn) {
  try { return await fn(); } catch (e) { toast(e.message, true); }
}

// ------------------------------------------------------------------ pestañas
function irA(tab) {
  $$(".pestanas button").forEach(b => b.classList.toggle("activa", b.dataset.tab === tab));
  $$(".tab").forEach(t => t.classList.toggle("activa", t.id === "tab-" + tab));
  try { localStorage.setItem("c2r-tab", tab); } catch {}
  if (tab === "resultado") dibujarVisor();
  if (tab === "estructura") intentar(cargarEstructura);
  if (tab === "sap") intentar(cargarSap);
  if (tab === "fundaciones") intentar(cargarFundacion);
  if (tab === "placas") intentar(cargarPlacas);
  if (tab === "secundarios") intentar(() => cargarCostaneras());
  if (tab === "memoria") intentar(cargarMemoria);
  if (tab === "planosifc") intentar(cargarPlanosIfc);
}
$$(".pestanas button").forEach(b => b.addEventListener("click", () => irA(b.dataset.tab)));

// ------------------------------------------------------------------ proyectos
const etiquetaProyecto = (nombre, n) => `${nombre}  (${n} ${n === 1 ? "corrida" : "corridas"})`;
async function cargarProyectos(seleccionar) {
  const lista = await api("GET", "/api/proyectos");
  const sel = $("#sel-proyecto");
  sel.replaceChildren(...lista.map(p => h("option", { value: p.id }, etiquetaProyecto(p.nombre, p.corridas))));
  if (!lista.length) {
    sel.append(h("option", { value: "" }, "— crea un proyecto —"));
    estado.proyecto = null;
    $("#dlg-nuevo").showModal();
    return;
  }
  let guardado = null;
  try { guardado = localStorage.getItem("c2r-proyecto"); } catch {}
  const id = seleccionar || (lista.some(p => p.id === guardado) ? guardado : lista[0].id);
  sel.value = id;
  await abrirProyecto(id);
}

async function abrirProyecto(id) {
  if (estado.sucio.size && !confirm("Hay cambios sin guardar en los lineamientos. ¿Descartarlos?")) {
    $("#sel-proyecto").value = estado.proyecto;
    return;
  }
  estado.proyecto = id;
  estado.sucio.clear();
  estado.cadCache = {};
  try { localStorage.setItem("c2r-proyecto", id); } catch {}
  await Promise.all([cargarPlanos(), cargarEntradas(), cargarCorridas(), cargarLegos()]);
  if ($("#tab-sap").classList.contains("activa")) intentar(cargarSap);
  if ($("#tab-secundarios").classList.contains("activa")) { cos.nombre = null; intentar(() => cargarCostaneras()); }
}

$("#sel-proyecto").addEventListener("change", e => intentar(() => abrirProyecto(e.target.value)));
$("#btn-nuevo").addEventListener("click", () => $("#dlg-nuevo").showModal());
$("#dlg-nuevo").addEventListener("close", () => {
  if ($("#dlg-nuevo").returnValue !== "ok") return;
  const nombre = $("#nuevo-nombre").value.trim();
  if (!nombre) return;
  intentar(async () => {
    const p = await api("POST", "/api/proyectos", { nombre, con_ejemplo: $("#nuevo-ejemplo").checked });
    $("#nuevo-nombre").value = "";
    toast(`Proyecto "${p.nombre}" creado`);
    await cargarProyectos(p.id);
  });
});

// ------------------------------------------------------------------ eliminar proyectos (papelera)
async function cargarPapelera() {
  const lista = await api("GET", "/api/papelera");
  const caja = $("#papelera");
  if (!lista.length) { caja.replaceChildren("vacía"); return; }
  caja.replaceChildren(h("table", { class: "tabla" }, h("tbody", {}, lista.map(p => h("tr", {},
    h("td", {}, p.nombre), h("td", { class: "tenue" }, p.eliminado ? p.eliminado.slice(0, 16).replace("T", " ") : ""),
    h("td", {}, h("button", { type: "button", class: "sec", onclick: () => intentar(async () => {
      const r = await api("POST", `/api/papelera/${encodeURIComponent(p.item)}/restaurar`);
      toast(`Proyecto "${p.nombre}" restaurado`); $("#dlg-eliminar").close("restaurado"); await cargarProyectos(r.id);
    }) }, "Restaurar")),
    h("td", {}, h("button", { type: "button", class: "sec peligro", onclick: () => intentar(async () => {
      if (!confirm(`¿Borrar definitivamente "${p.nombre}"? Esto no se puede deshacer.`)) return;
      await api("DELETE", `/api/papelera/${encodeURIComponent(p.item)}`); await cargarPapelera();
    }) }, "Borrar definitivamente")))))));
}
$("#btn-eliminar-proyecto").addEventListener("click", () => intentar(async () => {
  const op = $("#sel-proyecto").selectedOptions[0];
  const nombre = estado.proyecto ? (op?.textContent || "").replace(/\s+\(\d+ corridas?\)$/, "") : "";
  $("#elim-nombre").textContent = nombre || "(ningún proyecto)";
  $("#elim-confirmar").value = ""; $("#btn-elim-ok").disabled = true;
  $("#elim-confirmar").disabled = !estado.proyecto;
  $("#dlg-eliminar").dataset.nombre = nombre;
  $("#dlg-eliminar").dataset.pid = estado.proyecto || "";
  $("#dlg-eliminar").returnValue = "";
  await cargarPapelera();
  $("#dlg-eliminar").showModal();
}));
$("#elim-confirmar").addEventListener("input", ev => {
  $("#btn-elim-ok").disabled = ev.target.value.trim() !== $("#dlg-eliminar").dataset.nombre.trim();
});
$("#dlg-eliminar").addEventListener("close", () => {
  const dlg = $("#dlg-eliminar"), nombre = dlg.dataset.nombre, pid = dlg.dataset.pid;
  const ok = dlg.returnValue === "ok" && pid && $("#elim-confirmar").value.trim() === (nombre || "").trim();
  dlg.returnValue = "";
  if (!ok) return;
  intentar(async () => {
    await api("DELETE", `/api/proyectos/${encodeURIComponent(pid)}`);
    try { localStorage.removeItem("c2r-proyecto"); } catch {}
    estado.proyecto = null;
    toast(`Proyecto "${nombre}" enviado a la papelera`);
    await cargarProyectos();
  });
});

// ------------------------------------------------------------------ planos
// ------------------------------------------------------------------ niveles y uso de planos
const dist = { niveles: [], usos: {} };

function filaNivel(n = { nombre: "", cota: 0 }) {
  return h("tr", {},
    h("td", {}, h("input", { "data-k": "nombre", value: n.nombre, placeholder: "N1" })),
    h("td", {}, h("input", { "data-k": "cota", type: "number", step: "0.01", value: n.cota })),
    h("td", {}, h("button", { class: "sec", title: "Quitar", onclick: e => { e.target.closest("tr").remove(); autoGuardar("niveles", nivelesGuardarAuto); } }, "✕")));
}

function nivelesEnPantalla() {
  return $$("#tabla-niveles tbody tr").map(tr => ({
    nombre: tr.querySelector('[data-k="nombre"]').value.trim(), cota: +tr.querySelector('[data-k="cota"]').value || 0 }));
}

async function guardarDistribucion(nota) {
  const r = await api("PUT", P("/distribucion"), { niveles: nivelesEnPantalla(), usos: dist.usos });
  mostrarErroresEntradas(r.errores);
  toast(nota);
  await Promise.all([cargarPlanos(), cargarEntradas(), cargarLegos()]);
}

$("#btn-agregar-nivel").addEventListener("click", () => {
  const ns = nivelesEnPantalla();
  const ultima = ns.length ? Math.max(...ns.map(n => n.cota)) : -2.7;
  $("#tabla-niveles tbody").append(filaNivel({ nombre: `N${ns.length + 1}`, cota: +(ultima + 2.7).toFixed(2) }));
});
$("#btn-guardar-niveles").addEventListener("click", () => intentar(() => guardarDistribucion("Niveles guardados")));

async function cargarCapas() {
  $("#lista-capas").replaceChildren(h("p", { class: "tenue" }, "Leyendo las capas de tus plantas… (un plano grande puede tardar hasta un minuto la primera vez)"));
  let c;
  try { c = await api("GET", P("/capas")); }
  catch (e) {
    $("#lista-capas").replaceChildren(h("p", { class: "estado-error" }, `No se pudieron leer las capas: ${e.message}. Recarga la página para reintentar.`));
    return;
  }
  if (!c.capas_plano.length) {
    $("#lista-capas").replaceChildren(h("p", { class: "tenue" }, "Asigna al menos una planta a un nivel para ver sus capas."));
    return;
  }
  $("#lista-capas").replaceChildren(...c.categorias.map(cat => {
    const marcadas = new Set(cat.usadas);
    const chips = c.capas_plano.map(capa => {
      const chip = h("span", { class: "chip-capa" + (marcadas.has(capa) ? " on" : ""), title: capa }, capa);
      chip.addEventListener("click", () => intentar(async () => {
        chip.classList.toggle("on");
        const elegidas = [...chip.parentElement.querySelectorAll(".chip-capa.on")].map(x => x.textContent);
        $("#capas-estado").textContent = "guardando…";
        await api("PUT", P("/capas"), { categoria: cat.clave, capas: elegidas });
        $("#capas-estado").textContent = "guardado ✓ (presiona ▶ Ejecutar para aplicarlo)";
        await cargarCapas();
        await cargarLegos();
      }));
      return chip;
    });
    const nuevas = (cat.sugeridas || []).filter(x => !marcadas.has(x.capa));
    const sugerencia = nuevas.length ? h("div", { class: "sugerencia" },
      h("span", {}, "Por su dibujo (líneas paralelas) parecen muros: " +
        nuevas.map(x => `${x.capa} (${x.metros} m)`).join(", ") + " "),
      h("button", { class: "pri", style: "padding:2px 10px;font-size:12px", onclick: () => intentar(async () => {
        await api("PUT", P("/capas"), { categoria: cat.clave, capas: [...cat.usadas, ...nuevas.map(x => x.capa)] });
        $("#capas-estado").textContent = "guardado ✓ (presiona ▶ Ejecutar para aplicarlo)";
        await cargarCapas();
      }) }, cat.usadas.length ? "Agregarlas" : "Usarlas como muros")) : null;
    return h("div", { class: "cat-capas" },
      h("div", {}, h("strong", {}, cat.nombre),
        h("div", { class: "origen" }, cat.elegidas ? "elegidas por ti" : (cat.usadas.length ? "según la regla general" : "ninguna reconocida")),
        cat.elegidas ? h("button", { class: "sec", style: "margin-top:4px;padding:2px 8px;font-size:12px", onclick: () => intentar(async () => {
          await api("PUT", P("/capas"), { categoria: cat.clave, capas: null });
          await cargarCapas();
        }) }, "Usar regla general") : null),
      h("div", {}, sugerencia, h("div", { class: "chips" }, chips)));
  }));
}

async function cargarPlanos() {
  $("#tit-proyecto-planos").textContent = $("#sel-proyecto").selectedOptions[0]?.textContent.replace(/\s*\(\d+ corridas?\)$/, "") ?? "";
  // niveles primero (respuesta inmediata); luego capas y planos, que leen los archivos
  const d = await api("GET", P("/distribucion"));
  dist.niveles = d.niveles; dist.usos = d.usos;
  $("#tabla-niveles tbody").replaceChildren(...d.niveles.map(filaNivel));
  const tb0 = $("#tabla-planos tbody");
  tb0.replaceChildren(h("tr", {}, h("td", { colspan: 5, class: "tenue" }, "Leyendo planos…")));
  let planos;
  try { planos = await api("GET", P("/planos")); }
  catch (e) {
    tb0.replaceChildren(h("tr", {}, h("td", { colspan: 5, class: "estado-error" }, `No se pudieron leer los planos: ${e.message}`)));
    throw e;
  }
  cargarCapas();
  const ejemplos = ["planta_n1.dxf", "planta_n2.dxf", "elevacion_norte.dxf"];
  const sinUsar = planos.filter(p => p.uso === "no").map(p => p.nombre);
  const soloEjemplos = Object.keys(d.usos).length && Object.keys(d.usos).every(n => ejemplos.includes(n));
  const aviso = $("#aviso-planos");
  const msg = [];
  if (sinUsar.length) msg.push(`Estos planos no se están usando: ${sinUsar.join(", ")}. Elige su uso en la tabla (planta de un nivel o elevación).`);
  if (soloEjemplos && sinUsar.length) msg.push("El proyecto todavía usa los planos de ejemplo: cámbialos a «No usar» o elimínalos.");
  aviso.textContent = msg.join(" ");
  aviso.classList.toggle("oculto", !msg.length);
  const tb = $("#tabla-planos tbody");
  if (!planos.length) {
    tb.replaceChildren(h("tr", {}, h("td", { colspan: 5, class: "tenue" }, "Sin planos todavía.")));
    return;
  }
  tb.replaceChildren(...planos.flatMap(pl => [h("tr", {},
    h("td", {}, h("strong", {}, pl.nombre), pl.ejemplo ? h("span", { class: "chip", style: "margin-left:6px" }, "ejemplo") : null,
      h("div", { class: "tenue" }, `${(pl.bytes / 1024).toFixed(0)} KB` +
        (pl.desde_dwg ? ` · convertido desde ${pl.desde_dwg}` : "")),
      pl.error ? h("div", { class: "estado-error" }, pl.error) : null),
    h("td", {}, pl.vistas.length ? h("div", { class: "aviso-vistas" },
      h("strong", {}, `Este plano trae ${pl.vistas.length} vistas`),
      " de un mismo edificio. La planta genera los muros; los cortes y fachadas dan las alturas (niveles, alero, " +
      "cumbrera y pendiente) y la planta de techo da la forma de la cubierta. Ninguno crea estructura aparte. " +
      "Si una vista es una lámina completa (planta, elevaciones y cortes juntos), elige «Lámina: planta de … + elevaciones y cortes».",
      h("div", {}, h("button", { class: "sec", style: "margin-top:6px", onclick: () => intentar(() =>
        guardarVistas(pl, Object.fromEntries(pl.vistas.map(v => [v.k, sugerenciaVista(v)])), "Vistas según la sugerencia"))
      }, "Usar la sugerencia"))) : (() => {
      const sel = h("select", {},
        h("option", { value: "no", selected: pl.uso === "no" }, "No usar"),
        ...dist.niveles.map(n => h("option", { value: `planta:${n.nombre}`, selected: pl.uso === `planta:${n.nombre}` }, `Planta de ${n.nombre}`)),
        h("option", { value: "elevacion", selected: pl.uso === "elevacion" }, "Elevación / corte (cotas)"),
        ...dist.niveles.map(n => h("option", { value: `lamina:${n.nombre}`, selected: pl.uso === `lamina:${n.nombre}` },
          `Lámina: planta de ${n.nombre} + elevaciones y cortes`)));
      sel.addEventListener("change", () => intentar(async () => {
        // un nivel tiene una sola planta: si otro plano la tenía, pasa a "No usar"
        if (/^(planta|lamina):/.test(sel.value))
          for (const [k, v] of Object.entries(dist.usos)) if (nivelDeUso(v) === nivelDeUso(sel.value) && k !== pl.nombre) dist.usos[k] = "no";
        dist.usos[pl.nombre] = sel.value;
        await guardarDistribucion(`${pl.nombre}: ${sel.options[sel.selectedIndex].text}`);
      }));
      return h("div", {}, sel, pl.uso === "no" && pl.parece_elevacion
        ? h("div", { class: "tenue" }, "Tiene textos de nivel (NPT): parece una elevación") : null,
        textoEscala(pl.escala, null, "plano"));
    })()),
    h("td", {}, h("div", { class: "chips" }, pl.capas.map(c => h("span", { class: "chip" }, c)))),
    h("td", {}, h("div", { class: "chips" }, pl.bloques.map(c => h("span", { class: "chip" }, c)))),
    h("td", {}, h("div", { class: "acciones" },
      h("button", { class: "sec", onclick: () => intentar(() => verPlano(pl.nombre)) }, "Ver"),
      h("a", { class: "boton sec", href: P(`/planos/${encodeURIComponent(pl.nombre)}/archivo`), download: pl.nombre,
               title: "Descargar el DXF con que trabaja la app" }, "DXF"),
      h("button", { class: "sec", onclick: () => intentar(async () => {
        if (!confirm(`¿Eliminar ${pl.nombre}?`)) return;
        await api("DELETE", P(`/planos/${encodeURIComponent(pl.nombre)}`));
        delete estado.cadCache[pl.nombre];
        await cargarPlanos();
      }) }, "Eliminar"))),
  ), filaVistas(pl)].filter(Boolean)));
}

// ---- vistas dentro de un plano (planta y fachadas lado a lado)
const nivelDeUso = u => (/^(planta|lamina):/.test(u || "") ? u.slice(7) : null);
function textoEscala(f, n, origen) {
  if (!f || Math.abs(f - 1) < 1e-6) return null;
  const x = String(Math.round(f * 1000) / 1000).replace(".", ",");
  return h("div", { class: "aviso-escala" }, `Dibujo a escala: las medidas se multiplican por ${x}`,
    h("span", { class: "tenue" }, origen === "vista" && n ? ` (de ${n} cotas de esta vista)` : origen === "plano" ? " (de las cotas del plano)" : " (de las cotas)"));
}
function sugerenciaVista(v) {
  if (v.sugerido === "planta") return `planta:${dist.niveles[0]?.nombre ?? "N1"}`;
  return ["elevacion", "techo"].includes(v.sugerido) ? v.sugerido : "no";
}

async function guardarVistas(pl, nuevos, nota) {
  delete dist.usos[pl.nombre];
  for (const v of pl.vistas) dist.usos[`${pl.nombre}#${v.k}`] = nuevos[v.k] ?? v.uso;
  // un nivel tiene planta de un solo plano: si otro plano la tenía, pasa a "No usar"
  const plantas = new Set(Object.values(nuevos).map(nivelDeUso).filter(Boolean));
  for (const [k, u] of Object.entries(dist.usos))
    if (plantas.has(nivelDeUso(u)) && k.split("#")[0] !== pl.nombre) dist.usos[k] = "no";
  await guardarDistribucion(nota);
}

const NOMBRE_SUGERENCIA = { planta: "planta", elevacion: "corte o fachada", techo: "planta de techo", no: "no usar" };

function filaVistas(pl) {
  if (!pl.vistas.length) return null;
  const tarjetas = pl.vistas.map(v => {
    const svg = s("svg", { class: "mini-vista" });
    geometriaCAD(pl.nombre).then(g => {
      const [x0, y0, x1, y1] = v.caja, m = 0.5;
      const d = [];
      for (const [a, b, c, e] of g.segmentos) {
        const mx = (a + c) / 2, my = (b + e) / 2;
        if (mx >= x0 - m && mx <= x1 + m && my >= y0 - m && my <= y1 + m) d.push(`M${a} ${b}L${c} ${e}`);
      }
      const raiz = s("g", { transform: "scale(1,-1)" });
      raiz.append(s("path", { d: d.join(""), stroke: "currentColor", "stroke-width": 1, fill: "none", "vector-effect": "non-scaling-stroke" }));
      svg.replaceChildren(raiz);
      encuadrar(svg, [[x0, y0], [x1, y1]]);
    }).catch(() => {});
    const sel = h("select", {},
      h("option", { value: "no", selected: v.uso === "no" }, "No usar"),
      ...dist.niveles.map(n => h("option", { value: `planta:${n.nombre}`, selected: v.uso === `planta:${n.nombre}` }, `Planta de ${n.nombre}`)),
      h("option", { value: "elevacion", selected: v.uso === "elevacion" }, "Corte / fachada (alturas)"),
      h("option", { value: "techo", selected: v.uso === "techo" }, "Planta de techo (cubierta)"),
      ...(v.contenido?.plantas && (v.contenido.elevaciones || v.contenido.techo) ? dist.niveles.map(n => h("option",
        { value: `lamina:${n.nombre}`, selected: v.uso === `lamina:${n.nombre}` }, `Lámina: planta de ${n.nombre} + elevaciones y cortes`)) : []));
    sel.addEventListener("change", () => intentar(() =>
      guardarVistas(pl, { [v.k]: sel.value }, `Vista ${v.k + 1}: ${sel.options[sel.selectedIndex].text}`)));
    const f = v.escala || 1;
    const real = Math.abs(f - 1) > 1e-6 ? ` (a tamaño real ${Math.round(v.ancho * f * 10) / 10} × ${Math.round(v.alto * f * 10) / 10} m)` : "";
    const datos = [`${v.ancho} × ${v.alto} m${real}`, v.aberturas ? `${v.aberturas} puertas/ventanas` : null,
      v.muros_m ? `${v.muros_m} m de muros` : null, v.textos_nivel ? `${v.textos_nivel} cotas de nivel` : null].filter(Boolean);
    return h("div", { class: "tarjeta-vista" + (v.uso !== "no" ? " usada" : "") }, svg,
      h("div", {}, h("strong", {}, v.titulo ? `${v.k + 1} · ${v.titulo}` : `Vista ${v.k + 1}`), " ",
        h("span", { class: "tenue" }, `parece ${v.tipo ?? NOMBRE_SUGERENCIA[v.sugerido]}`)),
      h("div", { class: "tenue" }, datos.join(" · ")),
      v.contenido?.plantas && (v.contenido.elevaciones || v.contenido.techo)
        ? h("div", { class: "contenido-lamina" }, "Lámina con ",
            h("strong", {}, v.contenido.planta ? `planta «${v.contenido.planta}»` : "planta"),
            v.contenido.elevaciones ? ` + ${v.contenido.elevaciones} ${v.contenido.elevaciones === 1 ? "elevación o corte" : "elevaciones o cortes"}` : "",
            v.contenido.techo ? " + planta de cubierta" : "") : null,
      textoEscala(v.escala, v.escala_cotas, v.escala_origen), sel);
  });
  return h("tr", { class: "fila-vistas" }, h("td", { colspan: 5 }, h("div", { class: "vistas" }, tarjetas)));
}

async function subir(files) {
  const fd = new FormData();
  [...files].forEach(f => fd.append("archivos", f));
  await intentar(async () => {
    const r = await api("POST", P("/planos"), fd);
    const usos = Object.entries(r.asignados || {}).map(([n, u]) => `${n} → ${u === "elevacion" ? "elevación" : "planta de " + u.slice(7)}`);
    toast([`Subidos: ${r.guardados.join(", ")}.`, usos.length ? `Asignados: ${usos.join("; ")}.` : "",
      r.ejemplos_quitados?.length ? "Se quitaron los planos de ejemplo." : ""].join(" "));
    r.guardados.forEach(n => delete estado.cadCache[n]);
    await cargarPlanos();
    await cargarLegos();
  });
}
$("#inp-planos").addEventListener("change", e => { subir(e.target.files); e.target.value = ""; });
const zona = $("#zona-subida");
zona.addEventListener("dragover", e => { e.preventDefault(); zona.classList.add("encima"); });
zona.addEventListener("dragleave", () => zona.classList.remove("encima"));
zona.addEventListener("drop", e => { e.preventDefault(); zona.classList.remove("encima"); subir(e.dataTransfer.files); });

async function geometriaCAD(nombre) {
  if (!estado.cadCache[nombre]) estado.cadCache[nombre] = await api("GET", P(`/planos/${encodeURIComponent(nombre)}/geometria`));
  return estado.cadCache[nombre];
}

async function verPlano(nombre) {
  const g = await geometriaCAD(nombre);
  $("#vista-plano").classList.remove("oculto");
  $("#tit-vista-plano").textContent = nombre + (g.recortado ? " (vista recortada)" : "");
  const svg = $("#svg-plano");
  const capas = [...new Set(g.segmentos.map(x => x[4]))];
  const col = Object.fromEntries(capas.map((c, i) => [c, PALETA[i % PALETA.length]]));
  const raiz = s("g", { transform: "scale(1,-1)" });
  const lineas = {};
  for (const [x1, y1, x2, y2, capa] of g.segmentos) {
    (lineas[capa] ||= []).push(`M${x1} ${y1}L${x2} ${y2}`);
  }
  for (const [capa, d] of Object.entries(lineas)) {
    const p = s("path", { d: d.join(""), stroke: col[capa], "stroke-width": 1.2, fill: "none", "vector-effect": "non-scaling-stroke" });
    p.append(s("title")); p.firstChild.textContent = capa;
    raiz.append(p);
  }
  svg.replaceChildren(raiz);
  encuadrar(svg, g.segmentos.flatMap(([a, b, c, d]) => [[a, b], [c, d]]));
  $("#vista-plano").scrollIntoView({ behavior: "smooth" });
}
$("#cerrar-vista-plano").addEventListener("click", () => $("#vista-plano").classList.add("oculto"));

// ------------------------------------------------------------------ legos
async function cargarLegos() {
  const [cat, sel] = await Promise.all([api("GET", "/api/catalogo"), api("GET", P("/legos"))]);
  estado.catalogo = cat;
  const porNombre = Object.fromEntries(cat.muros.map(m => [m.nombre, m]));
  const opciones = (lista, actual, auto) => [h("option", { value: "" }, auto),
    ...lista.map(t => h("option", { value: t.nombre, selected: t.nombre === actual }, t.nombre))];
  const espesor = n => porNombre[n] ? `${(porNombre[n].espesor_total * 100).toFixed(1)} cm` : "según reglas";

  const tb = $("#tabla-legos tbody");
  if (!sel.capas_muro.length) {
    tb.replaceChildren(h("tr", {}, h("td", { colspan: 3, class: "tenue" },
      "No hay capas de muros en los planos de este proyecto (revisa la pestaña Planos y proyecto.yaml).")));
  } else {
    tb.replaceChildren(...sel.capas_muro.map(capa => {
      const s = h("select", { "data-capa": capa }, opciones(cat.muros, sel.muros[capa], "Automático (según reglas)"));
      const td = h("td", { class: "tenue" }, espesor(sel.muros[capa]));
      s.addEventListener("change", () => { td.textContent = espesor(s.value); marcarUsados(); legosCambio(); });
      return h("tr", {}, h("td", {}, h("code", {}, capa)), h("td", {}, s), td);
    }));
  }
  // marcos de acero
  const sistemaDe = n => ({ momento: "de momento", arriostrado_x: "arriostrado en cruz" })[cat.marcos.find(m => m.nombre === n)?.sistema] ?? "según reglas";
  $("#bloque-marcos").classList.toggle("oculto", !sel.capas_marco.length);
  $("#tabla-marcos tbody").replaceChildren(...sel.capas_marco.map(capa => {
    const s = h("select", { "data-capa-marco": capa }, opciones(cat.marcos, sel.marcos[capa], "Automático (según reglas)"));
    const td = h("td", { class: "tenue" }, sistemaDe(sel.marcos[capa]));
    s.addEventListener("change", () => { td.textContent = sistemaDe(s.value); marcarUsados(); legosCambio(); });
    return h("tr", {}, h("td", {}, h("code", {}, capa)), h("td", {}, s), td);
  }));
  $("#sel-lego-losa").replaceChildren(...opciones(cat.losas, sel.losa, `Por defecto (${cat.por_defecto.losa ?? "—"})`));
  $("#sel-lego-cubierta").replaceChildren(...opciones(cat.cubiertas, sel.cubierta, `Por defecto (${cat.por_defecto.cubierta ?? "—"})`));
  [$("#sel-lego-losa"), $("#sel-lego-cubierta")].forEach(x => x.onchange = () => { marcarUsados(); legosCambio(); });
  $("#legos-estado").textContent = "";
  pintarCatalogo(cat);
}

function legosElegidos() {
  const muros = {};
  $$("#tabla-legos select").forEach(s => { muros[s.dataset.capa] = s.value || null; });
  const marcos = {};
  $$("#tabla-marcos select").forEach(s => { marcos[s.dataset.capaMarco] = s.value || null; });
  return { muros, marcos, losa: $("#sel-lego-losa").value || null, cubierta: $("#sel-lego-cubierta").value || null };
}

function pintarCatalogo(cat) {
  const tarjeta = (t, grupo) => {
    const total = t.capas.reduce((a, c) => a + c.espesor, 0) || 1;
    const e = t.entramado;
    return h("div", { class: "lego", "data-nombre": t.nombre },
      h("h5", {}, t.nombre),
      h("div", { class: "etiquetas" },
        h("span", { class: "etiqueta" }, `${(t.espesor_total * 100).toFixed(1)} cm`),
        t.estructural ? h("span", { class: "etiqueta" }, "estructural") : null,
        e ? h("span", { class: "etiqueta madera" }, `entramado ${e.material}`) : null),
      h("div", { class: "capas-barra", title: "Capas (de exterior a interior / de arriba hacia abajo)" },
        t.capas.map(c => h("span", { style: `flex:${Math.round(c.espesor * 1000)} 1 0;background:${c.color ? `rgb(${c.color})` : "#bbb"}`,
          title: `${c.material ?? "genérico"} · ${(c.espesor * 1000).toFixed(0)} mm` }))),
      h("ul", {}, t.capas.map(c => h("li", {}, `${c.material ?? "genérico"} · ${(c.espesor * 1000).toFixed(0)} mm`)),
        e ? h("li", {}, `Piezas ${(e.pie_derecho.b * 1000).toFixed(0)}×${(e.pie_derecho.h * 1000).toFixed(0)} mm · ` +
          `pies derechos @${(e.separacion_pies_derechos ?? 0.4) * 100} cm · cadenetas @${(e.separacion_horizontales ?? 0.4) * 100} cm`) : null,
        e?.revit ? h("li", {}, `Revit: ${e.revit.familia_vertical?.familia ?? "?"} / ${e.revit.familia_horizontal?.familia ?? "?"}`) : null),
      h("div", { class: "acciones-lego" },
        h("button", { class: "sec", onclick: () => abrirEditorLego(grupo, t, false) }, "Editar"),
        h("button", { class: "sec", onclick: () => abrirEditorLego(grupo, t, true) }, "Duplicar"),
        h("button", { class: "sec", onclick: () => intentar(async () => {
          if (!confirm(`¿Eliminar el lego "${t.nombre}"?`)) return;
          await api("DELETE", `/api/catalogo/${grupo}/${encodeURIComponent(t.nombre)}`);
          toast(`"${t.nombre}" eliminado`);
          await recargarTodo();
        }) }, "Eliminar")));
  };
  const grupo = (titulo, clave, lista) => h("div", { class: "grupo-legos" },
    h("div", { class: "tit" }, h("h4", {}, titulo),
      h("button", { class: "sec", onclick: () => abrirEditorLego(clave, null, false) }, "+ Nuevo")),
    h("div", { class: "legos" }, lista.map(t => tarjeta(t, clave))));
  const es = cat.estructura;
  $("#catalogo").replaceChildren(
    grupo("Muros y tabiques", "muros", cat.muros), grupo("Losas", "losas", cat.losas), grupo("Cubiertas", "cubiertas", cat.cubiertas),
    h("div", { class: "grupo-legos" },
      h("div", { class: "tit" }, h("h4", {}, "Marcos de acero"),
        h("button", { class: "sec", onclick: () => abrirEditorMarco(null, false) }, "+ Nuevo")),
      h("div", { class: "legos" }, cat.marcos.map(tarjetaMarco))),
    h("div", { class: "grupo-legos" }, h("h4", {}, "Estructura"),
      h("div", { class: "lego" }, h("h5", {}, `Sistema: ${es.sistema ?? "—"}`),
        h("ul", {},
          h("li", {}, `Material estructural: ${es.material ?? "—"}`),
          es.columnas ? h("li", {}, `Pilares ${es.columnas.forma ?? "rectangular"} ${es.columnas.seccion_defecto?.b * 100}×${es.columnas.seccion_defecto?.h * 100} cm · ${es.columnas.familia_revit ?? ""}`) : null,
          es.vigas ? h("li", {}, `Vigas ${es.vigas.forma ?? "rectangular"} ${es.vigas.seccion_defecto?.b * 100}×${es.vigas.seccion_defecto?.h * 100} cm · ${es.vigas.familia_revit ?? ""}`) : null))));
  marcarUsados();
}

function marcarUsados() {
  const el = legosElegidos();
  const usados = new Set(Object.values(el.muros).concat(Object.values(el.marcos)).filter(Boolean)
    .concat([$("#sel-lego-losa").value, $("#sel-lego-cubierta").value].filter(Boolean)));
  $$("#catalogo .lego").forEach(c => c.classList.toggle("usado", usados.has(c.dataset.nombre)));
}

// ------------------------------------------------------------------ estructuración por tramos
const TIPOLOGIA = {
  muro: { nombre: "Muro estructural", color: "#94a3b8" },
  tabique: { nombre: "Tabique (no estructural)", color: "#14b8a6" },
  momento: { nombre: "Marco de momento", color: "#f59e0b" },
  arriostrado: { nombre: "Marco arriostrado en X", color: "#2563eb" },
  ninguno: { nombre: "Sin elemento", color: "#cbd5e1" },
};
const est = { modelo: null, elecciones: {}, tramo: null, nivel: null, ocupado: false,
  modo: "tramo", pend: [], eje: null, muroSel: null, nuevo: null, marcoSel: null, ed: { ejes: {}, muros: [], quitar: [], marcos: [], editar: [] }, ultimoLego: null, ultimoQue: "tabique" };
/** "tabique:TM-11 …" -> "Tabique (no estructural) · TM-11 …" */
const nombreTipologia = (v, tipo) => {
  const [base, ...resto] = (v || "").split(":");
  const lego = tipo ?? (resto.join(":") || null);
  return (TIPOLOGIA[base]?.nombre ?? base) + (lego ? ` · ${lego}` : "");
};
const chipTipo = (t, marca, tipo) => h("span", { class: "chip-tipo" }, h("i", { style: `background:${TIPOLOGIA[t]?.color}` }),
  nombreTipologia(t, tipo), marca ? " ✎" : "");

async function cargarEstructura() {
  if (!estado.catalogo) estado.catalogo = await api("GET", "/api/catalogo");    // legos de muro para los tramos
  const ultima = estado.corridas.find(c => c.ok);
  $("#est-vacio").classList.toggle("oculto", !!ultima);
  $("#est-contenido").classList.toggle("oculto", !ultima);
  if (!ultima) {
    const fallida = estado.corridas[0];
    $("#est-vacio").textContent = fallida
      ? `La última corrida tuvo errores, así que no hay estructuración que mostrar: ${fallida.error ?? "revisa la pestaña Resultado"}`
      : "Presiona ▶ Ejecutar para que la app proponga la estructuración.";
    return;
  }
  const [r, el, ed] = await Promise.all([api("GET", P(`/corridas/${ultima.n}`)), api("GET", P("/tramos")),
    api("GET", P("/ediciones"))]);
  est.modelo = r.modelo;
  est.elecciones = el.elecciones || {};
  est.ed = { ejes: ed.ejes || {}, muros: ed.muros || [], quitar: ed.quitar || [], marcos: ed.marcos || [], editar: ed.editar || [],
    buhardilla: !!ed.buhardilla, cotas: ed.cotas || {} };
  const tramos = est.modelo.tramos || [];
  if (!tramos.length && !est.modelo.muros.length && !est.modelo.ejes.length) {
    $("#est-contenido").classList.add("oculto");
    $("#est-vacio").classList.remove("oculto");
    const m = est.modelo;
    $("#est-vacio").textContent = !m.muros.length
      ? `La corrida ${ultima.n} no encontró muros ni ejes en tus plantas. Ve a Planos: revisa que cada planta esté asignada a un ` +
        "nivel y, en «Capas de tu plano», marca cuáles son tus capas de muros y de ejes. Luego presiona ▶ Ejecutar."
      : !m.ejes.length
        ? "No hay ejes: marca tu capa de ejes en Planos → «Capas de tu plano» (o activa la generación desde muros) y ejecuta de nuevo."
        : "Los ejes encontrados no se cruzan entre sí, por lo que no forman tramos. Revisa la capa de ejes en Planos.";
    return;
  }
  $("#est-vacio").classList.add("oculto");
  $("#est-contenido").classList.remove("oculto");
  const niveles = [...new Set([...tramos.flatMap(t => Object.keys(t.niveles)), ...est.modelo.muros.map(w => w.nivel)])];
  if (!niveles.includes(est.nivel)) est.nivel = niveles[0];
  $("#est-nivel").replaceChildren(...niveles.map(n => h("option", { value: n, selected: n === est.nivel }, n)));
  $("#est-leyenda").replaceChildren(...Object.keys(TIPOLOGIA).map(t => chipTipo(t)));
  if (!tramos.some(t => t.id === est.tramo)) est.tramo = null;
  pintarEstructura();
}
$("#est-nivel").addEventListener("change", e => { est.nivel = e.target.value; pintarEstructura(); });

function infoTramo(t, nivel) { return t.niveles[nivel]; }
const elegido = (id, nivel) => est.elecciones[`${id}@${nivel}`] ?? est.elecciones[id];

function pintarEstructura() {
  pintarPlantaEst();
  pintarDetalleEst();
  pintarElevacionEst();
  pintarTablaEst();
}

function pintarPlantaEst() {
  const m = est.modelo, nivel = est.nivel, svg = $("#est-planta");
  const raiz = s("g", { transform: "scale(1,-1)" });
  const puntos = [];
  const texto = (x, y, txt, extra = {}) => {
    const t = s("text", { x, y: -y, transform: "scale(1,-1)", "font-size": 0.35, "text-anchor": "middle",
      "dominant-baseline": "middle", fill: "var(--texto)", ...extra });
    t.textContent = txt; return t;
  };
  for (const w of m.muros.filter(x => x.nivel === nivel)) {
    const [x1, y1] = w.inicio, [x2, y2] = w.fin, L = Math.hypot(x2 - x1, y2 - y1) || 1;
    const e2 = Math.max(w.espesor, 0.08) / 2;
    const nx = -(y2 - y1) / L * e2, ny = (x2 - x1) / L * e2;
    const sel = w.id === est.muroSel;
    const pol = s("polygon", { points: [[x1 + nx, y1 + ny], [x2 + nx, y2 + ny], [x2 - nx, y2 - ny], [x1 - nx, y1 - ny]].map(p => p.join(",")).join(" "),
      fill: sel ? "#dc2626" : "var(--cad)", "fill-opacity": sel ? 0.7 : 0.35, style: "cursor:pointer" });
    const tt = s("title"); tt.textContent = `${w.id} · ${w.tipo} · ${w.espesor} m (clic para seleccionar)`; pol.append(tt);
    pol.addEventListener("click", ev => { if (est.modo !== "tramo") return; ev.stopPropagation();
      est.muroSel = w.id; est.marcoSel = null; est.eje = null; est.tramo = null; est.nuevo = null; pintarEstructura(); });
    raiz.append(pol);
    puntos.push(w.inicio, w.fin);
  }
  for (const w of m.muros.filter(x => x.nivel === nivel && x.capa_cad === "dibujado en la app")) {
    const sel = w.id === est.muroSel;
    const l = s("line", { x1: w.inicio[0], y1: w.inicio[1], x2: w.fin[0], y2: w.fin[1], stroke: sel ? "var(--acento)" : "#7c3aed",
      "stroke-width": sel ? 6 : 4, "stroke-opacity": 0.8, "vector-effect": "non-scaling-stroke", style: "cursor:pointer" });
    const tt = s("title"); tt.textContent = `${w.id} · dibujado en la app · ${w.tipo}`; l.append(tt);
    l.addEventListener("click", ev => { if (est.modo !== "tramo") return; ev.stopPropagation();
      est.muroSel = w.id; est.marcoSel = null; est.eje = null; est.tramo = null; est.nuevo = null; pintarEstructura(); });
    raiz.append(l);
  }
  for (const e of m.ejes) {
    const selE = e.nombre === est.eje;
    raiz.append(s("line", { x1: e.inicio[0], y1: e.inicio[1], x2: e.fin[0], y2: e.fin[1], stroke: selE ? "var(--acento)" : "var(--tenue)",
      "stroke-dasharray": "12 3 2 3", "stroke-width": selE ? 2 : 0.8, "vector-effect": "non-scaling-stroke" }));
    // franja invisible para poder hacer clic en el eje
    const hit = s("line", { x1: e.inicio[0], y1: e.inicio[1], x2: e.fin[0], y2: e.fin[1], stroke: "transparent",
      "stroke-width": 10, "vector-effect": "non-scaling-stroke", style: "cursor:pointer" });
    const tt = s("title"); tt.textContent = `Eje ${e.nombre}${e.origen ? ` · ${e.origen}` : ""} (clic para editar)`; hit.append(tt);
    hit.addEventListener("click", ev => { if (est.modo !== "tramo") return; ev.stopPropagation();
      est.eje = e.nombre; est.tramo = null; est.muroSel = null; est.marcoSel = null; est.nuevo = null; pintarEstructura(); });
    raiz.append(hit);
    const burbuja = s("circle", { cx: e.inicio[0], cy: e.inicio[1], r: 0.35, fill: selE ? "var(--acento)" : "var(--superficie)",
      stroke: selE ? "var(--acento)" : "var(--tenue)", "vector-effect": "non-scaling-stroke", style: "cursor:pointer" });
    const tb = s("title"); tb.textContent = `Eje ${e.nombre}: clic para moverlo, cambiar hasta dónde llega o borrarlo`; burbuja.append(tb);
    burbuja.addEventListener("click", ev => { if (est.modo !== "tramo") return; ev.stopPropagation();
      est.eje = e.nombre; est.tramo = null; est.muroSel = null; est.marcoSel = null; est.nuevo = null; pintarEstructura(); });
    raiz.append(burbuja);
    raiz.append(texto(e.inicio[0], e.inicio[1], e.nombre, { "font-weight": 600, "pointer-events": "none",
      fill: selE ? "var(--acento-texto)" : "var(--texto)" }));
    puntos.push(e.inicio, e.fin);
  }
  // marcos dibujados en la app: línea del color de su sistema + columnas; clic para editar o eliminar
  for (const f of (m.marcos || []).filter(x => x.nivel === nivel && (x.origen || "").startsWith("dibujado en la app"))) {
    const i = +f.origen.split("#").pop() - 1, sel = i === est.marcoSel;
    const color = TIPOLOGIA[f.sistema === "momento" ? "momento" : "arriostrado"].color;
    const l = s("line", { x1: f.inicio[0], y1: f.inicio[1], x2: f.fin[0], y2: f.fin[1], stroke: sel ? "#dc2626" : color,
      "stroke-width": sel ? 9 : 6, "vector-effect": "non-scaling-stroke", style: "cursor:pointer" });
    const tt = s("title"); tt.textContent = `${f.id} · ${f.tipo} · dibujado en la app (clic para editar)`; l.append(tt);
    l.addEventListener("click", ev => { if (est.modo !== "tramo") return; ev.stopPropagation();
      est.marcoSel = i; est.muroSel = null; est.eje = null; est.tramo = null; est.nuevo = null; pintarEstructura(); });
    raiz.append(l);
    for (const c of f.columnas) raiz.append(s("rect", { x: c.punto[0] - 0.15, y: c.punto[1] - 0.15, width: 0.3, height: 0.3,
      fill: color, "pointer-events": "none" }));
    puntos.push(f.inicio, f.fin);
  }
  for (const t of m.tramos) {
    const inf = infoTramo(t, nivel); if (!inf) continue;
    const sel = t.id === est.tramo;
    const linea = s("line", { x1: t.inicio[0], y1: t.inicio[1], x2: t.fin[0], y2: t.fin[1],
      stroke: TIPOLOGIA[inf.final].color, "stroke-width": sel ? 11 : 7, "stroke-linecap": "butt",
      "stroke-dasharray": inf.final === "ninguno" ? "6 4" : "", "vector-effect": "non-scaling-stroke", style: "cursor:pointer" });
    const tit = s("title"); tit.textContent = `${t.id} · ${nombreTipologia(inf.final, inf.tipo_muro)}\n${inf.motivo}`; linea.append(tit);
    linea.addEventListener("click", ev => { if (est.modo !== "tramo") return; ev.stopPropagation();
      est.tramo = t.id; est.eje = null; est.muroSel = null; est.marcoSel = null; est.nuevo = null; pintarEstructura(); });
    raiz.append(linea);
    if (sel) raiz.append(s("line", { x1: t.inicio[0], y1: t.inicio[1], x2: t.fin[0], y2: t.fin[1], stroke: "var(--texto)",
      "stroke-width": 2, "stroke-dasharray": "2 3", "vector-effect": "non-scaling-stroke", "pointer-events": "none" }));
    if (elegido(t.id, nivel)) {
      const mx = (t.inicio[0] + t.fin[0]) / 2, my = (t.inicio[1] + t.fin[1]) / 2;
      raiz.append(texto(mx, my + 0.45, "✎", { "font-size": 0.45, "pointer-events": "none" }));
    }
  }
  // marcos dibujados en el CAD (no vienen de tramos): solo como referencia
  for (const f of (m.marcos || []).filter(x => x.nivel === nivel && x.origen === "plano CAD")) {
    raiz.append(s("line", { x1: f.inicio[0], y1: f.inicio[1], x2: f.fin[0], y2: f.fin[1], stroke: TIPOLOGIA[f.sistema === "momento" ? "momento" : "arriostrado"].color,
      "stroke-width": 4, "stroke-opacity": 0.5, "vector-effect": "non-scaling-stroke" }));
    puntos.push(f.inicio, f.fin);
  }
  const fSel = (m.marcos || []).find(x => x.nivel === nivel && est.marcoSel != null && x.origen === `dibujado en la app #${est.marcoSel + 1}`);
  if (fSel) raiz.append(s("line", { x1: fSel.inicio[0], y1: fSel.inicio[1], x2: fSel.fin[0], y2: fSel.fin[1], stroke: "#dc2626",
    "stroke-width": 9, "stroke-opacity": 0.85, "vector-effect": "non-scaling-stroke", "pointer-events": "none" }));
  // muro seleccionado: resaltado encima de todo (los tramos suelen ir sobre los muros)
  const wSel = m.muros.find(x => x.id === est.muroSel && x.nivel === nivel);
  if (wSel) raiz.append(s("line", { x1: wSel.inicio[0], y1: wSel.inicio[1], x2: wSel.fin[0], y2: wSel.fin[1], stroke: "#dc2626",
    "stroke-width": 9, "stroke-opacity": 0.85, "vector-effect": "non-scaling-stroke", "pointer-events": "none" }));
  // dibujo en curso (puntos ya marcados y línea guía hasta el cursor)
  const guia = s("g", { "pointer-events": "none" });
  raiz.append(guia);
  est.guia = guia;
  pintarGuia();
  svg.replaceChildren(raiz);
  est.raiz = raiz;
  svg.classList.toggle("dibujando", est.modo !== "tramo");
  if (svg.dataset.clave !== `${m.proyecto}|${nivel}` && puntos.length) {
    encuadrar(svg, puntos);
    svg.dataset.clave = `${m.proyecto}|${nivel}`;
  }
}

// ---- dibujo de ejes y muros sobre la planta
function puntoModelo(ev) {
  const ctm = est.raiz?.getScreenCTM();
  if (!ctm) return null;
  const pt = new DOMPoint(ev.clientX, ev.clientY).matrixTransform(ctm.inverse());
  return { p: [pt.x, pt.y], escala: Math.abs(ctm.a) };     // px por metro
}

function cruces() {
  const m = est.modelo, out = [];
  const ej = m.ejes;
  for (let i = 0; i < ej.length; i++) for (let j = i + 1; j < ej.length; j++) {
    const [a1, b1] = [ej[i].inicio, ej[i].fin], [a2, b2] = [ej[j].inicio, ej[j].fin];
    const d1 = [b1[0] - a1[0], b1[1] - a1[1]], d2 = [b2[0] - a2[0], b2[1] - a2[1]];
    const den = d1[0] * d2[1] - d1[1] * d2[0];
    if (Math.abs(den) < 1e-9) continue;
    const t = ((a2[0] - a1[0]) * d2[1] - (a2[1] - a1[1]) * d2[0]) / den;
    const u = ((a2[0] - a1[0]) * d1[1] - (a2[1] - a1[1]) * d1[0]) / den;
    if (t > -0.05 && t < 1.05 && u > -0.05 && u < 1.05) out.push([a1[0] + d1[0] * t, a1[1] + d1[1] * t]);
  }
  for (const w of m.muros.filter(x => x.nivel === est.nivel)) out.push(w.inicio, w.fin);
  return out;
}

/** Ajuste: a un cruce de ejes o extremo de muro (14 px); si no, ortogonal al punto anterior. */
function ajustar(p, escala) {
  const radio = 14 / escala;
  let mejor = null;
  for (const q of cruces()) {
    const d = Math.hypot(q[0] - p[0], q[1] - p[1]);
    if (d <= radio && (!mejor || d < mejor.d)) mejor = { q, d };
  }
  if (mejor) return { p: [...mejor.q], ajustado: true };
  const prev = est.pend[0];
  if (prev) {
    const dx = p[0] - prev[0], dy = p[1] - prev[1];
    if (Math.abs(dx) < Math.abs(dy) * 0.14) return { p: [prev[0], p[1]] };
    if (Math.abs(dy) < Math.abs(dx) * 0.14) return { p: [p[0], prev[1]] };
  }
  return { p: [Math.round(p[0] * 100) / 100, Math.round(p[1] * 100) / 100] };
}

function pintarGuia(cursor) {
  const g = est.guia; if (!g) return;
  g.replaceChildren();
  const color = est.modo === "eje" ? "var(--tenue)" : "#7c3aed";
  for (const p of est.pend) g.append(s("circle", { cx: p[0], cy: p[1], r: 0.18, fill: "var(--acento)" }));
  if (est.pend.length === 1 && cursor) {
    g.append(s("line", { x1: est.pend[0][0], y1: est.pend[0][1], x2: cursor.p[0], y2: cursor.p[1], stroke: color,
      "stroke-width": est.modo === "eje" ? 1.5 : 5, "stroke-dasharray": est.modo === "eje" ? "8 4" : "", "vector-effect": "non-scaling-stroke" }));
    const L = Math.hypot(cursor.p[0] - est.pend[0][0], cursor.p[1] - est.pend[0][1]);
    const t = s("text", { x: cursor.p[0] + 0.3, y: -(cursor.p[1] + 0.3), transform: "scale(1,-1)", "font-size": 0.35, fill: "var(--texto)" });
    t.textContent = `${L.toFixed(2)} m`; g.append(t);
  }
  if (cursor?.ajustado) g.append(s("circle", { cx: cursor.p[0], cy: cursor.p[1], r: 0.3, fill: "none", stroke: "var(--acento)",
    "stroke-width": 2, "vector-effect": "non-scaling-stroke" }));
}

$("#est-planta").addEventListener("mousemove", ev => {
  if (est.modo === "tramo" || est.modo === "borrar" || !est.modelo) return;
  const r = puntoModelo(ev); if (!r) return;
  pintarGuia(ajustar(r.p, r.escala));
});
/** Muro más cercano al punto (a menos de 15 px), del piso que se está viendo. */
function muroCercano(p, escala) {
  let mejor = null;
  for (const w of est.modelo.muros.filter(x => x.nivel === est.nivel)) {
    const [ax, ay] = w.inicio, [bx, by] = w.fin, dx = bx - ax, dy = by - ay, L2 = dx * dx + dy * dy || 1;
    const t = Math.max(0, Math.min(1, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2));
    const d = Math.hypot(p[0] - (ax + dx * t), p[1] - (ay + dy * t)) - w.espesor / 2;
    if (d <= 15 / escala && (!mejor || d < mejor.d)) mejor = { w, d };
  }
  return mejor?.w ?? null;
}

function marcoCercano(p, escala) {
  let mejor = null;
  for (const f of (est.modelo.marcos || []).filter(x => x.nivel === est.nivel && (x.origen || "").startsWith("dibujado en la app"))) {
    const [ax, ay] = f.inicio, [bx, by] = f.fin, dx = bx - ax, dy = by - ay, L2 = dx * dx + dy * dy || 1;
    const t = Math.max(0, Math.min(1, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2));
    const d = Math.hypot(p[0] - (ax + dx * t), p[1] - (ay + dy * t));
    if (d <= 15 / escala && (!mejor || d < mejor.d)) mejor = { f, d };
  }
  return mejor?.f ?? null;
}

$("#est-planta").addEventListener("click", ev => {
  if (est.modo === "tramo" && est.modelo) {          // clic en un espacio vacío: quitar la selección
    est.tramo = null; est.eje = null; est.muroSel = null; est.marcoSel = null; est.nuevo = null;
    pintarEstructura();
    return;
  }
  if (est.modo === "tramo" || !est.modelo || est.ocupado) return;
  const r = puntoModelo(ev); if (!r) return;
  if (est.modo === "borrar") {
    const w = muroCercano(r.p, r.escala), f = w ? null : marcoCercano(r.p, r.escala);
    est.muroSel = w?.id ?? null; est.marcoSel = f ? +f.origen.split("#").pop() - 1 : null;
    est.eje = null; est.tramo = null; est.nuevo = null;
    if (!w && !f) toast("No hay un muro ni un marco dibujado ahí");
    pintarEstructura();
    return;
  }
  const q = ajustar(r.p, r.escala).p;
  est.pend.push(q);
  if (est.pend.length === 2) {
    const [a, b] = est.pend;
    est.pend = [];
    if (Math.hypot(b[0] - a[0], b[1] - a[1]) < 0.3) { toast("El trazo es muy corto", true); pintarGuia(); return; }
    est.nuevo = { tipo: est.modo, inicio: a, fin: b };
    est.tramo = null; est.eje = null; est.muroSel = null; est.marcoSel = null;
    pintarDetalleEst();
  }
  pintarGuia();
});
$$("#est-modos button").forEach(b => b.addEventListener("click", () => {
  est.modo = b.dataset.modo; est.pend = []; est.nuevo = null;
  $$("#est-modos button").forEach(x => x.classList.toggle("activo", x === b));
  $("#est-ayuda").textContent = { tramo: "", borrar: "Haz clic sobre el muro que quieres eliminar (también los que están bajo un tramo).", eje: "Haz clic en el inicio y en el fin del eje (se ajusta a cruces y en horizontal/vertical).",
    muro: "Haz clic en el inicio y en el fin del muro o marco (se ajusta a cruces de ejes y extremos de muros)." }[est.modo];
  if (est.modelo) pintarEstructura();
}));
document.addEventListener("keydown", ev => {
  if (ev.key === "Escape" && est.modo !== "tramo") { est.pend = []; est.nuevo = null; pintarGuia(); pintarDetalleEst(); }
});

/** Clave de ejes_usuario para un eje mostrado (puede haber sido renombrado). */
function claveEje(nombre) {
  for (const [k, c] of Object.entries(est.ed.ejes)) if (c && c.nombre === nombre) return k;
  return nombre;
}

/** Cotas de ejes «1 6000 2 3650 5 …» (eje, distancia en mm al siguiente, eje…) <-> {eje: posición en m}. */
function cotasATexto(c) {
  const ord = Object.entries(c || {}).sort((a, b) => a[1] - b[1]);
  return ord.map(([n, v], i) => i ? `${Math.round((v - ord[i - 1][1]) * 1000)} ${n}` : n).join(" ");
}
function textoACotas(t) {
  const tok = t.trim().split(/[\s;,]+/).filter(Boolean);
  if (!tok.length) return {};
  const out = {}; let pos = 0, nombre = tok[0];
  out[nombre] = 0;
  for (let i = 1; i + 1 < tok.length; i += 2) {
    const d = parseFloat(tok[i].replace(",", "."));
    if (!isFinite(d)) throw new Error(`«${tok[i]}» no es una distancia (escribe eje, distancia en mm, eje…)`);
    pos += d > 50 ? d / 1000 : d;
    out[tok[i + 1]] = Math.round(pos * 10000) / 10000;
  }
  if (tok.length % 2 === 0) throw new Error("Falta el eje después de la última distancia");
  return out;
}
function panelCotas() {
  const c = est.ed.cotas || {};
  const v = h("input", { value: cotasATexto(c.verticales), placeholder: "1 6000 2 3650 5 2350 6 3000 7 …", style: "width:100%" });
  const hz = h("input", { value: cotasATexto(c.horizontales), placeholder: "A 1200 B 1250 C 1750 E …", style: "width:100%" });
  return h("div", { style: "margin-top:14px;font-size:13px" },
    h("strong", {}, "Cotas de ejes (medidas cerradas)"),
    h("div", { class: "tenue" }, "Eje, distancia en mm al siguiente, eje… como en la planta del calculista. Los ejes quedan ",
      "exactamente en sus cotas y todo el modelo (muros, puertas, ventanas, techo) se reajusta tramo a tramo entre ellos. ",
      "Déjalo vacío para usar las medidas del plano."),
    h("label", {}, "Ejes verticales (de izquierda a derecha)", v),
    h("label", {}, "Ejes horizontales (de abajo hacia arriba)", hz),
    h("button", { class: "pri", style: "margin-top:6px", disabled: est.ocupado, onclick: () => intentar(async () => {
      est.ed.cotas = { verticales: textoACotas(v.value), horizontales: textoACotas(hz.value) };
      await guardarEdiciones(Object.keys(est.ed.cotas.verticales).length || Object.keys(est.ed.cotas.horizontales).length
        ? "Cotas de ejes aplicadas" : "Cotas de ejes quitadas");
    }) }, "Aplicar cotas"));
}

async function guardarEdiciones(nota) {
  est.ocupado = true;
  $("#est-estado").textContent = "Recalculando…";
  try {
    const r = await api("PUT", P("/ediciones"), { ejes: est.ed.ejes, muros: est.ed.muros, quitar: est.ed.quitar, marcos: est.ed.marcos, editar: est.ed.editar,
      buhardilla: !!est.ed.buhardilla, cotas: est.ed.cotas || {} });
    mostrarErroresEntradas(r.errores);
    const c = await api("POST", P("/corridas"), { notas: nota });
    await cargarCorridas(c.n);
    await cargarEntradas();
    toast(c.ok ? `${nota} · corrida ${c.n}` : `Corrida ${c.n} con errores`, !c.ok);
  } catch (e) {
    toast(e.message, true);
  } finally {
    est.ocupado = false; est.nuevo = null;
    $("#est-estado").textContent = "";
    await intentar(cargarEstructura);
  }
}

function siguienteNombreEje(vertical) {
  const usados = new Set(est.modelo.ejes.map(e => e.nombre));
  if (vertical) { let n = 1; while (usados.has(String(n))) n++; return String(n); }
  const letras = "ABCDEFGHJKLMNPQRSTUVWXYZ";
  for (const l of letras) if (!usados.has(l)) return l;
  let n = 1; while (usados.has(`E${n}`)) n++; return `E${n}`;
}

function selectorLego(actual) {
  const muros = estado.catalogo?.muros || [];
  const def = actual ?? est.ultimoLego ?? muros.find(m => !m.estructural)?.nombre ?? muros[0]?.nombre;
  return h("select", {}, muros.map(m => h("option", { value: m.nombre, selected: m.nombre === def }, m.nombre)));
}

/** Panel cuando hay algo recién dibujado, un eje o un muro dibujado seleccionado. Devuelve true si lo pintó. */
function pintarPanelEdicion(box) {
  const m = est.modelo;
  if (est.nuevo?.tipo === "eje") {
    const { inicio: a, fin: b } = est.nuevo;
    const vertical = Math.abs(b[0] - a[0]) < Math.abs(b[1] - a[1]);
    const nombre = h("input", { value: siguienteNombreEje(vertical) });
    box.replaceChildren(h("div", { class: "form-est" }, h("h4", {}, "Nuevo eje"),
      h("div", { class: "tenue" }, `${Math.hypot(b[0] - a[0], b[1] - a[1]).toFixed(2)} m · ${vertical ? "vertical" : "horizontal"}`),
      h("label", {}, "Nombre", nombre),
      h("div", { class: "fila" },
        h("button", { class: "pri", onclick: () => {
          const n = nombre.value.trim();
          if (!n) return toast("Ponle un nombre al eje", true);
          if (m.ejes.some(e => e.nombre === n)) return toast(`Ya existe un eje ${n}`, true);
          est.ed.ejes[n] = { inicio: a.map(v => +v.toFixed(4)), fin: b.map(v => +v.toFixed(4)) };
          guardarEdiciones(`Eje ${n} agregado`);
        } }, "Agregar eje"),
        h("button", { class: "sec", onclick: () => { est.nuevo = null; pintarDetalleEst(); } }, "Cancelar"))));
    return true;
  }
  if (est.nuevo?.tipo === "muro") {
    const { inicio: a, fin: b } = est.nuevo;
    const QUE = { tabique: "Tabique (no estructural)", muro: "Muro estructural", momento: "Marco de momento",
      arriostrado: "Marco arriostrado en X" };
    const que = h("select", {}, Object.entries(QUE).map(([v, n]) => h("option", { value: v, selected: v === est.ultimoQue }, n)));
    const lego = h("select", {});
    const llenar = () => {
      const q = que.value;
      const lista = q === "momento" || q === "arriostrado"
        ? (estado.catalogo?.marcos || []).filter(t => t.sistema === (q === "momento" ? "momento" : "arriostrado_x"))
        : (estado.catalogo?.muros || []).slice().sort((x, y) => (!!y.estructural === (q === "muro")) - (!!x.estructural === (q === "muro")));
      lego.replaceChildren(...lista.map(t => h("option", { value: t.nombre, selected: t.nombre === est.ultimoLego }, t.nombre)));
      if (!lista.length) lego.append(h("option", { value: "" }, "(no hay legos de este tipo en el catálogo)"));
    };
    que.addEventListener("change", llenar); llenar();
    const pisos = h("select", {}, h("option", { value: "uno" }, `Solo ${est.nivel}`), h("option", { value: "todos" }, "Todos los pisos con planta"));
    box.replaceChildren(h("div", { class: "form-est" }, h("h4", {}, "Nuevo elemento"),
      h("div", { class: "tenue" }, `${Math.hypot(b[0] - a[0], b[1] - a[1]).toFixed(2)} m`),
      h("label", {}, "Qué es", que), h("label", {}, "Lego", lego), h("label", {}, "Pisos", pisos),
      h("div", { class: "fila" },
        h("button", { class: "pri", onclick: () => {
          if (!lego.value) return toast("Elige un lego (créalo en la pestaña Legos si no existe)", true);
          const niveles = pisos.value === "todos" ? [...new Set(m.muros.map(w => w.nivel))] : [est.nivel];
          const esMarco = que.value === "momento" || que.value === "arriostrado";
          for (const n of niveles) {
            if (esMarco) est.ed.marcos.push({ nivel: n, inicio: a, fin: b, tipo: lego.value });
            else est.ed.muros.push({ nivel: n, inicio: a, fin: b, tipo: lego.value, estructural: que.value === "muro" });
          }
          est.ultimoLego = lego.value; est.ultimoQue = que.value;
          guardarEdiciones(`${QUE[que.value]} ${lego.value} dibujado (${niveles.join(", ")})`);
        } }, "Agregar"),
        h("button", { class: "sec", onclick: () => { est.nuevo = null; pintarDetalleEst(); } }, "Cancelar"))));
    return true;
  }
  if (est.marcoSel != null) {
    const f0 = est.ed.marcos[est.marcoSel];
    const f = (m.marcos || []).find(x => x.origen === `dibujado en la app #${est.marcoSel + 1}`);
    if (!f0) { est.marcoSel = null; return false; }
    const lego = h("select", {}, (estado.catalogo?.marcos || []).map(t => h("option", { value: t.nombre, selected: t.nombre === f0.tipo },
      `${t.nombre} (${t.sistema === "momento" ? "momento" : "arriostrado"})`)));
    box.replaceChildren(h("div", { class: "form-est" }, h("h4", {}, `Marco dibujado ${f?.id ?? ""}`),
      h("div", { class: "tenue" }, `${Math.hypot(f0.fin[0] - f0.inicio[0], f0.fin[1] - f0.inicio[1]).toFixed(2)} m · ${f0.nivel}` +
        (f ? ` · ${f.vanos} vano(s) · ${f.techo === "horizontal" ? "viga horizontal" : `viga ${f.techo}`}` : "")),
      h("label", {}, "Lego", lego),
      h("div", { class: "fila" },
        h("button", { class: "pri", onclick: () => {
          f0.tipo = lego.value; guardarEdiciones(`Marco dibujado: ${lego.value}`);
        } }, "Guardar"),
        h("button", { class: "sec", onclick: () => {
          est.ed.marcos.splice(est.marcoSel, 1); est.marcoSel = null;
          guardarEdiciones("Marco dibujado eliminado");
        } }, "Eliminar marco"))));
    return true;
  }
  if (est.muroSel) {
    const w = m.muros.find(x => x.id === est.muroSel);
    if (!w) { est.muroSel = null; return false; }
    if (w.capa_cad !== "dibujado en la app") {
      const mismo = q => q.nivel === w.nivel && ((Math.hypot(q.inicio[0] - w.inicio[0], q.inicio[1] - w.inicio[1]) < 0.2 &&
        Math.hypot(q.fin[0] - w.fin[0], q.fin[1] - w.fin[1]) < 0.2) || (Math.hypot(q.inicio[0] - w.fin[0], q.inicio[1] - w.fin[1]) < 0.2 &&
        Math.hypot(q.fin[0] - w.inicio[0], q.fin[1] - w.inicio[1]) < 0.2));
      const iEd = est.ed.editar.findIndex(mismo);
      const lego = selectorLego(w.tipo);
      const caracter = h("select", {}, h("option", { value: "muro", selected: w.estructural }, "Muro estructural"),
        h("option", { value: "tabique", selected: !w.estructural }, "Tabique (no estructural)"));
      lego.addEventListener("change", () => { const t = (estado.catalogo?.muros || []).find(x => x.nombre === lego.value);
        caracter.value = t?.estructural ? "muro" : "tabique"; });
      box.replaceChildren(h("div", { class: "form-est" }, h("h4", {}, `Muro ${w.id}${w.editado ? " ✎" : ""}`),
        h("div", { class: "tenue" }, `Del plano (capa ${w.capa_cad}) · ${(w.espesor * 100).toFixed(0)} cm dibujado · ` +
          `${Math.hypot(w.fin[0] - w.inicio[0], w.fin[1] - w.inicio[1]).toFixed(2)} m · ${w.nivel}`),
        h("label", {}, "Lego", lego), h("label", {}, "Carácter", caracter),
        h("div", { class: "fila" },
          h("button", { class: "pri", onclick: () => {
            const e = { nivel: w.nivel, inicio: w.inicio, fin: w.fin, id: w.id, tipo: lego.value, estructural: caracter.value === "muro" };
            if (iEd >= 0) est.ed.editar[iEd] = e; else est.ed.editar.push(e);
            est.ultimoLego = lego.value;
            guardarEdiciones(`Muro ${w.id}: ${lego.value}`);
          } }, "Guardar cambios"),
          iEd >= 0 ? h("button", { class: "sec", onclick: () => {
            est.ed.editar.splice(iEd, 1);
            guardarEdiciones(`Muro ${w.id}: vuelve al del plano`);
          } }, "Volver al del plano") : null),
        h("div", { class: "fila" },
          h("button", { class: "pri", style: "background:#dc2626;border-color:#dc2626", onclick: () => {
            est.ed.quitar.push({ nivel: w.nivel, inicio: w.inicio, fin: w.fin, id: w.id });
            est.muroSel = null;
            guardarEdiciones(`Muro ${w.id} eliminado`);
          } }, "Eliminar muro"),
          h("button", { class: "sec", onclick: () => { est.muroSel = null; pintarEstructura(); } }, "Cancelar")),
        h("div", { class: "tenue" }, "Se quita del modelo (y sus vanos). Puedes restaurarlo desde la lista de tus cambios.")));
      return true;
    }
    const i = +w.id.split("-D").pop() - 1;
    if (!est.ed.muros[i]) { est.muroSel = null; return false; }
    const lego = selectorLego(w.tipo);
    const caracter = h("select", {}, h("option", { value: "tabique", selected: !w.estructural }, "Tabique (no estructural)"),
      h("option", { value: "muro", selected: w.estructural }, "Muro estructural"));
    box.replaceChildren(h("div", { class: "form-est" }, h("h4", {}, `Muro dibujado ${w.id}`),
      h("div", { class: "tenue" }, `${Math.hypot(w.fin[0] - w.inicio[0], w.fin[1] - w.inicio[1]).toFixed(2)} m · ${w.nivel}`),
      h("label", {}, "Lego", lego), h("label", {}, "Carácter", caracter),
      h("div", { class: "fila" },
        h("button", { class: "pri", onclick: () => {
          Object.assign(est.ed.muros[i], { tipo: lego.value, estructural: caracter.value === "muro" });
          guardarEdiciones(`Muro ${w.id}: ${lego.value}`);
        } }, "Guardar"),
        h("button", { class: "sec", onclick: () => {
          est.ed.muros.splice(i, 1); est.muroSel = null;
          guardarEdiciones(`Muro ${w.id} eliminado`);
        } }, "Eliminar muro"))));
    return true;
  }
  if (est.eje) {
    const e = m.ejes.find(x => x.nombre === est.eje);
    if (!e) { est.eje = null; return false; }
    const clave = claveEje(e.nombre);
    const previo = est.ed.ejes[clave] || {};
    const vertical = Math.abs(e.fin[0] - e.inicio[0]) < Math.abs(e.fin[1] - e.inicio[1]);
    const pos = vertical ? (e.inicio[0] + e.fin[0]) / 2 : (e.inicio[1] + e.fin[1]) / 2;
    const nombre = h("input", { value: e.nombre });
    const mover = h("input", { type: "number", step: "0.05", value: "0" });
    const cruzan = m.ejes.filter(o => o !== e && Math.abs((e.fin[0] - e.inicio[0]) * (o.fin[1] - o.inicio[1]) -
      (e.fin[1] - e.inicio[1]) * (o.fin[0] - o.inicio[0])) > 1e-6);
    const opcionesEje = actual => [h("option", { value: "" }, "(como está)"),
      ...cruzan.map(o => h("option", { value: o.nombre, selected: o.nombre === actual }, `eje ${o.nombre}`))];
    const desde = h("select", {}, opcionesEje(previo.desde)), hasta = h("select", {}, opcionesEje(previo.hasta));
    const deUsuario = !!previo.inicio && !(e.origen || "").startsWith("editado");
    box.replaceChildren(h("div", { class: "form-est" }, h("h4", {}, `Eje ${e.nombre}`),
      h("div", { class: "tenue" }, `${e.origen || "plano"} · ${vertical ? "vertical, x" : "horizontal, y"} = ${pos.toFixed(2)} m · ` +
        `${Math.hypot(e.fin[0] - e.inicio[0], e.fin[1] - e.inicio[1]).toFixed(2)} m de largo`),
      h("label", {}, "Nombre", nombre),
      h("label", {}, `Mover (m, ${vertical ? "+ a la derecha" : "+ hacia arriba"})`, mover),
      h("div", { class: "fila" }, h("label", {}, "Desde el eje", desde), h("label", {}, "Hasta el eje", hasta)),
      h("div", { class: "tenue" }, "El eje se extiende o recorta para empezar y terminar en esos ejes (sobresale 60 cm)."),
      h("div", { class: "fila" },
        h("button", { class: "pri", onclick: () => {
          const c = { ...previo };
          const dm = +mover.value || 0;
          if (dm) c.posicion = +(pos + dm).toFixed(4);
          if (desde.value) c.desde = desde.value; else delete c.desde;
          if (hasta.value) c.hasta = hasta.value; else delete c.hasta;
          const n = nombre.value.trim();
          if (n && n !== e.nombre) { if (m.ejes.some(o => o.nombre === n)) return toast(`Ya existe un eje ${n}`, true); c.nombre = n; }
          est.ed.ejes[clave] = c;
          est.eje = n || e.nombre;
          guardarEdiciones(`Eje ${e.nombre} editado`);
        } }, "Guardar cambios"),
        h("button", { class: "sec", onclick: () => {
          if (deUsuario) delete est.ed.ejes[clave]; else est.ed.ejes[clave] = null;
          est.eje = null;
          guardarEdiciones(`Eje ${e.nombre} eliminado`);
        } }, "Eliminar eje"),
        clave in est.ed.ejes && !deUsuario ? h("button", { class: "sec", onclick: () => {
          delete est.ed.ejes[clave]; est.eje = null;
          guardarEdiciones(`Eje ${e.nombre}: vuelve a como viene del plano`);
        } }, "Volver al del plano") : null)));
    return true;
  }
  return false;
}

function opcionesTramo(t, actual, conIgual, propuestaTxt) {
  const elegido = actual ?? (conIgual ? "" : "auto");
  const op = (v, n) => h("option", { value: v, selected: v === elegido }, n);
  const ops = conIgual ? [op("", "Igual que todos los pisos")] : [op("auto", `Automático (propuesta: ${propuestaTxt})`)];
  const legos = (estado.catalogo?.muros || []).map(m => m.nombre);
  const grupo = (base, titulo) => h("optgroup", { label: titulo }, ...legos.map(n => op(`${base}:${n}`, n)));
  return [...ops, ...Object.entries(TIPOLOGIA).map(([k, v]) => op(k, v.nombre)),
    ...(legos.length ? [grupo("tabique", "Tabique con el lego…"), grupo("muro", "Muro estructural con el lego…")] : [])];
}

function pintarDetalleEst() {
  const box = $("#est-detalle");
  if (pintarPanelEdicion(box)) return;
  const t = est.modelo.tramos.find(x => x.id === est.tramo);
  if (!t) {
    const nEjes = Object.keys(est.ed.ejes).length, nMuros = est.ed.muros.length + est.ed.quitar.length + est.ed.marcos.length + est.ed.editar.length;
    const fijados = (est.modelo.ejes_generados || est.modelo.ejes || []).some(e => e.origen === "fijado");
    const notaEjes = h("div", { class: "tenue", style: "margin-top:10px" },
      fijados ? "Ejes fijados en el proyecto: cambiar capas o el plano no los mueve ni renombra. "
              : "Los ejes se fijan en el proyecto apenas editas la estructuración. ",
      fijados ? h("button", { class: "sec", style: "padding:1px 8px;font-size:12px", onclick: () => intentar(async () => {
        if (!confirm("¿Volver a generar los ejes desde el plano? Tus elecciones de tramos y ediciones de ejes pueden dejar de calzar.")) return;
        await api("POST", P("/ejes/regenerar"));
        const c = await api("POST", P("/corridas"), { notas: "Ejes regenerados desde el plano" });
        await cargarCorridas(c.n); await cargarEstructura();
      }) }, "Regenerar ejes desde el plano") : null);
    box.replaceChildren(h("p", { class: "tenue" }, "Selecciona un tramo, la burbuja de un eje o un muro en la planta, o usa ",
      h("strong", {}, "＋ Agregar eje"), " / ", h("strong", {}, "✎ Dibujar muro"), " / ", h("strong", {}, "🗑 Borrar muro"), "."),
      nEjes || nMuros ? h("div", {}, h("strong", {}, "Tus cambios sobre el plano"),
        h("ul", { class: "lista-dibujados" },
          ...Object.entries(est.ed.ejes).map(([k, c]) => h("li", {}, c === null ? `Eje ${k}: eliminado` :
            c.inicio && !est.modelo.ejes.some(e => e.nombre === k && (e.origen || "").startsWith("editado")) ? `Eje ${c.nombre || k}: agregado` :
            `Eje ${k}: ${[c.posicion != null && "movido", (c.desde || c.hasta) && `entre ${c.desde || "…"} y ${c.hasta || "…"}`,
              c.nombre && `renombrado ${c.nombre}`].filter(Boolean).join(", ")}`)),
          ...est.ed.muros.map((w, i) => h("li", {}, `Muro ${w.nivel}-D${String(i + 1).padStart(3, "0")}: ${w.tipo} (${w.nivel})`)),
          ...est.ed.marcos.map(f => h("li", {}, `Marco dibujado: ${f.tipo} (${f.nivel})`)),
          ...est.ed.editar.map((q, i) => h("li", {}, `Muro ${q.id ?? ""} (${q.nivel}) → ${q.tipo}${q.estructural ? " (estructural)" : ""} `,
            h("button", { class: "sec", style: "padding:1px 8px;font-size:12px", onclick: () => {
              est.ed.editar.splice(i, 1); guardarEdiciones(`Muro ${q.id ?? ""}: vuelve al del plano`); } }, "Deshacer"))),
          ...est.ed.quitar.map((q, i) => h("li", {}, `Muro ${q.id ?? ""} (${q.nivel}) eliminado `,
            h("button", { class: "sec", style: "padding:1px 8px;font-size:12px", onclick: () => {
              est.ed.quitar.splice(i, 1);
              guardarEdiciones(`Muro ${q.id ?? ""} restaurado`);
            } }, "Restaurar")))),
        h("button", { class: "sec", style: "margin-top:6px", onclick: () => {
          if (!confirm("¿Borrar todos tus ejes y muros dibujados y volver a lo que viene del plano?")) return;
          est.ed = { ejes: {}, muros: [], quitar: [], marcos: [], editar: [], cotas: est.ed.cotas || {} };
          guardarEdiciones("Ejes y muros: vuelven a los del plano");
        } }, "Deshacer todos mis cambios")) : null, notaEjes,
      h("label", { style: "display:flex;gap:8px;align-items:flex-start;margin-top:12px;font-size:13px" },
        h("input", { type: "checkbox", checked: !!est.ed.buhardilla, disabled: est.ocupado, onchange: ev => {
          est.ed.buhardilla = ev.target.checked;
          guardarEdiciones(ev.target.checked ? "Nivel buhardilla: muros hasta la cubierta" : "Nivel buhardilla: libre");
        } }),
        h("span", {}, h("strong", {}, "Nivel buhardilla"), " — completar los muros del último piso hasta la cubierta (frontones), ",
          "con su entramado siguiendo la pendiente. Por defecto queda libre: los muros llegan horizontales a su nivel.")),
      panelCotas());
    return;
  }
  const niveles = Object.keys(t.niveles);
  const propuestas = [...new Set(niveles.map(n => nombreTipologia(t.niveles[n].propuesta)))].join(" / ");
  const todos = h("select", { disabled: est.ocupado }, opcionesTramo(t, est.elecciones[t.id], false, propuestas));
  todos.addEventListener("change", () => {
    if (todos.value === "auto") delete est.elecciones[t.id]; else est.elecciones[t.id] = todos.value;
    aplicarTramos(`Tramo ${t.id}: ${todos.value === "auto" ? "automático" : nombreTipologia(todos.value)}`);
  });
  // tramo sin muro en el plano: agregar uno con un lego del catálogo (todos los pisos)
  const sinMuro = niveles.every(n => (t.niveles[n].cobertura_muros ?? 0) < 0.3 && !["muro", "tabique"].includes(t.niveles[n].final));
  let agregar = null;
  if (sinMuro && (estado.catalogo?.muros || []).length) {
    const lego = h("select", {}, estado.catalogo.muros.map(m => h("option", { value: m.nombre }, m.nombre)));
    const caracter = h("select", {}, h("option", { value: "muro" }, "Muro estructural"), h("option", { value: "tabique" }, "Tabique (no estructural)"));
    const sinc = () => { const m = estado.catalogo.muros.find(x => x.nombre === lego.value); caracter.value = m?.estructural ? "muro" : "tabique"; };
    lego.addEventListener("change", sinc); sinc();
    agregar = h("div", { class: "agregar-muro" },
      h("strong", {}, "＋ Agregar muro en este tramo"),
      h("div", { class: "tenue" }, "En el plano no hay muro aquí. Elige el lego y se crea a lo largo del tramo, en todos los pisos."),
      lego, caracter,
      h("button", { class: "pri", disabled: est.ocupado, onclick: () => {
        est.elecciones[t.id] = `${caracter.value}:${lego.value}`;
        aplicarTramos(`Tramo ${t.id}: se agrega ${nombreTipologia(est.elecciones[t.id])}`);
      } }, "Agregar muro"));
  }
  // muros del plano (o dibujados) sobre este tramo en el piso que se ve: se pueden eliminar aquí
  const idsTramo = t.niveles[est.nivel]?.muros || [];
  const murosTramo = est.modelo.muros.filter(w => idsTramo.includes(w.id));
  const listaMuros = murosTramo.length ? h("div", { style: "margin-top:8px" }, h("strong", {}, `Muros en este tramo (${est.nivel})`),
    h("ul", { class: "lista-dibujados" }, ...murosTramo.map(w => h("li", {}, `${w.id} · ${w.tipo} `,
      h("button", { class: "sec", style: "padding:1px 8px;font-size:12px", onclick: () => {
        est.muroSel = w.id; est.tramo = null; est.marcoSel = null; pintarEstructura(); } }, "Editar"), " ",
      h("button", { class: "sec", style: "padding:1px 8px;font-size:12px", disabled: est.ocupado, onclick: () => {
        if (w.capa_cad === "dibujado en la app") est.ed.muros.splice(+w.id.split("-D").pop() - 1, 1);
        else est.ed.quitar.push({ nivel: w.nivel, inicio: w.inicio, fin: w.fin, id: w.id });
        guardarEdiciones(`Muro ${w.id} eliminado`);
      } }, "Eliminar"))))) : null;
  // marcos dibujados sobre este tramo (colineales y superpuestos)
  const sobre = (a, b) => {
    const ux = (t.fin[0] - t.inicio[0]) / t.largo, uy = (t.fin[1] - t.inicio[1]) / t.largo;
    const d = q => Math.abs((q[0] - t.inicio[0]) * uy - (q[1] - t.inicio[1]) * ux);
    const pr = q => (q[0] - t.inicio[0]) * ux + (q[1] - t.inicio[1]) * uy;
    if (d(a) > 0.15 || d(b) > 0.15) return false;
    const [p0, p1] = [pr(a), pr(b)].sort((x, y) => x - y);
    return Math.min(p1, t.largo) - Math.max(p0, 0) > 0.2;
  };
  const marcosTramo = (est.modelo.marcos || []).filter(f => f.nivel === est.nivel && (f.origen || "").startsWith("dibujado en la app") && sobre(f.inicio, f.fin));
  const listaMarcos = marcosTramo.length ? h("div", { style: "margin-top:8px" }, h("strong", {}, `Marcos dibujados aquí (${est.nivel})`),
    h("ul", { class: "lista-dibujados" }, ...marcosTramo.map(f => {
      const i = +f.origen.split("#").pop() - 1;
      return h("li", {}, `${f.id} · ${f.tipo} `,
        h("button", { class: "sec", style: "padding:1px 8px;font-size:12px", onclick: () => {
          est.marcoSel = i; est.tramo = null; pintarEstructura(); } }, "Editar"), " ",
        h("button", { class: "sec", style: "padding:1px 8px;font-size:12px", disabled: est.ocupado, onclick: () => {
          est.ed.marcos.splice(i, 1); guardarEdiciones(`Marco ${f.id} eliminado`); } }, "Eliminar"));
    }))) : null;
  box.replaceChildren(
    h("h4", {}, `Tramo ${t.id}`),
    h("div", { class: "tenue" }, `Eje ${t.eje} entre ${t.entre[0]} y ${t.entre[1]} · ${t.largo.toFixed(2)} m · dirección ${t.direccion}`),
    ...[agregar, listaMuros, listaMarcos].filter(Boolean),
    h("label", { style: "display:flex;flex-direction:column;gap:4px;margin-top:10px" }, h("strong", {}, "Todos los pisos"), todos),
    ...niveles.map(n => {
      const inf = t.niveles[n];
      const sel = h("select", { disabled: est.ocupado }, opcionesTramo(t, est.elecciones[`${t.id}@${n}`], true));
      sel.addEventListener("change", () => {
        const k = `${t.id}@${n}`;
        if (!sel.value) delete est.elecciones[k]; else est.elecciones[k] = sel.value;
        aplicarTramos(`Tramo ${t.id} en ${n}: ${sel.value ? nombreTipologia(sel.value) : "igual que todos"}`);
      });
      return h("div", { class: "piso" },
        h("div", {}, h("strong", {}, n), " · resultado: ", chipTipo(inf.final, inf.eleccion !== "auto", inf.tipo_muro)),
        inf.muro_quitado?.length ? h("div", { class: "nocumple", style: "margin:4px 0" },
          `⚠ Elegiste ${nombreTipologia(inf.final_elegido, inf.tipo_muro_elegido)}, pero su muro está eliminado en tus cambios `
          + `(${[...new Set(inf.muro_quitado.map(k => est.ed.quitar[k]?.id || `n.º ${k + 1}`))].join(", ")}): `
          + "en el modelo no hay muro aquí, ni sus puertas o ventanas. Restáuralo, o elige «Sin elemento» si no va muro. ",
          h("button", { class: "sec", style: "padding:1px 8px;font-size:12px", disabled: est.ocupado, onclick: () => {
            [...inf.muro_quitado].sort((x, y) => y - x).forEach(k => est.ed.quitar.splice(k, 1));
            guardarEdiciones(`Tramo ${t.id}: muro restaurado`);
          } }, "Restaurar el muro")) : null,
        h("div", { class: "tenue" }, `Propuesta: ${nombreTipologia(inf.propuesta)}. ${inf.motivo}.`),
        h("label", {}, "Solo este piso", sel));
    }));
}

/** Tramo de referencia para la elevación: el seleccionado, o uno del eje / muro / marco seleccionado. */
function tramoDeSeleccion() {
  const m = est.modelo;
  const t = m.tramos.find(x => x.id === est.tramo);
  if (t) return t;
  if (est.eje) return m.tramos.find(x => x.eje === est.eje) ?? null;
  const linea = est.muroSel ? m.muros.find(w => w.id === est.muroSel)
    : est.marcoSel != null ? (m.marcos || []).find(f => f.origen === `dibujado en la app #${est.marcoSel + 1}`) : null;
  if (!linea) return null;
  return m.tramos.find(x => {
    const L = x.largo, ux = (x.fin[0] - x.inicio[0]) / L, uy = (x.fin[1] - x.inicio[1]) / L;
    const d = q => Math.abs((q[0] - x.inicio[0]) * uy - (q[1] - x.inicio[1]) * ux);
    return d(linea.inicio) < 0.3 && d(linea.fin) < 0.3;
  }) ?? null;
}

function pintarElevacionEst() {
  const m = est.modelo, svg = $("#est-elevacion");
  const t0 = tramoDeSeleccion();
  if (!t0) { svg.replaceChildren(); $("#est-eje-tit").textContent = "(selecciona un tramo)"; return; }
  $("#est-eje-tit").textContent = t0.eje;
  const delEje = m.tramos.filter(x => x.eje === t0.eje);
  const ux = (t0.fin[0] - t0.inicio[0]) / t0.largo, uy = (t0.fin[1] - t0.inicio[1]) / t0.largo;
  const origen = delEje.reduce((a, x) => Math.min(a, (x.inicio[0] - t0.inicio[0]) * ux + (x.inicio[1] - t0.inicio[1]) * uy), 0);
  const pos = p => (p[0] - t0.inicio[0]) * ux + (p[1] - t0.inicio[1]) * uy - origen;
  const cota = Object.fromEntries(m.niveles.map(n => [n.nombre, n.cota]));
  const orden = m.niveles.map(n => n.nombre);
  const g = s("g", {});
  let maxX = 0, maxZ = 0;
  const linea = (x1, z1, x2, z2, color, ancho, extra = {}) => g.append(s("line", { x1, y1: -z1, x2, y2: -z2, stroke: color,
    "stroke-width": ancho, "vector-effect": "non-scaling-stroke", ...extra }));
  for (const t of delEje) {
    const a = pos(t.inicio), b = pos(t.fin), x0 = Math.min(a, b), x1 = Math.max(a, b);
    maxX = Math.max(maxX, x1);
    for (const [n, inf] of Object.entries(t.niveles)) {
      const sup = orden[orden.indexOf(n) + 1];
      if (sup === undefined) continue;
      const z0 = cota[n], z1 = cota[sup]; maxZ = Math.max(maxZ, z1);
      const c = TIPOLOGIA[inf.final].color;
      if (inf.final === "muro") g.append(s("rect", { x: x0, y: -z1, width: x1 - x0, height: z1 - z0, fill: c, "fill-opacity": 0.55 }));
      if (inf.final === "tabique") {
        g.append(s("rect", { x: x0, y: -z1, width: x1 - x0, height: z1 - z0, fill: c, "fill-opacity": 0.18 }));
        // pies derechos cada 40 cm (indicativo)
        for (let x = x0 + 0.4; x < x1 - 0.05; x += 0.4) linea(x, z0, x, z1, c, 1);
      }
      // marcos: fondo del color de la tipología; la geometría real (columnas, vigas, diagonales) se dibuja abajo
      if (inf.final === "momento" || inf.final === "arriostrado")
        g.append(s("rect", { x: x0, y: -z1, width: x1 - x0, height: z1 - z0, fill: c, "fill-opacity": 0.12 }));
      if (inf.final === "ninguno") g.append(s("rect", { x: x0, y: -z1, width: x1 - x0, height: z1 - z0, fill: "none",
        stroke: c, "stroke-dasharray": "4 3", "vector-effect": "non-scaling-stroke" }));
      if (t.id === est.tramo) g.append(s("rect", { x: x0, y: -z1, width: x1 - x0, height: z1 - z0, fill: "none",
        stroke: "var(--acento)", "stroke-width": 2.5, "vector-effect": "non-scaling-stroke" }));
      const r = s("rect", { x: x0, y: -z1, width: x1 - x0, height: z1 - z0, fill: "transparent", style: "cursor:pointer" });
      const tit = s("title"); tit.textContent = `${t.id} · ${n}: ${nombreTipologia(inf.final, inf.tipo_muro)}\n${inf.motivo}`; r.append(tit);
      r.addEventListener("click", () => { est.tramo = t.id; est.eje = null; est.muroSel = null; est.marcoSel = null; est.nuevo = null; pintarEstructura(); });
      g.append(r);
    }
    for (const [x, nombre] of [[pos(t.inicio), t.entre[0]], [pos(t.fin), t.entre[1]]]) {
      const tx = s("text", { x, y: 0.55, "font-size": 0.32, "text-anchor": "middle", fill: "var(--tenue)" });
      tx.textContent = nombre; g.append(tx);
    }
  }
  const enEje = q => Math.abs((q[0] - t0.inicio[0]) * uy - (q[1] - t0.inicio[1]) * ux) < 0.3;
  const enEjeM = enEje;
  // muros sobre este eje: con su altura y vanos; clic para seleccionarlos (editar o eliminar)
  const cotaN = Object.fromEntries(m.niveles.map(n => [n.nombre, n.cota]));
  for (const w of m.muros.filter(w => enEjeM(w.inicio) && enEjeM(w.fin))) {
    const a = pos(w.inicio), b = pos(w.fin), x0 = Math.min(a, b), x1 = Math.max(a, b);
    const z0 = cotaN[w.nivel] ?? 0, z1 = w.nivel_superior != null ? cotaN[w.nivel_superior] : z0 + (w.altura ?? 2.6);
    maxX = Math.max(maxX, x1); maxZ = Math.max(maxZ, z1);
    const sel = w.id === est.muroSel;
    const r = s("rect", { x: x0, y: -z1, width: x1 - x0, height: z1 - z0, fill: sel ? "#dc2626" : (w.estructural ? "#94a3b8" : "#14b8a6"),
      "fill-opacity": sel ? 0.55 : 0.35, stroke: sel ? "#dc2626" : "none", "stroke-width": 2, "vector-effect": "non-scaling-stroke",
      style: "cursor:pointer" });
    const tt = s("title"); tt.textContent = `${w.id} · ${w.tipo}${w.editado ? " (editado)" : ""} — clic para editar o eliminar`; r.append(tt);
    r.addEventListener("click", ev => { ev.stopPropagation(); est.muroSel = w.id; est.tramo = null; est.eje = null;
      est.marcoSel = null; est.nuevo = null; pintarPlantaEst(); pintarDetalleEst(); pintarElevacionEst(); });
    g.append(r);
    for (const ab of (m.aberturas || []).filter(x => x.muro === w.id)) {
      const xc = pos(ab.centro);
      g.append(s("rect", { x: xc - ab.ancho / 2, y: -(z0 + ab.antepecho + ab.alto), width: ab.ancho, height: ab.alto,
        fill: "var(--superficie)", stroke: "var(--tenue)", "stroke-width": 1, "vector-effect": "non-scaling-stroke", "pointer-events": "none" }));
    }
  }
  // marcos reales sobre este eje (de tramos, del plano o dibujados): columnas, vigas (también a dos aguas) y diagonales

  for (const f of (m.marcos || []).filter(f => enEje(f.inicio) && enEje(f.fin))) {
    const c = TIPOLOGIA[f.sistema === "momento" ? "momento" : "arriostrado"].color;
    const dib = (f.origen || "").startsWith("dibujado");
    for (const col of f.columnas) { const x = pos(col.punto); linea(x, col.z0, x, col.z1, "var(--texto)", 3); maxZ = Math.max(maxZ, col.z1); maxX = Math.max(maxX, x); }
    for (const v of f.vigas) { linea(pos(v.inicio), v.inicio[2], pos(v.fin), v.fin[2], dib ? "#7c3aed" : c, 3); maxZ = Math.max(maxZ, v.inicio[2], v.fin[2]); }
    for (const d of f.diagonales || []) linea(pos(d.inicio), d.inicio[2], pos(d.fin), d.fin[2], c, 1.5);
  }
  for (const n of m.niveles) {
    if (n.cota > maxZ + 1e-6) continue;
    linea(-0.3, n.cota, maxX + 0.3, n.cota, "var(--tenue)", 0.8, { "stroke-dasharray": "4 3" });
    const tx = s("text", { x: -0.45, y: -n.cota, "font-size": 0.3, "text-anchor": "end", "dominant-baseline": "middle", fill: "var(--tenue)" });
    tx.textContent = `${n.nombre} ${n.cota.toFixed(2)}`; g.append(tx);
  }
  svg.replaceChildren(g);
  svg.setAttribute("viewBox", `${-2.2} ${-maxZ - 0.6} ${maxX + 3} ${maxZ + 1.4}`);
  svg.setAttribute("preserveAspectRatio", "xMidYMid meet");
}

function pintarTablaEst() {
  const m = est.modelo;
  const niveles = [...new Set(m.tramos.flatMap(t => Object.keys(t.niveles)))];
  $("#est-tabla thead").replaceChildren(h("tr", {}, h("th", {}, "Tramo"), h("th", {}, "Largo"), h("th", {}, "Dir."),
    ...niveles.map(n => h("th", {}, n)), h("th", {}, `Motivo (${est.nivel})`)));
  $("#est-tabla tbody").replaceChildren(...m.tramos.map(t => h("tr", { class: t.id === est.tramo ? "sel" : "",
      onclick: () => { est.tramo = t.id; est.eje = null; est.muroSel = null; est.marcoSel = null; est.nuevo = null; pintarEstructura(); } },
    h("td", {}, h("strong", {}, t.id)), h("td", {}, `${t.largo.toFixed(2)} m`), h("td", {}, t.direccion),
    ...niveles.map(n => h("td", {}, t.niveles[n] ? chipTipo(t.niveles[n].final, t.niveles[n].eleccion !== "auto", t.niveles[n].tipo_muro) : "—")),
    h("td", { class: "tenue" }, t.niveles[est.nivel]?.motivo ?? ""))));
}

/** Guarda las elecciones y recalcula el modelo (una corrida nueva con nota). */
async function aplicarTramos(nota) {
  est.ocupado = true;
  $("#est-estado").textContent = "Recalculando…";
  pintarDetalleEst();
  try {
    const r = await api("PUT", P("/tramos"), { elecciones: est.elecciones });
    mostrarErroresEntradas(r.errores);
    const c = await api("POST", P("/corridas"), { notas: nota });
    await cargarCorridas(c.n);
    await cargarEntradas();
    toast(c.ok ? `${nota} · corrida ${c.n}` : `Corrida ${c.n} con errores`, !c.ok);
  } catch (e) {
    toast(e.message, true);
  } finally {
    est.ocupado = false;
    $("#est-estado").textContent = "";
    await intentar(cargarEstructura);
  }
}

// ------------------------------------------------------------------ marcos de acero
const ROLES_MARCO = { columna: "Columna", viga: "Viga", diagonal: "Diagonal" };
const FORMAS = { W: "W / I (doble T)", C: "C (canal)", L: "L (ángulo)", tubo: "Tubo", rectangular: "Rectangular", circular: "Circular" };

/** Esquema del marco (2 vanos): columnas, vigas, nudos de momento o cruz de diagonales. */
function esquemaMarco(svg, sistema, techo = "horizontal", pilar = true) {
  const S = (t, a) => { const e = document.createElementNS("http://www.w3.org/2000/svg", t); for (const k in a) e.setAttribute(k, a[k]); return e; };
  const dosAguas = techo === "dos_aguas";
  // dos aguas sin pilar central: un solo vano libre bajo la cumbrera
  const xs = dosAguas && !pilar ? [15, 205] : [15, 110, 205], y0 = 98;
  const ys = dosAguas ? (pilar ? [44, 12, 44] : [44, 44]) : [14, 14, 14];
  const hijos = [S("line", { x1: 5, y1: y0 + 4, x2: 215, y2: y0 + 4, class: "suelo" })];
  if (sistema === "arriostrado_x")
    for (let i = 0; i < xs.length - 1; i++) {
      hijos.push(S("line", { x1: xs[i], y1: y0, x2: xs[i + 1], y2: ys[i + 1], class: "dia" }));
      hijos.push(S("line", { x1: xs[i + 1], y1: y0, x2: xs[i], y2: ys[i], class: "dia" }));
    }
  xs.forEach((x, i) => hijos.push(S("line", { x1: x, y1: y0, x2: x, y2: ys[i], class: "col" })));
  if (dosAguas && !pilar) {        // viga a dos aguas con cumbrera sin columna
    hijos.push(S("line", { x1: xs[0], y1: ys[0], x2: 110, y2: 12, class: "vig" }));
    hijos.push(S("line", { x1: 110, y1: 12, x2: xs[1], y2: ys[1], class: "vig" }));
  } else for (let i = 0; i < xs.length - 1; i++) hijos.push(S("line", { x1: xs[i], y1: ys[i], x2: xs[i + 1], y2: ys[i + 1], class: "vig" }));
  if (sistema === "momento") xs.forEach((x, i) => hijos.push(S("rect", { x: x - 6, y: ys[i] - 1, width: 12, height: 12, class: "nudo" })));
  else xs.forEach((x, i) => hijos.push(S("circle", { cx: x, cy: ys[i] + 5, r: 4, fill: "var(--superficie)", stroke: "var(--texto)", "stroke-width": 2 })));
  svg.replaceChildren(...hijos);
  return svg;
}

function tarjetaMarco(t) {
  const svg = esquemaMarco(document.createElementNS("http://www.w3.org/2000/svg", "svg"), t.sistema);
  svg.setAttribute("viewBox", "0 0 220 110"); svg.setAttribute("class", "esquema-marco");
  const roles = ["columna", "viga"].concat(t.sistema === "arriostrado_x" ? ["diagonal"] : []);
  return h("div", { class: "lego", "data-nombre": t.nombre },
    h("h5", {}, t.nombre),
    h("div", { class: "etiquetas" },
      h("span", { class: "etiqueta" }, t.sistema === "momento" ? "marco de momento" : "arriostrado en X"),
      h("span", { class: "etiqueta" }, t.material),
      t.vano_maximo ? h("span", { class: "etiqueta" }, `vano máx. ${t.vano_maximo} m`) : null,
      t.techo === "dos_aguas" ? h("span", { class: "etiqueta" }, `viga a dos aguas${t.pendiente ? ` ${t.pendiente}°` : ""}` +
        (t.pilar_central ? " · con pilar central" : " · sin pilar central")) : null),
    svg,
    h("ul", {}, roles.map(r => {
      const p = t[r] || {};
      return h("li", {}, `${ROLES_MARCO[r]}: ${p.perfil || FORMAS[p.forma] || p.forma} · ${Math.round(p.b * 1000)}×${Math.round(p.h * 1000)} mm` +
        (p.familia ? ` · ${p.familia}` : ""));
    })),
    h("div", { class: "acciones-lego" },
      h("button", { class: "sec", onclick: () => abrirEditorMarco(t, false) }, "Editar"),
      h("button", { class: "sec", onclick: () => abrirEditorMarco(t, true) }, "Duplicar"),
      h("button", { class: "sec", onclick: () => intentar(async () => {
        if (!confirm(`¿Eliminar el lego "${t.nombre}"?`)) return;
        await api("DELETE", `/api/catalogo/marcos/${encodeURIComponent(t.nombre)}`);
        toast(`"${t.nombre}" eliminado`);
        await recargarTodo();
      }) }, "Eliminar")));
}

const editorMarco = { original: null };

function abrirEditorMarco(t, duplicar) {
  editorMarco.original = t && !duplicar ? t.nombre : null;
  $("#marco-titulo").textContent = (t ? (duplicar ? "Duplicar" : "Editar") : "Nuevo") + " marco de acero";
  $("#marco-nombre").value = t ? (duplicar ? `${t.nombre} (copia)` : t.nombre) : "";
  $("#marco-sistema").value = t?.sistema ?? "momento";
  const metales = estado.catalogo.materiales.filter(m => /metal|acero/i.test(m.clase ?? ""));
  $("#marco-material").replaceChildren(...(metales.length ? metales : estado.catalogo.materiales)
    .map(m => h("option", { value: m.nombre, selected: m.nombre === t?.material }, m.nombre)));
  $("#marco-vano").value = t?.vano_maximo ?? "";
  $("#marco-techo").value = t?.techo ?? "horizontal";
  $("#marco-pendiente").value = t?.pendiente ?? "";
  $("#marco-pilar").value = t?.pilar_central ? "si" : "no";
  const base = { columna: { forma: "W", b: 0.2, h: 0.2 }, viga: { forma: "W", b: 0.1, h: 0.3 }, diagonal: { forma: "L", b: 0.075, h: 0.075 } };
  $("#marco-perfiles tbody").replaceChildren(...Object.keys(ROLES_MARCO).map(rol => {
    const p = t?.[rol] ?? base[rol];
    return h("tr", { "data-rol": rol },
      h("td", {}, h("strong", {}, ROLES_MARCO[rol])),
      h("td", {}, h("input", { "data-k": "perfil", value: p.perfil ?? "", placeholder: "ej. W310X21" })),
      h("td", {}, h("select", { "data-k": "forma" }, Object.entries(FORMAS).map(([v, n]) => h("option", { value: v, selected: v === p.forma }, n)))),
      h("td", {}, h("input", { "data-k": "b", type: "number", step: "1", min: "1", value: Math.round((p.b ?? 0.1) * 1000) })),
      h("td", {}, h("input", { "data-k": "h", type: "number", step: "1", min: "1", value: Math.round((p.h ?? 0.1) * 1000) })),
      h("td", {}, h("input", { "data-k": "familia", value: p.familia ?? "", placeholder: "opcional" })));
  }));
  // al cambiar la forma de un perfil, la familia anterior ya no corresponde
  $$('#marco-perfiles select[data-k="forma"]').forEach(sel => sel.addEventListener("change", () => {
    sel.closest("tr").querySelector('[data-k="familia"]').value = "";
  }));
  actualizarSistemaMarco();
  $("#marco-error").classList.add("oculto");
  $("#dlg-marco").showModal();
}

function actualizarSistemaMarco() {
  const sis = $("#marco-sistema").value, techo = $("#marco-techo").value, pilar = $("#marco-pilar").value === "si";
  esquemaMarco($("#marco-esquema"), sis, techo, pilar);
  $("#marco-pendiente").closest("label").classList.toggle("oculto", techo !== "dos_aguas");
  $("#marco-pilar").closest("label").classList.toggle("oculto", techo !== "dos_aguas");
  const fila = $('#marco-perfiles tr[data-rol="diagonal"]');
  if (fila) fila.classList.toggle("oculto", sis !== "arriostrado_x");
}
$("#marco-sistema").addEventListener("change", actualizarSistemaMarco);
$("#marco-techo").addEventListener("change", actualizarSistemaMarco);
$("#marco-pilar").addEventListener("change", actualizarSistemaMarco);

$("#form-marco").addEventListener("submit", ev => {
  if (ev.submitter?.value !== "ok") return;
  ev.preventDefault();
  const datos = { nombre: $("#marco-nombre").value.trim(), sistema: $("#marco-sistema").value,
                  material: $("#marco-material").value, vano_maximo: +$("#marco-vano").value || null,
                  techo: $("#marco-techo").value, pendiente: +$("#marco-pendiente").value || null,
                  pilar_central: $("#marco-pilar").value === "si" };
  $$("#marco-perfiles tbody tr").forEach(tr => {
    if (tr.classList.contains("oculto")) return;
    const v = k => tr.querySelector(`[data-k="${k}"]`).value;
    datos[tr.dataset.rol] = { perfil: v("perfil").trim(), forma: v("forma"), b: +v("b") / 1000, h: +v("h") / 1000, familia: v("familia").trim() };
  });
  (async () => {
    try {
      if (editorMarco.original) await api("PUT", `/api/catalogo/marcos/${encodeURIComponent(editorMarco.original)}`, datos);
      else await api("POST", "/api/catalogo/marcos", datos);
      $("#dlg-marco").close();
      toast(`Lego "${datos.nombre}" guardado`);
      await recargarTodo();
    } catch (e) {
      $("#marco-error").textContent = e.message;
      $("#marco-error").classList.remove("oculto");
    }
  })();
});

// ------------------------------------------------------------------ editor de legos
const FUNCIONES = { terminacion1: "Terminación exterior / superior", sustrato: "Sustrato", aislacion: "Aislación",
  membrana: "Membrana", estructura: "Estructura (núcleo)", terminacion2: "Terminación interior / inferior" };
const lego = { grupo: null, original: null };

async function recargarTodo() {
  await cargarLegos();
  await cargarEntradas();
}

function filaCapa(c = { funcion: "estructura", material: "", espesor: 0.1 }) {
  const mats = estado.catalogo.materiales;
  const fn = h("select", {}, Object.entries(FUNCIONES).map(([v, t]) => h("option", { value: v, selected: v === c.funcion }, t)));
  const mt = h("select", {}, mats.map(m => h("option", { value: m.nombre, selected: m.nombre === c.material }, `${m.nombre} (${m.clase ?? "—"})`)));
  const es = h("input", { type: "number", step: "1", min: "0", value: Math.round(c.espesor * 1000) });
  const tr = h("tr", {}, h("td", {}, fn), h("td", {}, mt), h("td", {}, es), h("td", {},
    h("button", { type: "button", class: "sec", title: "Subir", onclick: () => { tr.previousElementSibling?.before(tr); vistaPreviaLego(); } }, "↑"), " ",
    h("button", { type: "button", class: "sec", title: "Bajar", onclick: () => { tr.nextElementSibling?.after(tr); vistaPreviaLego(); } }, "↓"), " ",
    h("button", { type: "button", class: "sec", title: "Quitar", onclick: () => { tr.remove(); vistaPreviaLego(); } }, "✕")));
  [fn, mt, es].forEach(x => x.addEventListener("input", vistaPreviaLego));
  return tr;
}

function capasDelEditor() {
  return $$("#lego-capas tbody tr").map(tr => {
    const [fn, mt] = tr.querySelectorAll("select");
    return { funcion: fn.value, material: mt.value, espesor: (+tr.querySelector("input").value || 0) / 1000 };
  });
}

function vistaPreviaLego() {
  const capas = capasDelEditor();
  const color = Object.fromEntries(estado.catalogo.materiales.map(m => [m.nombre, m.color]));
  $("#lego-total").textContent = Math.round(capas.reduce((a, c) => a + c.espesor, 0) * 1000);
  $("#lego-barra").replaceChildren(...capas.map(c => h("span", {
    style: `flex:${Math.max(1, Math.round(c.espesor * 1000))} 1 0;background:${color[c.material] ? `rgb(${color[c.material]})` : "#bbb"}`,
    title: `${c.material} · ${Math.round(c.espesor * 1000)} mm` })));
}

function abrirEditorLego(grupo, t, duplicar) {
  lego.grupo = grupo;
  lego.original = t && !duplicar ? t.nombre : null;
  const titulo = { muros: "muro / tabique", losas: "losa", cubiertas: "cubierta" }[grupo];
  $("#lego-titulo").textContent = (t ? (duplicar ? "Duplicar " : "Editar ") : "Nuevo ") + titulo;
  $("#lego-orden").textContent = grupo === "muros" ? "(de exterior a interior)" : "(de arriba hacia abajo)";
  $("#lego-nombre").value = t ? (duplicar ? `${t.nombre} (copia)` : t.nombre) : "";
  $("#lego-estructural").checked = !!t?.estructural;
  $("#lego-capas tbody").replaceChildren(...(t?.capas?.length ? t.capas : [{ funcion: "estructura", material: estado.catalogo.materiales[0]?.nombre, espesor: 0.1 }]).map(filaCapa));
  // entramado (solo muros)
  $("#lego-entramado-box").classList.toggle("oculto", grupo !== "muros");
  const e = t?.entramado;
  $("#lego-entramado").checked = !!e;
  const maderas = estado.catalogo.materiales.filter(m => /mader/i.test(m.clase ?? ""));
  $("#ent-material").replaceChildren(...(maderas.length ? maderas : estado.catalogo.materiales)
    .map(m => h("option", { value: m.nombre, selected: m.nombre === e?.material }, m.nombre)));
  $("#ent-b").value = Math.round((e?.pie_derecho?.b ?? 0.05) * 1000);
  $("#ent-h").value = Math.round((e?.pie_derecho?.h ?? 0.076) * 1000);
  $("#ent-sv").value = Math.round((e?.separacion_pies_derechos ?? 0.4) * 100);
  $("#ent-sh").value = Math.round((e?.separacion_horizontales ?? 0.4) * 100);
  $("#ent-soleras").checked = e?.soleras ?? true;
  $("#ent-refuerzo").checked = e?.refuerzo_vanos ?? true;
  $("#ent-fv").value = e?.revit?.familia_vertical?.familia ?? "Timber-Column";
  $("#ent-fvt").value = e?.revit?.familia_vertical?.tipo ?? "2x3";
  $("#ent-fh").value = e?.revit?.familia_horizontal?.familia ?? "Dimension Lumber";
  $("#ent-fht").value = e?.revit?.familia_horizontal?.tipo ?? "2x3";
  $("#lego-entramado-campos").classList.toggle("oculto", !e);
  $("#lego-error").classList.add("oculto");
  vistaPreviaLego();
  $("#dlg-lego").showModal();
}

$("#lego-entramado").addEventListener("change", e => $("#lego-entramado-campos").classList.toggle("oculto", !e.target.checked));
// la capa de estructura (núcleo) acompaña la profundidad de las piezas del entramado
$("#ent-h").addEventListener("input", () => {
  if (!$("#lego-entramado").checked) return;
  const fila = $$("#lego-capas tbody tr").find(tr => tr.querySelector("select").value === "estructura");
  if (fila) { fila.querySelector("input").value = $("#ent-h").value; vistaPreviaLego(); }
});
$("#lego-agregar-capa").addEventListener("click", () => {
  $("#lego-capas tbody").append(filaCapa({ funcion: "terminacion2", material: estado.catalogo.materiales[0]?.nombre, espesor: 0.015 }));
  vistaPreviaLego();
});
$("#lego-nuevo-material").addEventListener("click", () => $("#dlg-material").showModal());
$("#dlg-material").addEventListener("close", () => {
  if ($("#dlg-material").returnValue !== "ok" || !$("#mat-nombre").value.trim()) return;
  const hex = $("#mat-color").value;
  const color = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16));
  intentar(async () => {
    await api("POST", "/api/materiales", { nombre: $("#mat-nombre").value.trim(), clase: $("#mat-clase").value, color });
    estado.catalogo = await api("GET", "/api/catalogo");
    // refrescar las listas de material del editor sin perder lo escrito
    const capas = capasDelEditor();
    $("#lego-capas tbody").replaceChildren(...capas.map(filaCapa));
    const actual = $("#ent-material").value;
    const maderas = estado.catalogo.materiales.filter(m => /mader/i.test(m.clase ?? ""));
    $("#ent-material").replaceChildren(...maderas.map(m => h("option", { value: m.nombre, selected: m.nombre === actual }, m.nombre)));
    vistaPreviaLego();
    toast(`Material "${$("#mat-nombre").value.trim()}" creado`);
    $("#mat-nombre").value = "";
  });
});

$("#form-lego").addEventListener("submit", ev => {
  if (ev.submitter?.value !== "ok") return;
  ev.preventDefault();                                  // el diálogo se cierra solo si se guardó
  const datos = { nombre: $("#lego-nombre").value.trim(), estructural: $("#lego-estructural").checked, capas: capasDelEditor() };
  if (lego.grupo === "muros" && $("#lego-entramado").checked) {
    datos.entramado = {
      material: $("#ent-material").value,
      pie_derecho: { b: +$("#ent-b").value / 1000, h: +$("#ent-h").value / 1000 },
      separacion_pies_derechos: +$("#ent-sv").value / 100, separacion_horizontales: +$("#ent-sh").value / 100,
      soleras: $("#ent-soleras").checked, refuerzo_vanos: $("#ent-refuerzo").checked,
      revit: { familia_vertical: { familia: $("#ent-fv").value.trim(), tipo: $("#ent-fvt").value.trim() },
               familia_horizontal: { familia: $("#ent-fh").value.trim(), tipo: $("#ent-fht").value.trim() } },
    };
  }
  (async () => {
    try {
      if (lego.original) await api("PUT", `/api/catalogo/${lego.grupo}/${encodeURIComponent(lego.original)}`, datos);
      else await api("POST", `/api/catalogo/${lego.grupo}`, datos);
      $("#dlg-lego").close();
      toast(`Lego "${datos.nombre}" guardado`);
      await recargarTodo();
    } catch (e) {
      $("#lego-error").textContent = e.message;
      $("#lego-error").classList.remove("oculto");
    }
  })();
});

$("#btn-guardar-legos").addEventListener("click", () => intentar(async () => {
  const r = await api("PUT", P("/legos"), legosElegidos());
  $("#legos-estado").textContent = "guardado ✓";
  mostrarErroresEntradas(r.errores);
  await cargarEntradas();        // proyecto.yaml cambió
  toast("Selección de legos guardada. Presiona ▶ Ejecutar para aplicarla.");
}));

// ------------------------------------------------------------------ lineamientos
async function cargarEntradas() {
  const r = await api("GET", P("/entradas"));
  estado.entradas = r.archivos;
  mostrarErroresEntradas(r.errores);
  pintarListaArchivos();
  abrirArchivo(estado.archivo);
}

function mostrarErroresEntradas(errores) {
  const box = $("#errores-entradas");
  const badge = $("#badge-errores");
  if (errores.length) {
    box.textContent = "Los lineamientos tienen problemas (la corrida fallará hasta corregirlos):\n• " + errores.join("\n• ");
    box.classList.remove("oculto");
    badge.textContent = errores.length;
    badge.classList.remove("oculto");
  } else {
    box.classList.add("oculto");
    badge.classList.add("oculto");
  }
}

function pintarListaArchivos() {
  $("#lista-archivos").replaceChildren(...Object.keys(estado.entradas).map(a =>
    h("button", { class: a === estado.archivo ? "activa" : "", onclick: () => abrirArchivo(a) },
      h("span", {}, a, estado.sucio.has(a) ? h("span", { class: "sucio" }, " ●") : null, h("small", {}, AYUDA[a] || "")))));
}

function abrirArchivo(a) {
  // (lo escrito ya se guarda en estado.entradas con cada tecla; aquí no se copia nada de la
  //  pantalla, para no pisar con texto viejo lo que acaba de llegar del servidor)
  estado.archivo = a;
  $("#ed-titulo").textContent = a;
  $("#ed-ayuda").textContent = AYUDA[a] || "";
  const ta = $("#ed-texto");
  ta.value = estado.entradas[a] ?? "";
  ta.dataset.archivo = a;
  $("#ed-estado").textContent = estado.sucio.has(a) ? "sin guardar" : "";
  pintarListaArchivos();
}

$("#ed-texto").addEventListener("input", () => {
  estado.entradas[estado.archivo] = $("#ed-texto").value;
  if (!estado.sucio.has(estado.archivo)) { estado.sucio.add(estado.archivo); pintarListaArchivos(); }
  $("#ed-estado").textContent = "sin guardar";
  autoGuardar("lineamientos", async () => { if (estado.archivo && estado.sucio.has(estado.archivo)) await guardarArchivo(); }, 1500);
});
$("#ed-texto").addEventListener("keydown", e => {
  if (e.key === "Tab") {   // YAML: insertar 2 espacios
    e.preventDefault();
    const ta = e.target, i = ta.selectionStart;
    ta.setRangeText("  ", i, ta.selectionEnd, "end");
    ta.dispatchEvent(new Event("input"));
  }
});

async function guardarArchivo(a = estado.archivo) {
  const r = await api("PUT", P(`/entradas/${a}`), { texto: estado.entradas[a] });
  intentar(cargarLegos);
  estado.sucio.delete(a);
  if (a === estado.archivo) $("#ed-estado").textContent = "guardado ✓";
  mostrarErroresEntradas(r.errores);
  pintarListaArchivos();
  return r;
}
async function guardarTodo() {
  for (const a of [...estado.sucio]) await guardarArchivo(a);
}
$("#btn-guardar").addEventListener("click", () => intentar(() => guardarArchivo()));

document.addEventListener("keydown", e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s" && $("#tab-lineamientos").classList.contains("activa")) {
    e.preventDefault();
    intentar(() => guardarArchivo());
  }
});
window.addEventListener("beforeunload", e => { if (estado.sucio.size) { e.preventDefault(); e.returnValue = ""; } });

// ------------------------------------------------------------------ ejecutar
$("#btn-ejecutar").addEventListener("click", () => intentar(async () => {
  if (!estado.proyecto) return toast("Primero crea un proyecto", true);
  const b = $("#btn-ejecutar");
  b.disabled = true; b.textContent = "Procesando…";
  try {
    await guardarTodo();
    const r = await api("POST", P("/corridas"), { notas: $("#notas-corrida").value });
    $("#notas-corrida").value = "";
    await cargarCorridas(r.n);
    irA("resultado");
    toast(r.ok ? `Corrida ${r.n} lista` : `Corrida ${r.n} con errores`, !r.ok);
  } finally {
    b.disabled = false; b.textContent = "▶ Ejecutar";
  }
}));

// ------------------------------------------------------------------ corridas
async function cargarCorridas(seleccionar) {
  estado.corridas = await api("GET", P("/corridas"));
  pintarHistorial();
  const op = $(`#sel-proyecto option[value="${CSS.escape(estado.proyecto)}"]`);
  if (op) op.textContent = etiquetaProyecto(op.textContent.replace(/\s+\(\d+ corridas?\)$/, ""), estado.corridas.length);
  const hay = estado.corridas.length > 0;
  $("#sin-resultado").classList.toggle("oculto", hay);
  $("#con-resultado").classList.toggle("oculto", !hay);
  $("#sel-corrida").replaceChildren(...estado.corridas.map(c =>
    h("option", { value: c.n }, `Corrida ${c.n} · ${new Date(c.fecha).toLocaleString()}${c.notas ? " · " + c.notas.slice(0, 40) : ""}`)));
  if (hay) await abrirCorrida(seleccionar || estado.corridas[0].n);
  else estado.corrida = null;
}
$("#sel-corrida").addEventListener("change", e => intentar(() => abrirCorrida(+e.target.value)));

async function abrirCorrida(n) {
  const r = await api("GET", P(`/corridas/${n}`));
  estado.corrida = r;
  estado.plantas = r.plantas;
  $("#sel-corrida").value = n;
  const res = r.resumen;
  $("#res-estado").replaceChildren(res.ok
    ? h("span", { class: "estado-ok" }, `✔ Correcta · LOD ${res.lod}`)
    : h("span", { class: "estado-error" }, "✖ Con errores"));
  const err = $("#res-error");
  const textoErr = res.error || (res.errores_esquema?.length ? "El modelo no cumple el esquema:\n• " + res.errores_esquema.join("\n• ") : "");
  err.textContent = textoErr;
  err.classList.toggle("oculto", !textoErr);
  const dl = $("#btn-descargar");
  dl.classList.toggle("oculto", !r.modelo);
  dl.href = P(`/corridas/${n}/modelo.json`);
  const dlEjes = $("#btn-descargar-ejes");
  dlEjes.classList.toggle("oculto", !r.modelo);
  dlEjes.href = P(`/corridas/${n}/ejes-niveles.json`);
  const dlAb = $("#btn-descargar-aberturas");
  dlAb.classList.toggle("oculto", !r.modelo);
  dlAb.href = P(`/corridas/${n}/aberturas.json`);

  // tarjetas con diferencia respecto de la corrida anterior
  const idx = estado.corridas.findIndex(c => c.n === n);
  const prev = estado.corridas.slice(idx + 1).find(c => c.conteos);
  const etiquetas = { muros: "Muros", muros_estructurales: "Estructurales", puertas: "Puertas", ventanas: "Ventanas",
    losas: "Losas", columnas: "Columnas", vigas: "Vigas", fundaciones: "Fundaciones", recintos: "Recintos",
    cielos: "Cielos", piezas_entramado: "Piezas de madera", marcos: "Marcos de acero", perfiles_acero: "Perfiles de acero", ejes: "Ejes", niveles: "Niveles", advertencias: "Advertencias" };
  $("#tarjetas").replaceChildren(...(res.conteos ? Object.entries(etiquetas).filter(([k]) => res.conteos[k] != null).map(([k, eti]) => {
    const v = res.conteos[k], pv = prev?.conteos?.[k];
    const d = pv == null ? null : v - pv;
    return h("div", { class: "tarjeta" }, h("div", {}, h("span", { class: "num" }, v),
      d ? h("span", { class: "delta tenue" }, (d > 0 ? "+" : "") + d) : null), h("div", { class: "eti" }, eti));
  }) : []));

  const m = r.modelo;
  $("#lista-advertencias").replaceChildren(...(m?.advertencias?.length
    ? m.advertencias.map(a => h("li", {}, a)) : [h("li", { class: "tenue" }, "Sin advertencias.")]));

  // niveles
  const niveles = m?.niveles?.map(x => x.nombre) || [];
  const sel = $("#sel-nivel");
  sel.replaceChildren(...niveles.map(x => h("option", { value: x }, x)));
  if (!niveles.includes(estado.nivel)) estado.nivel = niveles[0];
  sel.value = estado.nivel || "";

  // colores por tipo de muro, estables
  (m?.tipos_muro || []).forEach(t => {
    if (!estado.colores[t.nombre]) estado.colores[t.nombre] = PALETA[Object.keys(estado.colores).length % PALETA.length];
  });
  dibujarVisor();
}

$("#sel-nivel").addEventListener("change", e => { estado.nivel = e.target.value; dibujarVisor(); });
$$("#capas-2d input").forEach(i => i.addEventListener("change", dibujarVisor));
$("#chk-corte").addEventListener("change", dibujarVisor);
$$(".seg button").forEach(b => b.addEventListener("click", () => {
  estado.vista = b.dataset.vista;
  $$(".seg button").forEach(x => x.classList.toggle("activa", x === b));
  dibujarVisor();
}));
$("#btn-como-revit").addEventListener("click", () => $("#dlg-revit").showModal());

// ------------------------------------------------------------------ visor
function dibujarVisor() {
  if (!$("#tab-resultado").classList.contains("activa") || !estado.corrida?.modelo) return;
  const es3d = estado.vista === "3d";
  $("#svg-resultado").classList.toggle("oculto", es3d);
  $("#visor-3d").classList.toggle("oculto", !es3d);
  $("#capas-2d").classList.toggle("oculto", es3d);
  $("#corte-3d").classList.toggle("oculto", !es3d);
  pintarLeyenda();
  if (es3d) {
    import("./vista3d.js").then(mod => mod.mostrar($("#visor-3d"), estado.corrida.modelo, estado.colores,
      $("#chk-corte").checked ? estado.nivel : null))
      .catch(e => toast("No se pudo cargar el visor 3D (¿sin internet para three.js?): " + e.message, true));
  } else {
    intentar(dibujar2D);
  }
}

function pintarLeyenda() {
  const m = estado.corrida.modelo;
  const usados = new Set(m.muros.map(x => x.tipo));
  $("#leyenda").replaceChildren(h("strong", {}, "Tipos de muro"),
    ...m.tipos_muro.filter(t => usados.has(t.nombre)).map(t =>
      h("div", {}, h("i", { style: `background:${estado.colores[t.nombre]}` }), t.nombre)),
    h("div", { class: "tenue" }, "borde grueso = estructural"));
}

const visible = capa => $(`#capas-2d input[data-capa="${capa}"]`).checked;

async function dibujar2D() {
  const m = estado.corrida.modelo, nivel = estado.nivel;
  const svg = $("#svg-resultado");
  const raiz = s("g", { transform: "scale(1,-1)" });
  const puntos = [];
  const titulo = (el, txt) => { const t = s("title"); t.textContent = txt; el.append(t); return el; };
  const texto = (x, y, txt, clase = {}) => {
    const t = s("text", { x, y: -y, transform: "scale(1,-1)", "font-size": 0.28, "text-anchor": "middle",
      fill: "var(--texto)", ...clase });
    t.textContent = txt;
    return t;
  };

  // CAD de fondo
  const archivo = estado.plantas[nivel];
  if (visible("cad") && archivo) {
    try {
      const g = await geometriaCAD(archivo);
      const d = g.segmentos.map(([a, b, c, e]) => `M${a} ${b}L${c} ${e}`).join("");
      raiz.append(s("path", { d, stroke: "var(--cad)", "stroke-width": 0.8, fill: "none", "vector-effect": "non-scaling-stroke" }));
      g.segmentos.forEach(([a, b, c, e]) => puntos.push([a, b], [c, e]));
    } catch { /* el plano pudo ser eliminado después de la corrida */ }
  }

  if (visible("losas")) for (const l of m.losas.filter(x => x.nivel === nivel && !x.terminacion)) {
    raiz.append(titulo(s("polygon", { points: l.contorno.map(p => p.join(",")).join(" "), fill: "var(--acento)",
      "fill-opacity": 0.06, stroke: "var(--acento)", "stroke-dasharray": "6 4", "stroke-width": 1, "vector-effect": "non-scaling-stroke" }),
      `${l.id} · ${l.tipo}`));
    puntos.push(...l.contorno);
  }

  if (visible("ejes")) for (const e of m.ejes) {
    raiz.append(s("line", { x1: e.inicio[0], y1: e.inicio[1], x2: e.fin[0], y2: e.fin[1], stroke: "var(--tenue)",
      "stroke-dasharray": "12 3 2 3", "stroke-width": 0.8, "vector-effect": "non-scaling-stroke" }));
    raiz.append(s("circle", { cx: e.inicio[0], cy: e.inicio[1], r: 0.3, fill: "var(--superficie)", stroke: "var(--tenue)", "vector-effect": "non-scaling-stroke" }));
    raiz.append(texto(e.inicio[0], e.inicio[1] - 0.1, e.nombre));
  }

  const muros = m.muros.filter(x => x.nivel === nivel);
  const porId = Object.fromEntries(muros.map(x => [x.id, x]));
  if (visible("muros")) for (const w of muros) {
    const [x1, y1] = w.inicio, [x2, y2] = w.fin;
    const L = Math.hypot(x2 - x1, y2 - y1) || 1, nx = -(y2 - y1) / L * w.espesor / 2, ny = (x2 - x1) / L * w.espesor / 2;
    const pts = [[x1 + nx, y1 + ny], [x2 + nx, y2 + ny], [x2 - nx, y2 - ny], [x1 - nx, y1 - ny]];
    raiz.append(titulo(s("polygon", { points: pts.map(p => p.join(",")).join(" "), fill: estado.colores[w.tipo] || "#888",
      "fill-opacity": 0.55, stroke: estado.colores[w.tipo] || "#888", "stroke-width": w.estructural ? 2.2 : 0.8,
      "vector-effect": "non-scaling-stroke" }),
      `${w.id}\n${w.tipo}\nespesor medido ${w.espesor} m · largo ${L.toFixed(2)} m\n${w.estructural ? "estructural" : "no estructural"}${w.perimetral ? " · perimetral" : ""}\ncapa CAD: ${w.capa_cad}`));
    puntos.push(...pts);
  }

  if (visible("muros")) for (const e of (m.entramados || []).filter(x => x.nivel === nivel)) {
    for (const p of e.piezas.filter(p => p.inicio[0] === p.fin[0] && p.inicio[1] === p.fin[1])) {
      raiz.append(titulo(s("rect", { x: p.inicio[0] - (Math.abs(e.direccion[0]) * p.ancho + Math.abs(e.direccion[1]) * p.profundidad) / 2,
        y: p.inicio[1] - (Math.abs(e.direccion[1]) * p.ancho + Math.abs(e.direccion[0]) * p.profundidad) / 2,
        width: Math.abs(e.direccion[0]) * p.ancho + Math.abs(e.direccion[1]) * p.profundidad,
        height: Math.abs(e.direccion[1]) * p.ancho + Math.abs(e.direccion[0]) * p.profundidad,
        fill: "#a8743f" }), `${e.muro} · ${p.rol} ${p.ancho * 1000}×${p.profundidad * 1000} mm`));
    }
  }

  if (visible("estructura")) for (const f of (m.marcos || []).filter(x => x.nivel === nivel)) {
    raiz.append(titulo(s("line", { x1: f.inicio[0], y1: f.inicio[1], x2: f.fin[0], y2: f.fin[1], stroke: "#64748b",
      "stroke-width": 3, "stroke-dasharray": f.sistema === "arriostrado_x" ? "10 4" : "", "vector-effect": "non-scaling-stroke" }),
      `${f.id} · ${f.tipo}\n${f.sistema === "momento" ? "marco de momento" : "arriostrado en X"} · ${f.vanos} vano(s)`));
    const pc = f.perfiles.columna;
    for (const c of f.columnas) {
      raiz.append(titulo(s("rect", { x: c.punto[0] - pc.b / 2, y: c.punto[1] - pc.h / 2, width: pc.b, height: pc.h, fill: "#475569",
        transform: `rotate(${Math.atan2(f.direccion[1], f.direccion[0]) * 180 / Math.PI} ${c.punto[0]} ${c.punto[1]})` }),
        `${f.id} · columna ${pc.perfil || pc.forma}`));
      puntos.push(c.punto);
    }
  }

  if (visible("aberturas")) for (const a of m.aberturas.filter(x => porId[x.muro])) {
    const w = porId[a.muro];
    const L = Math.hypot(w.fin[0] - w.inicio[0], w.fin[1] - w.inicio[1]) || 1;
    const ux = (w.fin[0] - w.inicio[0]) / L, uy = (w.fin[1] - w.inicio[1]) / L;
    const col = a.categoria === "puerta" ? "#b45309" : "#0ea5e9";
    raiz.append(titulo(s("line", { x1: a.centro[0] - ux * a.ancho / 2, y1: a.centro[1] - uy * a.ancho / 2,
      x2: a.centro[0] + ux * a.ancho / 2, y2: a.centro[1] + uy * a.ancho / 2, stroke: col, "stroke-width": 6,
      "stroke-linecap": "butt", "vector-effect": "non-scaling-stroke" }),
      `${a.id} · ${a.categoria} (${a.modo})\n${a.familia ?? ""} : ${a.tipo ?? ""}\n${a.ancho} × ${a.alto} m, antepecho ${a.antepecho} m\nbloque CAD: ${a.bloque_cad}`));
  }

  if (visible("estructura")) {
    for (const c of m.columnas.filter(x => x.nivel === nivel)) {
      raiz.append(titulo(s("rect", { x: c.centro[0] - c.b / 2, y: c.centro[1] - c.h / 2, width: c.b, height: c.h,
        transform: `rotate(${c.rotacion || 0} ${c.centro[0]} ${c.centro[1]})`, fill: "var(--texto)", "fill-opacity": 0.8 }),
        `${c.id} · columna ${c.b} × ${c.h} m\n${c.familia ?? ""}`));
      puntos.push(c.centro);
    }
    // vigas que se apoyan en el nivel superior a esta planta
    const iNiv = m.niveles.findIndex(x => x.nombre === nivel);
    const sup = m.niveles[iNiv + 1]?.nombre;
    for (const v of m.vigas.filter(x => x.nivel === sup)) {
      raiz.append(titulo(s("line", { x1: v.inicio[0], y1: v.inicio[1], x2: v.fin[0], y2: v.fin[1], stroke: "var(--texto)",
        "stroke-dasharray": "8 4", "stroke-width": 2, "vector-effect": "non-scaling-stroke" }),
        `${v.id} · viga ${v.b} × ${v.h} m (en ${v.nivel})`));
    }
    if (iNiv === 0) for (const z of m.fundaciones.aisladas) {
      raiz.append(titulo(s("rect", { x: z.centro[0] - z.b / 2, y: z.centro[1] - z.l / 2, width: z.b, height: z.l,
        fill: "none", stroke: "var(--tenue)", "stroke-dasharray": "3 3", "vector-effect": "non-scaling-stroke" }),
        `zapata ${z.b} × ${z.l} × ${z.h} m`));
    }
  }

  if (visible("recintos")) for (const r of m.recintos.filter(x => x.nivel === nivel)) {
    raiz.append(texto(r.punto[0], r.punto[1], r.nombre, { "font-weight": 600 }));
  }

  svg.replaceChildren(raiz);
  if (svg.dataset.clave !== `${estado.corrida.resumen.n}-${nivel}`) {
    encuadrar(svg, puntos.length ? puntos : [[0, 0], [10, 10]]);
    svg.dataset.clave = `${estado.corrida.resumen.n}-${nivel}`;
  }
}

// ------------------------------------------------------------------ zoom / pan SVG
function encuadrar(svg, puntos) {
  const xs = puntos.map(p => p[0]), ys = puntos.map(p => -p[1]);
  const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
  const m = Math.max(x1 - x0, y1 - y0) * 0.06 + 0.5;
  svg.setAttribute("viewBox", `${x0 - m} ${y0 - m} ${x1 - x0 + 2 * m} ${y1 - y0 + 2 * m}`);
  svg.setAttribute("preserveAspectRatio", "xMidYMid meet");
}

function habilitarZoom(svg) {
  const vb = () => svg.getAttribute("viewBox").split(" ").map(Number);
  svg.addEventListener("wheel", e => {
    e.preventDefault();
    const [x, y, w, hh] = vb();
    const r = svg.getBoundingClientRect();
    const escala = Math.max(w / r.width, hh / r.height);
    const px = x + (e.clientX - r.left - (r.width - w / escala) / 2) * escala;
    const py = y + (e.clientY - r.top - (r.height - hh / escala) / 2) * escala;
    const k = e.deltaY > 0 ? 1.15 : 1 / 1.15;
    svg.setAttribute("viewBox", `${px - (px - x) * k} ${py - (py - y) * k} ${w * k} ${hh * k}`);
  }, { passive: false });
  let arr = null;
  // el arrastre empieza recién al mover unos píxeles, para no tapar los clics sobre los elementos
  svg.addEventListener("pointerdown", e => { arr = { x: e.clientX, y: e.clientY, vb: vb(), moviendo: false, id: e.pointerId }; });
  svg.addEventListener("pointermove", e => {
    if (!arr) return;
    if (!arr.moviendo) {
      if (Math.hypot(e.clientX - arr.x, e.clientY - arr.y) < 4) return;
      arr.moviendo = true;
      svg.setPointerCapture(arr.id);
    }
    const r = svg.getBoundingClientRect();
    const [x, y, w, hh] = arr.vb;
    const escala = Math.max(w / r.width, hh / r.height);
    svg.setAttribute("viewBox", `${x - (e.clientX - arr.x) * escala} ${y - (e.clientY - arr.y) * escala} ${w} ${hh}`);
  });
  svg.addEventListener("pointerup", () => { arr = null; });
}
habilitarZoom($("#svg-resultado"));
habilitarZoom($("#svg-plano"));
habilitarZoom($("#est-planta"));

// ------------------------------------------------------------------ historial
function pintarHistorial() {
  const tb = $("#tabla-historial tbody");
  if (!estado.corridas.length) {
    tb.replaceChildren(h("tr", {}, h("td", { colspan: 11, class: "tenue" }, "Sin corridas todavía.")));
    return;
  }
  tb.replaceChildren(...estado.corridas.map((c, i) => {
    const k = c.conteos || {};
    const anterior = estado.corridas[i + 1];
    const notas = h("input", { value: c.notas || "", placeholder: "qué cambió / qué falta" });
    notas.addEventListener("change", () => intentar(async () => {
      await api("PUT", P(`/corridas/${c.n}/notas`), { notas: notas.value });
      c.notas = notas.value;
      toast("Notas guardadas");
    }));
    return h("tr", {},
      h("td", {}, h("strong", {}, c.n)),
      h("td", {}, new Date(c.fecha).toLocaleString()),
      h("td", {}, c.lod ?? "—"),
      h("td", {}, c.ok ? h("span", { class: "estado-ok" }, "✔") : h("span", { class: "estado-error", title: c.error || "" }, "✖")),
      h("td", {}, k.muros ?? "—"), h("td", {}, k.puertas != null ? k.puertas + k.ventanas : "—"),
      h("td", {}, k.columnas ?? "—"), h("td", {}, k.vigas ?? "—"), h("td", {}, k.advertencias ?? "—"),
      h("td", {}, notas),
      h("td", {}, h("div", { class: "acciones" },
        h("button", { class: "sec", onclick: () => intentar(async () => { await abrirCorrida(c.n); irA("resultado"); }) }, "Ver"),
        anterior ? h("button", { class: "sec", onclick: () => intentar(() => comparar(anterior.n, c.n)) }, `Comparar con ${anterior.n}`) : null,
        h("button", { class: "sec", title: "Devuelve los lineamientos a los usados en esta corrida", onclick: () => intentar(async () => {
          if (!confirm(`¿Reemplazar los lineamientos actuales por los de la corrida ${c.n}?`)) return;
          estado.sucio.clear();
          await api("POST", P(`/corridas/${c.n}/restaurar`));
          await cargarEntradas();
          toast(`Lineamientos restaurados desde la corrida ${c.n}`);
        }) }, "Restaurar"))));
  }));
}

async function comparar(a, b) {
  const r = await api("GET", P(`/corridas/${a}/comparar/${b}`));
  $("#comparacion").classList.remove("oculto");
  $("#tit-comparacion").textContent = `Corrida ${a} → corrida ${b}`;
  const filas = Object.entries(r.conteos).filter(([, [x, y]]) => x !== y);
  $("#cmp-conteos").replaceChildren(filas.length
    ? h("table", { class: "tabla" }, h("thead", {}, h("tr", {}, h("th", {}, "Elemento"), h("th", {}, `#${a}`), h("th", {}, `#${b}`))),
        h("tbody", {}, filas.map(([k, [x, y]]) => h("tr", {}, h("td", {}, k), h("td", {}, x ?? "—"), h("td", {}, y ?? "—")))))
    : h("p", { class: "tenue" }, "Mismos conteos de elementos."));
  const difs = Object.entries(r.diferencias);
  $("#cmp-difs").replaceChildren(...(difs.length ? difs.map(([f, d]) => h("div", {}, h("h3", {}, f),
    h("pre", { class: "dif" }, d.split("\n").map(l => h("span", { class: l.startsWith("+") ? "mas" : l.startsWith("-") ? "menos" : "" }, l + "\n")))))
    : [h("p", { class: "tenue" }, "Los lineamientos no cambiaron entre estas corridas.")]));
  $("#comparacion").scrollIntoView({ behavior: "smooth" });
}
$("#cerrar-comparacion").addEventListener("click", () => $("#comparacion").classList.add("oculto"));

// ------------------------------------------------------------------ Análisis y diseño de ejes exportados desde Revit
// (PyNite en la nube; SAP2000 con el agente local queda como borrador opcional)
const AGENTE = "http://127.0.0.1:8000";            // app local de sap2000-toolkit en la PC con SAP2000
const sap = { auto: null, nombre: null, eje: null, vista: null, modo: "elementos", opciones: { excluir: [], apoyos: {}, secciones: {}, muros: {}, apoyos_nudo: {}, uniones: {} }, razones: {} };

function sapParametros() {
  const p = {};
  $$("[data-sap]").forEach(el => {
    let v = el.value;
    if (v === "") return;
    if (el.type === "number" || (el.tagName === "SELECT" && /^\d+(\.\d+)?$/.test(v))) v = Number(v);
    if (v === "true" || v === "false") v = v === "true";
    if (el.dataset.f) v = Number(v) * Number(el.dataset.f);
    const ruta = el.dataset.sap.split(".");
    let o = p;
    for (let i = 0; i < ruta.length - 1; i++) o = o[ruta[i]] = o[ruta[i]] || {};
    o[ruta.at(-1)] = v;
  });
  return p;
}
function sapPonerParametros(p) {
  $$("[data-sap]").forEach(el => {
    let o = p;
    for (const k of el.dataset.sap.split(".")) o = o == null ? undefined : o[k];
    if (o === undefined || o === null) return;
    el.value = el.dataset.f ? +(o / Number(el.dataset.f)).toPrecision(6) : String(o);
  });
  if (typeof sapCategoria === "function") sapCategoria();
}
const sapAjustes = () => ({ parametros: sapParametros(), opciones: sap.opciones });
// categoría de ocupación: fija los factores de importancia (NCh433 Tabla 6, NCh432) y los deja sin editar
const CATEGORIA_I = { I: [0.6, 0.87], II: [1.0, 1.0], III: [1.2, 1.15], IV: [1.2, 1.15] };
function sapCategoria() {
  const cat = $("#sel-categoria")?.value, iS = $('[data-sap="cargas.importancia_sismo"]'), iV = $('[data-sap="cargas.importancia_viento"]');
  if (!iS || !iV) return;
  const v = CATEGORIA_I[cat];
  if (v) { iS.value = String(v[0]); iV.value = String(v[1]); }
  iS.readOnly = iV.readOnly = !!v;
  iS.title = iV.title = v ? `Fijado por la categoría ${cat}` : "";
}
$("#sel-categoria")?.addEventListener("change", sapCategoria);
// Ga del Manual de diseño de estructuras en madera (Tablas 18 y 19; SDPWS 4.3A): OSB 9,5 mm, clavo 8d, por cara
const GA_MANUAL = { 150: 304, 100: 446, 50: 804 };
const sapGaManual = (clavos, caras) => GA_MANUAL[clavos] ? GA_MANUAL[clavos] * (caras || 1) : null;
function sapGaPlaceholder() {
  const c = Number($('[data-sap="muro.espaciamiento_clavos"]').value), k = Number($('[data-sap="muro.tableros"]').value);
  const ga = sapGaManual(c, k);
  $("#sap-ga").placeholder = ga ? `${ga} (Manual: OSB 9,5 mm 8d @${c} mm, ${k} cara${k > 1 ? "s" : ""})` : "";
}

async function cargarSap(elegir) {
  if (!estado.proyecto) return;
  const lista = await api("GET", P("/sap"));
  const sel = $("#sel-eje-sap");
  sel.replaceChildren(...(lista.length ? lista.map(e => h("option", { value: e.nombre },
    `Eje ${e.eje} · ${e.pilares} pilares, ${e.vigas} vigas, ${e.muros} muros · ${e.fecha.slice(0, 16).replace("T", " ")}`))
    : [h("option", { value: "" }, "— sin ejes: usa el botón «Eje a análisis» de Revit o sube un .sap.json —")]));
  if ($("#sap-borrador").open) sapAgente();
  const n = elegir || sap.nombre;
  if (lista.some(e => e.nombre === n)) sel.value = n;
  if (sel.value) await abrirEjeSap(sel.value);
  else $("#sap-contenido").classList.add("oculto");
  if (m3d.activo) await cargarModelos3d();
}

async function sapAgente() {
  const el = $("#sap-agente");
  try {
    const r = await fetch(AGENTE + "/api/eje/estado", { cache: "no-store" });
    const v = await r.json();
    el.textContent = `● agente SAP2000 en esta PC: conectado (sap2000-toolkit ${v.version || ""})`;
    el.style.color = "#1b6e20";
    return true;
  } catch {
    el.textContent = "● agente SAP2000 no encontrado: abre la app de sap2000-toolkit en esta PC (iniciar_app.bat) para armar en SAP2000; mientras tanto puedes descargar el .s2k";
    el.style.color = "";
    return false;
  }
}

async function abrirEjeSap(nombre) {
  sap.abriendo = true;
  try { await abrirEjeSapSin(nombre); } finally { sap.abriendo = false; }
}
async function abrirEjeSapSin(nombre) {
  const r = await api("GET", P(`/sap/${encodeURIComponent(nombre)}`));
  sap.nombre = nombre; sap.eje = r.eje; sap.razones = {};
  sap.opciones = Object.assign({ excluir: [], apoyos: {}, secciones: {}, muros: {}, apoyos_nudo: {}, uniones: {} }, r.ajustes.opciones || {});
  $("#sap-ancho").value = "";
  sapPonerParametros(r.ajustes.parametros || {});
  sapGaPlaceholder();
  $("#sap-ancho").placeholder = r.eje.ancho_tributario != null ? r.eje.ancho_tributario + " (tributario de Revit)" : "1";
  $("#sap-contenido").classList.remove("oculto");
  $("#sap-resultados").classList.add("oculto");
  $("#sap-nube").classList.add("oculto");
  $("#sap-leyenda-razon").classList.add("oculto");
  sapTablaElementos();
  await sapActualizar();
  let res = null;
  try { res = await api("GET", P(`/sap/${encodeURIComponent(nombre)}/resultado`)); } catch { /* aún sin análisis */ }
  const desdeRevit = sap.auto === nombre;
  sap.auto = null;
  if (res && !res.desactualizado) sapMostrarNube(res);
  // recién llegado desde Revit sin análisis, o resultado de una versión anterior del cálculo: se analiza de nuevo
  else if ((desdeRevit || res) && $("#tab-sap").classList.contains("activa")) await sapNube();
}

async function sapActualizar() {
  if (!sap.nombre) return;
  $("#sap-estado").textContent = "Armando el modelo…";
  sap.vista = await api("POST", P(`/sap/${encodeURIComponent(sap.nombre)}/vista`), sapAjustes());
  const v = sap.vista;
  $("#sap-estado").textContent = `${v.nombre}: ${v.conteo.nudos} nudos, ${v.conteo.barras} barras, ${v.conteo.shells} shells · ` +
    `ancho tributario ${v.ancho_tributario} m`;
  sapDibujar(); sapTablaSecciones(); sapTablaMuros();
  $("#sap-cargas").replaceChildren(...v.cargas.map(x => h("li", {}, x)),
    h("li", {}, `${v.combos.length} combinaciones: ${v.combos.join(", ")}`));
  $("#sap-avisos").replaceChildren(...v.avisos.map(x => h("li", {}, x)));
  if (!sap.abriendo && !m3d.activo) autoGuardar("sap", sapGuardarAuto);
}


// ---- selección de elementos para la modelación (clic en el dibujo) y sugerencias para limpiar el eje
function sapAlternar(id) {
  if (sap.modo !== "elementos") return;
  id = String(id);
  const o = sap.opciones;
  if (o.excluir.includes(id)) o.excluir = o.excluir.filter(x => x !== id); else o.excluir.push(id);
  sapTablaElementos();
  intentar(sapActualizar);
}
function sapNombreElem(id) {
  const e = sap.eje || {};
  const p = (e.pilares || []).find(x => String(x.id) === id); if (p) return `pilar ${p.seccion}`;
  const v = (e.vigas || []).find(x => String(x.id) === id); if (v) return `${v.tipo === "diagonal" ? "diagonal" : "viga"} ${v.seccion}`;
  const w = (e.muros || []).find(x => String(x.id) === id); if (w) return `muro ${w.tipo || ""}`.trim();
  return "elemento";
}
function sapBarraSel() {
  const caja = $("#sap-sel"); if (!caja || !sap.eje) return;
  const e = sap.eje, o = sap.opciones, v = sap.vista || {};
  const total = (e.pilares || []).length + (e.vigas || []).length + (e.muros || []).length;
  const exc = o.excluir.filter(id => [...(e.pilares || []), ...(e.vigas || []), ...(e.muros || [])].some(x => String(x.id) === id));
  const sug = (v.sugeridos || []).filter(s_ => !o.excluir.includes(String(s_.id)));
  const chip = (id, texto, accion, clase) => h("button", { class: "sec chip " + (clase || ""), title: "Clic para " + (accion === "incluir" ? "volver a incluirlo" : "quitarlo"),
    onclick: () => sapAlternar(id) }, texto);
  caja.replaceChildren(...[
    h("div", {}, h("strong", {}, "Elementos para la modelación: "),
      `${total - exc.length} de ${total} incluidos. Haz clic en un elemento del dibujo para incluirlo o quitarlo (los que no son parte del sistema sismorresistente).`),
    exc.length ? h("div", {}, h("span", { class: "tenue" }, "Excluidos: "), ...exc.map(id => chip(id, `${sapNombreElem(id)} · ${id} ↺`, "incluir", "fuera"))) : null,
    (Object.keys(o.apoyos_nudo || {}).length || Object.keys(o.uniones || {}).length) ? h("div", {},
      h("span", { class: "tenue" }, `Cambiados a mano: ${Object.keys(o.apoyos_nudo || {}).length} apoyo(s), ` +
        `${Object.values(o.uniones || {}).reduce((a, u) => a + Object.keys(u).length, 0)} unión(es) rotulada(s) `),
      h("button", { class: "sec chip", onclick: () => { o.apoyos_nudo = {}; intentar(sapActualizar); } }, "Restablecer apoyos"),
      h("button", { class: "sec chip", onclick: () => { o.uniones = {}; intentar(sapActualizar); } }, "Uniones rígidas")) : null,
    sug.length ? h("div", {}, h("span", { class: "nocumple" }, "Sugeridos para quitar: "),
      ...sug.map(s_ => chip(String(s_.id), `${sapNombreElem(String(s_.id))} · ${s_.id} (${s_.motivo})`, "quitar", "sug")),
      h("button", { class: "pri", onclick: () => { for (const s_ of sug) if (!o.excluir.includes(String(s_.id))) o.excluir.push(String(s_.id));
        sapTablaElementos(); intentar(sapActualizar); toast(`${sug.length} elemento(s) quitado(s) de la modelación`); } }, "Quitar sugeridos")) : null,
  ].filter(Boolean));
}


// ---- apoyos y uniones editables en el dibujo
const TIPOS_APOYO = [["empotrado", "Empotrado (traslaciones y giro)"], ["rotula", "Fijo / rotulado (traslaciones)"],
  ["deslizante", "Deslizante (solo vertical)"], ["x", "Solo horizontal"], ["libre", "Libre (sin apoyo)"]];
function sapMenu(ev, titulo, opciones, actual, elegir) {
  document.querySelector(".sap-menu")?.remove();
  const menu = h("div", { class: "sap-menu" }, h("div", { class: "sap-menu-tit" }, titulo),
    ...opciones.map(([v, t]) => h("button", { class: v === actual ? "activo" : "", onclick: () => { menu.remove(); elegir(v); } }, (v === actual ? "● " : "") + t)));
  menu.style.left = `${ev.pageX + 8}px`; menu.style.top = `${ev.pageY + 8}px`;
  document.body.append(menu);
  setTimeout(() => document.addEventListener("click", function fuera(e) { if (!menu.contains(e.target)) { menu.remove(); document.removeEventListener("click", fuera); } }), 0);
}
const claveNudo = (x, z) => `${Number(x).toFixed(4)},${Number(z).toFixed(4)}`;
function sapApoyo(ev, nudo) {
  const v = sap.vista, [x, z] = v.nudos[nudo], k = claveNudo(x, z);
  const actual = v.apoyos[nudo] || "libre", defecto = v.apoyos_defecto?.[nudo] || "libre";
  const ops = TIPOS_APOYO.map(([a, t]) => [a, t + (a === defecto ? " · por defecto" : "")]);
  sapMenu(ev, `Apoyo en x ${x.toFixed(2)}, z ${z.toFixed(2)} m`, ops, actual, tipo => {
    sap.opciones.apoyos_nudo = sap.opciones.apoyos_nudo || {};
    if (tipo === defecto) delete sap.opciones.apoyos_nudo[k]; else sap.opciones.apoyos_nudo[k] = tipo;
    intentar(sapActualizar);
  });
}
function sapUnion(id, lado) {
  const u = sap.opciones.uniones = sap.opciones.uniones || {};
  const o = u[id] = u[id] || {};
  if (o[lado] === "rotula") delete o[lado]; else o[lado] = "rotula";
  if (!Object.keys(o).length) delete u[id];
  intentar(sapActualizar);
}
// extremos (nudos) de cada viga de Revit en el modelo: [{id, lado, nudo, rotulada}]
function sapExtremosVigas() {
  const v = sap.vista, e = sap.eje || {}, out = [];
  for (const b of e.vigas || []) {
    const segs = v.barras.filter(s_ => String(s_.origen) === String(b.id));
    if (!segs.length) continue;
    const cuenta = {};
    for (const s_ of segs) for (const n of [s_.ni, s_.nj]) cuenta[n] = (cuenta[n] || 0) + 1;
    const ext = Object.keys(cuenta).filter(n => cuenta[n] === 1);
    for (const [lado, x, z] of [["i", b.x0, b.z0], ["j", b.x1, b.z1]]) {
      const n = ext.sort((a, c) => Math.hypot(v.nudos[a][0] - x, v.nudos[a][1] - z) - Math.hypot(v.nudos[c][0] - x, v.nudos[c][1] - z))[0];
      if (!n) continue;
      const seg = segs.find(s_ => s_.ni === n || s_.nj === n), lib = v.liberaciones?.[seg.nombre] || [false, false];
      out.push({ id: String(b.id), lado, nudo: n, rotulada: seg.ni === n ? lib[0] : lib[1], seccion: b.seccion });
    }
  }
  return out;
}

function sapDibujar() {
  const svg = $("#sap-lienzo"), v = sap.vista;
  const xs = Object.values(v.nudos).map(n => n[0]), zs = Object.values(v.nudos).map(n => n[1]);
  if (!xs.length) { svg.replaceChildren(); sapBarraSel(); return; }
  const x0 = Math.min(...xs), x1 = Math.max(...xs), z0 = Math.min(...zs), z1 = Math.max(...zs);
  const m = 0.6, w = x1 - x0 + 2 * m, hh = z1 - z0 + 2 * m, k = Math.max(w, hh) / 400;
  svg.setAttribute("viewBox", `${x0 - m} ${-z1 - m} ${w} ${hh}`);
  const Pn = n => v.nudos[n];
  const tonos = {}; Object.keys(v.secciones_area).forEach((n, i) => { tonos[n] = 30 + (i * 37) % 60; });
  const hijos = [];
  for (const a of v.areas) {
    const p = s("polygon", { points: a.nudos.map(n => `${Pn(n)[0]},${-Pn(n)[1]}`).join(" "),
      fill: `hsl(${tonos[a.seccion] || 35},55%,72%)`, stroke: "#a08050", "stroke-width": k * 0.4 });
    p.append(Object.assign(s("title"), { textContent: `${a.seccion} (muro ${a.origen}) · clic para quitarlo de la modelación` }));
    p.style.cursor = "pointer";
    p.addEventListener("click", () => sapAlternar(a.origen));
    hijos.push(p);
  }
  const color = { pilar: "#1f4e9c", techo: "#c06000", viga: "#555", diagonal: "#7a3fb0" };
  for (const b of v.barras) {
    const [xa, za] = Pn(b.ni), [xb, zb] = Pn(b.nj), r = sap.razones[b.nombre];
    const c = r != null ? (r > 1 ? "#b00020" : r > 0.7 ? "#e0a000" : "#1b6e20") : (color[b.rol] || "#333");
    const l = s("line", { x1: xa, y1: -za, x2: xb, y2: -zb, stroke: c, "stroke-width": k * 3 });
    l.append(Object.assign(s("title"), { textContent: `${b.seccion} · ${b.rol} · Revit ${b.origen}${r != null ? " · razón " + r.toFixed(2) : ""} · clic para quitarlo de la modelación` }));
    hijos.push(l);
    // franja ancha para hacer clic
    const z = s("line", { x1: xa, y1: -za, x2: xb, y2: -zb, stroke: "transparent", "stroke-width": k * 12, style: "cursor:pointer" });
    z.append(Object.assign(s("title"), { textContent: `${b.seccion} · ${b.rol} · Revit ${b.origen} · clic para quitarlo de la modelación` }));
    z.addEventListener("click", () => sapAlternar(b.origen));
    hijos.push(z);
  }
  const modoAp = sap.modo === "apoyos";
  const simbolo = (n, t, quitado) => {
    const [x, z] = Pn(n), d = k * (modoAp ? 8 : 6), col = quitado ? "#9a9a9a" : (sap.opciones.apoyos_nudo || {})[claveNudo(x, z)] ? "#2d6cdf" : "#222";
    const g = s("g", { style: modoAp ? "cursor:pointer" : "" });
    const tri = () => s("polygon", { points: `${x},${-z} ${x - d},${-z + 1.6 * d} ${x + d},${-z + 1.6 * d}`, fill: "none", stroke: col, "stroke-width": k * 1.2, "stroke-dasharray": quitado ? `${k * 2} ${k * 2}` : "" });
    if (t === "x") g.append(s("circle", { cx: x, cy: -z + d * 0.7, r: d * 0.7, fill: "none", stroke: col, "stroke-width": k }));
    else if (t === "empotrado") g.append(s("rect", { x: x - d, y: -z, width: 2 * d, height: d, fill: col }));
    else if (t === "deslizante") g.append(tri(), s("line", { x1: x - d * 1.2, y1: -z + 2.1 * d, x2: x + d * 1.2, y2: -z + 2.1 * d, stroke: col, "stroke-width": k * 1.2 }),
      s("circle", { cx: x - d * 0.5, cy: -z + 1.85 * d, r: d * 0.22, fill: col }), s("circle", { cx: x + d * 0.5, cy: -z + 1.85 * d, r: d * 0.22, fill: col }));
    else g.append(tri());
    const nombres = Object.fromEntries(TIPOS_APOYO);
    g.append(Object.assign(s("title"), { textContent: (quitado ? "Apoyo quitado (libre)" : nombres[t] || t) + (modoAp ? " · clic para cambiarlo" : "") }));
    if (modoAp) {
      g.append(s("rect", { x: x - d * 1.4, y: -z - d * 0.4, width: d * 2.8, height: d * 2.8, fill: "transparent" }));
      g.addEventListener("click", ev => { ev.stopPropagation(); sapApoyo(ev, n); });
    }
    hijos.push(g);
  };
  for (const [n, t] of Object.entries(v.apoyos)) simbolo(n, t, false);
  for (const [n, t] of Object.entries(v.apoyos_defecto || {})) if (!v.apoyos[n] && v.nudos[n]) simbolo(n, t, true);
  if (modoAp) {
    // nudos de las barras sin apoyo: un clic agrega uno
    const conApoyo = new Set([...Object.keys(v.apoyos), ...Object.keys(v.apoyos_defecto || {})]);
    // solo los extremos de cada elemento de Revit (no los nudos intermedios de la malla)
    const extremos = new Set();
    const porOrigen = {};
    for (const b of v.barras) for (const n of [b.ni, b.nj]) { const c = porOrigen[b.origen] ||= {}; c[n] = (c[n] || 0) + 1; }
    for (const c of Object.values(porOrigen)) for (const [n, k_] of Object.entries(c)) if (k_ === 1) extremos.add(n);
    for (const n of extremos) {
      if (conApoyo.has(n)) continue;
      const [x, z] = Pn(n);
      const c = s("circle", { cx: x, cy: -z, r: k * 4, fill: "#fff", stroke: "#2d6cdf", "stroke-width": k, style: "cursor:pointer" });
      c.append(Object.assign(s("title"), { textContent: "Nudo sin apoyo · clic para poner uno" }));
      c.addEventListener("click", ev => { ev.stopPropagation(); sapApoyo(ev, n); });
      hijos.push(c);
    }
  }
  if (sap.modo === "uniones") {
    for (const u of sapExtremosVigas()) {
      const [x, z] = Pn(u.nudo);
      const c = s("circle", { cx: x, cy: -z, r: k * 6, fill: u.rotulada ? "#fff" : "#1f4e9c", stroke: "#1f4e9c", "stroke-width": k * 1.5, style: "cursor:pointer" });
      c.append(Object.assign(s("title"), { textContent: `Viga ${u.id} (${u.seccion}), extremo ${u.lado === "i" ? "inicial" : "final"}: ` +
        (u.rotulada ? "rotulada · clic para hacerla rígida" : "rígida (empotrada) · clic para rotularla") }));
      c.addEventListener("click", ev => { ev.stopPropagation(); sapUnion(u.id, u.lado); });
      hijos.push(c);
    }
  }
  // excluidos (gris) y sin apoyo en el plano (naranjo), desde los datos de Revit: clic para incluir o quitar
  const e = sap.eje || {}, exc = new Set(sap.opciones.excluir.map(String)), suelto = new Set((v.sin_apoyo || []).map(String));
  const fantasma = (id, el, titulo) => {
    const fuera = exc.has(String(id));
    el.setAttribute("stroke", fuera ? "#9a9a9a" : "#d0702a");
    el.setAttribute("stroke-dasharray", `${k * 6} ${k * 4}`);
    el.style.cursor = "pointer";
    el.append(Object.assign(s("title"), { textContent: `${titulo} · Revit ${id} · ` + (fuera ? "excluido: clic para incluirlo" : "sin apoyo en el plano del eje: no se modela; clic para quitarlo") }));
    el.addEventListener("click", () => sapAlternar(id));
    hijos.push(el);
  };
  for (const p of e.pilares || []) {
    if (!exc.has(String(p.id)) && !suelto.has(String(p.id))) continue;
    const x = (p.x0 + p.x1) / 2;
    fantasma(p.id, s("line", { x1: x, y1: -p.z0, x2: x, y2: -p.z1, "stroke-width": k * 3, fill: "none" }), `pilar ${p.seccion}`);
  }
  for (const b of e.vigas || []) {
    if (!exc.has(String(b.id)) && !suelto.has(String(b.id))) continue;
    fantasma(b.id, s("line", { x1: b.x0, y1: -b.z0, x2: b.x1, y2: -b.z1, "stroke-width": k * 3, fill: "none" }), `viga ${b.seccion}`);
  }
  for (const w of e.muros || []) {
    if (!exc.has(String(w.id)) && !suelto.has(String(w.id))) continue;
    const top = [...(w.perfil || [])].sort((a, b) => b[0] - a[0]);
    const pts = [[w.x0, w.z0], [w.x1, w.z0], ...top].map(([x, z]) => `${x},${-z}`).join(" ");
    fantasma(w.id, s("polygon", { points: pts, fill: "rgba(150,150,150,.08)", "stroke-width": k * 1.5 }), `muro ${w.tipo || ""}`);
  }
  // el encuadre incluye lo excluido (para poder volver a incluirlo)
  const todos = [...(e.pilares || []).flatMap(p => [[p.x0, p.z0], [p.x1, p.z1]]), ...(e.vigas || []).flatMap(b => [[b.x0, b.z0], [b.x1, b.z1]])];
  if (todos.length) {
    const ax = Math.min(x0, ...todos.map(q => q[0])), bx = Math.max(x1, ...todos.map(q => q[0]));
    const az = Math.min(z0, ...todos.map(q => q[1])), bz = Math.max(z1, ...todos.map(q => q[1]));
    svg.setAttribute("viewBox", `${ax - m} ${-bz - m} ${bx - ax + 2 * m} ${bz - az + 2 * m}`);
  }
  svg.replaceChildren(...hijos);
  sapBarraSel();
}

function sapTablaElementos() {
  const e = sap.eje, o = sap.opciones;
  const incluir = id => h("input", { type: "checkbox", checked: !o.excluir.includes(String(id)), onchange: ev => {
    o.excluir = o.excluir.filter(x => x !== String(id));
    if (!ev.target.checked) o.excluir.push(String(id));
    intentar(sapActualizar);
  } });
  const selector = (opciones, valor, cambio) => {
    const sel = h("select", { onchange: ev => { cambio(ev.target.value); sapTablaElementos(); intentar(sapActualizar); } },
      ...opciones.map(([v, t]) => h("option", { value: v }, t)));
    sel.value = valor ?? "";
    return sel;
  };
  // largo no arriostrado fuera del plano por elemento
  const lFuera = id => {
    o.l_fuera = o.l_fuera || {};
    const v = o.l_fuera[id];
    const num = v != null && v !== "plano" && v !== "completo" ? v : "";
    const sel = h("select", { title: "Largo no arriostrado fuera del plano (pandeo y volcamiento)", onchange: ev => {
      if (ev.target.value === "") delete o.l_fuera[id]; else if (ev.target.value === "m") o.l_fuera[id] = Number(inp.value) || 3; else o.l_fuera[id] = ev.target.value;
      sapTablaElementos(); intentar(sapActualizar); } },
      h("option", { value: "" }, "fuera del plano: largo completo"), h("option", { value: "plano" }, "fuera del plano: entre elementos que llegan"),
      h("option", { value: "m" }, "fuera del plano: largo dado (m)"));
    sel.value = v == null ? "" : v === "plano" ? "plano" : "m";
    const inp = h("input", { type: "number", step: "any", min: "0.1", value: num, style: `width:64px;${sel.value === "m" ? "" : "display:none"}`,
      onchange: ev => { if (ev.target.value) { o.l_fuera[id] = Number(ev.target.value); intentar(sapActualizar); } } });
    return h("span", { class: "sap-lfuera" }, " ", sel, " ", inp);
  };
  const filas = [];
  for (const p of e.pilares || []) {
    filas.push(h("tr", {}, h("td", {}, incluir(p.id)), h("td", {}, "Pilar"), h("td", {}, p.id), h("td", {}, p.seccion),
      h("td", {}, `x ${((p.x0 + p.x1) / 2).toFixed(2)} · z ${p.z0.toFixed(2)}–${p.z1.toFixed(2)}`),
      h("td", {}, selector([["", "base por defecto"], ["empotrado", "empotrada"], ["rotula", "fija (rotulada)"], ["deslizante", "deslizante"]], o.apoyos[p.id],
        v => { if (v) o.apoyos[p.id] = v; else delete o.apoyos[p.id]; }), lFuera(String(p.id)))));
  }
  for (const b of e.vigas || []) {
    filas.push(h("tr", {}, h("td", {}, incluir(b.id)), h("td", {}, b.tipo === "diagonal" ? "Diagonal" : "Viga"), h("td", {}, b.id),
      h("td", {}, b.seccion), h("td", {}, `(${b.x0.toFixed(2)}, ${b.z0.toFixed(2)}) → (${b.x1.toFixed(2)}, ${b.z1.toFixed(2)})`), h("td", {}, lFuera(String(b.id)))));
  }
  for (const w of e.muros || []) {
    const mw = o.muros[w.id] || {};
    const nBorde = () => selector([["", "def."], ...["1", "2", "3", "4", "5", "6"].map(n => [n, n])], mw.n_ppdd_borde, v => fija("n_ppdd_borde", v));
    const fija = (k, v) => { const x = o.muros[w.id] = o.muros[w.id] || {}; if (v === "") delete x[k]; else x[k] = isNaN(Number(v)) ? v : Number(v); };
    filas.push(h("tr", {}, h("td", {}, incluir(w.id)), h("td", {}, `Muro (${w.material})`), h("td", {}, w.id), h("td", {}, w.tipo),
      h("td", {}, `x ${w.x0.toFixed(2)}–${w.x1.toFixed(2)} · ${(w.vanos || []).length} vano(s)`),
      h("td", {}, "clavos ", selector([["", "def."], ["150", "150"], ["100", "100"], ["50", "50"]], mw.espaciamiento_clavos, v => fija("espaciamiento_clavos", v)),
        " caras ", selector([["", "def."], ["1", "1"], ["2", "2"]], mw.tableros, v => fija("tableros", v)),
        " Ga ", h("input", { type: "number", step: "any", value: mw.ga ?? "", title: "vacío = Manual según clavado y caras",
          placeholder: String(sapGaManual(Number(mw.espaciamiento_clavos || $('[data-sap="muro.espaciamiento_clavos"]').value),
            Number(mw.tableros || $('[data-sap="muro.tableros"]').value)) ?? "def."), onchange: ev => { fija("ga", ev.target.value); intentar(sapActualizar); } }),
        " escuadría ", selector([["", "def."], ...["2x3", "2x4", "2x5", "2x6"].map(e => [e, e])], mw.escuadria_borde, v => fija("escuadria_borde", v)),
        " PPDD borde ", nBorde(),
        " anclaje ", selector([["", "def."], ["pilar", "unido al pilar"], ["hold_down", "hold-down"]], mw.anclaje, v => fija("anclaje", v)),
        " HD ", selector([["", "def."], ["auto", "auto"], ...["HD3B", "HD5B", "HD7B", "HD9B", "HD12", "HD19", "HD12 dobles"].map(m => [m, m])], mw.hold_down, v => fija("hold_down", v)))));
  }
  $("#sap-elementos").replaceChildren(
    h("thead", {}, h("tr", {}, ...["Incluir", "Elemento", "Id Revit", "Sección / tipo", "Posición (m)", "Ajuste"].map(t => h("th", {}, t)))),
    h("tbody", {}, filas));
}

function sapTablaSecciones() {
  const filas = Object.entries(sap.vista.secciones).map(([n, sc]) => h("tr", {}, h("td", {}, n), h("td", {}, sc.forma),
    ...["d", "bf", "tw", "tf", "t"].map(k => h("td", {}, sc[k] == null ? "" : h("input", { type: "number", step: "any", value: sc[k],
      onchange: ev => { (sap.opciones.secciones[n] = sap.opciones.secciones[n] || {})[k] = Number(ev.target.value); intentar(sapActualizar); } })))));
  $("#sap-secciones").replaceChildren(
    h("thead", {}, h("tr", {}, ...["Sección", "Forma", "d", "bf", "tw", "tf", "t (cajón)"].map(t => h("th", {}, t)))), h("tbody", {}, filas));
}

function sapTablaMuros() {
  $("#sap-muros").replaceChildren(
    h("thead", {}, h("tr", {}, ...["Muro", "Segmento x (m)", "L", "H", "PPDD de borde", "K_eq (tonf/m)", "E shell", "G shell (tonf/m²)"].map(t => h("th", {}, t)))),
    h("tbody", {}, sap.vista.muros.map(m => { const q = m.parametros || {};
      const borde = q.escuadria_borde ? `${q.n_ppdd_borde} × ${q.escuadria_borde} (${(q.a_ext * 1e4).toFixed(0)} cm², ${(q.b_ext * 100).toFixed(0)} cm)` : "";
      return h("tr", {}, ...[m.muro, `${m.x0}–${m.x1}`, m.L, m.H, borde, m.K_eq_tonf_m, m.E_shell, m.G_shell].map(x => h("td", {}, x))); })));
}

async function sapCorrer() {
  if (!(await sapAgente())) { toast("No se encontró el agente SAP2000 en esta PC (app de sap2000-toolkit)", true); return; }
  await api("PUT", P(`/sap/${encodeURIComponent(sap.nombre)}/ajustes`), sapAjustes());
  $("#sap-estado").textContent = "SAP2000: armando, analizando y diseñando… (puede tardar unos minutos)";
  const r = await fetch(AGENTE + "/api/eje/sap", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ eje: sap.eje, ...sapAjustes() }) });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) { $("#sap-estado").textContent = "Error en SAP2000"; throw new Error(d.detail || `el agente respondió ${r.status}`); }
  sap.razones = {};
  for (const x of d.razones) sap.razones[x.barra] = Math.max(sap.razones[x.barra] || 0, x.razon);
  const malas = d.razones.filter(x => x.razon > 1).length;
  $("#sap-resultados").classList.remove("oculto");
  $("#sap-leyenda-razon").classList.remove("oculto");
  $("#sap-res-resumen").replaceChildren(`Modelo guardado en ${d.guardado}. T* = ${d.T.toFixed(3)} s. `,
    h("span", { class: malas ? "nocumple" : "cumple" }, malas ? `${malas} barra(s) no cumplen` : "Todas las barras cumplen"));
  $("#sap-razones").replaceChildren(
    h("thead", {}, h("tr", {}, ...["Barra", "Id Revit", "Sección", "Razón", "Combinación"].map(t => h("th", {}, t)))),
    h("tbody", {}, d.razones.map(x => h("tr", {}, h("td", {}, x.barra), h("td", {}, x.origen ?? ""), h("td", {}, x.seccion ?? ""),
      h("td", { class: x.razon > 1 ? "nocumple" : "cumple" }, x.razon.toFixed(2)), h("td", {}, x.combo)))));
  $("#sap-estado").textContent = "Listo: diseño AISC 360-16";
  sapDibujar();
}

async function sapNube() {
  await api("PUT", P(`/sap/${encodeURIComponent(sap.nombre)}/ajustes`), sapAjustes());
  $("#sap-estado").textContent = "Analizando en la nube con PyNite (estático, modal y espectral)…";
  const nombre = sap.nombre, caja = $("#sap-avance"), boton = $("#btn-sap-nube");
  const poner = (pct, etapa) => {
    $("#sap-avance-relleno").style.width = `${pct}%`;
    $("#sap-avance-txt").textContent = `${pct} % · ${etapa}`;
  };
  poner(0, "Enviando el eje");
  caja.classList.remove("oculto");
  boton.disabled = true;
  // el servidor informa la etapa (pct) y dónde empieza la siguiente (hasta); en una etapa larga la barra avanza
  // sola, cada vez más lento, sin llegar a la siguiente hasta que el servidor la confirme
  let pct = 0, mostrado = 0, hasta = 0, etapa = "Enviando el eje";
  const reloj = setInterval(async () => {
    try {
      const a = await api("GET", P(`/sap/${encodeURIComponent(nombre)}/avance`));
      if (a.pct != null && a.pct >= pct) { pct = a.pct; hasta = Math.max(a.hasta ?? a.pct, a.pct); etapa = a.etapa; }
    } catch { /* se reintenta */ }
  }, 700);
  const suave = setInterval(() => {
    const techo = Math.min(99, pct + 0.95 * (hasta - pct));
    mostrado = Math.max(mostrado, pct);
    if (mostrado < techo) mostrado += (techo - mostrado) * 0.03;
    poner(Math.floor(mostrado), etapa);
  }, 150);
  let d;
  try {
    d = await api("POST", P(`/sap/${encodeURIComponent(nombre)}/analizar`), sapAjustes());
    clearInterval(suave);
    poner(100, "Listo");
  } finally {
    clearInterval(reloj);
    clearInterval(suave);
    boton.disabled = false;
    setTimeout(() => caja.classList.add("oculto"), 1200);
  }
  sapMostrarNube(d);
  $("#sap-estado").textContent = "Listo: análisis PyNite, acero AISC 360-16 y muros de madera";
}

function sapMostrarNube(d) {
  sap.nube = d;
  sapVisorOpciones(d);
  const f2 = x => x == null ? "" : Number(x).toFixed(2), f3 = x => x == null ? "" : Number(x).toFixed(3);
  const celda = r => h("td", { class: r > 1 ? "nocumple" : "cumple" }, f2(r));
  sap.razones = {};
  for (const a of d.acero) for (const b of a.barras) sap.razones[b] = a.razon;
  const malas = d.acero.filter(a => a.razon > 1).length, mmalas = d.madera.filter(m => m.FU > 1 || m.FU_anclaje > 1).length;
  const defs = d.deformaciones || [], dmalas = defs.filter(x => x.razon > 1).length;
  $("#sap-nube").classList.remove("oculto");
  $("#sap-leyenda-razon").classList.remove("oculto");
  $("#sap-nube-resumen").replaceChildren(
    `${d.nota} · ${d.fecha.slice(0, 16).replace("T", " ")} · T* = ${f3(d.T)} s (masa participante X ${(100 * d.masa_participante_x).toFixed(0)} %) · ` +
    `masa participante Z ${d.masa_participante_z != null ? (100 * d.masa_participante_z).toFixed(0) + " %" : "—"}` +
    (d.n_modos ? ` (${d.n_modos} modos calculados, ${d.n_modos_usados} con masa)` : "") + " · " +
    (d.sistema ? `${d.norma_sismo || "NCh433"}: ${d.sistema.texto}; R* = ${f2(d.R_estrella)}; deriva máx. ${d.sistema.deriva}·h · ` : "") +
    (d.torsion ? `${d.torsion.texto} · ` : "") +
    `P sísmico ${f2(d.peso_sismico)} tonf · Q0 espectral ${f2(d.corte_basal_espectral)} tonf (Qmín ${f2(d.q_min)}, Qmáx ${f2(d.q_max)}` +
    `${d.factor_corte !== 1 ? `, factor ${f2(d.factor_corte)}` : ""}) → Q = ${f2(d.corte_basal)} tonf` +
    (d.factor_corte < 1 ? " (los desplazamientos no se reducen, 6.3.6.2)" : "") +
    (d.separacion_m != null ? ` · separación mínima a deslindes ${(100 * d.separacion_m).toFixed(1)} cm (5.10.1; entre cuerpos, el doble)` : "") + ". ",
    h("span", { class: malas ? "nocumple" : "cumple" }, malas ? `${malas} elemento(s) de acero no cumplen` : "Acero: todo cumple"), " · ",
    h("span", { class: mmalas ? "nocumple" : "cumple" }, mmalas ? `${mmalas} muro(s) no cumplen` : "Muros: todos cumplen"),
    d.madera.some(m => m.falta_capacidad_union) ? h("span", { class: "nocumple" },
      ` (${d.madera.filter(m => m.falta_capacidad_union).length} anclaje(s) al pilar sin verificar: falta la capacidad de la unión)`) : "", " · ",
    h("span", { class: dmalas ? "nocumple" : "cumple" }, dmalas ? `${dmalas} deformación(es) exceden el límite` : "Deformaciones: todas cumplen"));
  const casos = (d.casos || []).filter(c => c.reaccion_x != null || c.caso !== "E");
  const pm = x => x == null ? "—" : (x.envolvente ? "± " : "");
  $("#sap-nube-casos-nota").textContent = "Suma de las reacciones de todos los apoyos. Fx horizontal (+ hacia +X), Fz vertical " +
    "(+ hacia arriba) y My momento basal respecto del apoyo de la izquierda (+ antihorario). Son reacciones: se oponen a la " +
    "carga aplicada. EX y EZ: CQC de las reacciones de cada modo (EX ya con el factor de corte), en ambos sentidos. " +
    (d.criterio_sismo ? "Diseño: " + d.criterio_sismo + "." : "");
  $("#sap-nube-casos").replaceChildren(
    h("thead", {}, h("tr", {}, ...["Caso", "Descripción", "ΣFx (tonf)", "ΣFz (tonf)", "ΣMy (tonf·m)"].map(t => h("th", {}, t)))),
    h("tbody", {}, casos.map(c => h("tr", {}, h("td", {}, h("strong", {}, c.caso)), h("td", {}, c.descripcion),
      h("td", {}, pm(c) + f2(c.reaccion_x)), h("td", {}, c.reaccion_y == null ? "—" : pm(c) + f2(c.reaccion_y)),
      h("td", {}, c.momento == null ? "—" : pm(c) + f2(c.momento))))));
  $("#sap-nube-casos-max").replaceChildren(
    h("thead", {}, h("tr", {}, ...["Caso", "δx máx (mm)", "δy máx (mm)", "|N| máx (tonf)", "|V| máx (tonf)", "|M| máx (tonf·m)"]
      .map(t => h("th", {}, t)))),
    h("tbody", {}, (d.casos || []).filter(c => !/^E[XZ]−$/.test(c.caso)).map(c => h("tr", {}, h("td", {}, h("strong", {}, c.caso.replace(/\+$/, " (±)"))),
      h("td", {}, c.dx_max_mm == null ? "—" : f2(c.dx_max_mm)), h("td", {}, c.dy_max_mm == null ? "—" : f2(c.dy_max_mm)),
      h("td", {}, c.N_max == null ? "—" : f2(c.N_max)), h("td", {}, c.V_max == null ? "—" : f2(c.V_max)), h("td", {}, c.M_max == null ? "—" : f2(c.M_max))))));
  const rango = (a, b) => Math.abs(a - b) < 5e-4 ? f3(a) : `${f3(a)} a ${f3(b)}`;
  $("#sap-nube-cargas").replaceChildren(
    h("thead", {}, h("tr", {}, ...["Caso", "Elemento (Revit)", "Rol", "Dirección", "Carga (tonf/m)"].map(t => h("th", {}, t)))),
    h("tbody", {}, casos.flatMap(c => c.cargas.map(x => h("tr", {}, h("td", {}, c.caso), h("td", {}, x.elemento), h("td", {}, x.rol),
      h("td", {}, x.direccion), h("td", {}, rango(x.min, x.max)))))));
  const om = d.omega0 || [];
  $("#sap-nube-omega").replaceChildren(
    h("thead", {}, h("tr", {}, ...["Pilar", "Sección", "Pu con E (tonf)", "Pu/φPn", "¿Aplica?", "Pu con Ω0·E (tonf)", "Tu con Ω0·E (tonf)",
      "φPn (tonf)", "Razón Ω0"].map(t => h("th", {}, t)))),
    h("tbody", {}, om.map(o => h("tr", {}, h("td", {}, o.origen), h("td", {}, o.seccion), h("td", {}, f2(o.Pu_E)), h("td", {}, f2(o.Pu_E_rel)),
      h("td", {}, o.aplica ? "sí" : "no (≤ 0,4)"), h("td", {}, f2(o.Pu_omega)), h("td", {}, f2(o.Tu_omega)), h("td", {}, f2(o.phiPn)),
      o.aplica ? celda(o.razon) : h("td", { class: "tenue" }, f2(o.razon))))));
  const cf = d.columna_fuerte || [];
  $("#sap-nube-cfvd").replaceChildren(
    h("thead", {}, h("tr", {}, ...["Nudo", "x, z (m)", "Pilares", "Vigas", "ΣM*pc (tonf·m)", "ΣM*pb (tonf·m)", "ΣM*pc/ΣM*pb",
      "Puc/(Fy·Ag)", "Estado"].map(t => h("th", {}, t)))),
    h("tbody", {}, cf.map(c => h("tr", {}, h("td", {}, c.nudo), h("td", {}, `${f2(c.x)}, ${f2(c.z)}`), h("td", {}, c.pilares.join(", ")),
      h("td", {}, c.vigas.join(", ")), h("td", {}, f2(c.sum_Mpc)), h("td", {}, f2(c.sum_Mpb)),
      h("td", { class: c.cumple ? "cumple" : (c.excepcion ? "" : "nocumple") }, f2(c.razon)), h("td", {}, f2(c.Puc_rel)),
      h("td", { title: c.detalle }, c.cumple ? "cumple" : (c.excepcion ? "no cumple; aplica excepción E3.4a(a)" : "NO cumple"))))));
  $("#sap-nube-cfvd-nota").textContent = d.sistema_acero && d.sistema_acero !== "SMF"
    ? `Informativo: con el sistema ${d.sistema_acero} no se exige (AISC 341 E3.4a es para marcos especiales SMF).` : "";
  $("#sap-nube-deform").replaceChildren(
    h("thead", {}, h("tr", {}, ...["Elemento", "Verificación", "Combinación", "δ (mm)", "Límite (mm)", "Criterio", "L o H (m)", "Razón"]
      .map(t => h("th", {}, t)))),
    h("tbody", {}, defs.map(x => h("tr", {}, h("td", {}, x.elemento), h("td", {}, x.tipo), h("td", {}, x.combo), h("td", {}, f2(x.delta_mm)),
      h("td", {}, f2(x.limite_mm)), h("td", {}, x.criterio), h("td", {}, f2(x.L)), celda(x.razon)))));
  $("#sap-nube-acero").replaceChildren(
    h("thead", {}, h("tr", {}, ...["Id Revit", "Sección", "L (m)", "L pandeo en el plano / fuera (m)", "Razón", "Interacción", "Corte", "Ec.", "Combinación", "Pu (tonf)", "Mu (tonf·m)",
      "Vu (tonf)", "φPn", "φMn", "φVn", "KL/r", "Notas"].map(t => h("th", {}, t)))),
    h("tbody", {}, d.acero.map(a => h("tr", {}, h("td", {}, a.origen ?? ""), h("td", {}, a.seccion), h("td", {}, f2(a.L)),
      h("td", { title: a.arriostramientos_plano != null ? `${a.arriostramientos_plano} punto(s) intermedio(s) arriostrado(s) en el plano` : "" },
        a.L_plano != null ? `${f2(a.L_plano)} / ${f2(a.L_fuera)}` : ""), celda(a.razon),
      h("td", {}, f2(a.interaccion)), h("td", {}, f2(a.corte)), h("td", {}, a.ecuacion ?? ""), h("td", {}, a.combo ?? ""),
      h("td", {}, f2(a.Pu)), h("td", {}, f2(a.Mu)), h("td", {}, f2(a.Vu)), h("td", {}, f2(a.phiPn)), h("td", {}, f2(a.phiMn)),
      h("td", {}, f2(a.phiVn)), h("td", {}, a.KL_r ? a.KL_r.toFixed(0) : ""), h("td", {}, (a.notas || []).join("; "))))));
  const anclajeTxt = m => (m.anclajes || []).map(a => `${a.borde}: ${a.tipo === "hold-down" ? a.modelo : "unión al pilar"}` +
    (a.T_adm ? ` (Tadm ${f2(a.T_adm)})` : " (falta Tadm)")).join(" · ");
  const celdaAnc = m => m.anclajes ? (m.sin_traccion || (m.T_anclaje != null && m.T_anclaje <= 1e-9)
    ? h("td", { class: "cumple", title: "el peso que baja por el muro supera el volcamiento: el borde no se levanta" }, "0.00 · sin tracción")
    : m.falta_capacidad_union && !(m.FU_anclaje > 1)
    ? h("td", { class: "pendiente" }, `sin verificar: el borde unido al pilar tracciona ${f2(m.T_anclaje)} tonf y falta la capacidad de esa unión. `,
        h("a", { href: "#", onclick: ev => { ev.preventDefault(); const i = $('[data-sap="muro.t_union_pilar"]'); i.scrollIntoView({ block: "center" }); i.focus(); } },
          "Ingrésala aquí"),
        (m.anclajes || []).some(a => a.tipo === "hold-down" && a.T_adm) ? ` · hold-down: FU ${f2(Math.max(...m.anclajes.filter(a => a.tipo === "hold-down" && a.T_adm).map(a => a.FU)))}` : "")
    : celda(m.FU_anclaje)) : h("td", {}, "");
  $("#sap-nube-madera").replaceChildren(
    h("thead", {}, h("tr", {}, ...["Muro", "Segmento x (m)", "L", "H", "FU corte = v/vadm", "v (tonf/m)", "vadm (tonf/m)", "Combinación",
      "T anclaje (tonf)", "L' (m)", "Combinación T", "Anclajes", "FU anclaje"].map(t => h("th", {}, t)))),
    h("tbody", {}, d.madera.map(m => h("tr", {}, h("td", {}, m.muro), h("td", {}, `${m.x0}–${m.x1}`), h("td", {}, f2(m.L)), h("td", {}, f2(m.H)),
      celda(m.FU), h("td", {}, f3(m.v)), h("td", {}, f3(m.vn)), h("td", {}, m.combo), h("td", {}, f2(m.T_anclaje)),
      h("td", {}, f2(m.L_prima)), h("td", {}, m.combo_anclaje ?? ""), h("td", {}, anclajeTxt(m)), celdaAnc(m)))));
  sapDibujar();
}

// ---- visor del modelo PyNite: geometría, cargas por caso, deformadas y formas modales ----
function sapVisorOpciones(d) {
  const v = d.visor, sel = $("#visor-modo"), antes = sel.value;
  if (!v) { sel.replaceChildren(); $("#visor-lienzo").replaceChildren(); return; }
  const ops = [["geo", "Modelo (barras, shells y apoyos)"]];
  for (const c of Object.keys(v.cargas)) ops.push([`carga:${c}`, `Cargas: ${c}`]);
  for (const c of Object.keys(v.deformadas)) ops.push([`def:${c}`, `Deformada: ${c}`]);
  v.modos.forEach((m, i) => ops.push([`modo:${i}`, `Modo ${m.n ?? i + 1}: T = ${m.T.toFixed(3)} s, masa X ${(100 * m.masa_x).toFixed(1)} %` +
    (m.masa_z != null ? `, Z ${(100 * m.masa_z).toFixed(1)} %` : "")]));
  sel.replaceChildren(...ops.map(([k, t]) => h("option", { value: k }, t)));
  sel.value = ops.some(o => o[0] === antes) ? antes : "geo";
  sapVisor();
}

function sapVisor() {
  const d = sap.nube, v = d && d.visor, svg = $("#visor-lienzo");
  if (!v) return;
  const modo = $("#visor-modo").value || "geo";
  const N = v.nudos, xs = Object.values(N).map(p => p[0]), zs = Object.values(N).map(p => p[1]);
  const x0 = Math.min(...xs), x1 = Math.max(...xs), z0 = Math.min(...zs), z1 = Math.max(...zs);
  const tam = Math.max(x1 - x0, z1 - z0, 1), mg = 0.12 * tam, k = tam / 500;
  svg.setAttribute("viewBox", `${x0 - mg} ${-z1 - mg} ${x1 - x0 + 2 * mg} ${z1 - z0 + 2 * mg}`);
  // desplazamientos a dibujar
  let U = null, info = "";
  const esc = Number($("#visor-escala").value) / 50;                 // 0 a 2
  if (modo.startsWith("def:")) {
    U = v.deformadas[modo.slice(4)];
    const mx = Math.max(...Object.values(U).map(u => Math.hypot(u[0], u[1])), 1e-12);
    const f = 0.08 * tam / mx * esc;
    info = `desplazamiento máximo ${(mx * 1000).toFixed(2)} mm · dibujado × ${f.toFixed(0)}`;
    U = Object.fromEntries(Object.entries(U).map(([n, u]) => [n, [u[0] * f, u[1] * f]]));
  } else if (modo.startsWith("modo:")) {
    const m = v.modos[Number(modo.slice(5))];
    const f = 0.08 * tam * esc;
    info = `forma modal normalizada (máx. = 1) · T = ${m.T.toFixed(4)} s · masa participante X ${(100 * m.masa_x).toFixed(1)} %`;
    U = Object.fromEntries(Object.entries(m.forma).map(([n, u]) => [n, [u[0] * f, u[1] * f]]));
  } else info = `${Object.keys(N).length} nudos, ${v.barras.length} barras, ${v.quads.length} shells (los triángulos van como 3 cuadriláteros)`;
  const P = n => { const p = N[n], u = U ? U[n] || [0, 0] : [0, 0]; return [p[0] + u[0], -(p[1] + u[1])]; };
  const hijos = [];
  // shells: original tenue y deformada encima
  for (const [q, ns] of v.quads) {
    if (U) hijos.push(s("polygon", { points: ns.map(n => `${N[n][0]},${-N[n][1]}`).join(" "), fill: "none", stroke: "#ccc", "stroke-width": k * 0.5 }));
    const pol = s("polygon", { points: ns.map(n => P(n).join(",")).join(" "), fill: "hsla(35,55%,70%,.55)", stroke: "#a08050", "stroke-width": k * 0.6 });
    pol.append(Object.assign(s("title"), { textContent: `${q}: ${ns.join(", ")}` }));
    hijos.push(pol);
  }
  const color = { pilar: "#1f4e9c", techo: "#c06000", viga: "#555", diagonal: "#7a3fb0" };
  for (const [f, a, b, orig, rol, sec] of v.barras) {
    if (U) hijos.push(s("line", { x1: N[a][0], y1: -N[a][1], x2: N[b][0], y2: -N[b][1], stroke: "#bbb", "stroke-width": k * 2 }));
    const [xa, ya] = P(a), [xb, yb] = P(b);
    const l = s("line", { x1: xa, y1: ya, x2: xb, y2: yb, stroke: color[rol] || "#333", "stroke-width": k * 3 });
    l.append(Object.assign(s("title"), { textContent: `${f} · ${sec} · ${rol} · Revit ${orig ?? ""} · ${a} → ${b}` }));
    hijos.push(l);
  }
  // cargas del caso: flechas a lo largo de cada barra, proporcionales a la carga (tonf/m)
  if (modo.startsWith("carga:")) {
    const lista = v.cargas[modo.slice(6)] || [], geo = Object.fromEntries(v.barras.map(b => [b[0], b]));
    const qmax = Math.max(...lista.map(c => Math.abs(c[2])), 1e-12), largo = 0.07 * tam * Math.max(esc, 0.1);
    info = `carga máxima ${qmax.toFixed(3)} tonf/m (${(qmax * 1000).toFixed(0)} kgf/m); flechas en la dirección de la carga`;
    for (const [f, dir, q] of lista) {
      const b = geo[f]; if (!b) continue;
      const [xa, za] = N[b[1]], [xb, zb] = N[b[2]];
      const L = Math.hypot(xb - xa, zb - za);
      let ux = 0, uz = 0;
      if (dir === "X") ux = Math.sign(q); else if (dir === "Z") uz = Math.sign(q); else uz = -Math.sign(q);
      const lq = largo * Math.abs(q) / qmax * (dir === "GRAV_PROY" ? Math.abs(xb - xa) / L : 1);
      const n = Math.max(2, Math.round(L / (0.04 * tam)));
      for (let i = 0; i <= n; i++) {
        const x = xa + (xb - xa) * i / n, z = za + (zb - za) * i / n;
        const c = dir === "X" ? "#b00020" : (uz > 0 ? "#1b6e20" : "#2d6cdf");
        hijos.push(s("line", { x1: x - ux * lq, y1: -(z - uz * lq), x2: x, y2: -z, stroke: c, "stroke-width": k * 1.2 }));
        hijos.push(s("circle", { cx: x, cy: -z, r: k * 2, fill: c }));
      }
    }
  }
  for (const [n, t] of Object.entries(v.apoyos)) {
    const [x, y] = [N[n][0], -N[n][1]], dd = k * 6;
    hijos.push(t === "x" ? s("circle", { cx: x, cy: y + dd * 0.7, r: dd * 0.7, fill: "none", stroke: "#222", "stroke-width": k })
      : t === "empotrado" ? s("rect", { x: x - dd, y, width: 2 * dd, height: dd, fill: "#222" })
      : s("polygon", { points: `${x},${y} ${x - dd},${y + 1.6 * dd} ${x + dd},${y + 1.6 * dd}`, fill: "none", stroke: "#222", "stroke-width": k }));
  }
  svg.replaceChildren(...hijos);
  $("#visor-info").textContent = info;
}
$("#visor-modo").addEventListener("change", sapVisor);
$("#visor-escala").addEventListener("input", sapVisor);

async function verificarHormigon() {
  const d = {};
  $$("[data-h]").forEach(el => { if (el.value !== "") d[el.dataset.h] = Number(el.value); });
  const r = await api("POST", "/api/hormigon/verificar", d);
  const f = x => x == null ? "—" : Number(x).toFixed(2);
  const linea = (t, cap, raz, notas) => h("li", {}, `${t}: ${cap}`,
    raz != null ? h("span", { class: raz > 1 ? "nocumple" : "cumple" }, ` · razón ${f(raz)}`) : "",
    notas && notas.length ? ` · ${notas.join("; ")}` : "");
  const items = [];
  if (r.flexion) items.push(linea("Flexión", `φMn = ${f(r.flexion.phiMn_kNm)} kN·m (φ ${f(r.flexion.phi)}, εt ${r.flexion.et.toFixed(4)})`,
    d.Mu ? r.flexion.razon : null, r.flexion.notas));
  items.push(linea("Corte", `φVn = ${f(r.corte.phiVn_kN)} kN (Vc ${f(r.corte.Vc_kN)}, Vs ${f(r.corte.Vs_kN)})`, d.Vu ? r.corte.razon : null, r.corte.notas));
  if (r.interaccion) items.push(linea("Flexo-compresión (diagrama P–M)", `φMn a Pu = ${f(r.interaccion.phiMn_kNm)} kN·m`,
    (d.Pu || d.Mu) ? r.interaccion.razon : null, []));
  $("#res-hormigon").replaceChildren(h("ul", {}, items));
}
$("#btn-hormigon").addEventListener("click", () => intentar(verificarHormigon));
$("#sap-borrador").addEventListener("toggle", ev => { if (ev.target.open) sapAgente(); });
$("#btn-sap-nube").addEventListener("click", () => intentar(sapNube));


// ------------------------------------------------------------------ Fundaciones (pestaña 7)
const fun = { res: null };

const fun3 = { activo: false, nombre: null, d: null, geo: null, cambios: {}, edicion: { eliminados: [], agregados: [] }, vista: null };
// panel «Geometría»: con fundaciones de Revit muestra los datos de la fundación elegida y no se edita (los da Revit)
const FUN_GEO = ["b_pedestal", "h_pedestal", "b_zapata", "h_zapata", "profundidad", "l_zapata"];
async function funEsquema3d() {
  const panel = $("#fun-esquema3d-panel");
  if (!fun3.activo || !fun3.geo) { panel.classList.add("oculto"); return; }
  const v = await api("POST", P(`/fundaciones-revit/${encodeURIComponent(fun3.geo)}/vista`), { modelo3d: fun3.nombre, edicion: fun3.edicion });
  fun3.vista = v;
  funEdicionMostrar(v);
  // con resultados: cada fundación en verde si pasa todas sus verificaciones y en rojo si alguna no pasa (sólidos y
  // tramos del emparrillado); las zapatas cambiadas en la app se dibujan con sus medidas de la app
  const leyenda = $("#fun-esquema3d-estado");
  leyenda.replaceChildren();
  if (fun3.d?.lineas && fun3.d.vigente !== false) {
    const deId = id => {
      const li = fun3.d.lineas.findIndex(l_ => (l_.ids || []).map(String).includes(String(id)) || String(l_.grupo) === String(id));
      if (li < 0) return null;
      const f = (fun3.d.fund || []).find(f_ => f_.lineas.includes(li));
      return { l: fun3.d.lineas[li], r: (f || fun3.d.lineas[li]).resultado, nombre: (f || fun3.d.lineas[li]).nombre };
    };
    const VERDE = 0x2e9e3e, ROJO = 0xd0302a;
    const malas = new Map();
    const pintar = (e, conMedidas) => {
      const x = deId(e.id);
      if (!x?.r) return;
      const fallas = funFallas(x.r);
      e.color = fallas.length ? ROJO : VERDE;
      if (fallas.length) malas.set(x.nombre, fallas);
      const g = x.l.geometria || {}, g0 = x.l.geometria_revit || {};
      if (conMedidas && x.l.aislada && x.l.cambios && Object.keys(x.l.cambios).length && e.a && e.b) {
        // el largo de la zapata aislada: L dado en la app (o el que creció con el ancho B)
        const dB = g.l_zapata != null && g0.l_zapata != null ? g.l_zapata - g0.l_zapata : (g.b_zapata ?? e.ancho) - (g0.b_zapata ?? e.ancho);
        const ux = e.b[0] - e.a[0], uy = e.b[1] - e.a[1], L = Math.hypot(ux, uy) || 1;
        e.a = [e.a[0] - ux / L * dB / 2, e.a[1] - uy / L * dB / 2];
        e.b = [e.b[0] + ux / L * dB / 2, e.b[1] + uy / L * dB / 2];
        e.ancho = g.b_zapata ?? e.ancho;
        if (g.profundidad != null && g0.profundidad != null) e.z_inf -= g.profundidad - g0.profundidad;
        if (g.h_zapata != null) e.z_sup = e.z_inf + g.h_zapata;
      }
    };
    for (const e of v.cajas || []) pintar(e, true);
    for (const e of v.anillos || []) pintar(e, false);
    for (const t of v.tramos || []) pintar(t, false);
    const n = new Set([...(v.cajas || []), ...(v.anillos || [])].filter(e => e.color != null).map(e => deId(e.id)?.nombre)).size;
    leyenda.replaceChildren(
      h("span", { class: "cumple" }, `▮ cumple (${n - malas.size})`), " ",
      h("span", { class: "nocumple" }, `▮ no cumple (${malas.size})`),
      ...(malas.size ? [h("ul", { class: "advertencias" }, ...[...malas].map(([nom, fs]) => h("li", {}, `${nom}: ${fs.join("; ")}`)))] : []));
  }
  panel.classList.remove("oculto");
  $("#fun-esquema3d-avisos").replaceChildren(...v.avisos.map(a => h("li", {}, a)));
  v.clave = `${fun3.geo}|${fun3.nombre}`;
  import("./visor_fundaciones.js").then(mod => mod.mostrar($("#fun-visor3d"), v))
    .catch(e => toast("No se pudo cargar el visor 3D (¿sin internet para three.js?): " + e.message, true));
}
// verificaciones que no cumple una fundación (resultado del emparrillado): suelo, estabilidad y hormigón
function funFallas(r) {
  const s = r.resumen_suelo, out = [];
  if (s) {
    if (s.inestables?.length) out.push(`vuelca o se levanta en ${s.inestables.length} comb.`);
    if (s.pct_compresion_min < (s.pct_exigido ?? 0.8) - 1e-9) out.push(`área en compresión ${(100 * s.pct_compresion_min).toFixed(0)} %`);
    if (s.FS_volc_min != null && s.FS_volc_min < (s.fs_volc_exigido ?? 1.2) - 1e-9) out.push(`FS volcamiento ${s.FS_volc_min.toFixed(2)}`);
    if (s.combos_06d && !s.combos_06d.cumple) out.push("0,6D (NCh3171): FS y área bajo lo exigido");
    if (s.FU_presion_max > 1 + 1e-9) out.push(`presión FU ${s.FU_presion_max.toFixed(2)}`);
    if (s.FS_desliz_min != null && s.FS_desliz_min < (s.fs_desliz_exigido ?? 1) - 1e-9) out.push(`deslizamiento FS ${s.FS_desliz_min.toFixed(2)}`);
  }
  const hm = [...(r.viga || []), ...(r.zapata || []), ...(r.pedestal || [])].filter(x => (x.razon || 0) > 1 + 1e-9);
  if (hm.length) out.push(`hormigón: ${hm.map(x => x.verificacion.split(":")[0]).slice(0, 2).join(", ")}${hm.length > 2 ? "…" : ""}`);
  return out;
}
// ---- agregar / eliminar elementos de la fundación (edición de la app sobre la geometría de Revit)
// combinaciones (7) 0,6D + W y (8) 0,6D + E: NCh3171 9.2.1 NOTA, FS al volcamiento > 1,5 o área comprimida ≥ 50 %
const funEs06 = n => String(n || "").replace(/\s/g, "").startsWith("0,6D");
function funCumple06(c, s) {
  const k = s.combos_06d || {}, fsE = k.fs_exigido ?? 1.5, pE = k.pct_exigido ?? 0.5;
  return (c.FS_volcamiento == null || c.FS_volcamiento > fsE) || c.pct_compresion >= pE - 1e-9;
}
const funPctOk = (c, s) => funEs06(c.combo) ? funCumple06(c, s) : c.pct_compresion >= (s.pct_exigido ?? 0.8) - 1e-9;
const funFsMal = (c, s) => c.FS_volcamiento != null && (funEs06(c.combo) ? !funCumple06(c, s) : c.FS_volcamiento < (s.fs_volc_exigido ?? 1.2));
function funTexto06(s) {
  const k = s.combos_06d, p = k.peor;
  return `con 0,6D (NCh3171 9.2.1): ${p.combo}: FS ${p.FS != null ? p.FS.toFixed(2) : "—"}, área ${(100 * p.pct).toFixed(1).replace(".", ",")} % → ` +
    (k.cumple ? `cumple${p.por ? " por " + p.por : ""}` : `no cumple (FS > ${k.fs_exigido} o área ≥ ${(100 * k.pct_exigido).toFixed(0)} %)`);
}
function funCelda06(s) {
  const k = s.combos_06d;
  if (!k?.peor) return h("td", { class: "tenue" }, "—");
  const p = k.peor;
  return h("td", { class: k.cumple ? "cumple" : "nocumple", title: `${funTexto06(s)}. ${k.criterio}` },
    `FS ${p.FS != null ? p.FS.toFixed(2) : "—"} · ${(100 * p.pct).toFixed(1).replace(".", ",")} %${k.cumple && p.por ? ` (por ${p.por})` : ""}`);
}
const FUN_CLASE = { zapata: "zapata aislada", viga: "viga de fundación", zapata_corrida: "zapata corrida", muro: "sobrecimiento",
  losa: "losa / radier", muro_fundacion: "sobrecimiento" };
function funEdicionMostrar(v) {
  const ed = fun3.edicion;
  const ptos = [h("option", { value: "xy" }, "coordenadas X, Y"),
    ...(v.apoyos || []).map((a, i) => h("option", { value: String(i) },
      `apoyo ${a.pilar ?? i + 1} (${a.p[0].toFixed(2)}, ${a.p[1].toFixed(2)})${a.ok ? "" : " · sin fundación"}`))];
  for (const id of ["#fun-ag-desde", "#fun-ag-hasta"]) {
    const sel = $(id), val = sel.value;
    sel.replaceChildren(...ptos.map(o => o.cloneNode(true)));
    // por defecto, el primer apoyo sin fundación
    const libre = (v.apoyos || []).findIndex(a => !a.ok);
    sel.value = [...sel.options].some(o => o.value === val) ? val : (id === "#fun-ag-desde" && libre >= 0 ? String(libre) : "xy");
  }
  if ($("#fun-ag-zsup").value === "") $("#fun-ag-zsup").value = +Number(v.z_sup_tipico || 0).toFixed(3);
  funAgregarForma();
  const els = v.elementos || [];
  const cab = h("thead", {}, h("tr", {}, ...["Elemento", "Origen", "Tipo", "Ancho (cm)", "Largo (m)", "Alto (cm)", "Cota sup. (m)", ""].map(t => h("th", {}, t))));
  $("#fun-elementos").replaceChildren(cab, h("tbody", {}, ...els.map(e => h("tr", { class: e.eliminado ? "fun-eliminado" : "" },
    h("td", {}, `${FUN_CLASE[e.clase] || e.clase} ${e.id}`), h("td", {}, e.agregado ? "agregado en la app" : "Revit"),
    h("td", {}, e.tipo), h("td", {}, e.ancho != null ? (e.ancho * 100).toFixed(0) : "—"), h("td", {}, e.largo != null ? Number(e.largo).toFixed(2) : "—"),
    h("td", {}, e.z_sup != null && e.z_inf != null ? ((e.z_sup - e.z_inf) * 100).toFixed(0) : "—"), h("td", {}, e.z_sup != null ? Number(e.z_sup).toFixed(2) : "—"),
    h("td", {}, e.agregado
      ? h("button", { type: "button", class: "link", onclick: () => intentar(() => funEditar({ quitar: e.id })) }, "Eliminar")
      : e.eliminado
        ? h("button", { type: "button", class: "link", onclick: () => intentar(() => funEditar({ restaurar: e.id })) }, "Restaurar")
        : h("button", { type: "button", class: "link", onclick: () => intentar(() => funEditar({ eliminar: e.id })) }, "Eliminar"))))));
  const n = ed.eliminados.length + ed.agregados.length;
  $("#fun-editar summary").textContent = `Agregar o eliminar elementos de la fundación (${els.length - ed.eliminados.length} en la modelación` +
    (n ? `; ${ed.agregados.length} agregado(s), ${ed.eliminados.length} eliminado(s) en la app)` : ")");
  if (n) $("#fun-editar").open = true;
}
function funAgregarForma() {
  const lineal = $("#fun-ag-clase").value !== "zapata";
  $("#fun-ag-lbl-desde").textContent = lineal ? "Desde" : "Centro";
  $("#fun-ag-hasta-w").classList.toggle("oculto", !lineal);
  $("#fun-ag-lbl-largo").classList.toggle("oculto", lineal);
  $("#fun-ag-xy1").classList.toggle("oculto", $("#fun-ag-desde").value !== "xy");
  $("#fun-ag-xy2").classList.toggle("oculto", $("#fun-ag-hasta").value !== "xy");
}
["#fun-ag-clase", "#fun-ag-desde", "#fun-ag-hasta"].forEach(id => $(id).addEventListener("change", funAgregarForma));
function funPunto(sel, x, y) {
  const v = $(sel).value;
  if (v !== "xy") { const a = fun3.vista.apoyos[Number(v)]; return [a.p[0], a.p[1]]; }
  const px = Number($(x).value), py = Number($(y).value);
  if ($(x).value === "" || $(y).value === "" || !isFinite(px) || !isFinite(py)) throw new Error("Indica las coordenadas X e Y (m, las de Revit)");
  return [px, py];
}
function funNuevoElemento() {
  const clase = $("#fun-ag-clase").value;
  const B = Number($("#fun-ag-ancho").value) / 100, hh = Number($("#fun-ag-alto").value) / 100, zs = Number($("#fun-ag-zsup").value);
  if (!(B > 0) || !(hh > 0) || !isFinite(zs)) throw new Error("Indica ancho, alto y cota superior válidos");
  const p1 = funPunto("#fun-ag-desde", "#fun-ag-x1", "#fun-ag-y1");
  let a, b;
  if (clase === "zapata") {
    const L = Number($("#fun-ag-largo").value) / 100;
    if (!(L > 0)) throw new Error("Indica el largo de la zapata");
    a = [p1[0] - L / 2, p1[1]]; b = [p1[0] + L / 2, p1[1]];
  } else {
    const p2 = funPunto("#fun-ag-hasta", "#fun-ag-x2", "#fun-ag-y2");
    if (Math.hypot(p2[0] - p1[0], p2[1] - p1[1]) < 0.05) throw new Error("El elemento debe tener al menos 5 cm de largo");
    a = p1; b = p2;
  }
  const usados = new Set(fun3.edicion.agregados.map(e => e.id));
  let k = 1; while (usados.has(`APP-${k}`)) k++;
  return { id: `APP-${k}`, clase, a, b, ancho: B, z_sup: zs, z_inf: zs - hh };
}
async function funEditar(acc) {
  if (!fun3.geo) throw new Error("Elige una geometría de fundaciones de Revit");
  if (!fun3.nombre) throw new Error("Elige el modelo 3D: la edición se guarda en sus ajustes");
  const ed = fun3.edicion = { eliminados: [...(fun3.edicion?.eliminados || [])], agregados: [...(fun3.edicion?.agregados || [])] };
  if (acc.agregar) ed.agregados.push(acc.agregar);
  if (acc.quitar) ed.agregados = ed.agregados.filter(e => e.id !== acc.quitar);
  if (acc.eliminar && !ed.eliminados.includes(acc.eliminar)) ed.eliminados.push(acc.eliminar);
  if (acc.restaurar) ed.eliminados = ed.eliminados.filter(x => x !== acc.restaurar);
  const R3 = resto => P(`/modelos3d/${encodeURIComponent(fun3.nombre)}${resto}`);
  const aj = (await api("GET", R3(""))).ajustes || {};
  const par = aj.parametros || {};
  const fu = par.fundacion || {};
  fu.edicion_revit = { ...(fu.edicion_revit || {}), [fun3.geo]: ed };
  await api("PUT", R3("/ajustes"), { parametros: { ...par, fundacion: fu }, opciones: aj.opciones || {} });
  await funEsquema3d();
  $("#fun-estado").textContent = "Elementos de la fundación cambiados y guardados: vuelve a analizar la fundación para ver su efecto";
}
$("#btn-fun-agregar").addEventListener("click", () => intentar(() => funEditar({ agregar: funNuevoElemento() })));
// geo: geometría usada; orig: la de Revit (null = no viene de Revit); clave: fundación de Revit (para guardar cambios)
function funGeoInputs(geo, desdeRevit, orig = null, clave = null) {
  for (const k of FUN_GEO) {
    const el = $(`[data-sap="fundacion.${k}"]`);
    if (!el) continue;
    const f = Number(el.dataset.f || 1);
    let marca = el.parentElement.querySelector(".revit-orig");
    if (!marca) { marca = h("span", { class: "revit-orig" }); el.after(marca); }
    const o = orig && orig[k] != null ? orig[k] : null;
    const cambio = clave ? fun3.cambios?.[clave]?.[k] : undefined;
    const valor = cambio != null ? cambio : (geo && geo[k] != null ? geo[k] : null);
    if (valor != null) el.value = +(valor / f).toPrecision(6);
    // el largo L solo es de las zapatas aisladas: en una fundación corrida de Revit su largo es el de Revit
    const soloAislada = k === "l_zapata" && desdeRevit && clave && fun3.aisladaSel === false;
    el.readOnly = !!soloAislada;
    el.dataset.linea = desdeRevit && clave && !soloAislada ? clave : "";
    el.dataset.orig = o != null ? String(o) : "";
    const mod = desdeRevit && o != null && cambio != null && Math.abs(cambio - o) > 1e-6;
    el.classList.toggle("desde-revit", !!desdeRevit && o != null && !mod);
    el.classList.toggle("modificado", !!mod);
    el.title = !desdeRevit || o == null ? "" : mod ? `Cambiado en la app; en Revit: ${(o / f).toFixed(1)} cm` : "Dato de la fundación de Revit (puedes cambiarlo aquí)";
    marca.replaceChildren(...(!desdeRevit || o == null ? [] : [
      `Revit: ${(o / f).toFixed(1).replace(/\.0$/, "")} cm`,
      ...(mod ? [" ", h("button", { type: "button", class: "link", title: "Volver al valor de Revit",
        onclick: () => intentar(() => funCambioRevit(el, null)) }, "↺")] : [])]));
  }
  const v = $(`[data-sap="fundacion.voladizo"]`);
  if (v) { v.readOnly = !!desdeRevit; v.classList.toggle("desde-revit", !!desdeRevit);
    v.title = desdeRevit ? "Con fundaciones de Revit, el largo de cada fundación es el de Revit" : ""; }
}
// cambio de un dato de la fundación de Revit: se guarda por fundación (con el original de Revit aparte)
async function funCambioRevit(el, valor) {
  const clave = el.dataset.linea, k = el.dataset.sap.split(".").pop(), f = Number(el.dataset.f || 1);
  if (!clave || !fun3.geo) return;
  const orig = el.dataset.orig !== "" ? Number(el.dataset.orig) : null;
  const v = valor === null ? null : Number(el.value) * f;
  fun3.cambios ||= {};
  const c = fun3.cambios[clave] ||= {};
  const valido = v != null && (v > 0 || (k === "h_pedestal" && v === 0));      // alto de pedestal 0 = sin pedestal
  if (!valido || (orig != null && Math.abs(v - orig) < 1e-6)) delete c[k]; else c[k] = v;
  if (!Object.keys(c).length) delete fun3.cambios[clave];
  const l = fun3.d?.fund?.find(x => String(x.clave_cambios || x.grupo) === clave) || fun3.d?.fund?.find(x => String(x.grupo) === clave)
    || fun3.d?.lineas?.find(x => String(x.ids?.[0]) === clave);
  funGeoInputs(l ? (l.geometria_revit || l.geometria) : null, true, l ? (l.geometria_revit || l.geometria) : (orig != null ? { [k]: orig } : null), clave);
  funEsquema();
  // guardar en los ajustes del modelo 3D
  const R3 = resto => P(`/modelos3d/${encodeURIComponent(fun3.nombre)}${resto}`);
  const aj = (await api("GET", R3(""))).ajustes || {};
  const par = aj.parametros || {};
  const fu = par.fundacion || {};
  fu.cambios_revit = { ...(fu.cambios_revit || {}), [fun3.geo]: fun3.cambios };
  await api("PUT", R3("/ajustes"), { parametros: { ...par, fundacion: fu }, opciones: aj.opciones || {} });
  $("#fun-estado").textContent = "Dato cambiado y guardado: vuelve a analizar la fundación para ver su efecto";
}
function funOrigen(tres) {
  fun3.activo = tres;
  $$('input[name="fun-origen"]').forEach(el => { el.checked = el.value === (tres ? "3d" : "2d"); });
  $("#fun-lbl-eje").classList.toggle("oculto", tres);
  $("#fun-lbl-m3d").classList.toggle("oculto", !tres);
  $("#fun-lbl-geo").classList.toggle("oculto", !tres);
  $("#fun-lbl-subir").classList.toggle("oculto", !tres);
  if (!tres) { funGeoInputs(null, false); $("#fun-esquema3d-panel").classList.add("oculto"); }
  $("#fun-nota-3d").classList.toggle("oculto", !tres);
  $("#fun-lineas-panel").classList.add("oculto");
  $("#fun-res").classList.add("oculto");
  try { localStorage.setItem("c2r-fun-origen", tres ? "3d" : "2d"); } catch {}
}
async function cargarFundacion3d() {
  const lista = await api("GET", P("/modelos3d"));
  const sel = $("#sel-m3d-fun");
  sel.replaceChildren(...(lista.length ? lista.map(e => h("option", { value: e.nombre },
    `${e.nombre.replace(/^3d-/, "")} · ${e.pilares} pilares, ${e.vigas} vigas${e.analizado ? " · analizado" : " · sin analizar"}`))
    : [h("option", { value: "" }, "— sin modelos 3D: súbelos en la pestaña 6 (modo 3D) —")]));
  const n = fun3.nombre || m3d.nombre;
  if (lista.some(e => e.nombre === n)) sel.value = n;
  fun3.nombre = sel.value || null;
  const geos = await api("GET", P("/fundaciones-revit"));
  const sg = $("#sel-geo-fun");
  sg.replaceChildren(h("option", { value: "" }, "automática: líneas de apoyos alineados (datos de «Geometría»)"),
    ...geos.map(g => h("option", { value: g.nombre }, `de Revit: ${g.nombre.replace(/^fun-/, "")} · ` +
      [[g.zapatas_corridas, "zapatas corridas"], [g.muros, "sobrecimientos"], [g.zapatas, "zapatas aisladas"], [g.vigas, "vigas"], [g.losas, "losas"]]
        .filter(([k]) => k).map(([k, t]) => `${k} ${t}`).join(", ") + ` · ${g.fecha.slice(0, 16).replace("T", " ")}`)));
  if (fun3.geo && geos.some(g => g.nombre === fun3.geo)) sg.value = fun3.geo;
  fun3.geo = sg.value || null;
  funGeoInputs(null, !!fun3.geo);
  fun3.edicion = { eliminados: [], agregados: [] };
  if (fun3.nombre && fun3.geo) try {
    const aj0 = (await api("GET", P(`/modelos3d/${encodeURIComponent(fun3.nombre)}`))).ajustes || {};
    fun3.edicion = { eliminados: [], agregados: [], ...((aj0.parametros?.fundacion?.edicion_revit || {})[fun3.geo] || {}) };
  } catch { /* sin ajustes */ }
  fun3.d = null;                                   // sin resultados de otro modelo: el esquema sin colores hasta cargarlos
  await funEsquema3d();
  $("#fun-estado").textContent = "";
  if (!fun3.nombre) return;
  try {
    const aj = (await api("GET", P(`/modelos3d/${encodeURIComponent(fun3.nombre)}`))).ajustes || {};
    if (aj.parametros?.fundacion) sapPonerParametros({ fundacion: aj.parametros.fundacion });
    fun3.cambios = (aj.parametros?.fundacion?.cambios_revit || {})[fun3.geo || ""] || {};
  } catch { /* sin ajustes */ }
  funEsquema();
  try { funMostrar3d(await api("GET", P(`/modelos3d/${encodeURIComponent(fun3.nombre)}/fundacion`))); } catch { /* aún sin análisis */ }
}
async function funAnalizar3d() {
  if (!fun3.nombre) throw new Error("Elige un modelo 3D (pestaña 6, modo 3D)");
  const nombre = fun3.nombre, R3 = resto => P(`/modelos3d/${encodeURIComponent(nombre)}${resto}`);
  const d0 = await api("GET", R3(""));
  const aj = d0.ajustes || {};
  const par = { ...(aj.parametros || {}), fundacion: { ...(sapParametros().fundacion || {}),
    cambios_revit: { ...(aj.parametros?.fundacion?.cambios_revit || {}), ...(fun3.geo ? { [fun3.geo]: fun3.cambios || {} } : {}) },
    edicion_revit: { ...(aj.parametros?.fundacion?.edicion_revit || {}), ...(fun3.geo ? { [fun3.geo]: fun3.edicion || {} } : {}) } } };
  await api("PUT", R3("/ajustes"), { parametros: par, opciones: aj.opciones || {} });
  let vigente = false;
  try { vigente = (await api("GET", R3("/resultado"))).apoyos != null; } catch { /* sin análisis */ }
  if (!vigente) {
    $("#fun-estado").textContent = "Analizando el modelo 3D (sus reacciones son las cargas de las fundaciones)…";
    await conAvance("fun", R3("/avance"), $("#btn-fundacion"), () => api("POST", R3("/analizar"), { parametros: par, opciones: aj.opciones || {} }));
  }
  $("#fun-estado").textContent = "Analizando las fundaciones…";
  const d = await conAvance("fun", R3("/fundacion/avance"), $("#btn-fundacion"),
    () => api("POST", R3("/fundacion"), { parametros: par.fundacion, geometria: fun3.geo }));
  funMostrar3d(d);
  $("#fun-estado").textContent = "Listo";
}
function funMostrar3d(d) {
  fun3.d = d;
  setTimeout(() => funEsquema3d().catch(() => {}), 0);   // colores del esquema 3D: verde cumple, rojo no cumple
  // cambios guardados con la clave de un sistema («S1»): a la de su elemento principal (como hace el servidor)
  for (const f_ of d.fundaciones || []) {
    const de = String(f_.grupo), a_ = String(f_.clave_cambios || f_.grupo);
    if (de !== a_ && fun3.cambios?.[de]) { fun3.cambios[a_] = { ...(fun3.cambios[a_] || {}), ...fun3.cambios[de] }; delete fun3.cambios[de]; }
  }
  // resultado guardado con una versión anterior de la app: se avisa (si no, se muestran valores ya corregidos)
  if (d.vigente === false) {
    $("#fun-estado").replaceChildren(h("strong", { class: "nocumple" },
      `Resultado del ${String(d.fecha || "").slice(0, 16).replace("T", " ")}, calculado con una versión anterior de la app: `),
      "vuelve a analizar las fundaciones (botón Analizar) para ver los valores actuales.");
    toast("Las fundaciones mostradas son de una versión anterior: vuelve a analizarlas", true);
  }
  // una fila por fundación (un cimiento en anillo con todos sus tramos es UNA fundación)
  d.fund = d.fundaciones?.length ? d.fundaciones : d.lineas.map((l, i) => ({ nombre: l.nombre, grupo: l.grupo || String(i), lineas: [i],
    revit: l.revit, geometria: l.geometria, geometria_revit: l.geometria_revit, cambios: l.cambios, resultado: l.resultado }));
  const f2 = x => x == null ? "—" : Number(x).toFixed(2), pc = x => x == null ? "—" : (100 * x).toFixed(0) + " %";
  const celda = (r, lim = 1, menor = false) => h("td", { class: r == null ? "" : ((menor ? r < lim : r > lim) ? "nocumple" : "cumple") }, f2(r));
  const maxR = (lista) => Math.max(0, ...lista.map(v => v.razon ?? 0));
  $("#fun-lineas-panel").classList.remove("oculto");
  $("#fun-lineas").replaceChildren(
    h("thead", {}, h("tr", {}, ...["Fundación", "L (m)", "FU presión", "Área en compresión mín. (D completa)", "Con 0,6D (NCh3171)", "FS deslizamiento mín.", "Viga (máx. razón)",
      "Zapata (máx. razón)", "Pedestal (máx. razón)"].map(t => h("th", {}, t)))),
    h("tbody", {}, ...d.fund.map((l, i) => { const r = l.resultado, s = r.resumen_suelo;
      if (!s) return h("tr", { class: "fila-clic", onclick: () => funElegirLinea(i) }, h("td", {}, l.nombre), h("td", {}, f2(r.L)),
        h("td", { colspan: 4, class: "tenue" }, "viga de fundación: no apoya en el suelo (sin verificación de estabilidad)"),
        celda(maxR(r.viga)), celda(maxR(r.zapata)), h("td", { class: "tenue" }, "—"));
      return h("tr", { class: "fila-clic", onclick: () => funElegirLinea(i) },
        h("td", {}, l.nombre), h("td", {}, f2(r.L)), celda(s.FU_presion_max),
        s.inestables?.length
          ? h("td", { class: "nocumple", title: "Sin equilibrio (vuelca o se levanta entera) con: " + s.inestables.join(", ") },
            `vuelca o se levanta en ${s.inestables.length} comb.`)
          : h("td", { class: s.pct_compresion_min >= (s.pct_exigido ?? 0.8) - 1e-9 ? "cumple" : "nocumple",
              title: `${s.combo_pct}; exigido ≥ ${pc(s.pct_exigido ?? 0.8)} (NCh433 7.2.1)` }, pc(s.pct_compresion_min)),
        funCelda06(s),
        celda(s.FS_desliz_min, s.fs_desliz_exigido ?? 1, true), celda(maxR(r.viga)), celda(maxR(r.zapata)), celda(maxR(r.pedestal))); })));
  const antes = $("#sel-linea-fun").value;
  const nMal = d.fund.filter(l => funFallas(l.resultado).length).length;
  $("#fun-todas-tit").textContent = `Resumen de todas las fundaciones (${d.fund.length}; ${nMal ? nMal + " no cumplen" : "todas cumplen"})`;
  funSelector(antes !== "" && Number(antes) < d.fund.length ? Number(antes) : 0);
  const sel = $("#sel-linea-fun");
  const cj = d.conjunto;
  $("#fun-nota-lineas").textContent = (cj ? `Emparrillado 3D: ${d.lineas.length} fundación(es), ${cj.nudos} nudos, ${cj.cruces} unión(es) entre fundaciones; ` +
    `deslizamiento de todas las fundaciones juntas (referencia): FS ${cj.FS_desliz_min != null ? cj.FS_desliz_min.toFixed(2) : "—"}. ` : "") +
    (d.geometria ? `Geometría de Revit: ${d.geometria.replace(/^fun-/, "")}. ` : "Geometría automática. ") +
    (d.avisos?.length ? d.avisos.join(". ") + ". " : "") + (d.nota || "") + (d.fecha ? ` · ${d.fecha.slice(0, 16).replace("T", " ")}` : "");
  funPlanta3d();
  if (d.fund.length) funElegirLinea(Number(sel.value) || 0);
  intentar(funEsquema3d);
}
// ---- tipo de fundación: aislada, corrida, viga de fundación o continua (anillo, rectangular, en L, en T, en cruz…)
const FUN_GRUPO = { aislada: "Zapatas aisladas", combinada: "Zapatas unidas (combinadas o con vigas de fundación)",
  corrida: "Fundaciones corridas", continua: "Fundaciones continuas (anillo, rectangular, en L, en T…)", viga: "Vigas de fundación" };
function funTipo(f) {
  const d = fun3.d, ls = (f.lineas || []).map(i => d?.lineas?.[i]).filter(Boolean);
  const r = f.resultado || {};
  if (!r.resumen_suelo) return { clave: "viga", texto: "Viga de fundación (no apoya en el suelo)" };
  const ais = l => l.aislada ?? false, sinSuelo = l => !l.resultado?.resumen_suelo;
  if (ls.length <= 1) {
    const l = ls[0] || f;
    return (l.aislada ?? /zapata aislada/i.test(f.nombre || "")) ? { clave: "aislada", texto: "Zapata aislada" }
      : { clave: "corrida", texto: "Fundación corrida (un tramo recto)" };
  }
  if (ls.every(ais)) return { clave: "combinada", texto: `Zapatas aisladas unidas (${ls.length}): zapata combinada` };
  if (ls.some(ais) && ls.some(sinSuelo)) return { clave: "combinada", texto: `${ls.filter(ais).length} zapata(s) unidas por ${ls.filter(sinSuelo).length} viga(s) de fundación` };
  // forma: uniones entre los tramos (extremo con extremo = esquina, extremo con el medio = T, medio con medio = cruz)
  const seg = ls.map(l => {
    const u = l.dir || [1, 0], A = l.A || [0, 0], x0 = l.resultado?.x0 ?? 0, x1 = l.resultado?.x1 ?? 0;
    return { p: [A[0] + u[0] * x0, A[1] + u[1] * x0], q: [A[0] + u[0] * x1, A[1] + u[1] * x1], u, B: l.geometria?.b_zapata || 0.6 };
  });
  let esq = 0, te = 0, cruz = 0, paralelas = 0;
  const grado = new Map(), clave = p => `${Math.round(p[0] * 5)}|${Math.round(p[1] * 5)}`;
  for (let i = 0; i < seg.length; i++) for (let j = i + 1; j < seg.length; j++) {
    const a = seg[i], b = seg[j], tol = Math.max(a.B, b.B) / 2 + 0.1;
    const det = a.u[0] * -b.u[1] + b.u[0] * a.u[1];
    if (Math.abs(det) < 1e-6) { if ([a.p, a.q].some(x => [b.p, b.q].some(y => Math.hypot(x[0] - y[0], x[1] - y[1]) < tol))) paralelas++; continue; }
    const dx = b.p[0] - a.p[0], dy = b.p[1] - a.p[1];
    const s_ = (dx * -b.u[1] + b.u[0] * dy) / det, t_ = (a.u[0] * dy - a.u[1] * dx) / det;
    const La = Math.hypot(a.q[0] - a.p[0], a.q[1] - a.p[1]), Lb = Math.hypot(b.q[0] - b.p[0], b.q[1] - b.p[1]);
    if (s_ < -tol || s_ > La + tol || t_ < -tol || t_ > Lb + tol) continue;
    const extA = s_ < tol || s_ > La - tol, extB = t_ < tol || t_ > Lb - tol;
    if (extA && extB) {
      esq++;
      const P_ = [a.p[0] + a.u[0] * s_, a.p[1] + a.u[1] * s_];
      grado.set(clave(P_), (grado.get(clave(P_)) || 0) + 1);
    } else if (extA || extB) te++; else cruz++;
  }
  const n = seg.length, tramos = `${n} tramos`;
  let forma;
  if (!te && !cruz && esq === n && n >= 3) forma = n === 4 && seg.every(x => Math.abs(x.u[0]) > 0.99 || Math.abs(x.u[1]) > 0.99) ? "rectangular (anillo cerrado)" : `anillo cerrado de ${n} lados`;
  else if (n === 2 && esq === 1 && !te && !cruz) forma = "en L";
  else if (n === 2 && te === 1) forma = "en T";
  else if (n === 2 && cruz === 1) forma = "en cruz";
  else if (!esq && !te && !cruz && paralelas === n - 1) forma = "corrida de varios tramos alineados";
  else if (n === 3 && esq === 2 && !te && !cruz) forma = "en U (abierta)";
  else forma = `continua de ${tramos} (${esq} esquina(s), ${te} unión(es) en T, ${cruz} cruce(s))`;
  return { clave: "continua", texto: `Fundación continua ${forma}${forma.includes("tramos") ? "" : `, ${tramos}`}` };
}
// selector de una fundación: agrupado por tipo, con ✔ / ✘, y el filtro «solo las que no cumplen»
function funSelector(elegida) {
  const d = fun3.d; if (!d?.fund) return;
  const malas = $("#chk-fun-malas").checked;
  const grupos = {};
  d.fund.forEach((f, i) => {
    const mal = funFallas(f.resultado).length > 0;
    if (malas && !mal) return;
    (grupos[funTipo(f).clave] ||= []).push(h("option", { value: i }, `${mal ? "✘" : "✔"} ${f.nombre}`));
  });
  const sel = $("#sel-linea-fun");
  sel.replaceChildren(...Object.keys(FUN_GRUPO).filter(k => grupos[k]).map(k => h("optgroup", { label: `${FUN_GRUPO[k]} (${grupos[k].length})` }, ...grupos[k])));
  const vals = [...sel.options].map(o => Number(o.value));
  $("#fun-cuenta").textContent = malas ? `${vals.length} de ${d.fund.length} no cumplen` : `${d.fund.length} fundación(es)`;
  if (!vals.length) { sel.replaceChildren(h("option", { value: "" }, "— todas cumplen —")); return; }
  sel.value = String(vals.includes(elegida) ? elegida : vals[0]);
}
function funMover(paso) {
  const sel = $("#sel-linea-fun"), vals = [...sel.options].map(o => o.value).filter(v => v !== "");
  if (!vals.length) return;
  const k = (vals.indexOf(sel.value) + paso + vals.length) % vals.length;
  funElegirLinea(Number(vals[k]));
}
$("#btn-fun-ant").addEventListener("click", () => funMover(-1));
$("#btn-fun-sig").addEventListener("click", () => funMover(1));
$("#chk-fun-malas").addEventListener("change", () => {
  const antes = Number($("#sel-linea-fun").value) || 0;
  funSelector(antes);
  if ($("#sel-linea-fun").value !== "") funElegirLinea(Number($("#sel-linea-fun").value));
});
// la sección que se ve (①–⑤ y L) a todas las zapatas aisladas de Revit: se guarda como cambio de cada una
async function funAplicarTodas() {
  const d = fun3.d;
  if (!d?.fund?.length || !fun3.geo || !fun3.nombre) throw new Error("Primero analiza la fundación con las fundaciones de Revit");
  const val = {};
  for (const k of FUN_GEO) {
    const el = $(`[data-sap="fundacion.${k}"]`);
    if (el && el.value !== "") val[k] = Number(el.value) * Number(el.dataset.f || 1);
  }
  const ais = d.fund.filter(l => l.revit && (l.aislada ?? /zapata aislada/i.test(l.nombre || "")));
  if (!ais.length) throw new Error("No hay zapatas aisladas de Revit en este análisis");
  if (!confirm(`¿Aplicar a las ${ais.length} zapatas aisladas: pedestal ${val.b_pedestal * 100} × alto ${val.h_pedestal * 100} cm, ` +
    `zapata B ${val.b_zapata * 100} × L ${val.l_zapata * 100} × alto ${val.h_zapata * 100} cm, Df ${val.profundidad * 100} cm?`)) return;
  fun3.cambios ||= {};
  for (const l of ais) {
    const clave = String(l.clave_cambios || l.grupo), g0 = l.geometria_revit || {};
    const c = {};
    for (const [k, v] of Object.entries(val))
      if (v > 0 || (k === "h_pedestal" && v === 0)) if (g0[k] == null || Math.abs(v - g0[k]) > 1e-6) c[k] = v;
    if (Object.keys(c).length) fun3.cambios[clave] = c; else delete fun3.cambios[clave];
  }
  const R3 = resto => P(`/modelos3d/${encodeURIComponent(fun3.nombre)}${resto}`);
  const aj = (await api("GET", R3(""))).ajustes || {};
  const par = aj.parametros || {}, fu = par.fundacion || {};
  fu.cambios_revit = { ...(fu.cambios_revit || {}), [fun3.geo]: fun3.cambios };
  await api("PUT", R3("/ajustes"), { parametros: { ...par, fundacion: fu }, opciones: aj.opciones || {} });
  funElegirLinea(Number($("#sel-linea-fun").value) || 0);
  $("#fun-estado").textContent = `Sección aplicada a ${ais.length} zapatas aisladas y guardada: vuelve a analizar la fundación`;
  toast(`Sección aplicada a ${ais.length} zapatas aisladas: vuelve a analizar la fundación`);
}
$("#btn-fun-todas").addEventListener("click", () => intentar(funAplicarTodas));
function funElegirLinea(i) {
  const d = fun3.d; if (!d || !d.fund?.[i]) return;
  if (![...$("#sel-linea-fun").options].some(o => o.value === String(i))) { $("#chk-fun-malas").checked = false; funSelector(i); }
  $("#sel-linea-fun").value = i;
  const l = d.fund[i];
  const deRevit = !!(d.geometria && l.revit);
  const tipo = fun3.tipoSel = funTipo(l);
  const g = l.geometria || l.resultado.seccion || {}, cm = x => x == null ? "—" : `${+(x * 100).toFixed(1)}`;
  const fallas = funFallas(l.resultado);
  $("#fun-tipo").replaceChildren(h("strong", {}, tipo.texto), " · ",
    tipo.clave === "aislada" ? `B ${cm(g.b_zapata)} × L ${cm(g.l_zapata ?? l.resultado.L)} × h ${cm(g.h_zapata)} cm`
      : `ancho B ${cm(g.b_zapata)} cm × h ${cm(g.h_zapata)} cm, largo total ${(l.resultado.L ?? 0).toFixed(2)} m`,
    tipo.clave === "viga" ? "" : `; pedestal ${g.h_pedestal >= 0.02 ? `${cm(g.b_pedestal)} × ${cm(g.h_pedestal)} cm` : "no tiene"}; sello Df ${cm(g.profundidad)} cm · `,
    fallas.length ? h("span", { class: "nocumple" }, "✘ no cumple: " + fallas.join("; ")) : h("span", { class: "cumple" }, "✔ cumple todas las verificaciones"));
  $("#fun-res .panel-tit span").textContent = `Resultados: ${l.nombre}`;
  // zapata aislada: su largo L se puede cambiar (en resultados anteriores sin «l_zapata», el largo sale de su nombre)
  fun3.aisladaSel = l.aislada ?? /zapata aislada/i.test(l.nombre || "");
  $("#btn-fun-todas").classList.toggle("oculto", !(deRevit && d.fund.some(x => x.revit && (x.aislada ?? /zapata aislada/i.test(x.nombre || "")))));
  const conL = g => {
    if (!g || g.l_zapata != null || !fun3.aisladaSel) return g;
    const m = /L = ([\d.]+) m/.exec(l.nombre || "");
    return m ? { ...g, l_zapata: Number(m[1]) } : g;
  };
  // la geometría de un sistema es la de su elemento principal: los cambios se guardan con su clave (no la del sistema)
  funGeoInputs(conL(l.geometria || l.resultado.seccion), deRevit, deRevit ? conL(l.geometria_revit || l.geometria) : null,
    deRevit ? String(l.clave_cambios || l.grupo) : null);
  funEsquema();
  funMostrar(l.resultado);
  funPlanta3d();
}
function funPlanta3d() {
  const d = fun3.d; if (!d) return;
  const svg = $("#fun-planta"), elegidaF = Number($("#sel-linea-fun").value) || 0;
  const deFund = i => (d.fund || []).findIndex(f => f.lineas.includes(i));
  const tramosElegidos = new Set(d.fund?.[elegidaF]?.lineas || [elegidaF]);
  const base = l => { const u = l.dir || (l.eje === "X" ? [1, 0] : [0, 1]); const A = l.A || (l.eje === "X" ? [0, l.coord] : [l.coord, 0]);
    return { u, A, P: t => [A[0] + u[0] * t, A[1] + u[1] * t] }; };
  const pts = d.lineas.flatMap(l => { const b = base(l); return [b.P(l.resultado.x0), b.P(l.resultado.x1)]; });
  const xs = pts.map(p => p[0]), ys = pts.map(p => p[1]);
  let x0 = Math.min(...xs) - 1, x1 = Math.max(...xs) + 1;
  const y0 = Math.min(...ys) - 1.5, y1 = Math.max(...ys) + 3;
  x1 += 0.25 * (x1 - x0) + 0.25 * (y1 - y0);         // espacio para la leyenda
  const W = x1 - x0, H = y1 - y0, k = Math.max(W, H) / 100;
  svg.setAttribute("viewBox", `${x0} ${-y1} ${W} ${H}`);
  const hijos = [];
  // presiones de contacto de la combinación elegida en «Presiones de» (la de la fundación mostrada)
  const combo = $("#fun-combo")?.selectedOptions?.[0]?.textContent || null;
  const valSel = String($("#fun-combo")?.value || "s:0"), esExtra = valSel[0] === "x", iExtra = Number(valSel.slice(2)) || 0;
  const grupoSel = $("#fun-combo")?.selectedOptions?.[0]?.parentElement?.label || "";
  const firmado = grupoSel.startsWith("Estados");                      // estados puros: con signo (negativo = levanta)
  const servDe = l => {
    if (!combo) return null;
    if (esExtra) { const p_ = l.resultado.presiones_extra?.[iExtra]; return p_ ? { q: p_.q, q_adm: l.resultado.resumen_suelo?.q_adm ?? 0 } : null; }
    return l.resultado.resumen_suelo ? l.resultado.servicio.find(c => c.combo === combo && c.estable) : null;
  };
  const qsPos = d.lineas.flatMap(l => { const sv = servDe(l); return sv ? sv.q.filter(q => firmado || q > 1e-9) : []; });
  const qsTodos = d.lineas.flatMap(l => { const sv = servDe(l); return sv ? sv.q : []; });
  // servicio y resistencia: la escala parte en 0 (el color dice cuán cerca de levantar está cada zona); estados puros:
  // del mínimo (negativo) al máximo
  const qLo = firmado ? (qsPos.length ? Math.min(...qsPos) : 0) : 0, qHi = qsPos.length ? Math.max(...qsPos, 1e-6) : 1;
  const qMinTodos = qsTodos.length ? Math.min(...qsTodos) : null;
  const NB = 12;                                       // bandas, como el contour de SAP2000
  const SAP = [[96, 96, 255], [64, 160, 255], [0, 210, 255], [0, 230, 200], [80, 220, 80], [170, 230, 40], [240, 240, 0],
               [255, 200, 0], [255, 150, 0], [255, 90, 40], [240, 40, 90], [220, 80, 220]];   // mínimo (azul) → máximo (magenta)
  const banda = q => Math.min(NB - 1, Math.max(0, Math.floor((q - qLo) / Math.max(qHi - qLo, 1e-9) * NB)));
  const colorQ = q => `rgb(${SAP[banda(q)].join(",")})`;
  const defs = s("defs");
  const pat = s("pattern", { id: "fun-levanta", width: 1.6 * k, height: 1.6 * k, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" });
  pat.append(s("rect", { width: 1.6 * k, height: 1.6 * k, fill: "#ffffff" }), s("line", { x1: 0, y1: 0, x2: 0, y2: 1.6 * k, stroke: "#b00020", "stroke-width": 0.55 * k }));
  defs.append(pat);
  hijos.push(defs);
  let qMax = null, area = 0, areaComp = 0;
  d.lineas.forEach((l, i) => {
    const r = l.resultado, sel_ = tramosElegidos.has(i), b = Math.max(r.seccion.b_zapata, 3 * k), g = base(l);
    const nx = -g.u[1] * b / 2, ny = g.u[0] * b / 2, p0 = g.P(r.x0), p1 = g.P(r.x1);
    const esq = [[p0[0] + nx, p0[1] + ny], [p1[0] + nx, p1[1] + ny], [p1[0] - nx, p1[1] - ny], [p0[0] - nx, p0[1] - ny]];
    const sv = servDe(l);
    if (sv) {
      // franjas entre nudos con el color de su presión; gris achurado donde la fundación se levanta (sin compresión)
      for (let n = 0; n < r.x.length - 1; n++) {
        const qa = sv.q[n], qb = sv.q[n + 1], qm = (qa + qb) / 2, a = g.P(r.x[n]), c = g.P(r.x[n + 1]);
        const largo = r.x[n + 1] - r.x[n];
        area += largo; if (qa > 1e-9 && qb > 1e-9) areaComp += largo;
        hijos.push(s("polygon", { points: [[a[0] + nx, a[1] + ny], [c[0] + nx, c[1] + ny], [c[0] - nx, c[1] - ny], [a[0] - nx, a[1] - ny]]
          .map(q => `${q[0]},${-q[1]}`).join(" "), fill: firmado || qa > 1e-9 || qb > 1e-9 ? colorQ(qm) : "url(#fun-levanta)",
          stroke: !firmado && qa <= 1e-9 && qb <= 1e-9 ? "#b00020" : "#222",
          "stroke-width": (!firmado && qa <= 1e-9 && qb <= 1e-9 ? 0.25 : 0.06) * k, "stroke-opacity": 0.8 }));
        for (const [qq, xx] of [[qa, r.x[n]], [qb, r.x[n + 1]]])
          if (qMax == null || qq > qMax.q) qMax = { q: qq, p: g.P(xx), q_adm: sv.q_adm };
      }
    }
    hijos.push(s("polygon", { points: esq.map(q => `${q[0]},${-q[1]}`).join(" "), fill: sv ? "transparent" : (sel_ ? "rgba(45,108,223,.35)" : "rgba(150,150,150,.35)"),
      stroke: sel_ ? "#2d6cdf" : "#888", "stroke-width": k * (sel_ ? 0.35 : 0.2), style: "cursor:pointer", "data-i": i }));
    const t = s("text", { x: esq[0][0], y: -(esq[0][1]) - k, "font-size": 2.4 * k, fill: "#333" });
    t.textContent = (d.fund?.[deFund(i)]?.nombre || l.nombre).split(":")[0].split(" (")[0].slice(0, 3);
    if ((d.fund?.length || d.lineas.length) > 1 && (!d.fund || d.fund[deFund(i)]?.lineas[0] === i)) {
      t.textContent = `F${(d.fund ? deFund(i) : i) + 1}`;
      hijos.push(t);
    }
    for (const a of r.apoyos) {
      const [px, py] = g.P(a.x);
      hijos.push(s("circle", { cx: px, cy: -py, r: 0.9 * k, fill: a.pilar ? "#1f4e9c" : "#b98a4a" }));
    }
  });
  if (qsPos.length) {                                // leyenda de bandas a la derecha, como SAP2000
    const lx = x1 - 0.13 * W, ly = y1 - 0.08 * H, alto = 0.8 * H / NB;
    const tit = s("text", { x: lx, y: -(ly + 0.6 * alto), "font-size": 2.2 * k, fill: "#222", "font-weight": "bold" });
    tit.textContent = "q (tonf/m²)";
    hijos.push(tit);
    for (let n = NB - 1, fila = 0; n >= 0; n--, fila++) {
      const yv = ly - fila * alto;
      hijos.push(s("rect", { x: lx, y: -yv, width: 2.2 * k, height: alto, fill: `rgb(${SAP[n].join(",")})`, stroke: "#555", "stroke-width": 0.05 * k }));
      const t = s("text", { x: lx + 3 * k, y: -yv + 0.75 * alto, "font-size": 1.9 * k, fill: "#222" });
      t.textContent = (qLo + (n + 1) * (qHi - qLo) / NB).toFixed(2);
      hijos.push(t);
    }
    const t0 = s("text", { x: lx + 3 * k, y: -(ly - NB * alto) + 0.75 * alto + 0.2 * alto, "font-size": 1.9 * k, fill: "#222" });
    t0.textContent = qLo.toFixed(2);
    hijos.push(t0);
  }
  if (qMax) {                                         // punto de presión máxima
    hijos.push(s("circle", { cx: qMax.p[0], cy: -qMax.p[1], r: 1.6 * k, fill: "none", stroke: "#000", "stroke-width": 0.4 * k }));
    const t = s("text", { x: qMax.p[0] + 2 * k, y: -qMax.p[1] - 1.5 * k, "font-size": 2.4 * k, fill: "#000" });
    t.textContent = `q máx. ${qMax.q.toFixed(2)} tonf/m²`;
    hijos.push(t);
  }
  svg.replaceChildren(...hijos);
  svg.querySelectorAll("polygon[data-i]").forEach(el => el.addEventListener("click", () => funElegirLinea(Math.max(deFund(Number(el.dataset.i)), 0))));
  const ley = $("#fun-planta-leyenda");
  if (ley) ley.replaceChildren(...(qMax ? [
    h("strong", {}, `Presión de contacto en planta · ${combo}${grupoSel ? ` (${grupoSel.split(":")[0].split(" (")[0].toLowerCase()})` : ""}`), " ",
    ...(firmado ? [h("span", { class: "tenue" }, "estado puro con suelo lineal: los valores negativos indican que ese estado levanta la fundación (se suma a los demás en las combinaciones) · ")] : []),
    h("span", { class: "fun-escala" }), ` ${qLo.toFixed(2)} → ${qHi.toFixed(2)} tonf/m² en ${NB} bandas (q adm. ${qMax.q_adm.toFixed(2)}) · `,
    ...(firmado ? [] : [h("span", { class: "fun-levanta" }), " sin compresión (se levanta) · ",
      areaComp >= area - 1e-6
        ? h("strong", { class: "cumple" }, `sin levantamiento: toda la fundación en compresión (q mín. ${(qMinTodos ?? 0).toFixed(2)} tonf/m²) · `)
        : h("strong", { class: "nocumple" }, `se levanta en ${(100 * (1 - areaComp / Math.max(area, 1e-9))).toFixed(0)} % del largo (achurado rojo) · `)]),
    `zona en compresión ${(100 * areaComp / Math.max(area, 1e-9)).toFixed(0)} % del largo de las fundaciones · q máx. ${qMax.q.toFixed(2)} tonf/m²`]
    : [h("span", { class: "tenue" }, "Elige una combinación en «Presiones de» para ver las presiones en planta")]));
}

async function cargarFundacion() {
  if (!estado.proyecto) return;
  if (fun3.activo) { await cargarFundacion3d(); return; }
  if (!sap.nombre) await cargarSap();
  const sel = $("#sel-eje-fun");
  sel.replaceChildren(...[...$("#sel-eje-sap").options].map(o => h("option", { value: o.value }, o.textContent)));
  sel.value = sap.nombre || "";
  $("#btn-arm-revit").disabled = !(sap.eje && sap.eje.fundacion);
  $("#btn-arm-revit").title = sap.eje && sap.eje.fundacion ? (sap.eje.fundacion.nota || "") :
    "Este eje no trae la sección de fundación: vuelve a exportarlo con el botón «Eje a análisis» de Revit";
  fun.res = null;
  funEsquema();
  $("#fun-res").classList.add("oculto");
  // imagen del detalle de armaduras exportada desde Revit
  const caja = $("#fun-detalle");
  caja.classList.add("oculto");
  if (sap.nombre) {
    const url = P(`/sap/${encodeURIComponent(sap.nombre)}/detalle`);
    const r = await fetch(url, { method: "GET", cache: "no-store" });
    if (r.ok) {
      $("#fun-detalle-img").src = URL.createObjectURL(await r.blob());
      caja.classList.remove("oculto");
      $("#fun-detalle-nota").textContent = "Detalle exportado desde Revit con «Eje a análisis»: referencia para ingresar las armaduras.";
    }
  }
  $("#fun-estado").textContent = "";
  if (!sap.nombre) return;
  try { funMostrar(await api("GET", P(`/sap/${encodeURIComponent(sap.nombre)}/fundacion`))); } catch { /* aún sin análisis */ }
}

// barra de avance genérica: prefijo de los elementos (#<p>-avance, #<p>-avance-relleno, #<p>-avance-txt), ruta que
// informa {pct, etapa, hasta}, botón a desactivar y la tarea (promesa)
async function conAvance(p, rutaAvance, boton, tarea) {
  const caja = $(`#${p}-avance`);
  const poner = (pct, etapa) => { $(`#${p}-avance-relleno`).style.width = `${pct}%`; $(`#${p}-avance-txt`).textContent = `${pct} % · ${etapa}`; };
  let pct = 0, mostrado = 0, hasta = 0, etapa = "Enviando";
  poner(0, etapa); caja.classList.remove("oculto"); boton.disabled = true;
  const reloj = setInterval(async () => {
    try { const a = await api("GET", rutaAvance); if (a.pct != null && a.pct >= pct) { pct = a.pct; hasta = Math.max(a.hasta ?? a.pct, a.pct); etapa = a.etapa; } }
    catch { /* se reintenta */ }
  }, 600);
  const suave = setInterval(() => {
    const techo = Math.min(99, pct + 0.95 * (hasta - pct));
    mostrado = Math.max(mostrado, pct);
    if (mostrado < techo) mostrado += (techo - mostrado) * 0.03;
    poner(Math.floor(mostrado), etapa);
  }, 150);
  try { const r = await tarea(); clearInterval(suave); poner(100, "Listo"); return r; }
  finally { clearInterval(reloj); clearInterval(suave); boton.disabled = false; setTimeout(() => caja.classList.add("oculto"), 1200); }
}

async function funAnalizar() {
  if (!sap.nombre) throw new Error("Elige un eje (pestaña 6)");
  await api("PUT", P(`/sap/${encodeURIComponent(sap.nombre)}/ajustes`), sapAjustes());
  const nombre = sap.nombre;
  // el eje sin análisis vigente: se analiza primero (con la barra de esta pestaña) y después la fundación
  let vigente = false;
  try { vigente = !(await api("GET", P(`/sap/${encodeURIComponent(nombre)}/resultado`))).desactualizado; } catch { /* sin análisis */ }
  if (!vigente) {
    $("#fun-estado").textContent = "Analizando el eje (sus reacciones son las cargas de la fundación)…";
    const res = await conAvance("fun", P(`/sap/${encodeURIComponent(nombre)}/avance`), $("#btn-fundacion"),
      () => api("POST", P(`/sap/${encodeURIComponent(nombre)}/analizar`), sapAjustes()));
    if (typeof sapMostrarNube === "function") try { sapMostrarNube(res); } catch { /* la pestaña 6 se actualiza al abrirla */ }
  }
  $("#fun-estado").textContent = "Analizando la fundación…";
  const d = await conAvance("fun", P(`/sap/${encodeURIComponent(nombre)}/fundacion/avance`), $("#btn-fundacion"),
    () => api("POST", P(`/sap/${encodeURIComponent(nombre)}/fundacion`), { parametros: sapParametros().fundacion || {} }));
  funMostrar(d);
  $("#fun-estado").textContent = "Listo";
}

function funMostrar(d) {
  fun.res = d;
  const f2 = x => x == null ? "—" : Number(x).toFixed(2), pc = x => x == null ? "—" : (100 * x).toFixed(0) + " %";
  const celda = r => h("td", { class: r == null ? "" : (r > 1 ? "nocumple" : "cumple") }, r == null ? "—" : f2(r));
  $("#fun-res").classList.remove("oculto");
  const s = d.resumen_suelo;
  // viga de fundación: no apoya en el suelo; solo diseño de hormigón armado
  $$("#fun-res .solo-suelo").forEach(el => el.classList.toggle("oculto", !s));
  if (!s) {
    $("#fun-resumen").replaceChildren(h("strong", {}, `Viga de fundación, L = ${f2(d.L)} m. `),
      "No apoya en el terreno: no se verifica estabilidad (presión, área en compresión, deslizamiento). Se diseña como viga de ",
      "hormigón armado (flexión, corte, torsión de referencia y armadura mínima) con los esfuerzos del emparrillado 3D.");
    const filas = lista => lista.map(v => h("tr", {}, h("td", {}, v.verificacion),
      h("td", {}, v.Mu_tonfm != null ? `Mu ${f2(v.Mu_tonfm)} tonf·m` : v.Vu_tonf != null ? `Vu ${f2(v.Vu_tonf)} tonf` : `ρ = ${v.valor != null ? v.valor.toFixed(4) : "—"}`),
      h("td", {}, v.phiMn_tonfm != null ? `φMn ${f2(v.phiMn_tonfm)}` : v.phiVn_tonf != null ? `φVn ${f2(v.phiVn_tonf)}` : `mín. ${v.minimo ?? "—"}`),
      celda(v.razon), h("td", {}, v.combo ?? ""), h("td", {}, (v.notas || []).join("; "))));
    const cab = h("thead", {}, h("tr", {}, ...["Verificación", "Demanda", "Capacidad", "Razón", "Combinación", "Notas"].map(t => h("th", {}, t))));
    $("#fun-viga").replaceChildren(cab, h("tbody", {}, filas([...d.viga, ...d.zapata])));
    return;
  }
  const okPct = s.pct_compresion_min >= (s.pct_exigido ?? 0.8) - 1e-9, okP = s.FU_presion_max <= 1;
  $("#fun-resumen").replaceChildren(
    `Fundación de x = ${f2(d.x0)} a ${f2(d.x1)} m (L = ${f2(d.L)} m), peso propio + suelo ${f2(d.peso_propio_tonf_m)} tonf/m. `,
    h("span", { class: okPct ? "cumple" : "nocumple" }, `Área en compresión mínima ${pc(s.pct_compresion_min)} (${s.combo_pct}; ≥ ${pc(s.pct_exigido ?? 0.8)}, NCh433 7.2.1)`), " · ",
    ...(s.combos_06d?.peor ? [h("span", { class: s.combos_06d.cumple ? "cumple" : "nocumple", title: s.combos_06d.criterio }, funTexto06(s)), " · "] : []),
    h("span", { class: okP ? "cumple" : "nocumple" }, `presión: FU máx. ${f2(s.FU_presion_max)} (${s.combo_presion})`), " · ",
    h("span", { class: s.FS_desliz_min != null && s.FS_desliz_min < (s.fs_desliz_exigido ?? 1) ? "nocumple" : "cumple" },
      `deslizamiento: FS mín. ${f2(s.FS_desliz_min)} (exigido ≥ ${f2(s.fs_desliz_exigido ?? 1)})`),
    ...(s.FS_volc_min != null ? [" · ", h("span", { class: s.FS_volc_min < (s.fs_volc_exigido ?? 1.2) ? "nocumple" : "cumple" },
      `volcamiento con D completa: FS mín. ${f2(s.FS_volc_min)} (${s.combo_volc}; exigido ≥ ${f2(s.fs_volc_exigido ?? 1.2)})`)] : []),
    s.inestables.length ? h("strong", { class: "nocumple" }, ` · ${s.inestables.length} combinación(es) sin equilibrio (vuelca o se levanta entera): ` +
      `${s.inestables.join(", ")}. Agranda la zapata o su profundidad (más peso y suelo encima)`) : "",
    h("div", { class: "tenue" }, s.nota_deslizamiento || ""));
  const sel = $("#fun-combo"), antes = sel.value;
  const grupos = [h("optgroup", { label: "Servicio (ASD): suelo" }, ...d.servicio.filter(c => c.estable).map((c, i) => h("option", { value: `s:${i}` }, c.combo)))];
  const extra = d.presiones_extra || [];
  for (const g of ["Resistencia (LRFD, mayorada)", "Estado de carga puro"]) {
    const ops = extra.map((p_, i) => [p_, i]).filter(([p_]) => p_.grupo === g)
      .map(([p_, i]) => h("option", { value: `x:${i}` }, g.startsWith("Estado") ? `${p_.nombre} (sin mayorar)` : p_.nombre));
    if (ops.length) grupos.push(h("optgroup", { label: g.startsWith("Estado") ? "Estados de carga puros (suelo lineal; negativo = levanta)" : g }, ...ops));
  }
  sel.replaceChildren(...grupos);
  const peor = d.servicio.filter(c => c.estable).findIndex(c => c.combo === s.combo_pct);
  sel.value = antes && [...sel.options].some(o => o.value === antes) ? antes : `s:${Math.max(peor, 0)}`;
  funDibujar();
  // qué falla en cada combinación (con el criterio que le corresponde: D completa o 0,6D de NCh3171)
  const pc1 = x => x == null ? "—" : (100 * x).toFixed(1).replace(".", ",") + " %", f2c = x => f2(x).replace(".", ",");
  const fallasCombo = c => {
    const out = [];
    if (!c.estable) return ["sin equilibrio"];
    if (c.FU_presion > 1) out.push(`presión q ${f2c(c.q_max)} > q adm. ${f2c(c.q_adm)}`);
    if (funEs06(c.combo)) {
      if (!funCumple06(c, s)) out.push(`0,6D (NCh3171): FS ${f2c(c.FS_volcamiento)} ≤ ${f2c(s.combos_06d?.fs_exigido ?? 1.5)} y área ${pc1(c.pct_compresion)} < ${pc1(s.combos_06d?.pct_exigido ?? 0.5)}`);
    } else {
      if (c.pct_compresion < (s.pct_exigido ?? 0.8) - 1e-9) out.push(`área en compresión ${pc1(c.pct_compresion)} < ${pc1(s.pct_exigido ?? 0.8)}`);
      if (c.FS_volcamiento != null && c.FS_volcamiento < (s.fs_volc_exigido ?? 1.2)) out.push(`FS volcamiento ${f2c(c.FS_volcamiento)} < ${f2c(s.fs_volc_exigido ?? 1.2)}`);
    }
    if (c.lateral !== false && c.FS_deslizamiento != null && c.FS_deslizamiento < (s.fs_desliz_exigido ?? 1)) out.push(`FS deslizamiento ${f2c(c.FS_deslizamiento)} < ${f2c(s.fs_desliz_exigido ?? 1)}`);
    return out;
  };
  const nMalas = d.servicio.filter(c => fallasCombo(c).length).length;
  $("#fun-servicio-estado").replaceChildren(nMalas
    ? h("span", { class: "nocumple" }, `${nMalas} de ${d.servicio.length} combinaciones no cumplen (filas en rojo; el motivo en la última columna)`)
    : h("span", { class: "cumple" }, `Las ${d.servicio.length} combinaciones cumplen`));
  // columnas según el tipo: aislada (área de la zapata rígida), corrida (largo en compresión) o continua (y el tramo
  // donde está la presión máxima)
  const tipo = (fun3.activo && fun3.tipoSel?.clave) || "corrida";
  const continua = tipo === "continua" || tipo === "combinada";
  const tramoQ = c => {
    if (!continua || !c.q?.length || !d.tramos?.length) return "—";
    const k = c.q.indexOf(Math.max(...c.q)), x_ = d.x?.[k];
    const t_ = x_ == null ? null : d.tramos.find(t => x_ >= t.x0 - 1e-6 && x_ <= t.x1 + 1e-6);
    return t_ ? t_.nombre || "—" : "—";
  };
  const cabPct = tipo === "aislada" ? "% área de la zapata en compresión" : "% largo en compresión";
  $("#fun-servicio").replaceChildren(
    h("thead", {}, h("tr", {}, ...["Combinación", "N (tonf)", "q máx. (tonf/m²)", ...(continua ? ["q máx. en"] : []), "q adm.", "FU presión", cabPct,
      ...(tipo === "aislada" ? [] : ["Asentamiento máx. (mm)"]), "H (tonf)", "FS deslizamiento", "FS volcamiento", "Resultado"].map(t => h("th", {}, t)))),
    h("tbody", {}, d.servicio.map(c => c.estable ? h("tr", { class: fallasCombo(c).length ? "fila-mala" : "" }, h("td", {}, c.combo), h("td", {}, f2(c.N)),
      h("td", {}, f2(c.q_max)), ...(continua ? [h("td", {}, tramoQ(c))] : []), h("td", {}, f2(c.q_adm)), celda(c.FU_presion),
      h("td", { class: funPctOk(c, s) ? "cumple" : "nocumple", title: funEs06(c.combo) ? (s.combos_06d?.criterio || "") : "NCh433 7.2.1" },
        pc1(c.pct_compresion)), ...(tipo === "aislada" ? [] : [h("td", {}, f2(c.asentamiento_max_mm))]),
      h("td", {}, c.lateral === false ? "—" : f2(c.H)),
      c.lateral === false ? h("td", { class: "tenue", title: "Solo cargas verticales: no hay fuerza que deslice" }, "no aplica")
        : h("td", { class: c.FS_deslizamiento != null && c.FS_deslizamiento < (s.fs_desliz_exigido ?? 1) ? "nocumple" : "",
          title: c.Pp != null ? `(μ·N + Pp) / H con empuje pasivo Pp = ${f2(c.Pp)} tonf` : "" }, f2(c.FS_deslizamiento) + (c.Pp ? ` (Pp ${f2(c.Pp)})` : "")),
      c.lateral === false ? h("td", { class: "tenue", title: "Solo cargas verticales: no hay momento volcante" }, "no aplica")
        : h("td", { class: funFsMal(c, s) ? "nocumple" : "",
          title: c.M_volcante != null ? `M estabilizante ${f2(c.M_estabilizante)} / M volcante ${f2(c.M_volcante)} tonf·m` : "" }, f2(c.FS_volcamiento)),
      fallasCombo(c).length ? h("td", { class: "nocumple" }, "✘ " + fallasCombo(c).join("; ")) : h("td", { class: "cumple" }, "✔ cumple"))
      : h("tr", { class: "fila-mala" }, h("td", {}, c.combo), h("td", { class: "nocumple", colspan: 12 }, "✘ sin equilibrio: la fundación vuelca o se levanta entera")))));
  const filas = lista => lista.map(v => h("tr", {}, h("td", {}, v.verificacion),
    h("td", {}, v.Mu_tonfm != null ? `Mu ${f2(v.Mu_tonfm)} tonf·m` : v.Vu_tonf != null ? `Vu ${f2(v.Vu_tonf)} tonf` : v.Pu_tonf != null ? `Pu ${f2(v.Pu_tonf)} tonf` : `ρ = ${v.valor != null ? v.valor.toFixed(4) : "—"}`),
    h("td", {}, v.phiMn_tonfm != null ? `φMn ${f2(v.phiMn_tonfm)}` : v.phiVn_tonf != null ? `φVn ${f2(v.phiVn_tonf)}` : v.phiPn_tonf != null ? `φPn ${f2(v.phiPn_tonf)}` : `mín. ${v.minimo}`),
    celda(v.razon), h("td", {}, v.combo ?? ""), h("td", {}, (v.notas || []).join("; "))));
  const cab = h("thead", {}, h("tr", {}, ...["Verificación", "Demanda", "Capacidad", "Razón", "Combinación", "Notas"].map(t => h("th", {}, t))));
  $("#fun-viga").replaceChildren(cab.cloneNode(true), h("tbody", {}, filas([...d.viga, ...d.zapata])));
  $("#fun-pedestal").replaceChildren(cab.cloneNode(true), h("tbody", {}, filas(d.pedestal)));
}

// presiones elegidas en «Presiones de»: de servicio (con q máx. y % en compresión) o extra (mayorada o estado puro)
function funPresionElegida(d) {
  const v = String($("#fun-combo").value || "s:0"), [tipo, n] = [v[0], Number(v.slice(2)) || 0];
  if (tipo === "x" && d.presiones_extra?.[n]) {
    const p_ = d.presiones_extra[n], q = p_.q, L = q.length;
    return { tipo, idx: n, nombre: p_.nombre, grupo: p_.grupo, q, q_max: Math.max(...q), q_min: Math.min(...q),
      pct_compresion: q.filter(x => x > 1e-9).length / Math.max(L, 1), firmado: p_.grupo.startsWith("Estado") };
  }
  const lista = d.servicio.filter(c => c.estable), c = lista[n] || lista[0];
  return c ? { tipo: "s", idx: n, nombre: c.combo, grupo: "Servicio", ...c } : null;
}
function funDibujar() {
  const d = fun.res; if (!d) return;
  // sistema de varios recorridos (anillo + vigas de fundación, grilla…): el diagrama lineal no aporta frente a la planta
  // (modo 3D); se muestra solo para una fundación de un recorrido continuo (zapata corrida, anillo solo, eje 2D)
  const recorridos = (d.tramos || []).filter(t_ => !t_.continuo).length;
  const svgL = $("#fun-lienzo");
  if (fun3.activo && recorridos > 1) {
    svgL.classList.add("oculto");
    const c0 = funPresionElegida(d);
    $("#fun-combo-info").textContent = c0 ? `q máx. ${c0.q_max.toFixed(2)} tonf/m² · área en compresión ${(100 * c0.pct_compresion).toFixed(0)} % ` +
      "· sistema de varios elementos: las presiones se ven en la planta de fundaciones (más arriba)" : "";
    return;
  }
  svgL.classList.remove("oculto");
  const lista = d.servicio.filter(c => c.estable), c = funPresionElegida(d);
  const svg = $("#fun-lienzo"), L = d.x1 - d.x0, sx = 100 / L, x = v => (v - d.x0) * sx;
  const sec = d.seccion, esc = 6 / Math.max(sec.h_pedestal + sec.h_zapata, 0.1);
  const hp = sec.h_pedestal * esc, hz = sec.h_zapata * esc;
  const qmax = Math.max(...lista.map(o => o.q_max), c ? Math.abs(c.q_max) : 0, c?.q_min != null ? Math.abs(c.q_min) : 0, 1e-9), qh = 12 / qmax;
  const hijos = [];
  hijos.push(s("rect", { x: 0, y: 4, width: 100, height: hp, fill: "#d7d7d7", stroke: "#888", "stroke-width": 0.1 }));
  hijos.push(s("rect", { x: 0, y: 4 + hp, width: 100, height: hz, fill: "#c4c4c4", stroke: "#888", "stroke-width": 0.1 }));
  const y0 = 4 + hp + hz;
  if (c) {
    // un polígono por recorrido continuo (p. ej. todo el anillo); entre elementos que no se tocan, la curva se corta
    const tr = d.tramos?.length ? d.tramos : [{ x0: d.x0, x1: d.x1, continuo: false }];
    const corridas = [];
    tr.forEach(t_ => { if (t_.continuo && corridas.length) corridas[corridas.length - 1].x1 = t_.x1; else corridas.push({ x0: t_.x0, x1: t_.x1 }); });
    for (const cr of corridas) {
      const ids = d.x.map((xx, i) => i).filter(i => d.x[i] >= cr.x0 - 1e-6 && d.x[i] <= cr.x1 + 1e-6);
      if (!ids.length) continue;
      const pts = ids.map(i => `${x(d.x[i])},${y0 + c.q[i] * qh}`).join(" ");
      hijos.push(s("polygon", { points: `${x(d.x[ids[0]])},${y0} ${pts} ${x(d.x[ids[ids.length - 1]])},${y0}`,
        fill: "rgba(45,108,223,.25)", stroke: "#2d6cdf", "stroke-width": 0.2 }));
    }
    if (corridas.length > 1) corridas.slice(1).forEach(cr => hijos.push(s("line", { x1: x(cr.x0), y1: 0, x2: x(cr.x0), y2: y0 + 13,
      stroke: "#888", "stroke-width": 0.15, "stroke-dasharray": "0.8 0.6" })));
    const nTr = tr.filter(t_ => !t_.continuo).length;
    if (nTr > 1) $("#fun-combo-info").dataset.extra = ` · ${corridas.length} recorridos (la curva es continua a lo largo de cada uno; las líneas de trazos separan elementos que no se tocan)`;
    else delete $("#fun-combo-info").dataset.extra;
    $("#fun-combo-info").textContent = `q máx. ${c.q_max.toFixed(2)} tonf/m² · área en compresión ${(100 * c.pct_compresion).toFixed(0)} %` +
      ($("#fun-combo-info").dataset.extra || "");
  }
  for (const a of d.apoyos) {
    hijos.push(s("line", { x1: x(a.x), y1: 0, x2: x(a.x), y2: 4, stroke: a.pilar ? "#1f4e9c" : "#b98a4a", "stroke-width": a.pilar ? 0.8 : 0.3 }));
  }
  svg.setAttribute("viewBox", `-2 -2 104 ${y0 + 16}`);
  svg.replaceChildren(...hijos);
}

function funLlenarArmaduras(a) {
  const pon = (k, v) => { const el = $(`[data-sap="fundacion.armaduras.${k}"]`); if (el && v != null) el.value = String(v); };
  pon("ped_barras_por_cara", a.pedestal.barras_por_cara); pon("ped_diametro_mm", a.pedestal.diametro_mm);
  pon("ped_estribo_diametro_mm", a.pedestal.estribo_diametro_mm); pon("ped_estribo_separacion_cm", a.pedestal.estribo_separacion_cm);
  pon("ped_estribo_hasta_fondo", a.pedestal.estribo_hasta_fondo_fundacion ? "true" : "false");
  pon("fun_barras_superiores", a.fundacion.barras_superiores); pon("fun_barras_inferiores", a.fundacion.barras_inferiores);
  pon("fun_diametro_mm", a.fundacion.diametro_mm); pon("fun_estribo_diametro_mm", a.fundacion.estribo_diametro_mm);
  pon("fun_estribo_separacion_cm", a.fundacion.estribo_separacion_cm);
  const rec = $('[data-sap="fundacion.recubrimiento"]');
  if (rec && a.recubrimiento_fundacion_cm) rec.value = String(a.recubrimiento_fundacion_cm);
  funEsquema();
}


// ---- corte del sobrecimiento (pedestal + zapata) dibujado con los datos ingresados ----
function funEsquema() {
  const svg = $("#fun-esquema"); if (!svg) return;
  const f = sapParametros().fundacion || {}, a = f.armaduras || {};
  const v = (x, d) => (x == null || x === "" || isNaN(x)) ? d : Number(x);
  // cm (los campos de geometría vienen en m)
  const bp = v(f.b_pedestal, 0.20) * 100, hp = v(f.h_pedestal, 0.60) * 100, B = v(f.b_zapata, 0.60) * 100, hz = v(f.h_zapata, 0.25) * 100;
  const Df = v(f.profundidad, 0.80) * 100, rec = v(f.recubrimiento, 0.05) * 100;
  const sinPed = hp < 2;                                                    // alto 0: sin pedestal ni sus armaduras
  const nCara = sinPed ? 0 : Math.max(0, Math.round(v(a.ped_barras_por_cara, 3))), dP = v(a.ped_diametro_mm, 10) / 10;
  const eP = sinPed ? 0 : v(a.ped_estribo_diametro_mm, 8) / 10, sP = v(a.ped_estribo_separacion_cm, 20);
  const hastaFondo = a.ped_estribo_hasta_fondo !== false;
  const nSup = Math.max(0, Math.round(v(a.fun_barras_superiores, 4))), nInf = Math.max(0, Math.round(v(a.fun_barras_inferiores, 4)));
  const dF = v(a.fun_diametro_mm, 10) / 10, eF = v(a.fun_estribo_diametro_mm, 8) / 10, sF = v(a.fun_estribo_separacion_cm, 20);
  // coordenadas: x desde el eje del muro, y hacia abajo desde la cara superior del pedestal
  const Ht = hp + hz, xP0 = -bp / 2, xP1 = bp / 2, xZ0 = -B / 2, xZ1 = B / 2, yZ = hp, yF = Ht;
  const yTerreno = yF - Df;
  const mg = Math.max(B, Ht) * 0.32, ancho = B + 1.3 * mg + Math.max(B, Ht) * 1.5, alto = Ht + 2 * mg;
  const x0 = xZ0 - 1.3 * mg - 18 * Math.max(B, Ht) / 100, y0 = Math.min(0, yTerreno) - mg * 0.6;
  svg.setAttribute("viewBox", `${x0} ${y0} ${ancho} ${alto}`);
  const k = Math.max(B, Ht) / 100;                                      // tamaño de textos y líneas
  const T = (x, y, t, o = {}) => { const e = s("text", { x, y, "font-size": 4.6 * k, fill: "currentColor", ...o }); e.textContent = t; return e; };
  const hijos = [];
  // terreno y hormigón
  hijos.push(s("line", { x1: x0, y1: yTerreno, x2: xZ1 + 10 * k, y2: yTerreno, stroke: "#7a5c2e", "stroke-width": 0.5 * k, "stroke-dasharray": `${2 * k} ${k}` }));
  hijos.push(T(x0 + 3 * k, yTerreno - 1.2 * k, "N.T.", { fill: "#7a5c2e" }));
  hijos.push(s("path", { d: `M${xP0},0 H${xP1} V${yZ} H${xZ1} V${yF} H${xZ0} V${yZ} H${xP0} Z`, fill: "rgba(160,160,160,.22)", stroke: "#666", "stroke-width": 0.4 * k }));
  // estribos (línea al eje de la barra) y barras longitudinales
  const radio = (d) => Math.max(2 * d, 0.8);
  const rect = (xa, ya, xb, yb, d, color) => s("rect", { x: xa, y: ya, width: xb - xa, height: yb - ya, rx: radio(d), fill: "none", stroke: color, "stroke-width": Math.max(d, 0.25 * k) });
  const eFx0 = xZ0 + rec + eF / 2, eFx1 = xZ1 - rec - eF / 2, eFy0 = yZ + rec + eF / 2, eFy1 = yF - rec - eF / 2;
  if (eF > 0) hijos.push(rect(eFx0, eFy0, eFx1, eFy1, eF, "#c0392b"));
  const ePx0 = xP0 + rec + eP / 2, ePx1 = xP1 - rec - eP / 2, ePy0 = rec + eP / 2;
  const ePy1 = hastaFondo ? yF - rec - eF - eP / 2 : yZ + rec;
  if (eP > 0) hijos.push(rect(ePx0, ePy0, ePx1, ePy1, eP, "#d35400"));
  const barra = (x, y, d, color) => s("circle", { cx: x, cy: y, r: Math.max(d / 2, 0.35 * k), fill: color });
  // posiciones como en el croquis: en la zapata, las barras de cada cara van primero en las esquinas del estribo de la
  // zapata y luego en las esquinas del estribo del pedestal (bajo el pedestal); las que sobran, en el hueco más grande.
  // En el pedestal, n barras por cara desde la esquina superior, repartidas hasta la capa superior de la zapata.
  const fx0 = eFx0 + eF / 2 + dF / 2, fx1 = eFx1 - eF / 2 - dF / 2;
  const px0 = ePx0 + eP / 2 + Math.max(dF, dP) / 2, px1 = ePx1 - eP / 2 - Math.max(dF, dP) / 2;
  const yFs = eFy0 + eF / 2 + dF / 2, yFi = eFy1 - eF / 2 - dF / 2;
  const posiciones = (n, bajoPedestal) => {
    if (n <= 0) return [];
    if (n === 1) return [(fx0 + fx1) / 2];
    const xs = [fx0, fx1];
    if (n >= 4 && bajoPedestal) xs.push(px0, px1);
    while (xs.length < n) {
      xs.sort((u, w) => u - w);
      let g = 0; for (let i = 1; i < xs.length - 1; i++) if (xs[i + 1] - xs[i] > xs[g + 1] - xs[g]) g = i;
      xs.push((xs[g] + xs[g + 1]) / 2);
    }
    return xs.slice(0, n);
  };
  for (const x of posiciones(nSup, true)) hijos.push(barra(x, yFs, dF, "#1f4e9c"));
  for (const x of posiciones(nInf, hastaFondo)) hijos.push(barra(x, yFi, dF, "#1f4e9c"));
  const xpI = ePx0 + eP / 2 + dP / 2, xpD = ePx1 - eP / 2 - dP / 2, ypA = ePy0 + eP / 2 + dP / 2;
  for (let i = 0; i < nCara; i++) {
    const y = ypA + (yFs - ypA) * i / nCara;
    hijos.push(barra(xpI, y, dP, "#1f4e9c"), barra(xpD, y, dP, "#1f4e9c"));
  }
  // cotas
  const cota = (xa, ya, xb, yb, t, lado = 1) => {
    const g = [s("line", { x1: xa, y1: ya, x2: xb, y2: yb, stroke: "#555", "stroke-width": 0.25 * k, "marker-start": "url(#fun-fl)", "marker-end": "url(#fun-fl)" })];
    if (ya === yb) g.push(T((xa + xb) / 2, lado > 0 ? ya - 1.5 * k : ya + 5.5 * k, t, { "text-anchor": "middle" }));
    else g.push(T(xa - 1.5 * k, (ya + yb) / 2, t, { "dominant-baseline": "middle", "text-anchor": "end" }));
    return g;
  };
  const defs = s("defs"); const mk = s("marker", { id: "fun-fl", viewBox: "0 0 10 10", refX: 5, refY: 5, markerWidth: 4, markerHeight: 4, orient: "auto-start-reverse" });
  mk.append(s("path", { d: "M0 0 L10 5 L0 10z", fill: "#555" })); defs.append(mk); hijos.unshift(defs);
  hijos.push(...cota(xZ0, yF + 6 * k, xZ1, yF + 6 * k, `${B.toFixed(0)} cm`, -1.8));
  if (!sinPed) {
    hijos.push(...cota(xP0, -5 * k, xP1, -5 * k, `${bp.toFixed(0)} cm`));
    hijos.push(...cota(xZ0 - 6 * k, 0, xZ0 - 6 * k, yZ, `${hp.toFixed(0)} cm`));
  } else hijos.push(T(0, -3 * k, "sin pedestal", { "text-anchor": "middle", fill: "#555" }));
  hijos.push(...cota(xZ0 - 6 * k, yZ, xZ0 - 6 * k, yF, `${hz.toFixed(0)} cm`));
  hijos.push(...cota(xZ0 - 24 * k, yTerreno, xZ0 - 24 * k, yF, `Df ${Df.toFixed(0)} cm`));
  // leyendas de armadura
  // leyendas a la derecha, con una línea guía hasta la barra o el estribo
  const xl = xZ1 + 22 * k, xUlt = fx1;
  const ley = [
    ...(sinPed ? [] : [
      [ypA + 2 * k, xpD, ypA, `${nCara} φ${(dP * 10).toFixed(0)} por cara (${2 * nCara} φ${(dP * 10).toFixed(0)})`, "#1f4e9c"],
      [ypA + 14 * k, ePx1, ypA + 14 * k, `E φ${(eP * 10).toFixed(0)}@${sP} pedestal${hastaFondo ? ", hasta el fondo" : ""}`, "#d35400"]]),
    [yZ - 3 * k, xUlt, yFs, `${nSup} φ${(dF * 10).toFixed(0)} sup. zapata`, "#1f4e9c"],
    [yZ + hz / 2 + 1 * k, eFx1, yZ + hz / 2, `E φ${(eF * 10).toFixed(0)}@${sF} zapata`, "#c0392b"],
    [yF + 4 * k, xUlt, yFi, `${nInf} φ${(dF * 10).toFixed(0)} inf. zapata`, "#1f4e9c"],
  ];
  for (const [y, xa, ya, t, c] of ley) {
    hijos.push(s("polyline", { points: `${xa},${ya} ${xl - 2 * k},${y - k} ${xl - 0.5 * k},${y - k}`, fill: "none", stroke: c, "stroke-width": 0.2 * k, opacity: 0.8 }));
    hijos.push(T(xl, y, t, { fill: c }));
  }
  const tot = 2 * nCara + nSup + nInf, mismo = Math.abs(dP - dF) < 1e-6;
  hijos.push(T(xl, yF + 24 * k, `total: ${tot} barras longitudinales` + (mismo ? ` (${tot} φ${(dP * 10).toFixed(0)})` : ""), { fill: "#1f4e9c" }));
  hijos.push(T(xl, yF + 15 * k, `recubrimiento ${rec.toFixed(1).replace(".0", "")} cm`, { fill: "#555" }));
  svg.replaceChildren(...hijos);
}

$("#btn-fundacion").addEventListener("click", () => intentar(() => fun3.activo ? funAnalizar3d() : funAnalizar()));
$$('input[name="fun-origen"]').forEach(el => el.addEventListener("change", () => intentar(async () => { funOrigen(el.value === "3d"); await cargarFundacion(); })));
$("#sel-m3d-fun").addEventListener("change", ev => intentar(async () => { fun3.nombre = ev.target.value || null; $("#fun-lineas-panel").classList.add("oculto"); $("#fun-res").classList.add("oculto"); await cargarFundacion3d(); }));
FUN_GEO.forEach(k => $(`[data-sap="fundacion.${k}"]`)?.addEventListener("change", ev => {
  if (ev.target.dataset.linea) intentar(() => funCambioRevit(ev.target));
}));
$("#sel-geo-fun").addEventListener("change", ev => { fun3.geo = ev.target.value || null; funGeoInputs(null, !!fun3.geo);
  fun3.d = null; $("#fun-lineas-panel").classList.add("oculto"); $("#fun-res").classList.add("oculto"); intentar(cargarFundacion3d); });
$("#inp-fun-revit").addEventListener("change", ev => intentar(async () => {
  const f = ev.target.files[0];
  if (!f) return;
  const fd = new FormData(); fd.append("archivo", f);
  const r = await api("POST", P("/fundaciones-revit"), fd);
  ev.target.value = "";
  fun3.geo = r.nombre;
  await cargarFundacion3d();
}));
$("#sel-linea-fun").addEventListener("change", () => funElegirLinea(Number($("#sel-linea-fun").value) || 0));
// eliminar modelos desde la pestaña Fundaciones
$("#btn-fun-borrar-geo").addEventListener("click", ev => intentar(async () => {
  ev.preventDefault();
  if (!fun3.geo) throw new Error("Elige una geometría de fundaciones de Revit (la automática no se puede eliminar)");
  if (!confirm(`¿Eliminar la geometría de fundaciones «${fun3.geo.replace(/^fun-/, "")}»?\n\nSe borran también los cambios y los ` +
    "elementos agregados o eliminados en la app sobre ella, y el análisis de fundaciones que la usaba. No se puede deshacer.")) return;
  await api("DELETE", P(`/fundaciones-revit/${encodeURIComponent(fun3.geo)}`));
  toast(`Geometría ${fun3.geo.replace(/^fun-/, "")} eliminada`);
  fun3.geo = null; fun3.d = null; fun3.cambios = {}; fun3.edicion = { eliminados: [], agregados: [] };
  $("#fun-lineas-panel").classList.add("oculto"); $("#fun-res").classList.add("oculto");
  await cargarFundacion3d();
}));
$("#btn-fun-borrar-m3d").addEventListener("click", ev => intentar(async () => {
  ev.preventDefault();
  if (!fun3.nombre) throw new Error("No hay un modelo 3D elegido");
  if (!confirm(`¿Eliminar el modelo 3D «${fun3.nombre.replace(/^3d-/, "")}» de este proyecto?\n\nSe borran su análisis, sus ajustes ` +
    "y el análisis de sus fundaciones. La geometría de fundaciones de Revit se conserva. No se puede deshacer.")) return;
  await api("DELETE", P(`/modelos3d/${encodeURIComponent(fun3.nombre)}`));
  toast(`Modelo 3D ${fun3.nombre.replace(/^3d-/, "")} eliminado`);
  if (m3d.nombre === fun3.nombre) m3d.nombre = null;
  fun3.nombre = null; fun3.d = null;
  $("#fun-lineas-panel").classList.add("oculto"); $("#fun-res").classList.add("oculto");
  await cargarFundacion3d();
}));
$("#btn-fun-borrar-eje").addEventListener("click", ev => intentar(async () => {
  ev.preventDefault();
  const n = $("#sel-eje-fun").value;
  if (!n) throw new Error("No hay un eje elegido");
  if (!confirm(`¿Eliminar ${n} de este proyecto?\n\nSe borran su análisis y el de su fundación. No se puede deshacer.`)) return;
  await api("DELETE", P(`/sap/${encodeURIComponent(n)}`));
  toast(`${n} eliminado`);
  if (sap.nombre === n) sap.nombre = null;
  $("#fun-res").classList.add("oculto");
  await cargarFundacion();
}));
try { if (localStorage.getItem("c2r-fun-origen") === "3d") funOrigen(true); } catch {}
$$('[data-sap^="fundacion."]').forEach(el => el.addEventListener("input", funEsquema));
$$('[data-sap^="fundacion."]').forEach(el => el.addEventListener("change", funEsquema));
$$('[data-sap^="fundacion."]').forEach(el => el.addEventListener("change", () => { if (!el.dataset.linea) autoGuardar("fun", funGuardarAuto); }));
$("#fun-combo").addEventListener("change", () => { funDibujar(); if (fun3.activo && fun3.d) funPlanta3d(); });
$("#sel-eje-fun").addEventListener("change", ev => intentar(async () => { await abrirEjeSap(ev.target.value); await cargarFundacion(); }));
$("#inp-lectura-fun").addEventListener("change", ev => intentar(async () => {
  const f = ev.target.files[0]; if (!f) return;
  let a;
  try { a = JSON.parse(await f.text()); } catch { throw new Error("El archivo no es un JSON válido"); }
  ev.target.value = "";
  if (!a.pedestal || !a.fundacion) throw new Error("No es una lectura de armaduras (.armaduras.json)");
  funLlenarArmaduras(a);
  $("#fun-arm-nota").textContent = `Tomado de ${f.name}` + (a.observaciones ? `: ${a.observaciones.replace(/\.\s*$/, "")}` : "") + ". Revisa los valores.";
}));
$("#btn-arm-revit").addEventListener("click", () => intentar(async () => {
  const fu = sap.eje && sap.eje.fundacion;
  if (!fu) throw new Error("Este eje no trae la sección de fundación desde Revit: vuelve a exportarlo con «Eje a análisis»");
  if (fu.armaduras) funLlenarArmaduras(fu.armaduras);
  const g = fu.geometria || {};
  const pon = (k, v) => { const el = $(`[data-sap="fundacion.${k}"]`); if (el && v) el.value = String(+(v * 100).toFixed(1)); };
  pon("b_pedestal", g.b_pedestal); pon("h_pedestal", g.h_pedestal); pon("b_zapata", g.b_zapata); pon("h_zapata", g.h_zapata);
  funEsquema();
  $("#fun-arm-nota").textContent = "Tomado de la sección de Revit" + (fu.nota ? `: ${fu.nota}` : "") + ". Revisa los valores.";
}));

$("#sel-eje-sap").addEventListener("change", ev => ev.target.value && intentar(() => abrirEjeSap(ev.target.value)));
$$("[data-sap]").forEach(el => el.addEventListener("change", () => {
  if (el.dataset.sap.startsWith("fundacion.")) return;                 // los datos de fundación no cambian el eje
  sapGaPlaceholder(); if (sap.eje) sapTablaElementos(); intentar(sapActualizar);
}));
$("#btn-sap-guardar").addEventListener("click", () => intentar(async () => {
  await api("PUT", P(`/sap/${encodeURIComponent(sap.nombre)}/ajustes`), sapAjustes());
  toast("Ajustes guardados");
}));
$("#btn-sap-s2k").addEventListener("click", () => intentar(async () => {
  const r = await fetch(P(`/sap/${encodeURIComponent(sap.nombre)}/s2k`), { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(sapAjustes()) });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || "No se pudo generar el .s2k");
  const a = h("a", { href: URL.createObjectURL(await r.blob()), download: `${sap.nombre}.s2k` });
  a.click();
}));
$("#btn-sap-correr").addEventListener("click", () => intentar(sapCorrer));
$("#btn-borrar-eje-sap").addEventListener("click", () => intentar(async () => {
  if (!sap.nombre || !confirm(`¿Eliminar ${sap.nombre} de este proyecto?`)) return;
  await api("DELETE", P(`/sap/${encodeURIComponent(sap.nombre)}`));
  sap.nombre = null;
  await cargarSap();
}));
$("#inp-eje-sap").addEventListener("change", ev => intentar(async () => {
  const f = ev.target.files[0];
  if (!f) return;
  const fd = new FormData(); fd.append("archivo", f);
  const r = await api("POST", P("/sap"), fd);
  ev.target.value = "";
  await cargarSap(r.nombre);
}));

// ------------------------------------------------------------------ Modelo 3D (pestaña 6, modo 3D): elementos elegidos en Revit
const m3d = { activo: false, nombre: null, modelo: null, vista: null, res: null, vigente: false, modo: "elementos",
  opciones: { excluir: [], apoyos: {}, l_fuera: {}, apoyos_nudo: {}, uniones: {} } };
const M3D_APOYO_COLOR = { empotrado: "#1b6e20", rotula: "#1f4e9c", deslizante: "#c06000", x: "#7a3fb0" };
const M3D_INFO = {
  elementos: "Clic en un elemento para quitarlo del modelo o volver a incluirlo · arrastra para girar, rueda para acercar",
  apoyos: "Clic en un nudo (punto) para elegir su apoyo · color: verde empotrado, azul fijo, naranjo deslizante, morado solo horizontal, gris libre",
  uniones: "Clic en el extremo de una viga (punto) para cambiar entre unión rígida (gris) y rotulada (rojo)",
};
const M3D_ROL = { pilar: "#1f4e9c", techo: "#c06000", viga: "#555555", diagonal: "#7a3fb0", enlace: "#e0218a" };
const m3dColorRazon = r => r == null ? "#888888" : r <= 0.7 ? "#1b6e20" : r <= 1 ? "#e0a000" : "#b00020";
const M3 = (resto = "") => P(`/modelos3d/${encodeURIComponent(m3d.nombre)}${resto}`);
const m3dAjustes = () => ({ parametros: sapParametros(), opciones: m3d.opciones });

function m3dModo(activo, guardar = true) {
  m3d.activo = activo;
  $("#tab-sap").classList.toggle("modo3d", activo);
  $$('input[name="sap-dim"]').forEach(el => { el.checked = el.value === (activo ? "3d" : "2d"); });
  if (guardar) try { localStorage.setItem("c2r-sap-dim", activo ? "3d" : "2d"); } catch {}
}

async function cargarModelos3d(elegir) {
  if (!estado.proyecto) return;
  const lista = await api("GET", P("/modelos3d"));
  const sel = $("#sel-m3d");
  sel.replaceChildren(...(lista.length ? lista.map(e => h("option", { value: e.nombre },
    `${e.nombre.replace(/^3d-/, "")} · ${e.pilares} pilares, ${e.vigas} vigas, ${e.muros} muros · ${e.fecha.slice(0, 16).replace("T", " ")}${e.analizado ? " · analizado" : ""}`))
    : [h("option", { value: "" }, "— sin modelos 3D: usa el botón «Modelo 3D a análisis» de Revit o sube un .modelo3d.json —")]));
  const n = elegir || m3d.nombre;
  if (lista.some(e => e.nombre === n)) sel.value = n;
  if (sel.value) await abrirModelo3d(sel.value);
  else { $("#m3d-panel").classList.add("oculto"); $("#m3d-res").classList.add("oculto"); m3d.nombre = null; }
}

async function abrirModelo3d(nombre) {
  m3d.nombre = nombre; m3d.abriendo = true;
  try { await abrirModelo3dSin(nombre); } finally { m3d.abriendo = false; }
}
async function abrirModelo3dSin(nombre) {
  const d = await api("GET", M3());
  m3d.modelo = d.modelo;
  const aj = d.ajustes || {};
  if (aj.parametros) sapPonerParametros(aj.parametros);
  m3d.opciones = { excluir: [], apoyos: {}, l_fuera: {}, apoyos_nudo: {}, uniones: {}, rol_muro: {}, ...(aj.opciones || {}) };
  $("#sap-contenido").classList.remove("oculto");
  $("#m3d-panel").classList.remove("oculto");
  m3d.res = null; m3d.vigente = false;
  $("#m3d-res").classList.add("oculto");
  await m3dActualizar();
  try { m3dMostrarRes(await api("GET", M3("/resultado")), true); } catch { /* sin análisis */ }
}

async function m3dActualizar() {
  if (!m3d.nombre || !m3d.modelo) return;
  m3d.vista = await api("POST", M3("/vista"), m3dAjustes());
  const v = m3d.vista;
  $("#m3d-estado").textContent = `${m3d.modelo.nombre || m3d.nombre} · ${v.conteo.nudos} nudos, ${v.conteo.barras} barras, ${v.conteo.shells} láminas`;
  $("#m3d-cargas").replaceChildren(...v.cargas.map(c => h("li", {}, c)));
  $("#m3d-avisos").replaceChildren(...v.avisos.map(a => h("li", {}, a)));
  m3dTabla();
  m3dSecciones();
  m3dBotonTechos();
  m3dOpcionesVer();
  m3dDibujar();
  if (!m3d.abriendo) autoGuardar("m3d", m3dGuardarAuto);
}

// nombre del caso de viento → su dirección: W+X, W-Y (3D), con _Z+ / _Z- según el techo; W+x_1+i (2D, a lo largo del eje)
function vientoTexto(n) {
  const m = /^W([+-])([XYxy])(?:_Z([+-]))?/.exec(n);
  if (!m) return "viento";
  const eje = m[2] === "x" ? "x del eje" : m[2];
  return `viento hacia ${m[1] === "+" ? "+" : "−"}${eje}` +
    (m[3] ? (m[3] === "+" ? ", techo en succión (hacia +Z)" : ", techo en presión (hacia −Z)") : "");
}
function m3dOpcionesVer() {
  const sel = $("#m3d-ver"), antes = sel.value;
  const ops = [["modelo", "Modelo (elementos y apoyos)"]];
  const NOMBRE_TIPO = { DEAD: "peso propio y permanentes", "ROOF LIVE": "sobrecarga de techo", WIND: "viento" };
  Object.entries(m3d.vista?.cargas_casos || {}).forEach(([n, c]) =>
    ops.push([`carga:${n}`, `Cargas ${n} (${c.tipo === "WIND" ? vientoTexto(n) : NOMBRE_TIPO[c.tipo] || c.tipo}, sin mayorar)`]));
  if (m3d.res) {
    ops.push(["diseno", "Diseño: razón demanda/capacidad" + (m3d.vigente ? "" : " (análisis anterior)")], ["D", "Deformada por peso propio y techo (D)"]);
    (m3d.res.visor?.modos || []).forEach((m, i) => ops.push([`modo${i}`,      // vienen de mayor a menor masa
      `Modo ${m.n}: T = ${m.T.toFixed(3)} s · masa X ${(100 * m.masa_x).toFixed(0)} %, Y ${(100 * m.masa_y).toFixed(0)} %`]));
  }
  sel.replaceChildren(...ops.map(([v, t]) => h("option", { value: v }, t)));
  sel.value = ops.some(o => o[0] === antes) ? antes : "modelo";
}

function m3dFantasmas(ox, oy) {
  const M = m3d.modelo, v = m3d.vista;
  const excl = new Set(m3d.opciones.excluir.map(String)), sin = new Set(v?.sin_apoyo || []), auto = new Set(v?.excluidos_auto || []);
  const out = [];
  const Q = p => [p[0] - ox, p[1] - oy, p[2]];
  const color = id => sin.has(id) ? 0xd0702a : 0x999999;
  [...(M.pilares || []), ...(M.vigas || [])].forEach(e => {
    const id = String(e.id);
    if (excl.has(id) || sin.has(id) || auto.has(id)) out.push({ origen: id, p: [Q(e.p0), Q(e.p1)], color: color(id) });
  });
  (M.muros || []).forEach(w => {
    const id = String(w.id);
    if (!(excl.has(id) || sin.has(id))) return;
    const zt = Math.max(...(w.perfil || [[0, w.z0 + 2.4]]).map(q => q[1]));
    const a = [w.a[0] - ox, w.a[1] - oy], b = [w.b[0] - ox, w.b[1] - oy];
    out.push({ origen: id, cerrado: true, color: color(id), p: [[...a, w.z0], [...b, w.z0], [...b, zt], [...a, zt]] });
  });
  return out;
}

function m3dDibujar() {
  const v = m3d.vista;
  if (!v) return;
  const modo = $("#m3d-ver").value || "modelo";
  const R = m3d.res?.visor;
  const [ox, oy] = v.origen_xy || [0, 0];
  let d;
  if (modo === "modelo" || modo.startsWith("carga:") || !R) {
    d = { nudos: v.nudos, apoyos: v.apoyos,
      barras: v.barras.map(b => ({ ni: b.ni, nj: b.nj, origen: b.origen, color: M3D_ROL[b.rol] || "#555555" })),
      quads: v.areas.map(a => ({ nudos: a.nudos, origen: a.origen, color: "#d9b26b" })) };
  } else {
    const fu = R.fu_muros || {};
    d = { nudos: R.nudos, apoyos: R.apoyos,
      barras: R.barras.map(([, ni, nj, origen, rol, , razon]) => ({ ni, nj, origen,
        color: modo === "diseno" ? m3dColorRazon(razon) : (M3D_ROL[rol] || "#555555") })),
      quads: R.quads.map(([, ns, origen]) => ({ nudos: ns, origen,
        color: modo === "diseno" ? m3dColorRazon(fu[origen]) : "#d9b26b" })) };
    if (modo === "D") d.desp = R.deformada_D;
    else if (modo.startsWith("modo")) d.desp = R.modos[Number(modo.slice(4))]?.forma;
    d.escala = Number($("#m3d-escala").value) / 40;
  }
  d.fantasmas = m3dFantasmas(ox, oy);
  d.superficies = $("#m3d-ver-techos").checked ? (v.superficies || []) : [];
  d.marcas = (modo === "modelo" || modo.startsWith("carga:")) ? (v.nudos_convergencia || []) : [];
  d.clave = m3d.nombre;
  // rótulas de vigas (siempre visibles en el modelo) y puntos editables según el modo
  const lib = v.liberaciones || {};
  if (modo === "modelo" || modo.startsWith("carga:") || !R) {
    d.rotulas = v.barras.flatMap(b => { const L_ = lib[b.nombre] || [false, false], o = [];
      if (L_[0]) o.push([v.nudos[b.ni], v.nudos[b.nj]]); if (L_[1]) o.push([v.nudos[b.nj], v.nudos[b.ni]]); return o; });
    if (m3d.modo === "apoyos")
      d.puntos = Object.entries(v.nudos).map(([n, p]) => ({ p, color: M3D_APOYO_COLOR[v.apoyos[n]] || "#b8b8b8", tipo: "nudo", nudo: n }));
    else if (m3d.modo === "uniones")
      d.puntos = m3dExtremosVigas().map(e => ({ p: v.nudos[e.nudo], color: e.rotulada ? "#ff3b3b" : "#666666", tipo: "extremo", ...e }));
  }
  $("#m3d-info").textContent = M3D_INFO[m3d.modo];
  $("#m3d-leyenda-razon").classList.toggle("oculto", modo !== "diseno");
  if (modo.startsWith("carga:")) {
    const caso = v.cargas_casos?.[modo.slice(6)];
    const color = { DEAD: "#7a5a2a", "ROOF LIVE": "#2e8b3a", WIND: "#1f6fd1" }[caso?.tipo] || "#b00020";
    const bar = Object.fromEntries(v.barras.map(b => [b.nombre, b]));
    d.flechas = [];
    let maxB = 0, maxN = 0;
    for (const [f, vals] of caso?.barras || []) {
      const b = bar[f];
      if (!b) continue;
      const p0 = v.nudos[b.ni], p1 = v.nudos[b.nj];
      for (const [t, fx, fy, fz] of vals) {
        d.flechas.push({ p: [0, 1, 2].map(k => p0[k] + t * (p1[k] - p0[k])), v: [fx, fy, fz], color });
        maxB = Math.max(maxB, Math.hypot(fx, fy, fz));
      }
    }
    for (const [n, fx, fy, fz] of caso?.nudos || []) {
      if (!v.nudos[n]) continue;
      d.flechas.push({ p: v.nudos[n], v: [fx, fy, fz], color: "#7a3fb0", nudo: true });
      maxN = Math.max(maxN, Math.hypot(fx, fy, fz));
    }
    $("#m3d-info").textContent = `Estado ${modo.slice(6)} sin mayorar · flechas sobre barras: hasta ${(1000 * maxB).toFixed(1)} kgf/m` +
      (maxN ? ` · en nudos de muros (morado): hasta ${(1000 * maxN).toFixed(1)} kgf` : "") +
      " · el largo de cada flecha es proporcional a su valor";
  }
  import("./visor3d_analisis.js").then(mod => mod.mostrar($("#m3d-visor"), d, (ud, ev) => {
    if (ud.tipo === "nudo") m3dApoyo(ev, ud.nudo);
    else if (ud.tipo === "extremo") m3dUnion(ud.id, ud.lado);
    else if (m3d.modo === "elementos" && ud.origen) intentar(() => m3dAlternar(ud.origen));
  }))
    .catch(e => toast("No se pudo cargar el visor 3D (¿sin internet para three.js?): " + e.message, true));
}

// peso sísmico: de qué está hecho (acero por tipo de barra, muros, cubierta, cerramientos, % de Lr) y chequeos de cuadre
function m3dPesoSismico(r) {
  const p = r.peso_sismico_detalle, caja = $("#m3d-peso-caja");
  if (!p) { caja.classList.add("oculto"); return; }
  caja.classList.remove("oculto");
  const f3 = x => x == null ? "—" : Number(x).toFixed(3), tot = p.total_cargado || 1;
  const fila = (t, v, cls = "") => h("tr", { class: cls }, h("td", {}, t), h("td", {}, f3(v)), h("td", {}, (100 * v / tot).toFixed(1) + " %"),
    h("td", {}, p.area_planta_m2 ? (1000 * v / p.area_planta_m2).toFixed(1) : "—"));
  $("#m3d-peso").replaceChildren(
    h("thead", {}, h("tr", {}, ...["Componente", "Peso (tonf)", "% del total", "kgf/m² de planta"].map(t => h("th", {}, t)))),
    h("tbody", {}, ...p.partes.map(x => fila(x.nombre, x.tonf)),
      fila("Total cargado en el modelo", p.total_cargado, "fila-total"),
      fila("− en los nudos de apoyo (no participa: no se mueven)", p.en_apoyos),
      fila("= Peso sísmico P (masa que vibra)", p.peso_sismico, "fila-total")));
  const ok = p.chequeos.every(c => c.ok);
  $("#m3d-peso-sum").replaceChildren(` · P = ${f3(p.peso_sismico)} tonf` + (p.kgf_m2 ? ` (${p.kgf_m2.toFixed(1)} kgf/m² en ${p.area_planta_m2.toFixed(1)} m² de planta)` : "") + " · ",
    h("span", { class: ok ? "cumple" : "nocumple" }, ok ? "cuadra" : "revisar"));
  $("#m3d-peso-chequeos").replaceChildren(...p.chequeos.map(c => h("li", { class: c.ok ? "cumple" : "nocumple" }, `${c.ok ? "✔" : "✘"} ${c.texto}: ${c.detalle}`)));
  $("#m3d-peso-nota").textContent = p.nota + (p.pct_lr ? ` Incluye ${p.pct_lr} % de Lr como masa (no como carga estática).` : "");
}

// extremos de cada viga de Revit en el modelo 3D: [{id, lado, nudo, rotulada}] (lado i = p0, j = p1 de Revit)
function m3dExtremosVigas() {
  const v = m3d.vista, [ox, oy] = v.origen_xy || [0, 0], out = [];
  for (const b of m3d.modelo.vigas || []) {
    const segs = v.barras.filter(s_ => String(s_.origen) === String(b.id));
    if (!segs.length) continue;
    const cuenta = {};
    for (const s_ of segs) for (const n of [s_.ni, s_.nj]) cuenta[n] = (cuenta[n] || 0) + 1;
    const ext = Object.keys(cuenta).filter(n => cuenta[n] === 1);
    for (const [lado, p] of [["i", b.p0], ["j", b.p1]]) {
      const q = [p[0] - ox, p[1] - oy, p[2]];
      const dist = n => Math.hypot(v.nudos[n][0] - q[0], v.nudos[n][1] - q[1], v.nudos[n][2] - q[2]);
      const n = [...ext].sort((a, c) => dist(a) - dist(c))[0];
      if (!n) continue;
      const seg = segs.find(s_ => s_.ni === n || s_.nj === n), l = v.liberaciones?.[seg.nombre] || [false, false];
      out.push({ id: String(b.id), lado, nudo: n, rotulada: seg.ni === n ? l[0] : l[1] });
    }
  }
  return out;
}
function m3dApoyo(ev, nudo) {
  const v = m3d.vista, p = v.nudos[nudo], k = p.map(c => Number(c).toFixed(4)).join(",");
  const actual = v.apoyos[nudo] || "libre", defecto = v.apoyos_defecto?.[nudo] || "libre";
  const ops = TIPOS_APOYO.map(([a, t]) => [a, t + (a === defecto ? " · por defecto" : "")]);
  sapMenu(ev, `Apoyo en x ${p[0].toFixed(2)}, y ${p[1].toFixed(2)}, z ${p[2].toFixed(2)} m`, ops, actual, tipo => {
    const an = m3d.opciones.apoyos_nudo ||= {};
    if (tipo === defecto) delete an[k]; else an[k] = tipo;
    m3d.vigente = false; intentar(m3dActualizar);
  });
}
function m3dUnion(id, lado) {
  const u = m3d.opciones.uniones ||= {};
  const o = u[id] ||= {};
  if (o[lado] === "rotula") delete o[lado]; else o[lado] = "rotula";
  toast(`Viga ${id}, extremo ${lado === "i" ? "inicial" : "final"}: unión ${o[lado] ? "rotulada" : "rígida"}`);
  if (!Object.keys(o).length) delete u[id];
  m3d.vigente = false; intentar(m3dActualizar);
}

async function m3dAlternar(id) {
  id = String(id);
  const ex = m3d.opciones.excluir.map(String);
  m3d.opciones.excluir = ex.includes(id) ? ex.filter(x => x !== id) : [...ex, id];
  m3d.vigente = false;
  toast(ex.includes(id) ? `Elemento ${id} incluido en el modelo` : `Elemento ${id} quitado del modelo`);
  await m3dActualizar();
}

function m3dTabla() {
  const M = m3d.modelo, v = m3d.vista, op = m3d.opciones;
  const excl = new Set(op.excluir.map(String)), sin = new Set(v.sin_apoyo || []), auto = new Set(v.excluidos_auto || []);
  const largo = (a, b) => Math.hypot(b[0] - a[0], b[1] - a[1], (b[2] ?? 0) - (a[2] ?? 0)).toFixed(2);
  const chk = id => h("input", { type: "checkbox", checked: !excl.has(id) || null, onchange: () => intentar(() => m3dAlternar(id)) });
  const estadoTxt = id => excl.has(id) ? "excluido" : sin.has(id) ? "sin apoyo (no se modela)" : auto.has(id) ? "costanera (pestaña 8)" : "";
  const sel = (valor, ops, cambio) => h("select", { onchange: ev => intentar(() => cambio(ev.target.value)) },
    ...ops.map(([v_, t]) => h("option", { value: v_, selected: v_ === valor || null }, t)));
  const baseOps = [["", "por defecto"], ["rotula", "fija (rotulada)"], ["empotrado", "empotrada"], ["deslizante", "deslizante"]];
  const lfOps = [["", "largo completo"], ["plano", "entre nudos"]];
  const setOp = (clave, id) => async val => {
    if (val) op[clave][id] = val; else delete op[clave][id];
    m3d.vigente = false; await m3dActualizar();
  };
  const filas = [];
  (M.pilares || []).forEach(e => { const id = String(e.id); filas.push(h("tr", {}, h("td", {}, chk(id)), h("td", {}, id), h("td", {}, "pilar"),
    h("td", {}, e.seccion), h("td", {}, largo(e.p0, e.p1)),
    h("td", {}, sel(op.apoyos[id] || "", baseOps, setOp("apoyos", id))), h("td", {}, sel(op.l_fuera[id] || "", lfOps, setOp("l_fuera", id))),
    h("td", { class: "tenue" }, estadoTxt(id)))); });
  (M.vigas || []).forEach(e => { const id = String(e.id); filas.push(h("tr", {}, h("td", {}, chk(id)), h("td", {}, id),
    h("td", {}, e.costanera ? "costanera" : e.tipo), h("td", {}, e.seccion), h("td", {}, largo(e.p0, e.p1)), h("td", {}, "—"),
    h("td", {}, sel(op.l_fuera[id] || "", lfOps, setOp("l_fuera", id))), h("td", { class: "tenue" }, estadoTxt(id)))); });
  op.rol_muro ||= {};
  const rolOps = [["estructural", "muro estructural (lámina con rigidez)"], ["cerramiento", "cerramiento (solo peso y viento)"]];
  const supOps = [["techo", "techo (peso, Lr y viento)"], ["muro", "cerramiento (peso y viento)"]];
  const rolSel = (id, defecto, ops) => sel(op.rol_muro[id] || defecto, ops, async val => {
    if (val === defecto) delete op.rol_muro[id]; else op.rol_muro[id] = val;
    m3d.vigente = false; await m3dActualizar();
  });
  (M.muros || []).forEach(w => { const id = String(w.id); filas.push(h("tr", {}, h("td", {}, chk(id)), h("td", {}, id),
    h("td", {}, rolSel(id, w.material === "madera" ? "estructural" : "cerramiento", rolOps)),
    h("td", {}, `${w.tipo} (${w.material})`), h("td", {}, Number(w.largo).toFixed(2)), h("td", {}, "—"), h("td", {}, "—"),
    h("td", { class: "tenue" }, estadoTxt(id) || `${(w.vanos || []).length} vano(s)`))); });
  const supV = Object.fromEntries((v.superficies || []).map(s_ => [s_.id, s_]));
  [...(M.techos || []), ...(M.superficies || [])].forEach(t => { const id = String(t.id), sv = supV[id];
    const area = sv ? sv.tris.reduce((a, [p, q, r]) => { const u = [q[0] - p[0], q[1] - p[1], q[2] - p[2]], w = [r[0] - p[0], r[1] - p[1], r[2] - p[2]];
      return a + Math.hypot(u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0]) / 2; }, 0) : null;
    filas.push(h("tr", {}, h("td", {}, chk(id)), h("td", {}, id),
      h("td", {}, sv ? rolSel(id, sv.tipo, supOps) : (t.categoria || "superficie")),
      h("td", {}, `${t.categoria || ""} ${t.tipo || ""}`.trim()), h("td", {}, area == null ? "—" : `${area.toFixed(1)} m²`),
      h("td", {}, "—"), h("td", {}, "—"), h("td", { class: "tenue" }, excl.has(id) ? "excluido" : "sin rigidez: reparte cargas"))); });
  $("#m3d-elementos").replaceChildren(h("thead", {}, h("tr", {}, ...["Incluir", "Id Revit", "Tipo / rol", "Sección", "L o área", "Base",
    "Pandeo fuera del plano", "Estado"].map(t => h("th", {}, t)))), h("tbody", {}, ...filas));
}

function m3dSecciones() {
  const S = m3d.vista.secciones || {};
  m3d.opciones.secciones ||= {};
  const campos = { I: ["d", "bf", "tw", "tf"], Box: ["d", "bf", "t"], Pipe: ["d", "t"] };
  const nombres = { d: "d / D", bf: "b", tw: "tw", tf: "tf", t: "t" };
  const guardar = async (nom, forma, fila) => {
    const c = { forma }, s_ = S[nom] || {};
    // al cambiar de forma, la fila aún no tiene las casillas de la nueva: lo que falte sale de la sección actual
    const respaldo = { d: s_.d, bf: s_.bf || s_.d, t: s_.t || s_.tw || 0.003, tw: s_.tw || s_.t || 0.006, tf: s_.tf || s_.t || 0.008 };
    campos[forma].forEach(k => {
      const el = fila.querySelector(`[data-k="${k}"]`);
      const v = el ? Number(el.value) / 1000 : respaldo[k];
      if (v > 0) c[k] = v;
    });
    if (forma === "Pipe") c.D = c.d;
    m3d.opciones.secciones[nom] = c;
    m3d.vigente = false;
    await api("PUT", M3("/ajustes"), m3dAjustes());          // se guarda primero (si no, al recargar volvía a Revit)
    toast(`Sección ${nom} cambiada y guardada: vuelve a analizar para ver su efecto`);
    await m3dActualizar();
  };
  const filas = Object.entries(S).map(([nom, s_]) => {
    const fila = h("tr", {});
    const forma = s_.forma;
    const selF = h("select", { onchange: ev => intentar(() => guardar(nom, ev.target.value, fila)) },
      ...[["I", "I"], ["Box", "cajón"], ["Pipe", "tubo circular"]].map(([v, t]) => h("option", { value: v, selected: v === forma || null }, t)));
    fila.append(h("td", {}, nom), h("td", {}, selF),
      ...["d", "bf", "t", "tw", "tf"].map(k => h("td", {}, campos[forma].includes(k) && !(forma === "Pipe" && k === "bf")
        ? h("input", { type: "number", step: "any", "data-k": k, value: +(1000 * (s_[k] || 0)).toFixed(2), style: "width:6em",
          onchange: () => intentar(() => guardar(nom, forma, fila)) }) : "—")),
      h("td", {}, m3d.opciones.secciones[nom] ? h("button", { type: "button", class: "sec", onclick: () => intentar(async () => {
        delete m3d.opciones.secciones[nom]; m3d.vigente = false;
        await api("PUT", M3("/ajustes"), m3dAjustes()); toast(`Sección ${nom}: de nuevo la de Revit`); await m3dActualizar(); }) }, "Volver a Revit") : h("span", { class: "tenue" }, "de Revit")));
    return fila;
  });
  $("#m3d-secciones").replaceChildren(h("thead", {}, h("tr", {}, ...["Sección", "Forma", "d / D", "b", "t", "tw", "tf", ""].map(t => h("th", {}, t)))),
    h("tbody", {}, ...filas));
  if (Object.keys(S).length && (m3d.vista.avisos || []).some(a => a.startsWith("Sección"))) $("#m3d-secciones-caja").open = true;
}

async function m3dAnalizar() {
  if (!m3d.nombre) throw new Error("Elige un modelo 3D");
  const r = await conAvance("m3d", M3("/avance"), $("#btn-m3d-analizar"), () => api("POST", M3("/analizar"), m3dAjustes()));
  m3dMostrarRes(r, false);
  toast("Análisis 3D listo");
}

function m3dMostrarRes(r, guardado) {
  m3d.res = r; m3d.vigente = true;
  const f2 = x => x == null ? "—" : Number(x).toFixed(2), f3 = x => x == null ? "—" : Number(x).toFixed(3);
  const pc = x => x == null ? "—" : (100 * x).toFixed(0) + " %";
  const celda = x => h("td", { class: x == null ? "" : (x > 1 ? "nocumple" : "cumple") }, f2(x));
  const tabla = (id, cab, filas) => $(id).replaceChildren(h("thead", {}, h("tr", {}, ...cab.map(t => h("th", {}, t)))), h("tbody", {}, ...filas));
  $("#m3d-res").classList.remove("oculto");
  const mp = r.masa_participante, dX = r.direcciones.X, dY = r.direcciones.Y;
  const malos = r.acero.filter(a => a.razon > 1).length + r.madera.filter(m => m.FU > 1).length + r.deformaciones.filter(d => d.razon > 1).length;
  $("#m3d-resumen").replaceChildren(
    `${r.conteo.nudos} nudos, ${r.conteo.barras} barras, ${r.conteo.shells} láminas · ${r.n_modos} modos (masa X ${pc(mp.X)}, Y ${pc(mp.Y)}) · `,
    `peso sísmico ${f2(r.peso_sismico)} tonf · Qmín ${f2(r.q_min)}, Qmáx ${f2(r.q_max)} tonf · `,
    `T* X ${f3(dX.T)} s, Y ${f3(dY.T)} s · ${r.sistema?.texto || ""} · `,
    r.metodo_sismo ? `${r.metodo_sismo}${dX.C_usado != null ? ` (0,8·C: X ${f3(dX.C_usado)}, Y ${f3(dY.C_usado)})` : ""} · ` : "",
    r.criterio_sismo ? h("span", { class: "tenue", title: r.criterio_sismo }, (r.sismo_vertical ? "con sismo vertical" : "sin sismo vertical") +
      `, direcciones ${r.combinacion_direcciones === "100/30" ? "100/30" : "independientes"} · `) : "",
    h("strong", { class: malos ? "nocumple" : "cumple" }, malos ? `${malos} verificación(es) no cumplen` : "todas las verificaciones cumplen"),
    r.fecha ? h("span", { class: "tenue" }, ` · ${r.fecha.slice(0, 16).replace("T", " ")}`) : "");
  m3dPesoSismico(r);
  // modos ordenados de mayor a menor masa traslacional en cada dirección, con la masa acumulada en ese orden
  const todos = r.modos_masa || (r.visor?.modos || []);
  const pc1 = x => x == null ? "—" : (100 * x).toFixed(1) + " %";
  for (const [dir, k, otra] of [["x", "masa_x", "masa_y"], ["y", "masa_y", "masa_x"]]) {
    const orden = [...todos].sort((a, b) => b[k] - a[k]);
    const visibles = orden.filter(m => m[k] >= 0.001);
    let acum = 0;
    tabla(`#m3d-modos-${dir}`, ["Modo", "T (s)", `Masa ${dir.toUpperCase()}`, "Acumulada", `Masa ${otra.slice(-1).toUpperCase()}`],
      visibles.map(m => { acum += m[k]; return h("tr", {}, h("td", {}, m.n), h("td", {}, f3(m.T)), h("td", {}, h("strong", {}, pc1(m[k]))),
        h("td", { class: acum >= 0.9 ? "cumple" : "" }, pc1(acum)), h("td", { class: "tenue" }, pc1(m[otra]))); }));
  }
  $("#m3d-modos-nota").textContent = `${todos.length} modos calculados; se listan los que aportan al menos 0,1 % de la masa en esa dirección. ` +
    "En verde, desde donde la masa acumulada alcanza el 90 % (NCh433:2026).";
  tabla("#m3d-casos", ["Caso", "Tipo", "Rx (tonf)", "Ry (tonf)", "Rz (tonf)", "Corte basal (tonf)", "Factor Qmín/Qmáx", "T* (s)"],
    r.casos.map(c => h("tr", {}, h("td", {}, c.caso), h("td", {}, c.tipo), h("td", {}, f2(c.Rx)), h("td", {}, f2(c.Ry)), h("td", {}, f2(c.Rz)),
      h("td", {}, f2(c.corte_basal)), h("td", {}, c.factor == null ? "—" : f3(c.factor)), h("td", {}, c.T == null ? "—" : f3(c.T)))));
  // corte en las dos direcciones: Vz (plano del alto d, almas) contra φVn y Vy (plano del ancho b, alas o paredes) contra φVny
  const vu = a => a.Vz != null ? `${f2(a.Vz)} / ${f2(a.Vy)}` : f2(a.Vu);
  const vn = a => a.phiVny != null ? `${f2(a.phiVn)} / ${f2(a.phiVny)}` : f2(a.phiVn);
  tabla("#m3d-acero", ["Elemento", "Rol", "Sección", "L (m)", "Combo", "Pu (tonf)", "Mux (tonf·m)", "Muy (tonf·m)", "Vu alto / ancho (tonf)",
    "φPn", "φMnx", "φMny", "φVn alto / ancho", "KL/r", "Ec.", "Interacción", "Corte", "Notas"],
    r.acero.map(a => h("tr", {}, h("td", {}, a.origen), h("td", {}, a.rol), h("td", {}, a.seccion), h("td", {}, f2(a.L)), h("td", {}, a.combo || "—"),
      h("td", {}, f2(a.Pu)), h("td", {}, f2(a.Mux)), h("td", {}, f2(a.Muy)), h("td", {}, vu(a)), h("td", {}, f2(a.phiPn)),
      h("td", {}, f2(a.phiMnx)), h("td", {}, f2(a.phiMny)), h("td", {}, vn(a)), h("td", {}, a.KL_r == null ? "—" : Number(a.KL_r).toFixed(0)), h("td", {}, a.ecuacion || ""),
      celda(a.interaccion), celda(a.corte), h("td", { class: "tenue" }, (a.notas || []).join("; ")))));
  tabla("#m3d-madera", ["Muro", "x0–x1 (m)", "L (m)", "H (m)", "Combo", "v (tonf/m)", "vadm (tonf/m)", "FU corte", "T anclaje (tonf)", "Combo anclaje"],
    r.madera.map(m => h("tr", {}, h("td", {}, m.muro), h("td", {}, `${f2(m.x0)}–${f2(m.x1)}`), h("td", {}, f2(m.L)), h("td", {}, f2(m.H)),
      h("td", {}, m.combo), h("td", {}, f3(m.v)), h("td", {}, f3(m.vn)), celda(m.FU), h("td", {}, f2(m.T_anclaje)), h("td", {}, m.combo_anclaje || "—"))));
  tabla("#m3d-deform", ["Elemento", "Tipo", "Combo", "δ (mm)", "Límite (mm)", "Criterio", "Razón"],
    r.deformaciones.map(d => h("tr", {}, h("td", {}, d.elemento), h("td", {}, d.tipo), h("td", {}, d.combo), h("td", {}, f2(d.delta_mm)),
      h("td", {}, f2(d.limite_mm)), h("td", {}, d.criterio), celda(d.razon))));
  m3dOpcionesVer();
  if (!guardado) $("#m3d-ver").value = "diseno";
  m3dDibujar();
}

$$('input[name="sap-dim"]').forEach(el => el.addEventListener("change", () => intentar(async () => {
  m3dModo(el.value === "3d");
  if (m3d.activo) await cargarModelos3d(); else await cargarSap();
})));
$("#sel-m3d").addEventListener("change", ev => ev.target.value && intentar(() => abrirModelo3d(ev.target.value)));
$("#m3d-ver").addEventListener("change", m3dDibujar);
$("#m3d-ver-techos").addEventListener("change", m3dDibujar);
// ids de los techos de Revit del modelo (cubiertas y superficies clasificadas como techo)
function m3dIdsTechos() {
  const M = m3d.modelo || {}, rol = m3d.opciones.rol_muro || {};
  const supV = Object.fromEntries((m3d.vista?.superficies || []).map(s_ => [s_.id, s_.tipo]));
  return [...(M.techos || []), ...(M.superficies || [])].map(t => String(t.id))
    .filter(id => (rol[id] || supV[id] || ((M.techos || []).some(t => String(t.id) === id) ? "techo" : "")) === "techo"
      || /roof|cubierta/i.test(((M.superficies || []).find(t => String(t.id) === id) || {}).categoria || ""));
}
function m3dBotonTechos() {
  const ids = m3dIdsTechos(), ex = new Set(m3d.opciones.excluir.map(String));
  const b = $("#btn-m3d-techos");
  b.classList.toggle("oculto", !ids.length);
  b.textContent = ids.length && ids.every(i => ex.has(i)) ? "Incluir techos en el modelo" : "Quitar techos del modelo";
}
$("#btn-m3d-techos").addEventListener("click", () => intentar(async () => {
  const ids = m3dIdsTechos(), ex = new Set(m3d.opciones.excluir.map(String));
  const quitar = !ids.every(i => ex.has(i));
  m3d.opciones.excluir = quitar ? [...new Set([...ex, ...ids])] : [...ex].filter(i => !ids.includes(i));
  m3d.vigente = false;
  await m3dActualizar();
  toast(quitar ? `Techos quitados del modelo (${ids.length}): sin su peso, Lr ni viento; rige la opción «Cubierta» del panel de cargas`
    : `Techos incluidos de nuevo (${ids.length})`);
}));
$$('input[name="m3d-modo"]').forEach(el => el.addEventListener("change", () => {
  m3d.modo = el.value;
  if (m3d.modo !== "elementos" && $("#m3d-ver").value !== "modelo") $("#m3d-ver").value = "modelo";
  m3dDibujar();
}));
$("#btn-m3d-restablecer").addEventListener("click", () => intentar(async () => {
  m3d.opciones.apoyos_nudo = {}; m3d.opciones.uniones = {}; m3d.opciones.apoyos = {};
  m3d.vigente = false; await m3dActualizar(); toast("Apoyos y uniones por defecto");
}));
$("#m3d-escala").addEventListener("input", () => { if ($("#m3d-ver").value !== "modelo") m3dDibujar(); });
$("#btn-m3d-analizar").addEventListener("click", () => intentar(m3dAnalizar));
$("#btn-m3d-guardar").addEventListener("click", () => intentar(async () => {
  await api("PUT", M3("/ajustes"), m3dAjustes()); toast("Ajustes del modelo 3D guardados");
}));
$("#btn-borrar-m3d").addEventListener("click", () => intentar(async () => {
  if (!m3d.nombre || !confirm(`¿Eliminar el modelo 3D ${m3d.nombre} de este proyecto?`)) return;
  await api("DELETE", M3());
  m3d.nombre = null;
  await cargarModelos3d();
}));
$("#inp-m3d").addEventListener("change", ev => intentar(async () => {
  const f = ev.target.files[0];
  if (!f) return;
  const fd = new FormData(); fd.append("archivo", f);
  const r = await api("POST", P("/modelos3d"), fd);
  ev.target.value = "";
  await cargarModelos3d(r.nombre);
}));
// los parámetros (paneles compartidos con el 2D) cambian también la vista del modelo 3D
$$("[data-sap]").forEach(el => el.addEventListener("change", () => {
  if (el.dataset.sap.startsWith("fundacion.")) return;                 // los datos de fundación no cambian el modelo 3D
  if (m3d.activo && m3d.nombre && m3d.modelo) { m3d.vigente = false; intentar(m3dActualizar); }
}));
try { if (localStorage.getItem("c2r-sap-dim") === "3d") m3dModo(true, false); } catch {}


// ------------------------------------------------------------------ Elementos secundarios: costaneras (pestaña 8)
const cos = { nombre: null, datos: null, res: null, sel: null, ids: new Set(), apoyosEd: {} };
const colorFU = r => r == null ? "#1f4e9c" : r > 1 ? "#b00020" : r > 0.7 ? "#e0a000" : "#1b6e20";

async function cargarCostaneras(elegir) {
  if (!estado.proyecto) return;
  const lista = await api("GET", P("/costaneras"));
  const sel = $("#sel-costaneras");
  sel.replaceChildren(...lista.map(t => h("option", { value: t.nombre },
    `${t.nombre} · ${t.costaneras} costaneras en ${t.sistemas} sistema(s) · ${t.fecha.slice(0, 16).replace("T", " ")}`)));
  if (!lista.length) sel.append(h("option", { value: "" }, "— exporta las costaneras desde Revit —"));
  const nombre = elegir || (lista.some(t => t.nombre === cos.nombre) ? cos.nombre : lista[0]?.nombre);
  if (nombre) { sel.value = nombre; await abrirCostaneras(nombre); }
  else { cos.nombre = null; $("#cos-contenido").classList.add("oculto"); }
}

async function abrirCostaneras(nombre) {
  const r = await api("GET", P(`/costaneras/${encodeURIComponent(nombre)}`));
  cos.nombre = nombre; cos.datos = r.datos; cos.res = null; cos.sel = null;
  cos.vista = null; cos.vigasApoyo = null; cos.apRevit = null; cos.iter = []; cosIterTabla();
  const par = r.ajustes || {};
  $$("[data-cos]").forEach(el => {
    const v = par[el.dataset.cos];
    if (v != null) el.value = String(v);
    else if (el.dataset.defecto != null) el.value = el.dataset.defecto;
  });
  cosTablaPerfiles(par.perfiles || {});
  cos.ids = new Set((par.ids?.length ? par.ids : (r.datos.elegidas || [])).map(String));
  cos.apoyosEd = par.apoyos_editados || {};
  cosElegidas();
  $("#cos-contenido").classList.remove("oculto");
  $("#cos-res").classList.add("oculto");
  $("#cos-estado").textContent = "";
  cosPlanta();
  try { cosMostrar(await api("GET", P(`/costaneras/${encodeURIComponent(nombre)}/resultado`))); } catch { /* aún sin verificar */ }
}

function cosTablaPerfiles(perfiles, leidos = {}) {
  const tipos = {};
  for (const c of cos.datos.costaneras || []) tipos[c.tipo || ""] = (tipos[c.tipo || ""] || 0) + 1;
  $("#cos-perfiles").replaceChildren(
    h("thead", {}, h("tr", {}, h("th", {}, "Tipo en Revit"), h("th", {}, "N°"), h("th", {}, "Perfil"), h("th", {}, "Leído"))),
    h("tbody", {}, Object.entries(tipos).map(([tp, n]) => h("tr", {}, h("td", {}, tp || "—"), h("td", {}, String(n)),
      h("td", {}, h("input", { "data-perfil": tp, value: perfiles[tp] || "", placeholder: "del nombre del tipo", style: "width:170px" })),
      h("td", { class: leidos[tp] === null ? "nocumple" : "" }, leidos[tp] === null ? "no se reconoce" : (leidos[tp] || ""))))));
}

// apoyos cambiados a mano (por costanera): se guardan en los ajustes y se vuelve a verificar
function cosEditarNucleo(id, L, revit, actuales, accion, x) {
  id = String(id);
  const ed = cos.apoyosEd[id] || (cos.apoyosEd[id] = { quitar: [], agregar: [] });
  const cerca = (a, b) => Math.abs(a - b) < 0.05;
  const deRevit = revit.some(r => cerca(r, x));
  if (accion === "quitar") {
    if (deRevit) ed.quitar.push(x); else ed.agregar = ed.agregar.filter(a => !cerca(a, x));
  } else if (accion === "devolver") {
    ed.quitar = ed.quitar.filter(a => !cerca(a, x));
  } else if (accion === "agregar") {
    if (x < 0 || x > L + 1e-6) throw new Error(`x debe estar entre 0 y ${L.toFixed(2)} m`);
    if (actuales.some(a => cerca(a, x))) throw new Error("Ya hay un apoyo ahí");
    if (deRevit) ed.quitar = ed.quitar.filter(a => !cerca(a, x)); else ed.agregar.push(x);
  } else if (accion === "revit") {
    delete cos.apoyosEd[id];
  }
  if (cos.apoyosEd[id] && !cos.apoyosEd[id].quitar.length && !cos.apoyosEd[id].agregar.length) delete cos.apoyosEd[id];
}

// desde el diagrama de una costanera verificada: se vuelve a verificar
async function cosEditarApoyo(c, accion, x) {
  cosEditarNucleo(c.id, c.L, c.apoyos_revit || [], c.apoyos.map(a => a.x), accion, x);
  cos.sel = c.id;
  await cosVerificar();
}

// apoyos de Revit de una costanera (cruces con las vigas que pasan por debajo, como en el cálculo): x desde su inicio (m)
function cosApoyosRevit(c) {
  cos.apRevit = cos.apRevit || {};
  const k = String(c.id);
  if (cos.apRevit[k]) return cos.apRevit[k];
  if (!cos.vigasApoyo) cos.vigasApoyo = cosVigasApoyo();
  const tol = Number($('[data-cos="tol_apoyo"]')?.value) || 1.0;
  const dx = c.p1[0] - c.p0[0], dy = c.p1[1] - c.p0[1], dz = c.p1[2] - c.p0[2], L = Math.hypot(dx, dy, dz);
  const hall = [];
  for (const v of cos.vigasApoyo) {
    const ex = v.p1[0] - v.p0[0], ey = v.p1[1] - v.p0[1], ez = v.p1[2] - v.p0[2];
    const den = dx * ey - dy * ex;
    if (Math.abs(den) < 1e-9) continue;
    const wx = v.p0[0] - c.p0[0], wy = v.p0[1] - c.p0[1];
    const t = (wx * ey - wy * ex) / den, u = (wx * dy - wy * dx) / den;
    const tt = 0.05 / L, tu = 0.05 / (Math.hypot(ex, ey) || 1);
    if (t < -tt || t > 1 + tt || u < -tu || u > 1 + tu) continue;
    const bajo = (c.p0[2] + dz * t) - (v.p0[2] + ez * u);
    if (bajo >= -0.10 && bajo <= tol) hall.push({ x: Math.min(Math.max(t, 0), 1) * L, bajo });
  }
  hall.sort((a, b) => a.x - b.x);
  const unicos = [];
  for (const a of hall) {
    if (unicos.length && a.x - unicos[unicos.length - 1].x < 0.05) { if (a.bajo < unicos[unicos.length - 1].bajo) unicos[unicos.length - 1] = a; continue; }
    unicos.push(a);
  }
  return (cos.apRevit[k] = unicos.map(a => a.x));
}

function cosApoyosActuales(id, revit, L) {
  const ed = cos.apoyosEd[String(id)] || {}, cerca = (a, b) => Math.abs(a - b) < 0.05;
  const act = revit.filter(x => !(ed.quitar || []).some(q => cerca(q, x)));
  for (const a of ed.agregar || []) if (a >= -1e-6 && a <= L + 1e-6 && !act.some(x => cerca(x, a))) act.push(a);
  return act.sort((a, b) => a - b);
}

function cosParametros() {
  const p = {};
  $$("[data-cos]").forEach(el => {
    const k = el.dataset.cos, v = el.value.trim();
    if (v === "") return;
    if (v === "true" || v === "false") p[k] = v === "true";
    else if (el.type === "number") p[k] = Number(v);
    else p[k] = v;
  });
  p.ids = [...cos.ids].map(i => isNaN(i) ? i : Number(i));
  p.apoyos_editados = cos.apoyosEd || {};
  p.perfiles = {};
  $$("[data-perfil]").forEach(el => { if (el.value.trim()) p.perfiles[el.dataset.perfil] = el.value.trim(); });
  return p;
}

async function cosVerificar() {
  cos.apoyosSinVerificar = false;
  if (!cos.nombre) throw new Error("Primero sube las costaneras desde Revit");
  if (!cos.ids.size) throw new Error("Elige en la planta (clic) las costaneras que quieres verificar");
  const nombre = cos.nombre;
  $("#cos-estado").textContent = "Verificando…";
  const d = await conAvance("cos", P(`/costaneras/${encodeURIComponent(nombre)}/avance`), $("#btn-costaneras"),
    () => api("POST", P(`/costaneras/${encodeURIComponent(nombre)}/analizar`), { parametros: cosParametros() }));
  cosMostrar(d);
  $("#cos-estado").textContent = "Listo";
}

// vigas que soportan alguna costanera: cruzan en planta una costanera y pasan bajo ella (como en el cálculo)
function cosVigasApoyo() {
  const d = cos.datos, tol = Number($('[data-cos="tol_apoyo"]')?.value) || 1.0;
  const cs = d.costaneras || [];
  return (d.vigas || []).filter(v => {
    const ex = v.p1[0] - v.p0[0], ey = v.p1[1] - v.p0[1], ez = v.p1[2] - v.p0[2];
    return cs.some(c => {
      const dx = c.p1[0] - c.p0[0], dy = c.p1[1] - c.p0[1], dz = c.p1[2] - c.p0[2];
      const den = dx * ey - dy * ex;
      if (Math.abs(den) < 1e-9) return false;
      const wx = v.p0[0] - c.p0[0], wy = v.p0[1] - c.p0[1];
      const t = (wx * ey - wy * ex) / den, u = (wx * dy - wy * dx) / den;
      if (t < -0.02 || t > 1.02 || u < -0.02 || u > 1.02) return false;
      const bajo = (c.p0[2] + dz * t) - (v.p0[2] + ez * u);
      return bajo >= -0.10 && bajo <= tol;
    });
  });
}

// planta del techo: solo costaneras y sus vigas de apoyo; trazos y textos en píxeles (no crecen con el edificio);
// rueda = zoom, arrastrar = mover, doble clic = ver todo; las etiquetas de FU no se tapan entre sí
function cosPlanta() {
  const svg = $("#cos-planta"), d = cos.datos; if (!svg || !d) return;
  const cs = d.costaneras || [];
  if (!cs.length) { svg.replaceChildren(); return; }
  if (!cos.vigasApoyo) cos.vigasApoyo = cosVigasApoyo();
  const xs = cs.flatMap(e => [e.p0[0], e.p1[0]]), ys = cs.flatMap(e => [e.p0[1], e.p1[1]]);
  const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
  const m = 0.06 * Math.max(x1 - x0, y1 - y0, 1);
  const todo = { x: x0 - m, y: -y1 - m, w: Math.max(x1 - x0, 1) + 2 * m, h: Math.max(y1 - y0, 1) + 2 * m };
  const v0 = cos.vista || todo;
  const caja = svg.getBoundingClientRect(), cw = caja.width || 800, chh = caja.height || 480;
  const esc = Math.min(cw / v0.w, chh / v0.h);                                     // px por metro
  // zona realmente visible (misma proporción que el dibujo en pantalla)
  const vb = { x: v0.x - (cw / esc - v0.w) / 2, y: v0.y - (chh / esc - v0.h) / 2, w: cw / esc, h: chh / esc };
  svg.setAttribute("viewBox", `${vb.x} ${vb.y} ${vb.w} ${vb.h}`);
  const px = 1 / esc;
  const res = {}; for (const r of cos.res?.costaneras || []) res[r.id] = r;
  const linea = (a, b, color, ancho, extra = {}) => s("line", { x1: a[0], y1: -a[1], x2: b[0], y2: -b[1], stroke: color,
    "stroke-width": ancho, "vector-effect": "non-scaling-stroke", ...extra });
  const capaVigas = [], capaCost = [], capaMarcas = [], capaTextos = [], capaApoyos = [];
  for (const v of cos.vigasApoyo) capaVigas.push(linea(v.p0, v.p1, "#a0a0a0", 1.5));
  const etiquetas = [];
  for (const c of cs) {
    const elegida = cos.ids.has(String(c.id)), r = elegida ? res[c.id] : null;
    const color = !elegida ? "#b7c3d6" : r ? colorFU(r.FU) : "#1f4e9c";
    const ln = linea(c.p0, c.p1, color, cos.sel === c.id ? 3.5 : elegida ? 2.2 : 1.2, { "pointer-events": "none" });
    const modoApoyos = cos.modo === "apoyos";
    const zona = linea(c.p0, c.p1, "transparent", 10, { style: modoApoyos ? "cursor:copy" : "cursor:pointer", "data-cos-id": c.id });
    const t = s("title"); t.textContent = `Costanera ${c.id} · ${c.tipo}` + (r?.FU != null ? ` · FU ${r.FU.toFixed(2)}` : "") +
      (modoApoyos ? " · clic para agregar un apoyo aquí" : elegida ? " · elegida (clic para quitarla)" : " · clic para elegirla");
    zona.append(t);
    // apoyos de esta costanera (de Revit, con los cambios hechos a mano)
    const Lc = Math.hypot(c.p1[0] - c.p0[0], c.p1[1] - c.p0[1], c.p1[2] - c.p0[2]);
    const Pc = x => [c.p0[0] + (c.p1[0] - c.p0[0]) * x / Lc, c.p0[1] + (c.p1[1] - c.p0[1]) * x / Lc];
    const revit = cosApoyosRevit(c), actuales = cosApoyosActuales(c.id, revit, Lc);
    const editar = (accion, x) => intentar(() => {
      cosEditarNucleo(c.id, Lc, revit, actuales, accion, x);
      cos.apoyosSinVerificar = true;
      cosPlanta();
    });
    for (const xr of revit) {
      if (actuales.some(x => Math.abs(x - xr) < 0.05)) continue;
      const [qx, qy] = Pc(xr);
      const o = s("circle", { cx: qx, cy: -qy, r: (modoApoyos ? 4 : 2.6) * px, fill: "#fff", stroke: "#555", "stroke-width": 1.2,
        "vector-effect": "non-scaling-stroke", style: modoApoyos ? "cursor:pointer" : "", "pointer-events": modoApoyos ? "all" : "none" });
      const tt = s("title"); tt.textContent = `Apoyo de Revit quitado · costanera ${c.id} · x = ${xr.toFixed(2)} m (clic para devolverlo)`; o.append(tt);
      o.addEventListener("click", ev => { ev.stopPropagation(); if (!cos.arrastro) editar("devolver", xr); });
      capaApoyos.push(o);
    }
    for (const xa of actuales) {
      const [qx, qy] = Pc(xa), agregado = !revit.some(x => Math.abs(x - xa) < 0.05);
      const o = s("circle", { cx: qx, cy: -qy, r: (modoApoyos ? 4 : 2.6) * px, fill: agregado ? "#2d6cdf" : "#333",
        stroke: "#fff", "stroke-width": modoApoyos ? 1 : 0, "vector-effect": "non-scaling-stroke",
        style: modoApoyos ? "cursor:pointer" : "", "pointer-events": modoApoyos ? "all" : "none" });
      const tt = s("title"); tt.textContent = `${agregado ? "Apoyo agregado" : "Apoyo de Revit"} · costanera ${c.id} · x = ${xa.toFixed(2)} m (clic para quitarlo)`; o.append(tt);
      o.addEventListener("click", ev => { ev.stopPropagation(); if (!cos.arrastro) editar("quitar", xa); });
      capaApoyos.push(o);
    }
    zona.addEventListener("click", ev => {
      if (cos.arrastro) return;
      if (modoApoyos) {
        const pt = svg.createSVGPoint(); pt.x = ev.clientX; pt.y = ev.clientY;
        const q = pt.matrixTransform(svg.getScreenCTM().inverse());
        const dx = c.p1[0] - c.p0[0], dy = c.p1[1] - c.p0[1];
        const tq = Math.min(Math.max(((q.x - c.p0[0]) * dx + (-q.y - c.p0[1]) * dy) / (dx * dx + dy * dy), 0), 1);
        editar("agregar", Math.round(tq * Lc / 0.05) * 0.05);
        return;
      }
      const id = String(c.id);
      if (cos.ids.has(id)) cos.ids.delete(id); else cos.ids.add(id);
      cosElegidas(); cosPlanta();
      if (cos.ids.has(id) && res[c.id]) cosDetalle(c.id);
    });
    capaCost.push(ln, zona);
    if (!r) continue;
    const L = r.L, P_ = x => [c.p0[0] + (c.p1[0] - c.p0[0]) * x / L, c.p0[1] + (c.p1[1] - c.p0[1]) * x / L];
    const tv = r.tramo_verificado;
    if (tv && r.FU != null) {
      const [ax, ay] = P_(tv.x0), [bx, by] = P_(tv.x1);
      const visible = Math.max(ax, bx) >= vb.x && Math.min(ax, bx) <= vb.x + vb.w && Math.max(-ay, -by) >= vb.y && Math.min(-ay, -by) <= vb.y + vb.h;
      capaCost.push(linea(P_(tv.x0), P_(tv.x1), colorFU(r.FU), cos.sel === c.id ? 6 : 4.5, { "stroke-linecap": "round", "pointer-events": "none" }));
      if (visible) etiquetas.push({ r, P_, tv });
    }
    for (const tx of r.tensores_x || []) {
      const [qx, qy] = P_(tx), e = 3 * px;
      capaMarcas.push(s("path", { d: `M${qx - e},${-qy - e}L${qx + e},${-qy + e}M${qx + e},${-qy - e}L${qx - e},${-qy + e}`,
        stroke: "#c06000", "stroke-width": 1.4, "vector-effect": "non-scaling-stroke", "pointer-events": "none" }));
    }
  }
  // etiquetas: de la más exigida a la menos; cada una prueba posiciones a lo largo de su tramo y a ambos lados de la
  // línea hasta encontrar un lugar libre; si no cabe, queda en el detalle y en el globo de la línea (o con zoom)
  const fs = 11 * px, puestas = [];
  const choca = (b) => puestas.some(o => b.x0 < o.x1 && b.x1 > o.x0 && b.y0 < o.y1 && b.y1 > o.y0);
  etiquetas.sort((a, b) => b.r.FU - a.r.FU);
  for (const { r, P_, tv } of etiquetas) {
    const txt = `FU ${r.FU.toFixed(2)}`, w = txt.length * 6.3 * px, hh = 12 * px;
    let hecho = false;
    for (const f of [0.5, 0.3, 0.7, 0.15, 0.85]) {
      for (const lado of [-1, 1]) {
        const [qx, qy] = P_(tv.x0 + (tv.x1 - tv.x0) * f);
        const cy = -qy + lado * (hh / 2 + 3 * px);
        const b = { x0: qx - w / 2 - 2 * px, x1: qx + w / 2 + 2 * px, y0: cy - hh / 2, y1: cy + hh / 2 };
        if (b.x1 < vb.x || b.x0 > vb.x + vb.w || b.y1 < vb.y || b.y0 > vb.y + vb.h || choca(b)) continue;
        puestas.push(b);
        const e = s("text", { x: qx, y: cy, "font-size": fs, "font-weight": 700, "text-anchor": "middle", "dominant-baseline": "central",
          fill: colorFU(r.FU), stroke: "#fff", "stroke-width": 3, "paint-order": "stroke", "vector-effect": "non-scaling-stroke",
          "pointer-events": "none" });
        e.textContent = txt;
        capaTextos.push(e);
        hecho = true;
        break;
      }
      if (hecho) break;
    }
  }
  const ocultas = etiquetas.length - capaTextos.length;
  $("#cos-planta-nota").textContent = (ocultas > 0 ? `${ocultas} FU no caben a esta escala: acerca con la rueda del mouse. ` : "") +
    "Rueda: zoom · arrastrar: mover · doble clic: ver todo.";
  svg.replaceChildren(...capaVigas, ...capaCost, ...capaMarcas, ...capaTextos, ...capaApoyos);
  const nEd = Object.keys(cos.apoyosEd || {}).length;
  $("#cos-planta-nota").textContent = (cos.modo === "apoyos"
    ? "Editar apoyos: clic en un apoyo (●) lo quita; clic en uno quitado (○) lo devuelve; clic sobre una costanera agrega uno. "
    : "Elegir costaneras: clic sobre una costanera la elige o la quita. ") +
    (nEd ? `${nEd} costanera(s) con apoyos cambiados a mano` + (cos.apoyosSinVerificar ? " (presiona «Verificar las elegidas» para recalcular). " : ". ") : "") +
    $("#cos-planta-nota").textContent;
}

// zoom y arrastre de la planta
(() => {
  const svg = $("#cos-planta"); if (!svg) return;
  const actual = () => { const [x, y, w, h] = svg.getAttribute("viewBox").split(" ").map(Number); return { x, y, w, h }; };
  const aMundo = (ev, vb) => {
    const c = svg.getBoundingClientRect(), esc = Math.min(c.width / vb.w, c.height / vb.h);
    const ox = (c.width - vb.w * esc) / 2, oy = (c.height - vb.h * esc) / 2;
    return [vb.x + (ev.clientX - c.left - ox) / esc, vb.y + (ev.clientY - c.top - oy) / esc, esc];
  };
  svg.addEventListener("wheel", ev => {
    if (!cos.datos) return;
    ev.preventDefault();
    const vb = actual(), [mx, my] = aMundo(ev, vb), f = ev.deltaY > 0 ? 1.25 : 0.8;
    cos.vista = { x: mx - (mx - vb.x) * f, y: my - (my - vb.y) * f, w: vb.w * f, h: vb.h * f };
    cosPlanta();
  }, { passive: false });
  let ini = null;
  svg.addEventListener("pointerdown", ev => { ini = { cx: ev.clientX, cy: ev.clientY, vb: actual() }; cos.arrastro = false; });
  window.addEventListener("pointermove", ev => {
    if (!ini) return;
    const dx = ev.clientX - ini.cx, dy = ev.clientY - ini.cy;
    if (!cos.arrastro && Math.hypot(dx, dy) < 4) return;
    cos.arrastro = true;
    const c = svg.getBoundingClientRect(), esc = Math.min(c.width / ini.vb.w, c.height / ini.vb.h);
    cos.vista = { ...ini.vb, x: ini.vb.x - dx / esc, y: ini.vb.y - dy / esc };
    cosPlanta();
  });
  window.addEventListener("pointerup", () => { ini = null; setTimeout(() => { cos.arrastro = false; }, 0); });
  svg.addEventListener("dblclick", () => { cos.vista = null; cosPlanta(); });
  window.addEventListener("resize", () => { if ($("#tab-secundarios").classList.contains("activa")) cosPlanta(); });
})();

// valores seguidos iguales: «10 × 3.00»
function compactar(lista) {
  const g = [];
  for (const v of lista) { if (g.length && g[g.length - 1][0] === v) g[g.length - 1][1]++; else g.push([v, 1]); }
  return g.map(([v, n]) => n > 1 ? `${n} × ${v}` : v).join(" · ");
}

function cosElegidas() {
  const n = cos.ids.size;
  cosIterTipos();
  $("#cos-elegidas").textContent = n ? `${n} costanera(s) elegida(s) para verificar` : "Ninguna elegida: haz clic en la planta sobre las más críticas";
  $("#cos-elegidas").className = n ? "tenue" : "nocumple";
}

function cosMostrar(d) {
  cos.res = d;
  const f2 = x => x == null ? "—" : Number(x).toFixed(2), f0 = x => x == null ? "—" : Number(x).toFixed(0);
  const celda = r => h("td", { class: r == null ? "" : (r > 1 ? "nocumple" : "cumple") }, r == null ? "—" : f2(r));
  $("#cos-res").classList.remove("oculto");
  $("#cos-resumen").replaceChildren(...d.resumen.map(t => h("li", {}, t)));
  const leidos = {}; for (const [tp, n] of Object.entries(d.perfiles || {})) leidos[tp] = n;
  cosTablaPerfiles(cosParametros().perfiles, leidos);
  $("#cos-sistemas").replaceChildren(
    h("thead", {}, h("tr", {}, ...["Sistema", "Verificadas", "Perfiles", "FU máx.", "Costanera más exigida"].map(t => h("th", {}, t)))),
    h("tbody", {}, d.sistemas.map(x => h("tr", {}, h("td", {}, x.nombre), h("td", {}, String(x.n)), h("td", {}, x.perfiles.join(", ")),
      celda(x.FU_max || null), h("td", {}, x.peor != null ? h("a", { href: "#", onclick: ev => { ev.preventDefault(); cosDetalle(x.peor); } }, String(x.peor)) : "—")))));
  $("#cos-props").replaceChildren(
    h("thead", {}, h("tr", {}, ...["Tipo", "Perfil", "A (cm²)", "Ix (cm⁴)", "Iy (cm⁴)", "Sx (cm³)", "Se,x (cm³)", "Peso (kgf/m)",
      "φMnxo (kgf·m)", "φMny (kgf·m)", "φVn (kgf)"].map(t => h("th", {}, t)))),
    h("tbody", {}, Object.entries(d.propiedades || {}).map(([tp, p]) => h("tr", {}, h("td", {}, tp), h("td", {}, p.perfil),
      h("td", {}, f2(p.A_cm2)), h("td", {}, f2(p.Ix_cm4)), h("td", {}, f2(p.Iy_cm4)), h("td", {}, f2(p.Sx_cm3)), h("td", {}, f2(p.Sex_cm3)),
      h("td", {}, f2(p.peso_kgf_m)), h("td", {}, f0(p.phiMnxo_kgfm)), h("td", {}, f0(p.phiMny_kgfm)), h("td", {}, f0(p.phiVn_kgf))))));
  const filas = [...d.costaneras].sort((a, b) => (b.FU ?? 99) - (a.FU ?? 99));
  $("#cos-tabla").replaceChildren(
    h("thead", {}, h("tr", {}, ...["Id", "Sistema", "Perfil", "Largo (m)", "Luces (m)", "Tramo que manda", "Zona viento", "Tensores", "Ancho colab. (m)", "Pend. (°)", "FU", "Manda", "Combinación", "Notas"].map(t => h("th", {}, t)))),
    h("tbody", {}, filas.map(c => {
      const peor = c.verificaciones.reduce((m, v) => (!m || v.razon > m.razon) ? v : m, null);
      const tr = h("tr", { style: "cursor:pointer", class: cos.sel === c.id ? "sel" : "" },
        h("td", {}, String(c.id)), h("td", {}, String(c.sistema ?? "")), h("td", { class: c.perfil ? "" : "nocumple" }, c.perfil || "sin perfil"),
        h("td", {}, f2(c.L)), h("td", {}, compactar(c.tramos.map(t => (t.tipo === "voladizo" ? "v " : "") + f2(t.luz))) || "—"),
        h("td", {}, c.tramo_verificado ? `${c.tramo_verificado.n} de ${c.tramo_verificado.n_tramos ?? "?"} · ${f2(c.tramo_verificado.luz)} m · ${c.tramo_verificado.posicion ?? ""}` : "—"),
        h("td", { title: "NCh432 componentes y revestimientos: 1 interior, 2 borde, 3 esquina" }, (c.tramo_verificado?.zonas || []).join(", ") || "—"),
        h("td", {}, compactar(c.tramos.filter(t => t.tipo === "tramo").map(t => ["—", "L/2", "L/3"][t.tensores] || ""))),
        h("td", { title: c.origen_s }, f2(c.s)), h("td", {}, f2(c.theta)), celda(c.FU), h("td", {}, c.manda?.verificacion || (peor ? peor.verificacion : "")), h("td", {}, c.manda?.combo || ""),
        h("td", {}, c.notas.join("; ")));
      tr.addEventListener("click", () => cosDetalle(c.id));
      return tr;
    })));
  cosPlanta();
  const peor = filas.find(c => c.FU != null);
  if (cos.sel != null && d.costaneras.some(c => c.id === cos.sel)) cosDetalle(cos.sel);
  else if (peor) cosDetalle(peor.id);
}

function cosDetalle(id) {
  const c = cos.res?.costaneras.find(x => x.id === id); if (!c) return;
  cos.sel = id;
  $$("#cos-tabla tbody tr").forEach(tr => tr.classList.toggle("sel", tr.firstChild.textContent === String(id)));
  cosPlanta();
  const f2 = x => x == null ? "—" : Number(x).toFixed(2), f0 = x => x == null ? "—" : Number(x).toFixed(0);
  $("#cos-detalle").classList.remove("oculto");
  const cg = c.cargas || {};
  $("#cos-det-tit").textContent = `Costanera ${c.id} · ${c.perfil || "sin perfil"} · L = ${f2(c.L)} m · ancho colaborante ${f2(c.s)} m (${c.origen_s}) · θ ${f2(c.theta)}°` +
    (c.cargas ? ` · D ${f0(cg.D_kgf_m)} kgf/m (peso propio ${f2(cg.peso_propio_kgf_m)}), Lr ${f0(cg.Lr_kgf_m)}, W +${f0(cg.W_pos_kgf_m)} / ${f0(cg.W_neg_kgf_m)} kgf/m` : "");
  // diagrama de momentos
  const svg = $("#cos-diagrama"), dg = c.diagrama;
  // el eje con sus apoyos se dibuja siempre (aunque la costanera no se haya podido calcular, para poder agregarle apoyos)
  const conDiagrama = !!(dg && dg.x.length);
  {
    const L = c.L, y0 = 20, sx = 100 / L;
    const mmax = conDiagrama ? Math.max(...dg.Mmax.map(Math.abs), ...dg.Mmin.map(Math.abs), 1e-9) : 1, sy = 14 / mmax;
    const pts = arr => dg.x.map((x, i) => `${x * sx},${y0 + arr[i] * sy}`).join(" ");
    const hijos = [];
    const tv = c.tramo_verificado;
    if (tv) hijos.push(s("rect", { x: tv.x0 * sx, y: 1, width: (tv.x1 - tv.x0) * sx, height: 38, fill: "rgba(255,200,0,.13)" }));
    hijos.push(s("line", { x1: 0, y1: y0, x2: 100, y2: y0, stroke: "#333", "stroke-width": 0.4 }));
    if (conDiagrama) {
      hijos.push(s("polygon", { points: `0,${y0} ${pts(dg.Mmax)} 100,${y0}`, fill: "rgba(176,0,32,.15)", stroke: "#b00020", "stroke-width": 0.25 }));
      hijos.push(s("polygon", { points: `0,${y0} ${pts(dg.Mmin)} 100,${y0}`, fill: "rgba(45,108,223,.15)", stroke: "#2d6cdf", "stroke-width": 0.25 }));
    } else {
      const aviso = s("text", { x: 50, y: 10, "font-size": 2.6, fill: "#b00020", "text-anchor": "middle" });
      aviso.textContent = c.apoyos.length < 2 ? `Sin calcular: tiene ${c.apoyos.length} apoyo(s) y necesita al menos 2 — haz clic sobre la costanera para agregarlos`
        : "Sin diagrama: " + (c.notas || []).join("; ");
      hijos.push(aviso);
    }
    // apoyos editables: los de Revit quitados se ven huecos; clic para quitar o devolver
    for (const xr of c.apoyos_revit || []) {
      if (c.apoyos.some(a => Math.abs(a.x - xr) < 0.05)) continue;
      const tri = s("path", { d: `M${xr * sx},${y0} l-2,3.6 h4 z`, fill: "#fff", stroke: "#666", "stroke-width": 0.35, "stroke-dasharray": "0.7 0.45", style: "cursor:pointer" });
      const t = s("title"); t.textContent = `Apoyo de Revit quitado en x = ${f2(xr)} m (clic para devolverlo)`; tri.append(t);
      tri.addEventListener("click", ev => { ev.stopPropagation(); intentar(() => cosEditarApoyo(c, "devolver", xr)); });
      hijos.push(tri);
    }
    for (const a of c.apoyos) {
      const agregado = a.viga == null;
      const tri = s("path", { d: `M${a.x * sx},${y0} l-2,3.6 h4 z`, fill: agregado ? "#2d6cdf" : "#333", stroke: "#fff", "stroke-width": 0.25, style: "cursor:pointer" });
      const t = s("title"); t.textContent = `${agregado ? "Apoyo agregado en la app" : `Apoyo en la viga ${a.viga}`} · x = ${f2(a.x)} m (clic para quitarlo)`;
      tri.append(t);
      tri.addEventListener("click", ev => { ev.stopPropagation(); intentar(() => cosEditarApoyo(c, "quitar", a.x)); });
      hijos.push(tri);
    }
    // franja para agregar un apoyo con un clic sobre la costanera
    const franja = s("rect", { x: 0, y: y0 - 3, width: 100, height: 6, fill: "transparent", style: "cursor:copy" });
    const tf = s("title"); tf.textContent = "Clic para agregar un apoyo aquí"; franja.append(tf);
    franja.addEventListener("click", ev => {
      const pt = svg.createSVGPoint(); pt.x = ev.clientX; pt.y = ev.clientY;
      const q = pt.matrixTransform(svg.getScreenCTM().inverse());
      const x = Math.round(Math.min(Math.max(q.x / sx, 0), L) / 0.05) * 0.05;
      intentar(() => cosEditarApoyo(c, "agregar", x));
    });
    hijos.splice(1, 0, franja);
    for (const tx of c.tensores_x || []) hijos.push(s("path", { d: `M${tx * sx - 0.8},${y0 - 0.8} l1.6,1.6 m0,-1.6 l-1.6,1.6`, stroke: "#c06000", "stroke-width": 0.35 }));
    if (conDiagrama) {
      const dentro = i => !tv || (dg.x[i] >= tv.x0 - 1e-6 && dg.x[i] <= tv.x1 + 1e-6);
      const idx = dg.x.map((_, i) => i).filter(dentro);
      const iM = idx.reduce((a, i) => dg.Mmax[i] > dg.Mmax[a] ? i : a, idx[0]);
      const im = idx.reduce((a, i) => dg.Mmin[i] < dg.Mmin[a] ? i : a, idx[0]);
      const T = (x, y, t) => { const e = s("text", { x: Math.min(Math.max(x, 4), 92), y, "font-size": 2.4, fill: "currentColor", "text-anchor": "middle" }); e.textContent = t; return e; };
      if (dg.Mmax[iM] > 0) hijos.push(T(dg.x[iM] * sx, y0 + dg.Mmax[iM] * sy + 3, `+${f0(dg.Mmax[iM])}`));
      if (dg.Mmin[im] < 0) hijos.push(T(dg.x[im] * sx, y0 + dg.Mmin[im] * sy - 1, f0(dg.Mmin[im])));
    }
    for (const e of hijos) if (!e.getAttribute("style")) e.setAttribute("pointer-events", "none");   // solo los apoyos y la franja reciben clics
    svg.replaceChildren(...hijos);
  }
  $("#cos-apoyos-estado").textContent = c.apoyos_editados ? "apoyos cambiados a mano en esta costanera" : "apoyos de Revit";
  $("#cos-apoyos-estado").className = c.apoyos_editados ? "nocumple" : "tenue";
  $("#cos-det-tramos").replaceChildren(
    h("thead", {}, h("tr", {}, ...["Tramo", "Desde (m)", "Hasta (m)", "Luz (m)", "Tensores", "Lr (kgf/m²)", "Área viento (m²)", "GCp +", "GCp − por zona"].map(t => h("th", {}, t)))),
    h("tbody", {}, c.tramos.map((t, i) => h("tr", { class: t.verificado ? "sel" : "" }, h("td", {}, `${i + 1} · ${t.tipo}` + (t.manda ? " · manda" : t.verificado ? " · verificado (mayor luz)" : "")), h("td", {}, f2(t.x0)), h("td", {}, f2(t.x1)), h("td", {}, f2(t.luz)),
      h("td", {}, t.tipo === "tramo" ? (["ninguno", "1 (L/2)", "2 (L/3)"][t.tensores] || String(t.tensores)) : "—"), h("td", {}, f0(t.Lr_kgf_m2)), h("td", {}, f2(t.area)),
      h("td", {}, f2(t.GCp_pos)), h("td", {}, Object.entries(t.GCp_neg || {}).map(([z, g]) => `zona ${z}: ${f2(g)}`).join(" · "))))));
  $("#cos-det-ver").replaceChildren(
    h("thead", {}, h("tr", {}, ...["Verificación", "Demanda", "Capacidad", "Razón", "Combinación", "x (m)", "Notas"].map(t => h("th", {}, t)))),
    h("tbody", {}, c.verificaciones.map(v => h("tr", {}, h("td", {}, v.verificacion), h("td", {}, v.demanda), h("td", {}, v.capacidad),
      h("td", { class: v.razon > 1 ? "nocumple" : "cumple" }, f2(v.razon)), h("td", {}, v.combo), h("td", {}, f2(v.x)), h("td", {}, (v.notas || []).join("; "))))));
}


// ---- iterar la sección de las costaneras elegidas
cos.iter = [];
async function cosIterar(candidatos) {
  if (!cos.nombre) throw new Error("Primero sube las costaneras desde Revit");
  if (!cos.ids.size) throw new Error("Elige en la planta las costaneras que quieres verificar");
  const tipo = $("#cos-it-tipo").value, nombre = cos.nombre;
  const r = await conAvance("cosit", P(`/costaneras/${encodeURIComponent(nombre)}/avance`), $("#btn-cos-buscar"),
    () => api("POST", P(`/costaneras/${encodeURIComponent(nombre)}/iterar`),
      { parametros: cosParametros(), candidatos, tipos: tipo ? [tipo] : [] }));
  const nuevos = new Map(cos.iter.map(x => [x.perfil + "|" + x.tipo, x]));
  for (const x of r) nuevos.set(x.perfil + "|" + tipo, { ...x, tipo });
  cos.iter = [...nuevos.values()].sort((a, b) => (a.peso_kgf_m ?? 1e9) - (b.peso_kgf_m ?? 1e9));
  cosIterTabla();
}

function cosIterTipos() {
  const tipos = [...new Set((cos.datos?.costaneras || []).filter(c => cos.ids.has(String(c.id))).map(c => c.tipo || ""))];
  const sel = $("#cos-it-tipo"), antes = sel.value;
  sel.replaceChildren(h("option", { value: "" }, "todos los tipos de las elegidas"), ...tipos.map(t => h("option", { value: t }, t || "—")));
  if (tipos.includes(antes)) sel.value = antes;
}

function cosIterTabla() {
  const f2 = x => x == null ? "—" : Number(x).toFixed(2);
  const ids = [...cos.ids].slice(0, 10);
  const liviano = cos.iter.find(x => x.cumple);
  const cab = ["Perfil", "Tipo", "Peso (kgf/m)", "FU máx.", "Manda", ...ids.map(i => `FU ${i}`), ""];
  $("#cos-it-tabla").replaceChildren(
    h("thead", {}, h("tr", {}, ...cab.map(t => h("th", {}, t)))),
    h("tbody", {}, cos.iter.map(x => x.error ? h("tr", {}, h("td", {}, x.perfil), h("td", { class: "nocumple", colspan: cab.length - 1 }, x.error)) :
      h("tr", { class: x === liviano ? "sel" : "" },
        h("td", {}, x.perfil + (x === liviano ? " · el más liviano que cumple" : "")), h("td", {}, x.tipo || "todos"),
        h("td", {}, f2(x.peso_kgf_m)),
        h("td", { class: x.FU_max > 1 ? "nocumple" : "cumple" }, f2(x.FU_max)),
        h("td", {}, x.peor != null ? `${x.peor} · ${x.manda?.combo || ""}` : "—"),
        ...ids.map(i => { const v = x.FU?.[i]; return h("td", { class: v == null ? "" : v > 1 ? "nocumple" : "cumple" }, f2(v)); }),
        h("td", {}, h("button", { class: "sec", onclick: () => intentar(() => cosAplicarPerfil(x)) }, "Aplicar"))))));
}

async function cosAplicarPerfil(x) {
  const tipos = x.tipo ? [x.tipo] : [...new Set((cos.datos?.costaneras || []).filter(c => cos.ids.has(String(c.id))).map(c => c.tipo || ""))];
  $$("[data-perfil]").forEach(el => { if (tipos.includes(el.dataset.perfil)) el.value = x.texto || x.perfil; });
  await cosVerificar();
  toast(`Perfil ${x.perfil} aplicado`);
}

$("#btn-cos-probar").addEventListener("click", () => intentar(() => {
  const v = $("#cos-it-perfil").value.trim();
  if (!v) throw new Error("Escribe el perfil a probar, por ejemplo CA 200x50x15x3");
  return cosIterar([v]);
}));
$("#btn-cos-buscar").addEventListener("click", () => intentar(() => cosIterar([])));
$$('input[name="cos-modo"]').forEach(el => el.addEventListener("change", () => { cos.modo = el.value; cosPlanta(); }));
$("#btn-cos-apoyo-agregar").addEventListener("click", () => intentar(() => {
  const c = cos.res?.costaneras.find(x => x.id === cos.sel), v = $("#cos-apoyo-x").value;
  if (!c) throw new Error("Elige una costanera verificada");
  if (v === "") throw new Error("Escribe la posición x del apoyo (m, desde el inicio de la costanera)");
  return cosEditarApoyo(c, "agregar", Number(v));
}));
$("#btn-cos-apoyo-revit").addEventListener("click", () => intentar(() => {
  const c = cos.res?.costaneras.find(x => x.id === cos.sel);
  if (!c) throw new Error("Elige una costanera verificada");
  return cosEditarApoyo(c, "revit");
}));
$("#btn-cos-it-limpiar").addEventListener("click", () => { cos.iter = []; cosIterTabla(); });
fetch("/api/costaneras/catalogo").then(r => r.json()).then(l => {
  $("#cos-it-catalogo").replaceChildren(...l.map(c => h("option", { value: c.perfil }, `${c.peso_kgf_m.toFixed(2)} kgf/m`)));
}).catch(() => {});

$("#sel-costaneras").addEventListener("change", ev => ev.target.value && intentar(() => abrirCostaneras(ev.target.value)));
$("#btn-costaneras").addEventListener("click", () => intentar(cosVerificar));
$("#btn-cos-limpiar").addEventListener("click", () => { cos.ids.clear(); cosElegidas(); cosPlanta(); });
$("#btn-borrar-costaneras").addEventListener("click", () => intentar(async () => {
  if (!cos.nombre || !confirm(`¿Eliminar ${cos.nombre} de este proyecto?`)) return;
  await api("DELETE", P(`/costaneras/${encodeURIComponent(cos.nombre)}`));
  cos.nombre = null;
  await cargarCostaneras();
}));
$("#inp-costaneras").addEventListener("change", ev => intentar(async () => {
  const f = ev.target.files[0]; if (!f) return;
  const fd = new FormData(); fd.append("archivo", f);
  const r = await api("POST", P("/costaneras"), fd);
  ev.target.value = "";
  await cargarCostaneras(r.nombre);
}));
$$("[data-cos]").forEach(el => { el.dataset.defecto = el.value; });

// ------------------------------------------------------------------ Memoria de cálculo (pestaña 9)
const mc = { cfg: null, opciones: null, ejes: new Set(), techos: new Set(), modelos3d: new Set(), sinFundacion: new Set() };

async function cargarMemoria() {
  if (!estado.proyecto) return;
  const c = await api("GET", P("/memoria"));
  mc.cfg = c;
  const g = c.guardadas || {};
  mc.opciones = JSON.parse(JSON.stringify(c.defecto));
  for (const [k, v] of Object.entries((g.opciones || {}).capitulos || {})) Object.assign(mc.opciones.capitulos[k] || {}, v);
  mc.opciones.datos = { ...(g.opciones || {}).datos };
  // formato nuevo (con modelos 3D): la selección guardada se respeta tal cual, también vacía
  const nuevo = Array.isArray(g.modelos3d);
  mc.ejes = new Set(nuevo || g.ejes?.length ? (g.ejes || []) : c.ejes.filter(e => e.analizado).map(e => e.nombre));
  mc.techos = new Set(nuevo || g.techos?.length ? (g.techos || []) : c.techos.filter(t => t.verificado).map(t => t.nombre));
  // memoria guardada antes de existir los modelos 3D: se agregan los analizados
  const m3dDisp = (c.modelos3d || []).filter(m => m.analizado).map(m => m.nombre);
  mc.modelos3d = new Set(Array.isArray(g.modelos3d) ? g.modelos3d.filter(n => m3dDisp.includes(n)) : m3dDisp);
  mc.sinFundacion = new Set(g.sin_fundacion || []);
  $("#mc-alcance").value = (g.opciones || {}).alcance || "";
  $("#mc-final").checked = !!(g.opciones || {}).final;
  $("#mc-obs").value = (g.opciones || {}).observaciones_extra || "";
  $$("[data-mc]").forEach(el => {
    const v = mc.opciones.datos[el.dataset.mc];
    el.value = v != null ? String(v) : (el.dataset.mc === "version" ? "1" : el.dataset.mc === "resumida" ? "true" : el.dataset.mc === "fecha" ? new Date().toISOString().slice(0, 10) : "");
  });
  if (!$('[data-mc="proyecto"]').value) $('[data-mc="proyecto"]').placeholder = c.proyecto;
  if (!$('[data-mc="version"]').value) $('[data-mc="version"]').value = "1";
  mc.revisiones = JSON.parse(JSON.stringify((g.opciones || {}).revisiones || REV_DEFECTO));
  mc.imagenes = {};
  for (const im of (g.opciones || {}).imagenes || []) mc.imagenes[im.id] = { incluir: im.incluir !== false, leyenda: im.leyenda, capitulo: im.capitulo };
  mcOpcionesCap($("#mc-img-cap"), "antecedentes");
  mcRevisiones();
  await cargarEmpresa();
  mcFuentes();
  mcCapitulos();
  await mcCargarImagenes();
  intentar(mcFinalLista);
}

function mcFuentes() {
  const c = mc.cfg, fecha = x => x ? x.slice(0, 16).replace("T", " ") : "";
  const cambio = () => { mcFuentes(); mcCapitulos(); mcImagenes(); };
  // fila de una modelación: casilla principal y, si tiene fundación, casilla «con su fundación»
  const item = (set, nombre, ok, texto, conFun = false, titulo = nombre) => {
    const dentro = set.has(nombre) && ok;
    return h("div", { class: "mc-item-fila" + (dentro ? " dentro" : "") },
      h("label", { class: "mc-item" + (ok ? "" : " tenue") },
        h("input", { type: "checkbox", checked: dentro, disabled: !ok, onchange: ev => { ev.target.checked ? set.add(nombre) : set.delete(nombre); cambio(); } }),
        ` ${titulo} `, h("span", { class: "tenue" }, texto)),
      conFun ? h("label", { class: "mc-item-fun" + (dentro ? "" : " tenue") },
        h("input", { type: "checkbox", checked: dentro && !mc.sinFundacion.has(nombre), disabled: !dentro,
          onchange: ev => { ev.target.checked ? mc.sinFundacion.delete(nombre) : mc.sinFundacion.add(nombre); cambio(); } }),
        " con su fundación") : null);
  };
  const m3 = c.modelos3d || [];
  $("#mc-modelos3d").replaceChildren(...(m3.length ? m3.map(m => item(mc.modelos3d, m.nombre, m.analizado,
    m.analizado ? `· analizado ${fecha(m.fecha)} · ${m.elementos} elementos de acero` +
      (m.razon_max != null ? ` (razón máx. ${m.razon_max.toFixed(2)})` : "") +
      (m.fundacion ? ` · ${m.n_fundaciones} fundación(es) analizada(s)` : " · sin fundación analizada (pestaña 7)")
      : "· sin análisis (pestaña 6, modo 3D)", m.analizado && m.fundacion, m.titulo || m.nombre))
    : [h("span", { class: "tenue" }, "No hay modelos 3D: expórtalos desde Revit con «Modelo 3D a análisis».")]));
  $("#mc-ejes").replaceChildren(...(c.ejes.length ? c.ejes.map(e => item(mc.ejes, e.nombre, e.analizado,
    e.analizado ? `· analizado ${fecha(e.fecha)}${e.vigente ? "" : " (versión anterior: vuelve a analizar)"}${e.fundacion ? " · con fundación" : " · sin fundación"}` : "· sin análisis (pestaña 6)",
    e.analizado && e.fundacion))
    : [h("span", { class: "tenue" }, "No hay ejes: expórtalos desde Revit con «Eje a análisis».")]));
  $("#mc-techos").replaceChildren(...(c.techos.length ? c.techos.map(t => item(mc.techos, t.nombre, t.verificado,
    t.verificado ? `· ${t.n} costanera(s) verificada(s) ${fecha(t.fecha)}` : "· sin verificar (pestaña 8)"))
    : [h("span", { class: "tenue" }, "No hay techos: expórtalos desde Revit con «Costaneras a análisis».")]));
  const nFun = [...mc.cfg.ejes.filter(e => mc.ejes.has(e.nombre) && e.fundacion), ...m3.filter(m => mc.modelos3d.has(m.nombre) && m.fundacion)]
    .filter(x => !mc.sinFundacion.has(x.nombre)).length;
  $("#mc-resumen-mod").textContent = `En la memoria: ${mc.modelos3d.size} modelo(s) 3D, ${mc.ejes.size} eje(s), ${mc.techos.size} techo(s); ` +
    `${nFun} con su fundación.`;
}
function mcTodas(agregar) {
  const c = mc.cfg;
  for (const [set, lista, ok] of [[mc.modelos3d, c.modelos3d || [], x => x.analizado], [mc.ejes, c.ejes, x => x.analizado],
    [mc.techos, c.techos, x => x.verificado]]) {
    set.clear();
    if (agregar) lista.filter(ok).forEach(x => set.add(x.nombre));
  }
  if (agregar) mc.sinFundacion.clear();
  mcFuentes(); mcCapitulos(); mcImagenes();
}
$("#btn-mc-mod-todas").addEventListener("click", () => mcTodas(true));
$("#btn-mc-mod-ninguna").addEventListener("click", () => mcTodas(false));

// capítulos con su número (solo los que entran) y sus detalles
function mcCapitulos() {
  const caps = mc.opciones.capitulos;
  const hayFun = [...mc.cfg.ejes.filter(e => mc.ejes.has(e.nombre) && e.fundacion),
    ...(mc.cfg.modelos3d || []).filter(m => mc.modelos3d.has(m.nombre) && m.fundacion)].some(x => !mc.sinFundacion.has(x.nombre));
  const hayEjes = mc.ejes.size > 0, hay3d = mc.modelos3d.size > 0, hayTechos = mc.techos.size > 0, hayEst = hayEjes || hay3d;
  const aplica = k => ({ acero: hayEst, madera: hayEjes, deformaciones: hayEst, modelo: hayEst, fundacion: hayFun, costaneras: hayTechos })[k] ?? true;
  let n = 0;
  $("#mc-capitulos").replaceChildren(...mc.cfg.capitulos.map(cap => {
    const o = caps[cap.clave], entra = o.incluir && aplica(cap.clave);
    if (entra && cap.clave !== "firma") n++;
    const fila = h("div", { class: "mc-cap" + (entra ? "" : " mc-fuera") },
      h("label", { class: "mc-cap-tit" }, h("input", { type: "checkbox", checked: o.incluir,
        onchange: ev => { o.incluir = ev.target.checked; mcCapitulos(); } }),
        ` ${entra && cap.clave !== "firma" ? n + ". " : ""}${cap.titulo}`,
        aplica(cap.clave) ? "" : h("span", { class: "tenue" }, cap.clave === "fundacion" ? " — ninguna modelación elegida tiene su fundación (pestaña 7)" :
          cap.clave === "costaneras" ? " — no hay techos elegidos" : cap.clave === "madera" ? " — no hay ejes elegidos" : " — no hay ejes ni modelos 3D elegidos")),
      cap.detalles.length ? h("div", { class: "mc-det" }, ...cap.detalles.map(d => h("label", {},
        h("input", { type: "checkbox", checked: o[d.clave] !== false, disabled: !o.incluir, onchange: ev => { o[d.clave] = ev.target.checked; } }),
        ` ${d.titulo}`))) : null);
    return fila;
  }));
  $("#mc-estado").textContent = `${n} capítulo(s) · ${mc.modelos3d.size} modelo(s) 3D · ${mc.ejes.size} eje(s) · ${mc.techos.size} techo(s)`;
  mcEstadoImagenes();
  if ($("#mc-final")?.checked) intentar(mcFinalLista);
}

function mcPedido() {
  const datos = {};
  $$("[data-mc]").forEach(el => { const v = el.value.trim(); if (v !== "") datos[el.dataset.mc] = v === "true" ? true : v === "false" ? false : v; });
  return { ejes: [...mc.ejes], techos: [...mc.techos], modelos3d: [...mc.modelos3d], sin_fundacion: [...mc.sinFundacion],
    opciones: { capitulos: mc.opciones.capitulos, datos, alcance: $("#mc-alcance").value.trim(), observaciones_extra: $("#mc-obs").value,
      final: $("#mc-final").checked,
      revisiones: (mc.revisiones || []).filter(r => Object.values(r).some(v => String(v || "").trim())),
      imagenes: mcImagenesVisibles().filter(d => mc.imagenes[d.id]?.incluir).map(d => ({ id: d.id, incluir: true,
        leyenda: mc.imagenes[d.id].leyenda ?? d.leyenda, capitulo: mc.imagenes[d.id].capitulo || d.capitulo })) } };
}



// ---- imágenes de la memoria
async function mcCargarImagenes() {
  mc.disponibles = await api("GET", P("/memoria/imagenes"));
  mcImagenes();
}
function mcOpcionesCap(sel, valor) {
  sel.replaceChildren(...mc.cfg.capitulos.filter(c => c.clave !== "firma").map(c => h("option", { value: c.clave }, c.titulo)));
  sel.value = valor || "antecedentes";
}
function mcImagenes() {
  const caja = $("#mc-imagenes");
  const lista = mcImagenesVisibles();
  if (!lista.length) { caja.replaceChildren(h("span", { class: "tenue" }, "No hay imágenes de las modelaciones elegidas: analiza un eje o un modelo 3D, verifica costaneras o sube una imagen.")); mcEstadoImagenes(); return; }
  const origen = { app: "dibujada por la app", revit: "exportada de Revit", usuario: "subida" };
  caja.replaceChildren(...lista.map(im => {
    const o = mc.imagenes[im.id] || (mc.imagenes[im.id] = { incluir: false, leyenda: im.leyenda, capitulo: im.capitulo });
    const sel = h("select", { onchange: ev => { o.capitulo = ev.target.value; } });
    mcOpcionesCap(sel, o.capitulo);
    const url = P(`/memoria/imagen?id=${encodeURIComponent(im.id)}`);
    return h("div", { class: "mc-img-card" + (o.incluir ? " elegida" : "") },
      h("label", { class: "mc-img-tit" }, h("input", { type: "checkbox", checked: o.incluir,
        onchange: ev => { o.incluir = ev.target.checked; ev.target.closest(".mc-img-card").classList.toggle("elegida", o.incluir); mcEstadoImagenes(); } }),
        ` ${im.titulo}`),
      h("a", { href: url, target: "_blank", title: "Ver en tamaño completo" }, h("img", { src: url, loading: "lazy", alt: im.titulo })),
      h("div", { class: "tenue" }, origen[im.origen] || ""),
      h("input", { value: o.leyenda || "", placeholder: "Leyenda", oninput: ev => { o.leyenda = ev.target.value; } }),
      h("div", { class: "fila-sap" }, h("span", { class: "tenue" }, "Capítulo"), sel,
        im.origen === "usuario" ? h("button", { class: "sec", title: "Eliminar esta imagen", onclick: () => intentar(async () => {
          if (!confirm("¿Eliminar esta imagen?")) return;
          await api("DELETE", P(`/memoria/imagenes/${encodeURIComponent(im.fuente)}`)); delete mc.imagenes[im.id]; await mcCargarImagenes();
        }) }, "✕") : null));
  }));
  mcEstadoImagenes();
}
// solo las imágenes de los ejes y techos elegidos (y las subidas)
function mcImagenesVisibles() {
  return (mc.disponibles || []).filter(d => d.origen === "usuario" || mc.techos.has(d.fuente) ||
    ((mc.ejes.has(d.fuente) || mc.modelos3d.has(d.fuente)) && !(d.capitulo === "fundacion" && mc.sinFundacion.has(d.fuente))));
}
function mcEstadoImagenes() {
  const n = mcImagenesVisibles().filter(d => mc.imagenes?.[d.id]?.incluir).length;
  const t = $("#mc-estado").textContent.replace(/ · \d+ imagen\(es\)$/, "");
  $("#mc-estado").textContent = `${t} · ${n} imagen(es)`;
}
$("#inp-mc-img").addEventListener("change", ev => intentar(async () => {
  const f = ev.target.files[0]; if (!f) return;
  const fd = new FormData(); fd.append("archivo", f); fd.append("titulo", $("#mc-img-titulo").value.trim()); fd.append("capitulo", $("#mc-img-cap").value);
  const r = await api("POST", P("/memoria/imagenes"), fd);
  ev.target.value = ""; $("#mc-img-titulo").value = "";
  mc.imagenes[r.id] = { incluir: true, leyenda: null, capitulo: null };
  await mcCargarImagenes();
  const d = mc.disponibles.find(x => x.id === r.id); if (d) Object.assign(mc.imagenes[r.id], { leyenda: d.leyenda, capitulo: d.capitulo });
  mcImagenes(); toast("Imagen subida y elegida");
}));
$("#btn-mc-img-todas").addEventListener("click", () => { for (const d of mcImagenesVisibles()) (mc.imagenes[d.id] ||= { leyenda: d.leyenda, capitulo: d.capitulo }).incluir = true; mcImagenes(); });
$("#btn-mc-img-ninguna").addEventListener("click", () => { for (const o of Object.values(mc.imagenes || {})) o.incluir = false; mcImagenes(); });


// ---- versión final: lista de lo que se omite (y aviso de verificaciones que no cumplen)
async function mcFinalLista() {
  const caja = $("#mc-final-lista");
  if (!$("#mc-final").checked) { caja.classList.add("oculto"); return; }
  caja.classList.remove("oculto");
  caja.replaceChildren(h("span", { class: "tenue" }, "Revisando las observaciones…"));
  const p = mcPedido();
  const obs = await api("POST", P("/memoria/observaciones"), p);
  if (!obs.length) { caja.replaceChildren(h("span", { class: "cumple" }, "No hay observaciones pendientes: la memoria queda lista para emitir.")); return; }
  const graves = obs.filter(o => o.no_cumple);
  caja.replaceChildren(
    graves.length ? h("div", { class: "nocumple" }, `Atención: ${graves.length} de estas observaciones son verificaciones que no cumplen. La versión final no las menciona, pero el resultado no cambia: resuélvelas antes de emitir.`) : null,
    h("div", { class: "tenue" }, `Se omitirán ${obs.length} observación(es):`),
    h("ul", {}, obs.map(o => h("li", { class: o.no_cumple ? "nocumple" : "tenue" }, h("strong", {}, o.titulo + ". "), o.texto))));
}
$("#mc-final").addEventListener("change", () => intentar(mcFinalLista));

// ---- empresa (logo y firma) y tabla de revisiones de la portada
const REV_DEFECTO = [{ rev: "0", comentario: "Aprobado Cliente" }, { rev: "B", ejecutor: "Andrés V.", comentario: "A Cliente" },
  { rev: "A", comentario: "Coordinación Interna" }];
async function cargarEmpresa() {
  const e = await api("GET", "/api/empresa");
  $$("[data-emp]").forEach(el => { el.value = e[el.dataset.emp] || ""; });
  $$("[data-emp10]").forEach(el => { el.value = e[el.dataset.emp10] || ""; });
  for (const pre of ["emp", "emp10"]) for (const k of ["logo", "firma"]) {
    const img = $(`#${pre}-${k}`);
    if (!img) continue;
    if (e[k]) { img.src = `/api/empresa/${k}?t=${Date.now()}`; img.classList.remove("oculto"); $(`#${pre}-${k}-no`).classList.add("oculto"); }
    else { img.classList.add("oculto"); $(`#${pre}-${k}-no`).classList.remove("oculto"); }
  }
}
for (const pre of ["emp", "emp10"]) for (const k of ["logo", "firma"]) {
  $(`#inp-${pre}-${k}`)?.addEventListener("change", ev => intentar(async () => {
    const f = ev.target.files[0]; if (!f) return;
    const fd = new FormData(); fd.append("archivo", f);
    await api("POST", `/api/empresa/${k}`, fd); ev.target.value = "";
    await cargarEmpresa(); toast(k === "logo" ? "Logo guardado" : "Firma guardada");
  }));
}
$$("[data-emp-quitar]").forEach(b => b.addEventListener("click", () => intentar(async () => {
  await api("DELETE", `/api/empresa/${b.dataset.empQuitar}`); await cargarEmpresa();
})));
$("#btn-emp-guardar").addEventListener("click", () => intentar(async () => {
  const d = await api("GET", "/api/empresa");
  $$("[data-emp]").forEach(el => { d[el.dataset.emp] = el.value.trim(); });
  await api("PUT", "/api/empresa", d); await cargarEmpresa(); toast("Datos de la empresa guardados");
}));
$("#btn-emp10-guardar")?.addEventListener("click", () => intentar(async () => {
  const d = await api("GET", "/api/empresa");
  $$("[data-emp10]").forEach(el => { d[el.dataset.emp10] = el.value.trim(); });
  await api("PUT", "/api/empresa", d); await cargarEmpresa(); toast("Datos de la empresa guardados");
}));

function mcRevisiones() {
  const campos = [["rev", "Rev.", 50], ["ejecutor", "Ejecutor", 110], ["fecha_ejecutor", "Fecha", 95], ["revisor", "Revisor", 110],
    ["fecha_revisor", "Fecha", 95], ["aprobador", "Aprobador", 110], ["fecha_aprobador", "Fecha", 95], ["comentario", "Comentario", 150]];
  $("#mc-revisiones").replaceChildren(
    h("thead", {}, h("tr", {}, ...campos.map(c => h("th", {}, c[1])), h("th", {}, ""))),
    h("tbody", {}, mc.revisiones.map((r, i) => h("tr", {}, ...campos.map(([k, , w]) => h("td", {},
      h("input", { value: r[k] || "", style: `width:${w}px`, oninput: ev => { r[k] = ev.target.value; } }))),
      h("td", {}, h("button", { class: "sec", title: "Quitar esta revisión", onclick: () => { mc.revisiones.splice(i, 1); mcRevisiones(); } }, "✕"))))));
}
$("#btn-mc-rev-agregar").addEventListener("click", () => { mc.revisiones.unshift({ rev: "", comentario: "" }); mcRevisiones(); });

$$("[data-mc-preset]").forEach(b => b.addEventListener("click", () => {
  const pr = mc.cfg.presets[b.dataset.mcPreset] || {};
  for (const [k, o] of Object.entries(mc.opciones.capitulos)) o.incluir = pr[k] ?? true;
  if (pr.costaneras) mc.cfg.techos.filter(t => t.verificado).forEach(t => mc.techos.add(t.nombre));
  if (pr.costaneras === false) mc.techos.clear();
  if (b.dataset.mcPreset === "costaneras") { mc.ejes.clear(); mc.modelos3d.clear(); }
  else if (!mc.ejes.size && !mc.modelos3d.size) {
    mc.cfg.ejes.filter(e => e.analizado).forEach(e => mc.ejes.add(e.nombre));
    (mc.cfg.modelos3d || []).filter(m => m.analizado).forEach(m => mc.modelos3d.add(m.nombre));
  }
  if (pr.fundacion) mc.sinFundacion.clear();
  mcFuentes(); mcCapitulos(); mcImagenes();
  toast(`Configuración: ${b.textContent}`);
}));
$("#btn-mc-todo").addEventListener("click", () => {
  for (const o of Object.values(mc.opciones.capitulos)) for (const k of Object.keys(o)) o[k] = true;
  mcCapitulos();
});
$("#btn-mc-guardar").addEventListener("click", () => intentar(async () => { await api("PUT", P("/memoria"), mcPedido()); toast("Opciones de la memoria guardadas"); }));
$("#btn-mc-generar").addEventListener("click", () => intentar(async () => {
  const b = $("#btn-mc-generar"); b.disabled = true; $("#mc-estado").textContent = "Generando la memoria…";
  try {
    const r = await fetch(P("/memoria/word"), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(mcPedido()) });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `el servidor respondió ${r.status}`);
    const nombre = (r.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/)?.[1] || "memoria.docx";
    const a = h("a", { href: URL.createObjectURL(await r.blob()), download: nombre });
    document.body.append(a); a.click(); a.remove();
    toast(`Memoria generada: ${nombre}`);
  } finally { b.disabled = false; mcCapitulos(); }
}));

// ------------------------------------------------------------------ inicio
fetch("/salud").then(r => r.json()).then(v => {
  if (!v.dwg) $("#nota-dwg").textContent = "Este servidor aún no tiene el convertidor de DWG: por ahora sube los planos como DXF " +
    "(AutoCAD: GUARDARCOMO → DXF).";
  $("#version").textContent = `v${v.version} · ${v.commit}`;
  $("#version").title = "Versión publicada (commit de GitHub)";
}).catch(() => {});

intentar(async () => {
  // abierta desde Revit: ?proyecto=<id>&tab=sap&eje=<nombre>
  const q = new URLSearchParams(location.search);
  if (q.get("eje")) sap.nombre = sap.auto = q.get("eje");
  if (q.get("techo")) cos.nombre = q.get("techo");
  if (q.get("modelo3d")) { m3d.nombre = q.get("modelo3d"); m3dModo(true); }
  if (q.get("fundrevit")) { fun3.geo = q.get("fundrevit"); funOrigen(true); }
  await cargarProyectos(q.get("proyecto") || undefined);
  let tab = q.get("tab");
  if (!tab) try { tab = localStorage.getItem("c2r-tab"); } catch {}
  if (tab === "lineamientos") tab = "planos";                        // pestaña retirada
  if (tab && $(`#tab-${tab}`)) irA(tab);
  if (q.toString()) history.replaceState(null, "", location.pathname);
});

$$('input[name="sap-modo"]').forEach(el => el.addEventListener("change", () => { sap.modo = el.value; if (sap.vista) sapDibujar(); }));

// acceso para pruebas automáticas del navegador (sin efecto en el uso normal)
window.c2r = { m3d, m3dApoyo, m3dUnion, m3dExtremosVigas };

// ------------------------------------------------------------------ ejes de referencia en los dibujos 2D
// (plantas: X a la derecha, Y hacia arriba; elevaciones de un eje: x a lo largo del eje, Z hacia arriba)
const EJES_2D = {
  "svg-plano": ["X", "Y"], "svg-resultado": ["X", "Y"], "est-planta": ["X", "Y"], "fun-planta": ["X", "Y"], "cos-planta": ["X", "Y"],
  "est-elevacion": ["x eje", "Z"], "sap-lienzo": ["x eje", "Z"], "visor-lienzo": ["x eje", "Z"], "fun-lienzo": ["x fundación", null],
};
const COLOR_EJE = { X: "#d0302a", Y: "#1b8e2e", Z: "#2d6cdf" };
function ejes2d(id, hor, ver) {
  const svg = document.getElementById(id);
  if (!svg || svg.parentElement.classList.contains("lienzo-ejes")) return;
  const caja = h("div", { class: "lienzo-ejes" });
  svg.replaceWith(caja);
  caja.append(svg);
  const ns = "http://www.w3.org/2000/svg";
  const e = (tag, at) => { const el = document.createElementNS(ns, tag); for (const [k, v] of Object.entries(at)) el.setAttribute(k, v); return el; };
  const ch = COLOR_EJE[hor] || "#b35a00", cv = COLOR_EJE[ver] || "#2d6cdf";
  const b = e("svg", { class: "ejes2d", viewBox: "0 0 96 64", "aria-label": `Ejes: ${hor} horizontal${ver ? `, ${ver} vertical` : ""}` });
  const flecha = (x1, y1, x2, y2, c) => {
    b.append(e("line", { x1, y1, x2, y2, stroke: c, "stroke-width": 2.5 }));
    const ang = Math.atan2(y2 - y1, x2 - x1), L = 8, A = 0.45;
    b.append(e("polygon", { fill: c, points: [[x2, y2], [x2 - L * Math.cos(ang - A), y2 - L * Math.sin(ang - A)],
      [x2 - L * Math.cos(ang + A), y2 - L * Math.sin(ang + A)]].map(p => p.join(",")).join(" ") }));
  };
  const texto = (x, y, t, c, anchor = "start") => { const el = e("text", { x, y, fill: c, "font-size": 12, "font-weight": 700, "text-anchor": anchor }); el.textContent = t; b.append(el); };
  flecha(10, 54, 52, 54, ch); texto(56, 58, hor, ch);
  if (ver) { flecha(10, 54, 10, 12, cv); texto(16, 14, ver, cv); }
  b.append(e("circle", { cx: 10, cy: 54, r: 3, fill: "#555" }));
  caja.append(b);
}
for (const [id, [hor, ver]] of Object.entries(EJES_2D)) ejes2d(id, hor, ver);


// ------------------------------------------------------------------ parámetros por comuna (sismo y viento)
// zona: NCh433 Tabla 4.1 (zonificación por comunas); v: velocidad básica NCh432 (null = no confirmada: no se cambia)
const COMUNAS = {
  "Calera de Tango (RM)": { zona: 2, v: 35,
    nota: "Zona sísmica 2 (A0 = 0,30 g), NCh433 Tabla 4.1. Viento: V = 35 m/s (NCh432, velocidad básica de la zona; " +
      "dato del calculista). Exposición y suelo: según el terreno y el informe de mecánica de suelos." },
  "Castro (Los Lagos)": { zona: 3, v: 40, nota: "Zona sísmica 3 (A0 = 0,40 g); V = 40 m/s (NCh432, 35°–42° S)." },
  "Ancud (Los Lagos)": { zona: 3, v: 40, nota: "Zona sísmica 3 (A0 = 0,40 g); V = 40 m/s (NCh432, 35°–42° S)." },
};
(() => {
  const sel = document.getElementById("sel-comuna");
  if (!sel) return;
  sel.append(...Object.keys(COMUNAS).map(n => h("option", { value: n }, n)));
  sel.addEventListener("change", () => {
    const c = COMUNAS[sel.value];
    $("#comuna-nota").textContent = c ? " " + c.nota : "";
    if (!c) return;
    const poner = (k, v) => { $$(`[data-sap="cargas.${k}"]`).forEach(el => { el.value = String(v); el.dispatchEvent(new Event("change", { bubbles: true })); }); };
    poner("zona", c.zona);
    if (c.v != null) poner("v_viento", c.v);
    toast(`${sel.value}: zona sísmica ${c.zona}` + (c.v != null ? `, V = ${c.v} m/s` : "; el viento queda como estaba (confírmalo)"));
  });
})();


// ------------------------------------------------------------------ pestaña 10: planos A1 desde un IFC de Bonsai
const pifc = { estado: null, cfg: null, tGuardar: null, tAvance: null, malla: null, mallaDe: null, visibles: null };
const PIFC_OPC = [["ejes", "Ejes con burbuja"], ["cotas", "Cotas entre ejes / de detalle"], ["niveles", "Niveles (elevaciones y cortes)"],
  ["etiquetas", "Etiquetas de elementos"], ["solo_ejes_con_pilares", "Solo ejes principales (con pilares)"],
  ["armaduras", "Armaduras (siempre en detalles)"], ["titulo", "Título y escala de la vista"]];
const PIFC_TIPO = { planta: "Planta", elevacion: "Elevación", corte: "Corte de eje", "3d": "Vista 3D", detalle_planta: "Detalle en planta",
  detalle_seccion: "Detalle en sección", bonsai: "Vista de Bonsai", armadura: "Armaduras" };

async function cargarPlanosIfc() {
  if (!estado.proyecto) return;
  pifc.estado = await api("GET", P("/ifc"));
  pifc.cfg = await api("GET", P("/ifc/config"));
  pifc.armaduras = await api("GET", P("/ifc/armaduras")).catch(() => []);
  intentar(cargarEmpresa);
  pifcPintarTodo();
  pifcSeguirAvance();
}

function pifcInfo() { return pifc.estado?.info || { niveles: [], ejes: [], zonas: [], camaras: [], detalle: [] }; }

function pifcPintarTodo() {
  const e = pifc.estado, inf = e?.info;
  $("#pifc-info").textContent = !e?.ifc ? "Sin modelo IFC: súbelo con «Subir IFC»." :
    `${e.ifc.nombre} (${(e.ifc.bytes / 1048576).toFixed(1)} MB)` + (inf ? ` · ${inf.schema} · ${inf.niveles.length} niveles · ` +
      `${new Set(inf.ejes.map(x => x.tag)).size} ejes · zonas: ${inf.zonas.map(z => z.nombre).join(", ") || "—"} · ` +
      `${inf.camaras.length} cámaras de Bonsai · ` + Object.entries(inf.elementos || {}).slice(0, 6).map(([k, v]) => `${v} ${k.replace("Ifc", "")}`).join(", ")
      : " · leyendo el modelo…");
  const rot = pifc.cfg?.rotulo || {};
  $$("[data-pifc-rot]").forEach(el => { el.value = rot[el.dataset.pifcRot] ?? ""; });
  $$("[data-pifc-rot-bool]").forEach(el => { el.checked = rot[el.dataset.pifcRotBool] !== false; });
  pifcRevisiones();
  const op = pifc.cfg?.opciones || {};
  $("#pifc-opciones").replaceChildren(...PIFC_OPC.map(([k, t]) => h("label", {},
    h("input", { type: "checkbox", checked: op[k] !== false && (op[k] || ["ejes", "cotas", "niveles", "etiquetas", "titulo"].includes(k)),
      onchange: ev => { pifc.cfg.opciones = { ...(pifc.cfg.opciones || {}), [k]: ev.target.checked }; pifcGuardar(); } }), " " + t)));
  pifcCampos();
  pifcLaminas();
  pifcDiagnostico();
  pifcPreliminar();
  const pdf = $("#lnk-pifc-pdf");
  pdf.classList.toggle("oculto", !e?.pdf);
  pdf.href = P("/ifc/planos.pdf") + `?t=${Date.now()}`;
}

function pifcRevisiones() {
  const revs = pifc.cfg.rotulo.revisiones = pifc.cfg.rotulo.revisiones || [];
  const t = $("#pifc-revisiones");
  t.replaceChildren(h("tr", {}, h("th", {}, "N.º"), h("th", {}, "Descripción"), h("th", {}, "Fecha"), h("th", {})),
    ...revs.map((r, i) => h("tr", {},
      ...["n", "descripcion", "fecha"].map(k => h("td", {}, h("input", { value: r[k] || "", style: k === "descripcion" ? "width:240px" : k === "fecha" ? "width:110px" : "width:50px",
        onchange: ev => { r[k] = ev.target.value; pifcGuardar(); } }))),
      h("td", {}, h("button", { class: "sec", onclick: () => { revs.splice(i, 1); pifcRevisiones(); pifcGuardar(); } }, "✕")))));
}

function pifcGuardar() {
  clearTimeout(pifc.tGuardar);
  pifc.tGuardar = setTimeout(() => intentar(() => api("PUT", P("/ifc/config"), pifc.cfg)), 500);
}

// --- diagnóstico del modelo según la guía de modelado IFC (niveles 1 básico, 2 recomendado, 3 completo)
const PIFC_NIVELES = { 1: "Básico", 2: "Recomendado", 3: "Completo" };
const PIFC_ICONO = { ok: "✓", aviso: "!", falta: "✕", info: "i" };
function pifcDiagnostico() {
  const caja = $("#pifc-diag"), d = pifc.estado?.info?.diagnostico;
  if (!pifc.estado?.info) { caja.replaceChildren(h("p", { class: "tenue" }, "Sube un IFC: aquí verás en qué nivel de la guía de modelado está y qué le falta.")); return; }
  if (!d || d.error) {
    caja.replaceChildren(h("p", { class: "tenue" }, d?.error ? `No se pudo revisar el modelo: ${d.error}` :
      "Este modelo se cargó antes de que existiera el diagnóstico: usa «Volver a revisar»."));
    return;
  }
  const solo = $("#pifc-diag-solo").checked;
  const sig = d.nivel < 3 ? d.nivel + 1 : null;
  const faltanSig = (d.revisiones || []).filter(r => r.nivel === sig && r.estado === "falta" && r.requerido);
  const prog = d.origen?.programas?.length ? `Hecho en ${d.origen.programas.join(" → ")}` : "";
  const cab = h("div", { class: "diag-cab" },
    h("div", { class: `diag-nivel n${d.nivel}` }, h("span", { class: "diag-num" }, String(d.nivel || 0)),
      h("div", {}, h("strong", {}, d.nivel ? `Nivel ${d.nivel} · ${d.nombre}` : "No alcanza el nivel 1"),
        h("div", { class: "tenue" }, `${d.resumen.ok} cumplen · ${d.resumen.aviso} por revisar · ${d.resumen.falta} faltan`),
        prog ? h("div", { class: "tenue" }, prog) : null)),
    sig ? h("p", { class: "diag-sig" }, `Para llegar al nivel ${sig} (${PIFC_NIVELES[sig]}) falta: `,
      ...faltanSig.flatMap((r, i) => [i ? ", " : "", h("strong", {}, `${r.punto} ${r.titulo}`)]), ".")
      : h("p", { class: "diag-sig ev-bien" }, "El modelo tiene todo lo que la app usa hoy."));
  const niveles = [1, 2, 3].map(n => {
    const rs = (d.revisiones || []).filter(r => r.nivel === n);
    const vis = solo ? rs.filter(r => r.estado === "aviso" || r.estado === "falta") : rs;
    const cnt = d.por_nivel?.[String(n)] || {};
    return h("details", { class: "diag-grupo", open: vis.length ? true : null },
      h("summary", {}, h("strong", {}, `Nivel ${n} · ${PIFC_NIVELES[n]}`),
        h("span", { class: "tenue" }, ` · ${cnt.ok || 0} ✓` + (cnt.aviso ? ` · ${cnt.aviso} por revisar` : "") + (cnt.falta ? ` · ${cnt.falta} faltan` : ""))),
      vis.length ? h("div", {}, ...vis.map(r => h("div", { class: `diag-it ${r.estado}` },
        h("span", { class: "diag-ico", title: { ok: "Cumple", aviso: "Por revisar", falta: "Falta", info: "Dato" }[r.estado] }, PIFC_ICONO[r.estado]),
        h("div", { class: "diag-txt" },
          h("div", {}, h("span", { class: "diag-punto" }, r.punto), h("strong", {}, r.titulo)),
          h("div", { class: "tenue" }, r.detalle),
          r.ejemplos?.length ? h("details", { class: "diag-ej" }, h("summary", {}, `Ver ${r.ejemplos.length === 1 ? "el elemento" : "ejemplos"}`),
            h("ul", {}, ...r.ejemplos.map(x => h("li", {}, x)))) : null))))
        : h("p", { class: "tenue" }, "Todo en orden en este nivel."));
  });
  caja.replaceChildren(cab, h("div", { class: "diag-grupos" }, ...niveles),
    h("p", { class: "tenue" }, "Los números corresponden a los puntos de la «Guía de modelado IFC». Hay puntos que no se pueden revisar en el archivo " +
      "(geometría cerrada, una pieza por elemento, posición real): revísalos a mano."));
}
$("#pifc-diag-solo")?.addEventListener("change", pifcDiagnostico);
$("#btn-pifc-diag")?.addEventListener("click", () => intentar(async () => {
  $("#pifc-diag").replaceChildren(h("p", { class: "tenue" }, "Revisando el modelo…"));
  const d = await api("POST", P("/ifc/diagnostico"));
  if (pifc.estado?.info) pifc.estado.info.diagnostico = d;
  pifcDiagnostico();
  toast(`Modelo revisado: nivel ${d.nivel} · ${d.nombre}`);
}));

// --- vista preliminar 3D y estructuras independientes detectadas
async function pifcPreliminar() {
  const inf = pifc.estado?.info, caja = $("#pifc-prev-3d");
  const ests = inf?.estructuras || [];
  const nLam = (pifc.cfg?.laminas || []).length;
  $("#pifc-est-resumen").replaceChildren(!inf ? "" : h("span", {},
    h("strong", {}, `${ests.length} estructura${ests.length === 1 ? "" : "s"} independiente${ests.length === 1 ? "" : "s"}`),
    ` · ${nLam} lámina${nLam === 1 ? "" : "s"} propuesta${nLam === 1 ? "" : "s"}` +
    (inf.camaras?.length ? ` (desde ${inf.camaras.length} cámaras de Bonsai)` : "")));
  const vis = pifc.visibles = pifc.visibles && pifc.visibles.size <= ests.length ? pifc.visibles : new Set(ests.map((_, k) => k));
  const { COLORES_EST, mostrar, leerMalla, visibilidad, encuadrar } = await import("./visor_ifc.js");
  const org = () => pifc.malla?.origen || [0, 0, 0];
  const rel = z => ({ x0: z.x0 - org()[0], x1: z.x1 - org()[0], y0: z.y0 - org()[1], y1: z.y1 - org()[1], z0: z.z0 - org()[2], z1: z.z1 - org()[2] });
  $("#pifc-est-lista").replaceChildren(...ests.map((z, k) => h("div", { class: "pifc-est", title: "Clic: acercar a esta estructura",
      onclick: ev => { if (ev.target.tagName !== "INPUT") encuadrar(rel(z)); } },
    h("input", { type: "checkbox", checked: vis.has(k), title: "Mostrar u ocultar",
      onchange: ev => { ev.target.checked ? vis.add(k) : vis.delete(k); visibilidad(vis); } }),
    h("span", { class: "muestra", style: `background:${COLORES_EST[k % COLORES_EST.length]}` }),
    h("div", {}, h("strong", {}, z.nombre), h("div", { class: "det" },
      `${(z.x1 - z.x0).toFixed(1)} × ${(z.y1 - z.y0).toFixed(1)} m en planta · alto ${(z.z1 - z.z0).toFixed(1)} m · ${z.n} elementos`),
      h("div", { class: "det" }, Object.entries(z.clases || {}).slice(0, 5).map(([c, n]) => `${n} ${c.replace("Ifc", "")}`).join(", "))))));
  if (!inf) { pifc.malla = null; return; }
  const clave = `${estado.proyecto}|${pifc.estado.ifc?.nombre}|${pifc.estado.ifc?.bytes}|${ests.length}`;
  if (pifc.mallaDe === clave) return;
  caja.replaceChildren(h("p", { class: "tenue" }, "Cargando la vista preliminar…"));
  const r = await fetch(P("/ifc/malla"));
  if (!r.ok) { caja.replaceChildren(h("p", { class: "tenue" }, "La vista preliminar aún no está lista.")); return; }
  pifc.malla = leerMalla(await r.arrayBuffer());
  pifc.mallaDe = clave;
  mostrar(caja, pifc.malla, inf.estructura_de || {}, vis);
}
$("#btn-pifc-prev-3d")?.addEventListener("click", () => import("./visor_ifc.js").then(m => m.encuadrar(null, "3d")));
$("#btn-pifc-prev-planta")?.addEventListener("click", () => import("./visor_ifc.js").then(m => m.encuadrar(null, "planta")));

// --- campos del formulario «Agregar vista» según el tipo
function pifcCampos() {
  const inf = pifcInfo();
  const opBonsai = $('#pifc-n-tipo option[value="bonsai"]');
  if (opBonsai) {
    opBonsai.hidden = !(inf.camaras || []).length;
    if (opBonsai.hidden && $("#pifc-n-tipo").value === "bonsai") $("#pifc-n-tipo").value = "planta";
  }
  const tipo = $("#pifc-n-tipo").value;
  const sel = (id, txt, ops) => h("label", {}, txt, h("select", { id }, ...ops.map(([v, t]) => h("option", { value: v }, t))));
  const inp = (id, txt, ph) => h("label", {}, txt, h("input", { id, placeholder: ph || "" }));
  const zonas = inf.zonas.map(z => [z.nombre, z.nombre]);
  const c = [];
  if (["planta", "elevacion", "corte", "3d"].includes(tipo)) c.push(sel("pifc-n-zona", "Zona / módulo", zonas.length ? zonas : [["", "todo"]]));
  if (tipo === "planta") {
    c.push(sel("pifc-n-nivel", "Nivel", inf.niveles.map(n => [n.nombre, `${n.nombre} (${n.z >= 0 ? "+" : ""}${n.z.toFixed(2)})`])));
    c.push(inp("pifc-n-corte", "Altura del corte sobre el nivel (m)", "1.0"));
  }
  if (tipo === "elevacion") c.push(sel("pifc-n-dir", "Mirando hacia", [["S", "el norte (elevación sur)"], ["N", "el sur (elevación norte)"], ["E", "el oeste (elevación este)"], ["O", "el este (elevación oeste)"]]));
  if (tipo === "corte") {
    const tags = [...new Set(inf.ejes.map(x => x.tag))];
    c.push(sel("pifc-n-eje", "Eje", tags.map(t => [t, t])));
    c.push(sel("pifc-n-sentido", "Sentido", [["+", "normal"], ["-", "invertido"]]));
    c.push(inp("pifc-n-prof", "Profundidad visible (m)", "3.0"));
  }
  if (tipo === "3d") c.push(sel("pifc-n-dir", "Desde", [["SO", "suroeste"], ["SE", "sureste"], ["NE", "noreste"], ["NO", "noroeste"]]));
  if (tipo.startsWith("detalle")) {
    c.push(sel("pifc-n-elem", "Elemento", (inf.detalle || []).map(d => [d.guid,
      `${d.zona ? d.zona + " · " : ""}${d.clase.replace("Ifc", "")}: ${d.nombre} (${d.medidas.map(x => x.toFixed(2)).join("×")} m)`])));
    c.push(inp("pifc-n-margen", "Margen alrededor (m)", "0.25"));
    if (tipo === "detalle_seccion") c.push(sel("pifc-n-dir", "Corte paralelo a", [["X", "X"], ["Y", "Y"]]));
  }
  if (tipo === "bonsai") c.push(sel("pifc-n-cam", "Cámara", inf.camaras.map(k => [k.nombre, `${k.nombre} (${k.escala})`])));
  if (tipo === "armadura") c.push((pifc.armaduras || []).length
    ? sel("pifc-n-arm", "Sección de fundación", pifc.armaduras.map(a => [a.fuente, a.nombre]))
    : h("p", { class: "tenue" }, "No hay fundaciones analizadas en la pestaña 7 (modelos 3D o ejes)."));
  $("#pifc-n-campos").replaceChildren(...c);
  const las = pifc.cfg?.laminas || [];
  const ls = $("#pifc-n-lamina"), ant = ls.value;
  ls.replaceChildren(...las.map((l, i) => h("option", { value: i }, `${l.numero || i + 1} · ${l.titulo || ""}`)));
  if (ant && +ant < las.length) ls.value = ant;
}
$("#pifc-n-tipo")?.addEventListener("change", pifcCampos);

function pifcNuevaVista() {
  const tipo = $("#pifc-n-tipo").value, val = id => $(`#${id}`)?.value ?? "";
  const v = { tipo };
  if (val("pifc-n-zona")) v.zona = val("pifc-n-zona");
  if (tipo === "planta") { v.nivel = val("pifc-n-nivel"); if (val("pifc-n-corte")) v.corte = +val("pifc-n-corte"); }
  if (tipo === "elevacion" || tipo === "3d" || tipo === "detalle_seccion") v.direccion = val("pifc-n-dir");
  if (tipo === "corte") { v.eje = val("pifc-n-eje"); v.sentido = val("pifc-n-sentido"); if (val("pifc-n-prof")) v.profundidad = +val("pifc-n-prof"); }
  if (tipo.startsWith("detalle")) { v.elemento = val("pifc-n-elem"); if (val("pifc-n-margen")) v.margen = +val("pifc-n-margen"); }
  if (tipo === "bonsai") v.camara = val("pifc-n-cam");
  const arm = (pifc.armaduras || []).find(a => a.fuente === val("pifc-n-arm"));
  if (tipo === "armadura") {
    if (!arm) throw new Error("No hay secciones de fundación analizadas en la pestaña 7");
    v.fuente = arm.fuente; v.elemento = arm.elemento;
  }
  if (+val("pifc-n-escala") > 0) v.escala = +val("pifc-n-escala");
  const det = (pifcInfo().detalle || []).find(d => d.guid === v.elemento);
  const dirTxt = { S: "SUR", N: "NORTE", E: "ESTE", O: "OESTE" };
  v.nombre = val("pifc-n-nombre").trim() || {
    planta: `PLANTA ${v.nivel || ""} ${v.zona || ""}`, elevacion: `ELEVACIÓN ${dirTxt[v.direccion] || ""} ${v.zona || ""}`,
    corte: `CORTE EJE ${v.eje} ${v.zona || ""}`, "3d": `VISTA 3D ${v.zona || ""}`, bonsai: v.camara,
    detalle_planta: `DETALLE ${det ? det.nombre : ""} (PLANTA)`, detalle_seccion: `DETALLE ${det ? det.nombre : ""} (SECCIÓN)`,
    armadura: `DETALLE ARMADURAS ${arm ? arm.nombre.split(" · ").pop() : ""}`,
  }[tipo].replace(/\s+/g, " ").trim().toUpperCase();
  return v;
}

async function pifcPrevia(v, titulo) {
  const caja = $("#pifc-previa");
  caja.replaceChildren("Dibujando la vista con ifcopenshell… (de 10 s a 1 min la primera vez; después queda en caché)");
  $("#pifc-previa-tit").textContent = `Vista previa: ${titulo || v.nombre}`;
  $("#pifc-previa-panel").scrollIntoView({ behavior: "smooth", block: "start" });
  const r = await fetch(P("/ifc/vista"), { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ vista: v, opciones: pifc.cfg?.opciones || {} }) });
  if (!r.ok) { const d = await r.json().catch(() => ({})); caja.replaceChildren(""); throw new Error(d.detail || `Error ${r.status}`); }
  const url = URL.createObjectURL(await r.blob());
  caja.replaceChildren(h("img", { src: url, alt: v.nombre }));
  const a = $("#lnk-pifc-previa"); a.href = url; a.classList.remove("oculto");
}
$("#btn-pifc-previa")?.addEventListener("click", () => intentar(() => pifcPrevia(pifcNuevaVista())));
$("#btn-pifc-agregar")?.addEventListener("click", () => intentar(() => {
  const las = pifc.cfg.laminas;
  if (!las.length) pifcAgregarLamina();
  const i = +($("#pifc-n-lamina").value || 0);
  (las[i].vistas = las[i].vistas || []).push(pifcNuevaVista());
  pifcLaminas(); pifcGuardar(); toast(`Vista agregada a la lámina ${las[i].numero}`);
}));

function pifcAgregarLamina() {
  const las = pifc.cfg.laminas = pifc.cfg.laminas || [];
  const pre = pifc.cfg.rotulo?.prefijo ?? "E-";
  las.push({ numero: `${pre}${101 + las.length}`, titulo: "NUEVA LÁMINA", vistas: [] });
  pifcLaminas(); pifcCampos(); pifcGuardar();
}
$("#btn-pifc-lamina")?.addEventListener("click", pifcAgregarLamina);
$("#btn-pifc-auto")?.addEventListener("click", () => intentar(async () => {
  if (!confirm("¿Reemplazar las láminas por la propuesta automática? Se pierden las vistas agregadas a mano.")) return;
  pifc.cfg = await api("DELETE", P("/ifc/config"));
  pifcPintarTodo();
}));

function pifcLaminas() {
  const las = pifc.cfg?.laminas || [], gen = new Set(pifc.estado?.laminas_generadas || []);
  const mover = (arr, i, d) => { const j = i + d; if (j < 0 || j >= arr.length) return; [arr[i], arr[j]] = [arr[j], arr[i]]; pifcLaminas(); pifcGuardar(); };
  $("#pifc-laminas").replaceChildren(...(las.length ? las.map((la, i) => {
    const hecha = gen.has(`lamina_${String(i).padStart(2, "0")}`);
    const vistas = (la.vistas = la.vistas || []).map((v, j) => {
      const opv = h("div", { class: "opv oculto" }, ...PIFC_OPC.map(([k, t]) => {
        const glob = (pifc.cfg.opciones || {})[k], val = v.opciones?.[k] ?? (glob ?? ["ejes", "cotas", "niveles", "etiquetas", "titulo"].includes(k));
        return h("label", {}, h("input", { type: "checkbox", checked: !!val,
          onchange: ev => { v.opciones = { ...(v.opciones || {}), [k]: ev.target.checked }; pifcGuardar(); } }), " " + t);
      }));
      const det = [v.zona, v.nivel, v.eje && `eje ${v.eje}`, v.direccion, v.camara && v.tipo !== "bonsai" ? v.camara : null].filter(Boolean).join(" · ");
      return h("li", {},
        h("span", {}, `${j + 1}.`), h("strong", {}, PIFC_TIPO[v.tipo] || v.tipo),
        h("input", { class: "nom", value: v.nombre || "", onchange: ev => { v.nombre = ev.target.value; pifcGuardar(); } }),
        h("span", {}, "1:"), h("input", { class: "esc", type: "number", min: 1, value: v.escala || "", placeholder: v.tipo.startsWith("detalle") ? "10" : "100",
          onchange: ev => { v.escala = +ev.target.value || undefined; pifcGuardar(); } }),
        h("span", { class: "det" }, det),
        h("button", { class: "sec", title: "Vista previa", onclick: () => intentar(() => pifcPrevia(v)) }, "👁"),
        h("button", { class: "sec", title: "Anotaciones de esta vista", onclick: () => opv.classList.toggle("oculto") }, "⚙"),
        h("button", { class: "sec", title: "Subir", onclick: () => mover(la.vistas, j, -1) }, "↑"),
        h("button", { class: "sec", title: "Bajar", onclick: () => mover(la.vistas, j, 1) }, "↓"),
        h("button", { class: "sec", title: "Quitar la vista", onclick: () => { la.vistas.splice(j, 1); pifcLaminas(); pifcGuardar(); } }, "✕"),
        opv);
    });
    const png = P(`/ifc/lamina/${i}.png`) + `?t=${Date.now()}`;
    return h("div", { class: "pifc-lamina" },
      h("div", { class: "pifc-lamina-cab" },
        h("input", { class: "num", value: la.numero || "", onchange: ev => { la.numero = ev.target.value; pifcGuardar(); pifcCampos(); } }),
        h("input", { class: "tit", value: la.titulo || "", onchange: ev => { la.titulo = ev.target.value; pifcGuardar(); pifcCampos(); } }),
        h("label", { class: "tenue" }, h("input", { type: "checkbox", checked: !!la.sin_notas, onchange: ev => { la.sin_notas = ev.target.checked; pifcGuardar(); } }), " sin notas generales"),
        h("button", { class: "sec", title: "Agregar una vista a esta lámina (planta, elevación, corte por eje, 3D, detalle, armaduras)",
          onclick: () => { pifcCampos(); $("#pifc-n-lamina").value = i; $("#pifc-agregar-panel").scrollIntoView({ behavior: "smooth", block: "center" });
            $("#pifc-n-tipo").focus(); } }, "+ Vista"),
        h("button", { class: "sec", title: "Ver la hoja a escala real, mover las vistas y cambiar sus escalas", onclick: () => pifcEditor(i) }, "✎ Editor"),
        h("button", { class: "pri", onclick: () => pifcGenerar([i]) }, "▶ Generar"),
        hecha ? h("img", { class: "pifc-mini", src: png, alt: `Lámina ${la.numero}`, onclick: () => {
          $("#pifc-previa").replaceChildren(h("img", { src: png, alt: la.numero }));
          $("#pifc-previa-tit").textContent = `Lámina ${la.numero} · ${la.titulo}`;
          const a = $("#lnk-pifc-previa"); a.href = P(`/ifc/lamina/${i}.svg`); a.classList.remove("oculto");
          $("#pifc-previa-panel").scrollIntoView({ behavior: "smooth" });
        } }) : null,
        hecha ? h("a", { class: "link", href: P(`/ifc/lamina/${i}.pdf`) }, "PDF") : null,
        h("button", { class: "sec", title: "Subir", onclick: () => mover(las, i, -1) }, "↑"),
        h("button", { class: "sec", title: "Bajar", onclick: () => mover(las, i, 1) }, "↓"),
        h("button", { class: "sec", title: "Eliminar la lámina", onclick: () => {
          if (!confirm(`¿Eliminar la lámina ${la.numero}?`)) return;
          las.splice(i, 1); pifcLaminas(); pifcCampos(); pifcGuardar(); } }, "✕")),
      h("details", { class: "pifc-notas" }, h("summary", { class: "tenue" }, `Notas de esta lámina (NOTA 1, NOTA 2…)${la.notas ? " ✓" : ""}`),
        h("textarea", { rows: 3, placeholder: "Una nota por línea. Ej.: El largo del vano se debe verificar en terreno.",
          onchange: ev => { la.notas = ev.target.value; pifcGuardar(); } }, la.notas || "")),
      h("ul", { class: "pifc-vistas" }, ...vistas),
      la.vistas.length ? null : h("p", { class: "tenue" }, "Sin vistas: agrégalas con «Agregar vista»."));
  }) : [h("p", { class: "tenue" }, pifc.estado?.ifc ? "Sin láminas: agrega una o usa la propuesta automática." : "Sube un IFC para empezar.")]));
}

async function pifcEditor(i) {
  clearTimeout(pifc.tGuardar);
  await api("PUT", P("/ifc/config"), pifc.cfg);
  const m = await import("./editor_laminas.js");
  await intentar(() => m.abrir({ i, cfg: () => pifc.cfg, info: () => pifcInfo(), armaduras: () => pifc.armaduras || [], guardar: () => api("PUT", P("/ifc/config"), pifc.cfg), api, P, h, toast,
    generar: k => pifcGenerar([k]), alCerrar: () => { pifcLaminas(); pifcCampos(); } }));
}

async function pifcGenerar(indices) {
  clearTimeout(pifc.tGuardar);
  await intentar(async () => {
    await api("PUT", P("/ifc/config"), pifc.cfg);
    await api("POST", P("/ifc/generar"), { indices });
    pifcSeguirAvance();
  });
}
$("#btn-pifc-generar")?.addEventListener("click", () => pifcGenerar(null));

function pifcSeguirAvance() {
  clearTimeout(pifc.tAvance);
  const pid = estado.proyecto;
  const paso = async () => {
    if (estado.proyecto !== pid) return;
    const e = await api("GET", P("/ifc")).catch(() => null);
    const a = e?.avance, caja = $("#pifc-avance");
    if (!a) { caja.classList.add("oculto"); return; }
    caja.classList.toggle("oculto", !!a.listo && !a.error);
    $("#pifc-avance-relleno").style.width = `${a.pct ?? 0}%`;
    $("#pifc-avance-txt").textContent = a.error ? `Error: ${a.error}` : `${a.pct ?? 0} % · ${a.etapa}`;
    if (!a.listo) {
      $("#pifc-info").textContent = `${e.ifc?.nombre || "IFC"}: ${a.etapa}`;
      pifc.tAvance = setTimeout(paso, 1500); return;
    }
    const antes = JSON.stringify([pifc.estado?.info ? 1 : 0, pifc.estado?.laminas_generadas, pifc.estado?.pdf]);
    pifc.estado = e;
    if (antes !== JSON.stringify([e.info ? 1 : 0, e.laminas_generadas, e.pdf])) {
      if (e.info) pifc.cfg = await api("GET", P("/ifc/config"));        // la propuesta depende de las estructuras
      pifcPintarTodo();
      if (a.etapa?.startsWith("Listo")) toast(a.etapa);
    }
  };
  paso();
}

$$("[data-pifc-rot-bool]").forEach(el => el.addEventListener("change", () => {
  if (!pifc.cfg) return;
  pifc.cfg.rotulo = { ...(pifc.cfg.rotulo || {}), [el.dataset.pifcRotBool]: el.checked };
  pifcGuardar();
}));
$$("[data-pifc-rot]").forEach(el => el.addEventListener("change", () => {
  if (!pifc.cfg) return;
  pifc.cfg.rotulo = { ...(pifc.cfg.rotulo || {}), [el.dataset.pifcRot]: el.value };
  pifcGuardar();
}));
$("#btn-pifc-rev")?.addEventListener("click", () => {
  if (!pifc.cfg) return;
  const revs = pifc.cfg.rotulo.revisiones = pifc.cfg.rotulo.revisiones || [];
  revs.push({ n: String(revs.length), descripcion: "", fecha: new Date().toLocaleDateString("es-CL") });
  pifcRevisiones(); pifcGuardar();
});
$("#inp-pifc")?.addEventListener("change", ev => intentar(async () => {
  const f = ev.target.files[0];
  ev.target.value = "";
  if (!f) return;
  const fd = new FormData(); fd.append("archivo", f);
  $("#pifc-info").textContent = `Subiendo ${f.name}…`;
  pifc.estado = await api("POST", P("/ifc"), fd);
  pifcPintarTodo();
  pifcSeguirAvance();
}));


// ------------------------------------------------------------------ pestaña 7: placas base y pernos de anclaje
const pb = { fuentes: [], datos: null, res: null, sel: new Set(), elegida: null, horm: {}, ref: null, activa: null, t: null,
  defecto: {}, parSec: {} };
const pbKey = f => `${f.tipo}/${encodeURIComponent(f.nombre)}`;
const pbNum = (x, d = 2) => (x == null ? "—" : Number(x).toFixed(d).replace(".", ","));

async function cargarPlacas() {
  if (!estado.proyecto) return;
  pb.fuentes = await api("GET", P("/placas"));
  const sel = $("#pb-fuente"), ant = sel.value;
  sel.replaceChildren(...(pb.fuentes.length ? pb.fuentes.map((f, i) => h("option", { value: i, disabled: !f.analizado },
    `${f.titulo}${f.analizado ? "" : " (sin analizar)"}${f.guardado ? " · con placas" : ""}`)) : [h("option", { value: "" }, "No hay modelos en la pestaña 6")]));
  const primero = pb.fuentes.findIndex(f => f.analizado);
  sel.value = ant && pb.fuentes[+ant]?.analizado ? ant : (primero >= 0 ? primero : "");
  if (sel.value !== "") await pbCargarPilares();
  else $("#pb-estado").textContent = "Analiza un modelo (3D o eje) en la pestaña 6: sus reacciones son las cargas de las placas base.";
}
$("#pb-fuente")?.addEventListener("change", () => intentar(pbCargarPilares));
$("#btn-pb-cargar")?.addEventListener("click", () => intentar(pbCargarPilares));

async function pbCargarPilares() {
  const f = pb.fuentes[+$("#pb-fuente").value];
  if (!f) return;
  $("#pb-estado").textContent = "Leyendo el modelo…";
  pb.datos = await api("GET", P(`/placas/${pbKey(f)}`));
  const d = pb.datos;
  $("#pb-estado").textContent = `${d.pilares.length} pilares con apoyo · ${d.combos} combinaciones del análisis` +
    (d.es_3d ? " (modelo 3D)" : " (eje 2D: momento en el plano del eje)");
  $("#pb-diametro").replaceChildren(h("option", { value: "auto" }, "automático"), ...d.opciones.pernos.map(x => h("option", { value: x }, x)));
  $("#pb-grado").replaceChildren(...d.opciones.grados.map(x => h("option", { value: x }, x)));
  // parámetros de cada sección (cada placa): los guardados, o los generales del último diseño, o los por defecto
  const gu = d.ajustes || d.guardado;               // los últimos valores escritos (guardado automático) o los del último diseño
  pb.defecto = { ...d.parametros_defecto, ...(gu?.parametros || {}) };
  pb.parSec = {};
  for (const sec of new Set(d.pilares.map(p => p.seccion)))
    pb.parSec[sec] = { ...pb.defecto, ...((gu?.parametros_seccion || {})[sec] || {}) };
  pb.sel = new Set(gu?.seleccion?.length ? gu.seleccion : d.pilares.map(p => p.nudo));
  pb.horm = JSON.parse(JSON.stringify(gu?.hormigon || {}));
  pb.ref = pbPorSeccion(d.pilares)[0]?.[1][0]?.nudo || null;
  pbFormDeSeccion();
  if (!d.con_fundacion) $("#pb-estado").textContent += " · sin fundaciones en la pestaña 8: el hormigón sale de los parámetros (o escríbelo en la tabla)";
  pbTablaPilares();
  pbPredim();
  pb.res = d.guardado;
  pb.elegida = null;
  pbResultados();
}

function pbHormBase(p) {
  const par = pb.parSec[p.seccion] || pb.defecto;
  return p.hormigon || { origen: "parámetros", desc: "sin fundación: parámetros", Px: par.pedestal_x || "", Py: par.pedestal_y || "", alto: par.pedestal_alto };
}

// una fila por sección de pilar (una placa por sección): el hormigón se ingresa una vez y vale para todos sus pilares
function pbSecDe(nudo) { return pb.datos?.pilares.find(p => p.nudo === nudo)?.seccion; }

function pbHormSeccion(ps) {
  // el de la fundación: el más chico de los pilares marcados (o de todos si no hay marcados), medida por medida
  const usados = ps.filter(p => pb.sel.has(p.nudo)).length ? ps.filter(p => pb.sel.has(p.nudo)) : ps;
  const hs = usados.map(pbHormBase), out = {};
  for (const k of ["Px", "Py", "alto"]) {
    const v = hs.map(x => +x[k] || 0).filter(x => x > 0);
    out[k] = v.length ? Math.min(...v) : "";
  }
  const descs = [...new Set(hs.map(x => x.desc.replace(/ F\d+$| Revit \d+.*$/, "")))];
  const distintos = new Set(hs.map(x => `${x.Px}|${x.Py}|${x.alto}`)).size > 1;
  out.desc = (descs.length === 1 ? descs[0] : descs.join(" / ")) + (distintos ? " · distinto entre pilares: se usa el más chico" : "");
  // lo ingresado por el usuario: el mismo valor en todos los pilares de la sección
  out.cambio = {};
  for (const k of ["Px", "Py", "alto"]) {
    const v = [...new Set(ps.map(p => pb.horm[p.nudo]?.[k]))];
    if (v.length === 1 && v[0] != null && v[0] !== "") out.cambio[k] = v[0];
  }
  return out;
}

function pbTablaPilares() {
  const d = pb.datos;
  const grupos = pbPorSeccion(d.pilares);
  const env = ps => {
    const m = k => Math.max(0, ...ps.filter(p => pb.sel.has(p.nudo) || !ps.some(q => pb.sel.has(q.nudo))).map(p => p.demandas[k] || 0));
    return { P_comp: m("P_comp"), P_trac: m("P_trac"), V: m("V"), M: m("M") };
  };
  const filas = [];
  grupos.forEach(([sec, ps], i) => {
    const hs = pbHormSeccion(ps), de = env(ps), refEs = pbSecDe(pb.ref) === sec;
    const celdaH = k => {
      const v = hs.cambio[k];
      const inp = h("input", { type: "number", step: 10, class: "pb-h" + (v != null ? " editado" : ""), value: v != null ? v : hs[k],
        placeholder: k === "alto" ? "" : "auto", "data-p": k,
        title: `${k === "alto" ? "Alto del hormigón bajo la placa" : `Hormigón en ${k === "Px" ? "x" : "y"}`} (mm), para los ${ps.length} pilares ${sec}`,
        onclick: ev => ev.stopPropagation(),
        onfocus: () => { if (pbSecDe(pb.ref) !== sec) { pb.ref = ps[0].nudo; pbMarcarRef(); pbFormDeSeccion(); } pbActivar(k); pbPredim(); },
        oninput: ev => {
          const x = ev.target.value, igual = x === "" || Math.abs(+x - (+hs[k] || 0)) < 0.5;
          for (const p of ps) {
            pb.horm[p.nudo] = { ...(pb.horm[p.nudo] || {}) };
            if (igual) delete pb.horm[p.nudo][k]; else pb.horm[p.nudo][k] = +x;
            autoGuardar("pb", pbGuardarAuto);
          }
          ev.target.classList.toggle("editado", !igual);
          pbPredimPronto();
        } });
      return h("td", {}, inp);
    };
    const nSel = ps.filter(p => pb.sel.has(p.nudo)).length;
    const chk = h("input", { type: "checkbox", checked: nSel === ps.length, onclick: ev => ev.stopPropagation(),
      onchange: ev => { ps.forEach(p => ev.target.checked ? pb.sel.add(p.nudo) : pb.sel.delete(p.nudo)); pbTablaPilares(); pbPredimPronto(); autoGuardar("pb", pbGuardarAuto); } });
    chk.indeterminate = nSel > 0 && nSel < ps.length;
    const abierto = pb.abiertos?.has(sec);
    const apoyos = [...new Set(ps.map(p => p.tipo_apoyo === "rotula" ? "rótula" : (p.tipo_apoyo || "")))].join(" / ");
    filas.push(h("tr", { "data-sec": sec, class: "pb-fila-sec" + (refEs ? " ref" : ""), onclick: () => { pb.ref = ps[0].nudo; pbMarcarRef(); pbFormDeSeccion(); pbPredim(); } },
      h("td", {}, chk),
      h("td", {}, h("strong", {}, `PB-${i + 1}`)), h("td", {}, sec),
      h("td", {}, h("button", { class: "sec pb-ver", title: "Ver los pilares de esta sección",
        onclick: ev => { ev.stopPropagation(); pb.abiertos = pb.abiertos || new Set(); abierto ? pb.abiertos.delete(sec) : pb.abiertos.add(sec); pbTablaPilares(); } },
        `${abierto ? "▾" : "▸"} ${nSel}/${ps.length}`)),
      h("td", {}, apoyos), h("td", { class: "tenue" }, hs.desc), celdaH("Px"), celdaH("Py"), celdaH("alto"),
      h("td", { class: "tenue pb-resumen-par" }, pbResumenPar(pb.parSec[sec] || pb.defecto)),
      h("td", {}, pbNum(de.P_comp)), h("td", {}, pbNum(de.P_trac)), h("td", {}, pbNum(de.V)), h("td", {}, pbNum(de.M))));
    if (abierto) {
      // detalle de la sección: cada pilar con su fundación y sus cargas; solo se marca o desmarca
      filas.push(h("tr", { class: "pb-sub" }, h("td", {}), h("td", { colspan: 13 },
        h("table", { class: "tabla pb-tabla-sub" },
          h("thead", {}, h("tr", {}, ...["", "Nudo", "Pilar (Revit)", "Apoyo", "Hormigón (de la fundación)", "Px × Py × alto (mm)", "Pu", "Tracción", "Vu", "Mu"].map(x => h("th", {}, x)))),
          h("tbody", {}, ...ps.map(p => {
            const b = pbHormBase(p);
            return h("tr", {},
              h("td", {}, h("input", { type: "checkbox", checked: pb.sel.has(p.nudo),
                onchange: ev => { ev.target.checked ? pb.sel.add(p.nudo) : pb.sel.delete(p.nudo); pbTablaPilares(); pbPredimPronto(); autoGuardar("pb", pbGuardarAuto); } })),
              h("td", {}, p.nudo), h("td", {}, p.pilar), h("td", {}, p.tipo_apoyo === "rotula" ? "rótula" : (p.tipo_apoyo || "")),
              h("td", { class: "tenue" }, b.desc), h("td", {}, `${b.Px || "auto"} × ${b.Py || "auto"} × ${b.alto}`),
              h("td", {}, pbNum(p.demandas.P_comp)), h("td", {}, pbNum(p.demandas.P_trac)), h("td", {}, pbNum(p.demandas.V)), h("td", {}, pbNum(p.demandas.M)));
          }))))));
    }
  });
  $("#pb-pilares").replaceChildren(
    h("thead", {}, h("tr", {}, h("th", {}, ""), h("th", {}, "Placa"), h("th", {}, "Sección"), h("th", {}, "Pilares"), h("th", {}, "Apoyo"),
      h("th", {}, "Hormigón bajo la placa"), h("th", {}, "Px (mm)"), h("th", {}, "Py (mm)"), h("th", {}, "Alto (mm)"),
      h("th", {}, "Parámetros"), h("th", {}, "Pu máx (tonf)"), h("th", {}, "Tracción máx (tonf)"), h("th", {}, "Vu máx (tonf)"), h("th", {}, "Mu máx (tonf·m)"))),
    h("tbody", {}, ...filas));
}

function pbResumenPar(p) {
  const v = x => (x ? x : "auto");
  return `${p.n_pernos} φ ${p.diametro === "auto" ? "auto" : p.diametro} · ${String(p.grado || "").replace("ASTM ", "")} · ` +
    `placa ${v(p.N)}×${v(p.B)}×${v(p.t)} · hef ${v(p.hef)} · f'c ${p.fc}`;
}

// pilares agrupados por sección (una placa por sección), de la sección con más pilares a la con menos
function pbPorSeccion(pilares) {
  const m = new Map();
  for (const p of pilares) { if (!m.has(p.seccion)) m.set(p.seccion, []); m.get(p.seccion).push(p); }
  return [...m.entries()].sort((a, b) => b[1].length - a[1].length || a[0].localeCompare(b[0]));
}

function pbMarcarRef() {
  const sec = pbSecDe(pb.ref);
  $$("#pb-pilares tbody tr.pb-fila-sec").forEach(tr => tr.classList.toggle("ref", tr.dataset.sec === sec));
}

function pbFormDeSeccion() {
  const sec = pbSecDe(pb.ref), par = pb.parSec[sec] || pb.defecto;
  $$("[data-pb]").forEach(el => { const v = par[el.dataset.pb]; el.value = typeof v === "boolean" ? String(v) : (v ?? ""); });
  const i = pbPorSeccion(pb.datos?.pilares || []).findIndex(([x]) => x === sec);
  const t = $("#pb-par-tit");
  if (t) t.textContent = sec ? `Parámetros de PB-${i + 1} · ${sec}` : "Parámetros";
}

function pbLeerForm() {
  const sec = pbSecDe(pb.ref);
  if (sec) pb.parSec[sec] = pbParametros();
}

function pbParametros() {
  const par = {};
  $$("[data-pb]").forEach(el => {
    const k = el.dataset.pb, v = el.value;
    par[k] = v === "true" ? true : v === "false" ? false : (el.type === "number" || /^(n_pernos|fy_placa)$/.test(k)) ? Number(v || 0) : v;
  });
  return par;
}

// ---- esquemas enlazados a los parámetros
const PB_COTA = { N: "N", B: "B", t: "t", borde_perno: "borde_perno", hef: "hef", mortero: "mortero",
  pedestal_x: "Px", pedestal_y: "Py", pedestal_alto: "alto", diametro: "perno", n_pernos: "perno", grado: "perno" };

function pbActivar(p) {
  pb.activa = p;
  $$("#pb-esquemas .pb-cota").forEach(g => g.classList.toggle("activa", g.dataset.p === p));
  $$(".pb-form label").forEach(l => { const el = l.querySelector("[data-pb]"); l.classList.toggle("activa", !!el && PB_COTA[el.dataset.pb] === p); });
}

function pbIrACampo(p) {
  if (["Px", "Py", "alto"].includes(p) && pb.ref) {
    const inp = $(`#pb-pilares tr.pb-fila-sec[data-sec="${CSS.escape(pbSecDe(pb.ref) || "")}"] input[data-p="${p}"]`);
    if (inp) { inp.scrollIntoView({ block: "center" }); inp.focus(); inp.select(); return; }
  }
  const k = Object.keys(PB_COTA).find(k => PB_COTA[k] === p && $(`[data-pb="${k}"]`));
  const el = k && $(`[data-pb="${k}"]`);
  if (el) { el.scrollIntoView({ block: "center" }); el.focus(); el.select?.(); }
}

function pbPredimPronto() { clearTimeout(pb.t); pb.t = setTimeout(() => intentar(pbPredim), 250); }

async function pbPredim() {
  const f = pb.fuentes[+$("#pb-fuente").value];
  if (!f || !pb.datos?.pilares.length) { $("#pb-esquemas").replaceChildren(); return; }
  const r = await api("POST", P(`/placas/${pbKey(f)}/predimension`), { parametros: pbParametros(), nudo: pb.ref, hormigon: pb.horm,
                                                                        seleccion: [...pb.sel] });
  $("#pb-ref").textContent = `placa de la sección ${r.seccion} (${r.n_pilares} pilar${r.n_pilares === 1 ? "" : "es"} marcados) · hormigón: ${r.hormigon.desc}`;
  const g = r.geometria, auto = pbParametros();
  const fila = (t, v, nota = "") => h("tr", {}, h("td", {}, t), h("td", {}, h("strong", {}, v)), h("td", { class: "tenue" }, nota));
  const a = x => (x ? "" : "automático");
  const disenada = (pb.res?.placas || []).find(x => x.seccion === r.seccion);
  $("#pb-esquemas").replaceChildren(...pbEsquemas(g, r.columna_mm, disenada?.critica),
    h("div", { class: "pb-predim" }, h("div", { class: "mc-sub" }, "Predimensionamiento (sin cargas)"),
      h("table", {}, h("tbody", {},
        fila("Placa N × B", `${g.N} × ${g.B} mm`, auto.N && auto.B ? "dada" : `mínimo ${g.N_min} × ${g.B_min} por el pilar y los pernos`),
        fila("Máximo en el hormigón", `${Math.max(g.N_max, 0)} × ${Math.max(g.B_max, 0)} mm`, `${pbNum(g.Px_apoyo, 0)} × ${pbNum(g.Py_apoyo, 0)} − 2 × 50 mm`),
        fila("Pernos", `${g.n} φ ${g.perno}`, a(auto.diametro !== "auto") && "automático: parte en 3/4\" (DG1 4.5.3)"),
        fila("Separación sx × sy", `${g.sx} × ${g.sy} mm`, "entre centros de pernos"),
        fila("Perno a borde de placa", `${g.e_b} mm`, auto.borde_perno ? "dado" : "½ perforación + 50 mm (DG1 4.5.3)"),
        fila("Perno a cara del pilar", `${g.c_col} mm`, "½ golilla + 10 mm"),
        fila("Perno a borde del hormigón", `${pbNum(g.borde_pernos, 0)} mm`, `recomendado ≥ 6 da = ${pbNum(6 * g.da, 0)} mm`),
        fila("Perforación / golilla", `⌀ ${pbNum(g.hueco, 1)} / ${pbNum(g.golilla, 1)} × ${pbNum(g.golilla_t, 1)} mm`, "DG1 tabla 4-3"),
        fila("Anclaje hef", `${g.hef} mm`, `máximo ${pbNum(g.hef_max, 0)} mm (alto ${pbNum(g.alto, 0)} − 75)`))),
      ...r.avisos.map(x => h("p", { class: "aviso" }, "⚠ " + x))));
  pbActivar(pb.activa);
}

// cota enlazada al parámetro p: de (xa, ya) a (xb, yb) medida sobre una línea horizontal (y = lin) o vertical (x = lin)
function pbCota(horizontal, a1, a2, ref1, ref2, lin, texto, p, fs) {
  const P1 = horizontal ? [a1, lin] : [lin, a1], P2 = horizontal ? [a2, lin] : [lin, a2];
  const R1 = horizontal ? [a1, ref1] : [ref1, a1], R2 = horizontal ? [a2, ref2] : [ref2, a2];
  const g = s("g", { class: "pb-cota", "data-p": p || "" });
  const sig = v => (v >= 0 ? 1 : -1);
  const ext = (R, Pp) => {                       // línea de referencia que pasa un poco la línea de cota
    const dx = Pp[0] - R[0], dy = Pp[1] - R[1];
    return s("line", { x1: R[0], y1: R[1], x2: Pp[0] + (horizontal ? 0 : sig(dx) * fs * 0.3), y2: Pp[1] + (horizontal ? sig(dy) * fs * 0.3 : 0), "stroke-width": 0.8 });
  };
  const k = fs * 0.4, d = Math.sign(a2 - a1) || 1;
  const fl = (Pp, dir) => horizontal ? `M${Pp[0]} ${Pp[1]}l${dir * k} ${-k * 0.35}M${Pp[0]} ${Pp[1]}l${dir * k} ${k * 0.35}`
    : `M${Pp[0]} ${Pp[1]}l${-k * 0.35} ${dir * k}M${Pp[0]} ${Pp[1]}l${k * 0.35} ${dir * k}`;
  g.append(ext(R1, P1), ext(R2, P2), s("line", { x1: P1[0], y1: P1[1], x2: P2[0], y2: P2[1], "stroke-width": 1.3 }),
    s("path", { d: fl(P1, d) + fl(P2, -d), "stroke-width": 1.3, fill: "none" }));
  const mx = (P1[0] + P2[0]) / 2, my = (P1[1] + P2[1]) / 2;
  const t = s("text", { x: horizontal ? mx : mx - fs * 0.35, y: horizontal ? my - fs * 0.35 : my, "font-size": fs, "text-anchor": "middle",
    transform: horizontal ? "" : `rotate(-90 ${mx - fs * 0.35} ${my})` });
  t.textContent = texto;
  // fondo blanco del texto para que se lea sobre el dibujo
  g.append(t);
  if (p) g.addEventListener("click", () => { pbActivar(p); pbIrACampo(p); });
  return g;
}

// flecha de carga (color de cargas) de (x1, y1) a (x2, y2)
function pbFlecha(x1, y1, x2, y2, w, color = "#7c3aed") {
  const L = Math.hypot(x2 - x1, y2 - y1) || 1, ux = (x2 - x1) / L, uy = (y2 - y1) / L, k = w * 4;
  const g = s("g");
  g.append(s("line", { x1, y1, x2: x2 - ux * k * 0.8, y2: y2 - uy * k * 0.8, stroke: color, "stroke-width": w }),
    s("path", { d: `M${x2} ${y2}L${x2 - ux * k - uy * k * 0.5} ${y2 - uy * k + ux * k * 0.5}L${x2 - ux * k + uy * k * 0.5} ${y2 - uy * k - ux * k * 0.5}Z`, fill: color }));
  return g;
}

function pbTextoCarga(x, y, t, fs, anchor = "middle", color = "#6d28d9") {
  const e = s("text", { x, y, "font-size": fs, "text-anchor": anchor, fill: color, "font-weight": 600 });
  e.textContent = t;
  return e;
}

// ejes de referencia en (x0, y0): ejes = [[nombre, ux, uy], ...] en coordenadas del dibujo
function pbEjes(x0, y0, L, fs, ejes) {
  const g = s("g");
  for (const [n, ux, uy] of ejes) {
    g.append(pbFlecha(x0, y0, x0 + ux * L, y0 + uy * L, fs * 0.12, "#111827"));
    const t = s("text", { x: x0 + ux * (L + fs * 0.7), y: y0 + uy * (L + fs * 0.7) + fs * 0.35, "font-size": fs, "text-anchor": "middle",
      fill: "#111827", "font-weight": 700, "font-style": "italic" });
    t.textContent = n;
    g.append(t);
  }
  return g;
}

// momento como arco con flecha alrededor de (cx, cy); horario = sentido horario en el dibujo
function pbArco(cx, cy, r, horario, w, color = "#7c3aed") {
  const a0 = -150 * Math.PI / 180, a1 = -30 * Math.PI / 180;
  const [i, j] = horario ? [a0, a1] : [a1, a0];
  const p0 = [cx + r * Math.cos(i), cy + r * Math.sin(i)], p1 = [cx + r * Math.cos(j), cy + r * Math.sin(j)];
  const tang = horario ? [-Math.sin(j), Math.cos(j)] : [Math.sin(j), -Math.cos(j)], k = w * 4;
  const n = [-tang[1], tang[0]];
  const g = s("g");
  g.append(s("path", { d: `M${p0[0]} ${p0[1]}A${r} ${r} 0 0 ${horario ? 1 : 0} ${p1[0]} ${p1[1]}`, fill: "none", stroke: color, "stroke-width": w }),
    s("path", { d: `M${p1[0] + tang[0] * k} ${p1[1] + tang[1] * k}L${p1[0] + n[0] * k * 0.5} ${p1[1] + n[1] * k * 0.5}L${p1[0] - n[0] * k * 0.5} ${p1[1] - n[1] * k * 0.5}Z`, fill: color }));
  return g;
}

// planta y corte de la placa con su pilar, pernos y hormigón; g en mm (como lo devuelve el servidor). crit: condición
// crítica de carga (combinación, pilar y cargas mayoradas): se dibuja como acciones del pilar sobre la placa
function pbEsquemas(g, c, crit) {
  const PxA = g.Px_apoyo || g.Px, PyA = g.Py_apoyo || g.Py;
  const lim = Math.max(g.N, g.B) * 1.6 + 200, vx = Math.min(PxA, lim), vy = Math.min(PyA, lim);
  const ax = Math.max(vx, g.N) / 2, ay = Math.max(vy, g.B) / 2;         // semiancho del dibujo
  const fs = Math.max(ax, ay) / 11;
  const rect = (x, y, w, hh, at) => s("rect", { x: x - w / 2, y: y - hh / 2, width: w, height: hh, ...at });
  const sigue = (v, real) => `${pbNum(real, 0)}${real > v + 1 ? " (sigue)" : ""}`;
  // ---- planta (y hacia arriba en el modelo = hacia arriba en el dibujo)
  const pl = s("svg", { viewBox: `${-ax - 4 * fs} ${-ay - 4.2 * fs} ${2 * ax + 8 * fs} ${2 * ay + 8.6 * fs}` });
  pl.append(rect(0, 0, vx, vy, { fill: "#eceff3", stroke: "#8a94a3", "stroke-width": 2, "stroke-dasharray": PxA > vx + 1 || PyA > vy + 1 ? "14 7" : "0" }));
  pl.append(rect(0, 0, g.N, g.B, { fill: "#dfe6f1", stroke: "#1f2937", "stroke-width": 3 }));
  if (c.forma === "Pipe") pl.append(s("circle", { cx: 0, cy: 0, r: c.d / 2, fill: "#9aa7b8", stroke: "#1f2937", "stroke-width": 2 }));
  else if (c.forma === "I") {
    const tf = Math.max(c.tf, 6), tw = Math.max(c.tf * 0.6, 5);
    pl.append(s("path", { d: `M${-c.d / 2} ${-c.bf / 2}h${tf}v${c.bf}h${-tf}z M${c.d / 2 - tf} ${-c.bf / 2}h${tf}v${c.bf}h${-tf}z M${-c.d / 2} ${-tw / 2}h${c.d}v${tw}h${-c.d}z`, fill: "#9aa7b8", stroke: "#1f2937", "stroke-width": 1.5 }));
  } else pl.append(rect(0, 0, c.d, c.bf, { fill: "#9aa7b8", stroke: "#1f2937", "stroke-width": 2 }), rect(0, 0, c.d - 2 * c.tf, c.bf - 2 * c.tf, { fill: "#dfe6f1", stroke: "#1f2937", "stroke-width": 1 }));
  for (const [x, y] of g.pernos) pl.append(rect(x, -y, g.golilla, g.golilla, { fill: "none", stroke: "#6b7280", "stroke-width": 1.2, "stroke-dasharray": "5 4" }),
    s("circle", { cx: x, cy: -y, r: g.hueco / 2, fill: "#fff", stroke: "#b42318", "stroke-width": 2.5 }), s("circle", { cx: x, cy: -y, r: g.da / 2, fill: "#b42318" }));
  const xs = [...new Set(g.pernos.map(p => p[0]))].sort((a, b) => a - b), ys = [...new Set(g.pernos.map(p => -p[1]))].sort((a, b) => a - b);
  const x1 = xs[xs.length - 1], yb = ys[ys.length - 1];
  const H = true, V = false;
  pl.append(
    pbCota(H, -g.N / 2, g.N / 2, -g.B / 2, -g.B / 2, -ay - 1.3 * fs, `N = ${g.N}`, "N", fs),
    pbCota(H, -vx / 2, vx / 2, -vy / 2, -vy / 2, -ay - 3 * fs, `Px = ${sigue(vx, PxA)}`, "Px", fs),
    pbCota(V, -g.B / 2, g.B / 2, -g.N / 2, -g.N / 2, -ax - 1.3 * fs, `B = ${g.B}`, "B", fs),
    pbCota(V, -vy / 2, vy / 2, vx / 2, vx / 2, ax + 3 * fs, `Py = ${sigue(vy, PyA)}`, "Py", fs),
    pbCota(H, xs[0], x1, yb, yb, ay + 1.3 * fs, `sx = ${g.sx}`, "perno", fs),
    pbCota(H, x1, g.N / 2, yb, g.B / 2, ay + 1.3 * fs, `${g.e_b}`, "borde_perno", fs * 0.85),
    pbCota(H, c.d / 2, x1, 0, yb, ay + 3 * fs, `c = ${g.c_col}`, "", fs * 0.85));
  if (ys.length > 1) pl.append(pbCota(V, ys[0], yb, x1, x1, ax + 1.3 * fs, `sy = ${g.sy}`, "perno", fs));
  const q = crit?.cargas;
  if (q) {
    const w = fs * 0.22, Lf = Math.min(g.N, g.B) * 0.42;
    // corte: acción del pilar sobre la placa = −reacción (y del modelo hacia arriba en el dibujo)
    const fx = -q.Vx, fy = -q.Vy, V = Math.hypot(fx, fy);
    if (V >= 0.005) {
      const k = Lf / V;
      // componentes con su sentido (hacia + o − de cada eje) y la resultante punteada
      if (Math.abs(fx) >= 0.005) pl.append(pbFlecha(0, 0, fx * k, 0, w),
        pbTextoCarga(fx * k + Math.sign(fx) * fs * 0.3, fs * 1.1, `Vx = ${pbNum(Math.abs(fx))} ${fx > 0 ? "→ +x" : "← −x"}`, fs * 0.8, fx > 0 ? "start" : "end"));
      if (Math.abs(fy) >= 0.005) pl.append(pbFlecha(0, 0, 0, -fy * k, w),
        pbTextoCarga(fs * 0.4, -fy * k - Math.sign(fy) * fs * 0.5, `Vy = ${pbNum(Math.abs(fy))} ${fy > 0 ? "↑ +y" : "↓ −y"}`, fs * 0.8, "start"));
      if (Math.abs(fx) >= 0.005 && Math.abs(fy) >= 0.005) {
        const r = s("line", { x1: 0, y1: 0, x2: fx * k, y2: -fy * k, stroke: "#7c3aed", "stroke-width": w * 0.6, "stroke-dasharray": `${w * 3} ${w * 2}` });
        pl.append(r, pbTextoCarga(fx * k + Math.sign(fx) * fs * 0.3, -fy * k - fs * 0.3, `V = ${pbNum(V)} tonf`, fs * 0.8, fx >= 0 ? "start" : "end"));
      }
    }
    // momentos como vectores de doble flecha (regla de la mano derecha)
    const vec = (M, ex, ey, nom, dy) => {
      if (Math.abs(M) < 0.005) return;
      const sg = M > 0 ? 1 : -1, L2 = Lf * 0.8, x0 = -ex * L2 / 2 * sg, y0 = ey * L2 / 2 * sg;
      pl.append(pbFlecha(x0, y0 + dy, -x0, -y0 + dy, w * 0.8, "#0e7490"), pbFlecha(x0, y0 + dy, -x0 * 0.45, -y0 * 0.45 + dy, w * 0.8, "#0e7490"),
        ey ? pbTextoCarga(fs * 0.5, -y0 + dy + Math.sign(-y0) * fs * 0.2, `${nom} = ${pbNum(Math.abs(M))} tonf·m`, fs * 0.75, "start", "#0e7490")
          : pbTextoCarga(0, dy + fs * 1.0, `${nom} = ${pbNum(Math.abs(M))} tonf·m`, fs * 0.75, "middle", "#0e7490"));
    };
    vec(-q.Mx, 1, 0, "Mx", -g.B * 0.33);
    vec(-q.My, 0, 1, "My", 0);
  }
  pl.append(pbEjes(-ax - 2.6 * fs, ay + 3.2 * fs, fs * 2.2, fs * 0.8, [["x", 1, 0], ["y", 0, -1]]));
  // ---- cortes en x y en y: cada uno con sus cargas (P, el corte y el momento de su plano) y sus ejes
  const t = g.t || Math.max(10, Math.round(g.da * 0.6)), mo = g.mortero || 0, alto = g.alto || 600;
  const cortes = [];
  for (const dir of ["x", "y"]) {
    const ex = dir === "x";
    const L = ex ? g.N : g.B, vv = ex ? vx : vy, real = ex ? PxA : PyA, bc = ex ? c.d : c.bf;
    const pos = [...new Set(g.pernos.map(p => (ex ? p[0] : p[1])))].sort((a, b) => a - b), ult = pos[pos.length - 1];
    const hcol = Math.max(c.d * 0.8, 120), arriba = mo + t + hcol;
    const fs2 = Math.max(ax, ay, (alto + arriba) / 2) / 11;
    const extra = q ? Math.min(hcol * 0.9, fs2 * 4) + fs2 : 0;
    const co = s("svg", { viewBox: `${-Math.max(ax, ay) - 4.4 * fs2} ${-arriba - 1.5 * fs2 - extra} ${2 * Math.max(ax, ay) + 8.8 * fs2} ${alto + arriba + 5 * fs2 + extra}` });
    const a2 = Math.max(vv, L) / 2;
    co.append(s("rect", { x: -vv / 2, y: 0, width: vv, height: alto, fill: "#eceff3", stroke: "#8a94a3", "stroke-width": 2 }));
    if (mo) co.append(s("rect", { x: -L / 2 - 10, y: -mo, width: L + 20, height: mo, fill: "#d6d3d1", stroke: "#78716c", "stroke-width": 1 }));
    co.append(s("rect", { x: -L / 2, y: -mo - t, width: L, height: t, fill: "#9aa7b8", stroke: "#1f2937", "stroke-width": 2 }));
    co.append(s("rect", { x: -bc / 2, y: -arriba, width: bc, height: hcol, fill: "#c3ccd8", stroke: "#1f2937", "stroke-width": 2 }));
    for (const x of pos) {
      co.append(s("line", { x1: x, y1: -mo - t - 30, x2: x, y2: g.hef, stroke: "#b42318", "stroke-width": Math.max(g.da * 0.6, 4) }),
        s("rect", { x: x - g.golilla / 2, y: -mo - t - 8, width: g.golilla, height: 8, fill: "#6b7280" }),
        s("rect", { x: x - g.da, y: -mo - t - 26, width: 2 * g.da, height: 18, fill: "#374151" }),
        s("rect", { x: x - g.da, y: g.hef - 4, width: 2 * g.da, height: 18, fill: "#374151" }));
    }
    co.append(
      pbCota(V, 0, g.hef, ult, ult, a2 + 1.3 * fs2, `hef = ${g.hef}`, "hef", fs2),
      pbCota(V, 0, alto, vv / 2, vv / 2, a2 + 3.2 * fs2, `alto = ${pbNum(alto, 0)}`, "alto", fs2),
      pbCota(V, -mo - t, -mo, -L / 2, -L / 2, -a2 - 1.3 * fs2, `t = ${g.t ? t : "auto"}`, "t", fs2 * 0.8),
      pbCota(V, -mo, 0, -L / 2, -vv / 2, -a2 - 3 * fs2, `${mo}`, "mortero", fs2 * 0.8),
      pbCota(H, -vv / 2, vv / 2, alto, alto, alto + 1.6 * fs2, `${ex ? "Px" : "Py"} = ${sigue(vv, real)}`, ex ? "Px" : "Py", fs2));
    if (q) {
      const w = fs2 * 0.22, top = -arriba, Lp = Math.min(hcol * 0.9, fs2 * 4);
      // P: compresión empuja hacia abajo sobre el pilar; tracción tira hacia arriba
      if (Math.abs(q.P) >= 0.005) {
        const comp = q.P > 0;
        co.append(comp ? pbFlecha(0, top - Lp, 0, top, w) : pbFlecha(0, top, 0, top - Lp, w),
          pbTextoCarga(fs2 * 0.4, top - Lp * 0.55, comp ? `Pu = ${pbNum(q.P)} tonf ↓ compresión` : `Tu = ${pbNum(-q.P)} tonf ↑ tracción`, fs2 * 0.85, "start"));
      }
      // corte del plano: acción del pilar = −reacción
      const fv = ex ? -q.Vx : -q.Vy;
      if (Math.abs(fv) >= 0.005) {
        const sg = fv > 0 ? 1 : -1, yv = top + hcol * 0.45, x0 = -sg * (bc / 2 + fs2 * 3.2);
        co.append(pbFlecha(x0, yv, -sg * bc / 2, yv, w),
          pbTextoCarga(x0, yv - fs2 * 0.45, `V${dir} = ${pbNum(Math.abs(fv))} ${sg > 0 ? `→ +${dir}` : `← −${dir}`}`, fs2 * 0.8, sg > 0 ? "start" : "end"));
      }
      // momento del plano: en x es My (y entra al dibujo: positivo = horario); en y es Mx (x sale: positivo = antihorario)
      const M = ex ? -q.My : -q.Mx, horario = ex ? M > 0 : M < 0;
      if (Math.abs(M) >= 0.005) {
        co.append(pbArco(0, top + hcol * 0.2, bc / 2 + fs2 * 1.1, horario, w),
          pbTextoCarga(bc / 2 + fs2 * 1.2, top - fs2 * 0.3, `${ex ? "My" : "Mx"} = ${pbNum(Math.abs(M))} tonf·m ${horario ? "↻" : "↺"}`, fs2 * 0.8, "start"));
      }
    }
    co.append(pbEjes(-a2 - 2.6 * fs2, -arriba + fs2 * 0.5, fs2 * 2.2, fs2 * 0.8, [[dir, 1, 0], ["z", 0, -1]]));
    const ye = s("text", { x: -a2 - 2.6 * fs2, y: -arriba + fs2 * 1.9, "font-size": fs2 * 0.6, "text-anchor": "middle", fill: "#6b7280" });
    ye.textContent = ex ? "y ⊗ (entra)" : "x ⊙ (sale)";
    co.append(ye);
    const tx = s("text", { x: 0, y: Math.min(g.hef + (alto - g.hef) / 2, alto - fs2 * 0.5), "font-size": fs2 * 0.8, "text-anchor": "middle",
      fill: g.hef + 75 <= alto ? "#6b7280" : "#b42318" });
    tx.textContent = g.hef + 75 <= alto ? `recubrimiento ${pbNum(alto - g.hef, 0)} mm` : "¡el anclaje no cabe en el alto!";
    co.append(tx);
    cortes.push(h("div", { class: "pb-esq" }, h("div", { class: "tit" }, `Corte en ${dir}`), co));
  }
  const leyenda = q ? h("div", { class: "pb-esq-carga" }, "Cargas críticas: ", h("strong", {}, crit.combinacion || crit.combo || ""),
    crit.pilar ? ` en ${crit.pilar}` : "", " (acciones del pilar sobre la placa, con su sentido respecto a los ejes x, y, z del modelo; ",
    "los momentos con la regla de la mano derecha: la doble flecha es el eje de giro)") : "";
  return [h("div", { class: "pb-esq" }, h("div", { class: "tit" }, "Planta"), pl, leyenda), ...cortes];
}
$$("[data-pb]").forEach(el => {
  el.addEventListener("focus", () => pbActivar(PB_COTA[el.dataset.pb]));
  el.addEventListener("input", () => { pbActivar(PB_COTA[el.dataset.pb]); if (pb.datos) { pbLeerForm(); pbPredimPronto(); } });
  el.addEventListener("change", () => {
    if (!pb.datos) return;
    pbLeerForm(); pbPredimPronto();
    // solo el resumen de la fila (redibujar la tabla aquí se come el clic que provocó el cambio de foco)
    const sec = pbSecDe(pb.ref), td = sec && $(`#pb-pilares tr.pb-fila-sec[data-sec="${CSS.escape(sec)}"] td.pb-resumen-par`);
    if (td) td.textContent = pbResumenPar(pb.parSec[sec]);
    autoGuardar("pb", pbGuardarAuto);
  });
});
$("#btn-pb-copiar")?.addEventListener("click", () => {
  if (!pb.datos) return;
  pbLeerForm();
  const par = pbParametros();
  for (const sec of Object.keys(pb.parSec)) pb.parSec[sec] = { ...par };
  pb.defecto = { ...par };
  pbTablaPilares();
  toast("Parámetros copiados a todas las secciones");
});
$("#btn-pb-todos")?.addEventListener("click", () => { pb.sel = new Set((pb.datos?.pilares || []).map(p => p.nudo)); pbTablaPilares(); });
$("#btn-pb-ninguno")?.addEventListener("click", () => { pb.sel = new Set(); pbTablaPilares(); });

$("#btn-pb-disenar")?.addEventListener("click", () => intentar(async () => {
  const f = pb.fuentes[+$("#pb-fuente").value];
  if (!f || !pb.datos) throw new Error("Elige un modelo analizado");
  if (!pb.sel.size) throw new Error("Marca al menos un pilar");
  pbLeerForm();
  $("#btn-pb-disenar").disabled = true;
  try {
    pb.res = await api("POST", P(`/placas/${pbKey(f)}`), { parametros: pb.defecto, parametros_seccion: pb.parSec,
                                                          seleccion: [...pb.sel], hormigon: pb.horm });
  } finally { $("#btn-pb-disenar").disabled = false; }
  pb.elegida = 0;
  pbResultados();
  const malos = pb.res.placas.filter(p => !p.cumple).length;
  toast(`${pb.res.placas.length} placa(s) diseñada(s)` + (malos ? ` · ${malos} no cumple(n)` : " · todas cumplen"), malos > 0);
}));

function pbGobierna(p) {
  const [k, v] = Object.entries(p.verificaciones).sort((a, b) => b[1].razon - a[1].razon)[0] || [];
  return k ? `${(pb.res.etiquetas || {})[k] || k}` : "";
}

function pbResultados() {
  const r = pb.res, t = $("#pb-resultados");
  $("#pb-norma").textContent = r ? `${r.norma} · ${new Date(r.fecha).toLocaleString("es-CL")}` : "";
  if (!r) { t.replaceChildren(h("tr", {}, h("td", { class: "tenue" }, "Elige los pilares y los parámetros, y presiona «Diseñar placas»."))); $("#pb-detalle").replaceChildren(); return; }
  t.replaceChildren(
    h("thead", {}, h("tr", {}, ...["Tipo", "Sección", "Pilares", "Placa N × B × t (mm)", "Pernos", "hef (mm)", "Hormigón Px × Py × alto (mm)", "FU", "Gobierna"].map(x => h("th", {}, x)))),
    h("tbody", {}, ...r.placas.map((p, i) => {
      const g = p.geometria;
      return h("tr", { class: "pb-fila" + (pb.elegida === i ? " sel" : ""), onclick: () => { pb.elegida = i; pbResultados(); } },
        h("td", {}, h("strong", {}, p.tipo)), h("td", {}, p.seccion),
        h("td", { title: p.pilares.map(x => `${x.nudo} (${x.pilar})`).join(", ") }, `${p.pilares.length}: ${p.pilares.slice(0, 4).map(x => x.nudo).join(", ")}${p.pilares.length > 4 ? "…" : ""}`),
        h("td", {}, `${g.N} × ${g.B} × ${g.t}`), h("td", {}, `${g.n} φ ${g.perno} ${g.grado.replace("ASTM ", "")}`),
        h("td", {}, String(g.hef)), h("td", { title: p.hormigon?.desc || "" }, `${pbNum(g.Px_apoyo ?? g.Px, 0)} × ${pbNum(g.Py_apoyo ?? g.Py, 0)} × ${pbNum(g.alto, 0)}${p.hormigon?.editado ? " *" : ""}`),
        h("td", {}, h("span", { class: "pb-fu " + (p.cumple ? "ok" : "mal") }, pbNum(p.FU))),
        h("td", { class: "tenue" }, pbGobierna(p), p.critica ? h("div", { class: "pb-crit-linea" },
          `Carga crítica: ${p.critica.combinacion} en ${p.critica.pilar} · ${pbCargasTexto(p.critica.cargas)}`) : ""));
    })));
  const p = r.placas[pb.elegida ?? -1];
  $("#pb-detalle").replaceChildren(p ? pbDetalle(p) : h("p", { class: "tenue" }, "Elige una placa para ver su dibujo y sus verificaciones."));
}

// dibujo de la placa en planta y en corte (mm), con el pilar, los pernos y el pedestal
function pbDibujo(p) {
  const g = p.geometria, c = p.columna_mm, W = Math.max(g.Px, g.N) + 160, H = Math.max(g.Py, g.B) + 160;
  const svg = s("svg", { viewBox: `${-W / 2} ${-H / 2} ${W} ${H}` });
  const rect = (w, hh, at) => s("rect", { x: -w / 2, y: -hh / 2, width: w, height: hh, ...at });
  svg.append(rect(g.Px, g.Py, { fill: "#eceff3", stroke: "#8a94a3", "stroke-width": 2, "stroke-dasharray": "12 6" }));
  svg.append(rect(g.N, g.B, { fill: "#dfe6f1", stroke: "#1f2937", "stroke-width": 3 }));
  if (c.forma === "Pipe") svg.append(s("circle", { cx: 0, cy: 0, r: c.d / 2, fill: "#9aa7b8", stroke: "#1f2937", "stroke-width": 2 }));
  else if (c.forma === "I") {
    const tf = Math.max(c.tf, 6), tw = Math.max(c.tf * 0.6, 5);
    svg.append(s("path", { d: `M${-c.d / 2} ${-c.bf / 2}h${tf}v${c.bf}h${-tf}z M${c.d / 2 - tf} ${-c.bf / 2}h${tf}v${c.bf}h${-tf}z M${-c.d / 2} ${-tw / 2}h${c.d}v${tw}h${-c.d}z`, fill: "#9aa7b8", stroke: "#1f2937", "stroke-width": 1.5 }));
  } else svg.append(rect(c.d, c.bf, { fill: "#9aa7b8", stroke: "#1f2937", "stroke-width": 2 }), rect(c.d - 2 * c.tf, c.bf - 2 * c.tf, { fill: "#dfe6f1", stroke: "#1f2937", "stroke-width": 1 }));
  for (const [x, y] of g.pernos) svg.append(s("circle", { cx: x, cy: -y, r: g.da * 0.9, fill: "#fff", stroke: "#b42318", "stroke-width": 3 }),
    s("circle", { cx: x, cy: -y, r: g.da / 2, fill: "#b42318" }));
  const txt = (x, y, t, at = {}) => { const e = s("text", { x, y, "font-size": Math.max(W, H) / 32, "text-anchor": "middle", fill: "#1f2937", ...at }); e.textContent = t; return e; };
  svg.append(txt(0, -g.B / 2 - 20, `N = ${g.N} mm`), txt(-g.N / 2 - 20, 0, `B = ${g.B}`, { transform: `rotate(-90 ${-g.N / 2 - 20} 0)` }),
    txt(0, g.Py / 2 + 50, `pedestal ${g.Px} × ${g.Py}`, { fill: "#6b7280" }), txt(0, g.B / 2 + 40, `pernos a ${g.sx} × ${g.sy} mm`, { fill: "#b42318" }));
  return svg;
}

function pbCargasTexto(c) {
  if (!c) return "";
  const P = c.P >= 0 ? `Pu = ${pbNum(c.P)} tonf (compresión)` : `Tu = ${pbNum(-c.P)} tonf (tracción)`;
  return `${P}, Vu = ${pbNum(Math.hypot(c.Vx, c.Vy))} tonf, Mx = ${pbNum(c.Mx)}, My = ${pbNum(c.My)} tonf·m`;
}

// recuadro con la verificación que gobierna por cargas: combinación, pilar, cargas mayoradas y el aporte de cada caso
function pbCritica(p) {
  const c = p.critica;
  if (!c) return h("span");
  const etq = pb.res.etiquetas || {};
  const col = ["P", "Vx", "Vy", "Mx", "My"];
  const fila = (t, x, cls = "") => h("tr", { class: cls }, h("td", {}, t), ...col.map(k => h("td", { class: "num" }, pbNum(x[k]))));
  const nombre = { DEAD: "D (peso propio)", LR: "Lr (sobrecarga de techo)", L: "L (sobrecarga)", EX: "Sismo X", EY: "Sismo Y", EZ: "Sismo vertical" };
  return h("div", { class: "pb-critica" },
    h("div", { class: "mc-sub" }, "Condición crítica de carga"),
    h("p", {}, h("strong", {}, etq[c.verificacion] || c.verificacion), ` · razón ${pbNum(c.razon)}`, h("br"),
      "Combinación ", h("strong", {}, c.combinacion || c.combo), " en el pilar ", h("strong", {}, c.pilar || ""),
      c.caso ? ` · ${c.caso}` : ""),
    h("div", { class: "tabla-wrap" }, h("table", { class: "tabla pb-tabla-crit" },
      h("thead", {}, h("tr", {}, h("th", {}, "Caso × factor"), h("th", {}, "P (tonf)"), h("th", {}, "Vx (tonf)"), h("th", {}, "Vy (tonf)"),
        h("th", {}, "Mx (tonf·m)"), h("th", {}, "My (tonf·m)"))),
      h("tbody", {}, ...(c.desglose || []).map(d => fila(`${pbNum(d.factor, 2)} × ${nombre[d.caso] || d.caso}`, d)),
        fila("Total mayorado", c.cargas, "total")))),
    h("p", { class: "tenue" }, "P positivo es compresión sobre la placa y negativo tracción (levantamiento); Mx gira en torno a x " +
      "(lo resiste el ancho B) y My en torno a y (lo resiste el largo N)."));
}

function pbDetalle(p) {
  const etq = pb.res.etiquetas || {}, g = p.geometria, rs = p.resistencias || {};
  const filas = Object.entries(p.verificaciones).sort((a, b) => b[1].razon - a[1].razon).map(([k, v]) => h("tr", {},
    h("td", {}, etq[k] || k),
    h("td", {}, h("span", { class: "pb-barra" + (v.razon > 1 ? " mal" : ""), style: `width:${Math.min(v.razon, 1.5) / 1.5 * 90}px` }),
      h("span", { class: "pb-fu " + (v.razon > 1 ? "mal" : "ok") }, pbNum(v.razon))),
    h("td", { class: "tenue" }, [v.combo || "", v.t_req != null ? ` · t requerido ${pbNum(v.t_req, 1)} mm` : "", v.caso ? ` · ${v.caso}` : "",
      v.T_kN != null ? ` · T = ${pbNum(v.T_kN, 1)} kN por perno` : "", v.V_kN != null ? ` · V = ${pbNum(v.V_kN, 1)} kN por perno` : ""].join(""),
      v.cargas ? h("div", { class: "pb-crit-linea" }, pbCargasTexto(v.cargas)) : "")));
  const res = [["φNsa (acero en tracción, por perno)", rs.phiNsa_kN], ["φNpn (extracción, por perno)", rs.phiNpn_kN],
    ["φNcbg (arranque del grupo, todos los pernos)", rs.phiNcb_grupo_kN], ["φVsa (acero en corte, por perno)", rs.phiVsa_kN],
    ["φVcbg hacia el borde en x / y", rs.phiVcb_x_kN != null ? `${pbNum(rs.phiVcb_x_kN, 1)} / ${pbNum(rs.phiVcb_y_kN, 1)}` : null],
    ["φVcpg (pryout)", rs.phiVcp_kN], ["φNsb (desprendimiento lateral, por perno)", rs.phiNsb_kN]]
    .filter(([, v]) => v != null).map(([t, v]) => h("tr", {}, h("td", {}, t), h("td", {}, typeof v === "string" ? v : pbNum(v, 1)), h("td", { class: "tenue" }, "kN")));
  return h("div", { class: "pb-detalle" },
    h("div", { class: "pb-dibujos" }, h("div", { class: "mc-sub" }, `${p.tipo} · ${p.seccion} · ${p.pilares.length} pilar(es) · ${p.hormigon?.desc || ""}`),
      ...(g.hueco ? pbEsquemas({ ...g, t: g.t }, p.columna_mm, p.critica) : [pbDibujo(p)]),
      h("p", { class: "tenue" }, `Placa ${g.N} × ${g.B} × ${g.t} mm (t requerido ${pbNum(g.t_req, 1)} mm; m = ${pbNum(g.m, 1)}, n = ${pbNum(g.n_voladizo, 1)} mm). ` +
        `${g.n} pernos φ ${g.perno} ${g.grado}, hef = ${g.hef} mm${g.h_ef_usado < g.hef ? ` (h'ef = ${g.h_ef_usado} mm por los bordes del pedestal)` : ""}. ` +
        `Aplastamiento admisible φ·fp(max) = ${pbNum(g.fp_max, 2)} MPa. Demandas: Pu ${pbNum(p.demandas.P_comp)} tonf, tracción ${pbNum(p.demandas.P_trac)} tonf, ` +
        `Vu ${pbNum(p.demandas.V)} tonf, Mu ${pbNum(p.demandas.M)} tonf·m.`),
      ...(p.sugerencias || []).map(x => h("p", { class: "pb-sug" }, "⚠ " + x))),
    h("div", {}, pbCritica(p), h("div", { class: "mc-sub" }, "Verificaciones (la combinación que gobierna cada una)"),
      h("div", { class: "tabla-wrap" }, h("table", { class: "tabla" }, h("tbody", {}, ...filas))),
      h("div", { class: "mc-sub" }, "Resistencias de diseño"),
      h("div", { class: "tabla-wrap" }, h("table", { class: "tabla" }, h("tbody", {}, ...res)))));
}

// ------------------------------------------------------------------ guardado automático
// cada celda cambiada se guarda sola (≈0,6 s después del último cambio): al volver a abrir la app quedan los últimos valores
const autoG = {};
function autoGuardar(clave, fn, ms = 600) {
  clearTimeout(autoG[clave]);
  autoG[clave] = setTimeout(() => fn().catch(e => toast(`No se pudieron guardar los cambios: ${e.message}`, true)), ms);
}
// datos generales de la fundación (sin los de una fundación de Revit elegida: esos se guardan por fundación)
function funParGlobales() {
  const fu = sapParametros().fundacion || {};
  for (const k of FUN_GEO) if ($(`[data-sap="fundacion.${k}"]`)?.dataset.linea) delete fu[k];
  return fu;
}
async function sapGuardarAuto() {
  if (!sap.nombre) return;
  await api("PUT", P(`/sap/${encodeURIComponent(sap.nombre)}/ajustes`), sapAjustes());
}
async function m3dGuardarAuto() {
  const nombre = m3d.nombre;
  if (!nombre) return;
  const R = resto => P(`/modelos3d/${encodeURIComponent(nombre)}${resto}`);
  const viejo = ((await api("GET", R(""))).ajustes || {}).parametros || {};
  const par = sapParametros();
  par.fundacion = viejo.fundacion || funParGlobales();     // la fundación la guarda su pestaña
  await api("PUT", R("/ajustes"), { parametros: par, opciones: m3d.opciones });
}
async function funGuardarAuto() {
  if (!fun3.activo) return sapGuardarAuto();
  const nombre = fun3.nombre;
  if (!nombre) return;
  const R = resto => P(`/modelos3d/${encodeURIComponent(nombre)}${resto}`);
  const aj = (await api("GET", R(""))).ajustes || {};
  const par = aj.parametros || {};
  const { cambios_revit, edicion_revit, ...viejo } = par.fundacion || {};   // esos dos los conserva el servidor
  await api("PUT", R("/ajustes"), { parametros: { ...par, fundacion: { ...viejo, ...funParGlobales() } }, opciones: aj.opciones || {} });
}
async function pbGuardarAuto() {
  const f = pb.fuentes?.[+$("#pb-fuente").value];
  if (!f || !pb.datos) return;
  pbLeerForm();
  await api("PUT", P(`/placas/${pbKey(f)}/ajustes`), { parametros: pb.defecto, parametros_seccion: pb.parSec,
    seleccion: [...pb.sel], hormigon: pb.horm });
}
async function cosGuardarAuto() {
  if (!cos.nombre || !cos.datos) return;
  await api("PUT", P(`/costaneras/${encodeURIComponent(cos.nombre)}/ajustes`), { parametros: cosParametros() });
}
$("#tab-secundarios").addEventListener("change", ev => {
  if (ev.target.matches("[data-cos], [data-perfil]")) autoGuardar("cos", cosGuardarAuto);
});
$("#tab-memoria").addEventListener("change", ev => {
  if (mc.opciones && ev.target.matches("input, select, textarea")) autoGuardar("mc", () => api("PUT", P("/memoria"), mcPedido()), 800);
});

// niveles: solo se guardan (sin recargar los planos, para no perder la celda en que se está escribiendo)
async function nivelesGuardarAuto() {
  const ns = nivelesEnPantalla();
  if (ns.some(n => !n.nombre)) return;                     // fila nueva aún sin nombre
  const r = await api("PUT", P("/distribucion"), { niveles: ns, usos: dist.usos });
  dist.niveles = ns;
  mostrarErroresEntradas(r.errores);
}
$("#tabla-niveles").addEventListener("change", () => autoGuardar("niveles", nivelesGuardarAuto));
// legos: la selección se guarda al cambiarla
function legosCambio() {
  $("#legos-estado").textContent = "guardando…";
  autoGuardar("legos", async () => {
    const r = await api("PUT", P("/legos"), legosElegidos());
    $("#legos-estado").textContent = "guardado ✓";
    mostrarErroresEntradas(r.errores);
    await cargarEntradas();
  });
}
// datos de la empresa (memoria y planos): se guardan al cambiarlos
for (const k of ["emp", "emp10"]) {
  $$(`[data-${k}]`).forEach(el => el.addEventListener("change", () => autoGuardar("empresa", async () => {
    const d = await api("GET", "/api/empresa");
    $$(`[data-${k}]`).forEach(x => { d[x.dataset[k]] = x.value.trim(); });
    await api("PUT", "/api/empresa", d);
  })));
}
