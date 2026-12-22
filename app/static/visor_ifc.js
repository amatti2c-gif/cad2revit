// Vista preliminar del modelo IFC (pestaña «Planos IFC»): malla liviana del servidor coloreada por estructura independiente.
// IFC (x, y, z) -> three (x, z, -y).
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { crearTriedro } from "./ejes3d.js";

export const COLORES_EST = ["#2563eb", "#d97706", "#059669", "#db2777", "#7c3aed", "#0891b2", "#65a30d", "#dc2626", "#4b5563",
  "#b45309", "#0f766e", "#9333ea"];
const GRIS = "#9aa3ad";
let ctx = null;

function iniciar(contenedor) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  contenedor.replaceChildren(renderer.domElement);
  const escena = new THREE.Scene();
  const camara = new THREE.PerspectiveCamera(40, 1, 0.1, 5000);
  const controles = new OrbitControls(camara, renderer.domElement);
  controles.enableDamping = true;
  escena.add(new THREE.HemisphereLight(0xffffff, 0x8a8f99, 1.2));
  const sol = new THREE.DirectionalLight(0xffffff, 1.3);
  sol.position.set(40, 80, 30);
  escena.add(sol);
  const grupo = new THREE.Group();
  escena.add(grupo);
  const ajustar = () => {
    const w = contenedor.clientWidth, h = contenedor.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    camara.aspect = w / h;
    camara.updateProjectionMatrix();
  };
  new ResizeObserver(ajustar).observe(contenedor);
  ajustar();
  const triedro = crearTriedro(renderer, camara);
  renderer.setAnimationLoop(() => { controles.update(); renderer.render(escena, camara); triedro.render(); });
  return { renderer, escena, camara, controles, grupo, contenedor, mallas: [] };
}

/** Lee el binario del servidor: "MALL", largo de la cabecera, cabecera JSON, vértices Float32 y caras Uint32. */
export function leerMalla(buf) {
  const dv = new DataView(buf);
  if (String.fromCharCode(...new Uint8Array(buf, 0, 4)) !== "MALL") throw new Error("Malla inválida");
  const n = dv.getUint32(4, true);
  const cab = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 8, n)));
  const nv = cab.elementos.reduce((s, e) => Math.max(s, e[2] + e[3]), 0);
  const verts = new Float32Array(buf, 8 + n, nv * 3);
  const caras = new Uint32Array(buf, 8 + n + nv * 12);
  return { ...cab, verts, caras };
}

/** Dibuja la malla; estructuraDe: guid → índice de estructura (o undefined = fuera de las estructuras). */
export function mostrar(contenedor, malla, estructuraDe, visibles) {
  if (!ctx || ctx.contenedor !== contenedor) ctx = iniciar(contenedor);
  ctx.grupo.clear();
  ctx.mallas = [];
  // una geometría por estructura (y una gris para lo que no pertenece a ninguna): pocas llamadas de dibujo
  const porGrupo = new Map();
  for (const e of malla.elementos) {
    const k = estructuraDe[e[0]] ?? -1;
    if (!porGrupo.has(k)) porGrupo.set(k, []);
    porGrupo.get(k).push(e);
  }
  for (const [k, els] of porGrupo) {
    const nv = els.reduce((s, e) => s + e[3], 0), nc = els.reduce((s, e) => s + e[5], 0);
    const pos = new Float32Array(nv * 3), idx = new Uint32Array(nc);
    let ov = 0, oc = 0;
    for (const [, , v0, n, c0, m] of els) {
      // IFC (x, y, z) -> three (x, z, -y)
      for (let i = 0; i < n; i++) {
        const a = (v0 + i) * 3, b = (ov + i) * 3;
        pos[b] = malla.verts[a]; pos[b + 1] = malla.verts[a + 2]; pos[b + 2] = -malla.verts[a + 1];
      }
      for (let j = 0; j < m; j++) idx[oc + j] = malla.caras[c0 + j] - v0 + ov;
      ov += n; oc += m;
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
    geo.setIndex(new THREE.BufferAttribute(idx, 1));
    geo.computeVertexNormals();
    const color = k < 0 ? GRIS : COLORES_EST[k % COLORES_EST.length];
    const m = new THREE.Mesh(geo, new THREE.MeshStandardMaterial({ color, roughness: 0.8, metalness: 0.05, side: THREE.DoubleSide,
      transparent: k < 0, opacity: k < 0 ? 0.45 : 1 }));
    m.userData.estructura = k;
    m.visible = k < 0 || !visibles || visibles.has(k);
    ctx.grupo.add(m);
    ctx.mallas.push(m);
  }
  encuadrar();
}

export function visibilidad(visibles) {
  if (!ctx) return;
  for (const m of ctx.mallas) m.visible = m.userData.estructura < 0 || visibles.has(m.userData.estructura);
}

/** Encuadra todo o una estructura (caja IFC {x0, y0, x1, y1, z0, z1} relativa al origen de la malla). modo: "3d" | "planta". */
export function encuadrar(caja = null, modo = "3d") {
  if (!ctx) return;
  let b;
  if (caja) b = new THREE.Box3(new THREE.Vector3(caja.x0, caja.z0, -caja.y1), new THREE.Vector3(caja.x1, caja.z1, -caja.y0));
  else b = new THREE.Box3().setFromObject(ctx.grupo);
  if (b.isEmpty()) return;
  const c = b.getCenter(new THREE.Vector3()), r = b.getSize(new THREE.Vector3()).length() / 2 || 10;
  const d = r / Math.tan((ctx.camara.fov * Math.PI) / 360) * (modo === "planta" ? 1.0 : 0.8);
  ctx.controles.target.copy(c);
  if (modo === "planta") ctx.camara.position.set(c.x, c.y + d, c.z + 0.001);
  else ctx.camara.position.set(c.x - d * 0.55, c.y + d * 0.6, c.z + d * 0.6);
  ctx.camara.near = d / 500; ctx.camara.far = d * 10;
  ctx.camara.updateProjectionMatrix();
  ctx.controles.update();
}
