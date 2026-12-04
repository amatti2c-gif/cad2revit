// Orientación de una vista 3D de lámina: el modelo (malla liviana del IFC) en proyección paralela, como sale en el
// plano; se gira con el mouse y se devuelve la dirección de la mirada (azimut y elevación, grados, ejes del IFC).
// IFC (x, y, z) -> three (x, z, -y).
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { leerMalla } from "./visor_ifc.js";

let mallaCache = null, mallaUrl = null;

async function cargarMalla(url) {
  if (mallaCache && mallaUrl === url) return mallaCache;
  const r = await fetch(url);
  if (!r.ok) throw new Error("La vista preliminar del modelo aún no está lista");
  mallaCache = leerMalla(await r.arrayBuffer());
  mallaUrl = url;
  return mallaCache;
}

/** Azimut y elevación (grados) de la posición de la cámara respecto del centro, en ejes del IFC. Por defecto: suroeste. */
export function direccionDe(v) {
  if (v.azimut != null && v.elevacion != null) return { az: +v.azimut, el: +v.elevacion };
  const esq = { SO: 225, SE: 315, NE: 45, NO: 135 }[v.direccion || "SO"] ?? 225;
  return { az: esq, el: +(Math.atan(0.8 / Math.SQRT2) * 180 / Math.PI).toFixed(1) };
}

/**
 * Abre el visor sobre `contenedor`. op: { url, zona ({x0,y0,x1,y1}), estructura (índice o null), estructuraDe, v (vista),
 * alCambiar({az, el}) }. Devuelve { cerrar(), fijar(az, el), leer() }.
 */
export async function abrir(contenedor, op) {
  const malla = await cargarMalla(op.url);
  const org = malla.origen || [0, 0, 0];
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  contenedor.replaceChildren(renderer.domElement);
  const escena = new THREE.Scene();
  escena.add(new THREE.HemisphereLight(0xffffff, 0x8a8f99, 1.3));
  const sol = new THREE.DirectionalLight(0xffffff, 1.2);
  escena.add(sol);
  // solo la estructura de la vista (si se conoce); si no, todo el modelo
  const els = malla.elementos.filter(e => op.estructura == null || op.estructuraDe?.[e[0]] === op.estructura);
  const nv = els.reduce((s, e) => s + e[3], 0), nc = els.reduce((s, e) => s + e[5], 0);
  const pos = new Float32Array(nv * 3), idx = new Uint32Array(nc);
  let ov = 0, oc = 0;
  for (const [, , v0, n, c0, m] of els) {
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
  const mesh = new THREE.Mesh(geo, new THREE.MeshStandardMaterial({ color: "#b9c2cc", roughness: 0.85, side: THREE.DoubleSide,
    polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 }));
  escena.add(mesh);
  escena.add(new THREE.LineSegments(new THREE.EdgesGeometry(geo, 25), new THREE.LineBasicMaterial({ color: "#1f2937" })));
  // centro: el de la zona de la vista (en coordenadas de la malla) o el del modelo mostrado
  const caja = new THREE.Box3().setFromObject(mesh);
  const c = caja.getCenter(new THREE.Vector3());
  if (op.zona) { c.x = (op.zona.x0 + op.zona.x1) / 2 - org[0]; c.z = -((op.zona.y0 + op.zona.y1) / 2 - org[1]); }
  const R = Math.max(caja.getSize(new THREE.Vector3()).length() / 2, 1);
  const camara = new THREE.OrthographicCamera(-R, R, R, -R, -R * 20, R * 20);
  const ctl = new OrbitControls(camara, renderer.domElement);
  ctl.target.copy(c);
  ctl.enablePan = false;
  ctl.enableDamping = true;
  ctl.minPolarAngle = 5 * Math.PI / 180;                 // elevación hasta ±85°, como el dibujo (necesita un «arriba»)
  ctl.maxPolarAngle = Math.PI - 5 * Math.PI / 180;
  const ajustar = () => {
    const w = contenedor.clientWidth, h = contenedor.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    const k = w / h;
    camara.left = -R * k; camara.right = R * k; camara.top = R; camara.bottom = -R;
    camara.updateProjectionMatrix();
  };
  const ro = new ResizeObserver(ajustar);
  ro.observe(contenedor);
  ajustar();
  const fijar = (az, el) => {
    const a = az * Math.PI / 180, e = el * Math.PI / 180;
    // IFC (cos e cos a, cos e sin a, sin e) -> three (x, z, -y)
    camara.position.set(c.x + 3 * R * Math.cos(e) * Math.cos(a), c.y + 3 * R * Math.sin(e), c.z - 3 * R * Math.cos(e) * Math.sin(a));
    camara.lookAt(c);
    ctl.update();
  };
  const leer = () => {
    const o = camara.position.clone().sub(ctl.target);
    const ox = o.x, oy = -o.z, oz = o.y, L = Math.hypot(ox, oy, oz) || 1;
    let az = Math.atan2(oy, ox) * 180 / Math.PI;
    if (az < 0) az += 360;
    return { az: Math.round(az * 10) / 10, el: Math.round(Math.asin(oz / L) * 1800 / Math.PI) / 10 };
  };
  const d0 = direccionDe(op.v || {});
  fijar(d0.az, d0.el);
  ctl.addEventListener("change", () => op.alCambiar?.(leer()));
  renderer.setAnimationLoop(() => {
    ctl.update();
    sol.position.copy(camara.position);
    renderer.render(escena, camara);
  });
  op.alCambiar?.(leer());
  return {
    fijar, leer,
    cerrar() { renderer.setAnimationLoop(null); ro.disconnect(); ctl.dispose(); geo.dispose(); renderer.dispose(); contenedor.replaceChildren(); },
  };
}
