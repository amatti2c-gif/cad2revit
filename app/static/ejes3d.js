// Triedro de referencia (X rojo, Y verde, Z azul) en la esquina inferior izquierda de un visor 3D: gira con la cámara,
// como en SAP2000. Ejes del análisis (x, y, z) con z vertical -> three (x, z, -y).
import * as THREE from "three";

const EJES = [["X", 0xd0302a, "#d0302a", [1, 0, 0]], ["Y", 0x1b8e2e, "#1b8e2e", [0, 0, -1]], ["Z", 0x2d6cdf, "#2d6cdf", [0, 1, 0]]];

function etiqueta(texto, color) {
  const c = document.createElement("canvas");
  c.width = c.height = 64;
  const g = c.getContext("2d");
  g.font = "bold 44px system-ui, sans-serif";
  g.textAlign = "center";
  g.textBaseline = "middle";
  g.lineWidth = 6;
  g.strokeStyle = "rgba(255,255,255,0.9)";
  g.strokeText(texto, 32, 34);
  g.fillStyle = color;
  g.fillText(texto, 32, 34);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, depthTest: false }));
  s.scale.set(0.6, 0.6, 1);
  return s;
}

export function crearTriedro(renderer, camara, tam = 140) {
  const escena = new THREE.Scene();
  const cam = new THREE.OrthographicCamera(-1.7, 1.7, 1.7, -1.7, 0.1, 20);
  for (const [t, c, css, d] of EJES) {
    const dir = new THREE.Vector3(...d);
    const m = new THREE.MeshBasicMaterial({ color: c });
    const palo = new THREE.Mesh(new THREE.CylinderGeometry(0.06, 0.06, 0.8, 12), m);
    const punta = new THREE.Mesh(new THREE.ConeGeometry(0.15, 0.3, 16), m);
    const q = new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), dir);
    palo.quaternion.copy(q); palo.position.copy(dir.clone().multiplyScalar(0.4));
    punta.quaternion.copy(q); punta.position.copy(dir.clone().multiplyScalar(0.95));
    escena.add(palo, punta);
    const e = etiqueta(t, css);
    e.position.copy(dir.clone().multiplyScalar(1.4));
    escena.add(e);
  }
  escena.add(new THREE.Mesh(new THREE.SphereGeometry(0.08, 12, 8), new THREE.MeshBasicMaterial({ color: 0x555555 })));
  const v = new THREE.Vector3(), tamano = new THREE.Vector2();
  return {
    render() {
      camara.getWorldDirection(v);
      cam.position.copy(v).multiplyScalar(-5);
      cam.quaternion.copy(camara.quaternion);
      renderer.getSize(tamano);
      const s = Math.min(tam, tamano.x / 3, tamano.y / 3);
      renderer.autoClear = false;
      renderer.clearDepth();
      renderer.setScissorTest(true);
      renderer.setScissor(6, 6, s, s);
      renderer.setViewport(6, 6, s, s);
      renderer.render(escena, cam);
      renderer.setScissorTest(false);
      renderer.setViewport(0, 0, tamano.x, tamano.y);
      renderer.autoClear = true;
    },
  };
}
