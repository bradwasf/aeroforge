/**
 * three.js scene controller for the 3-D viewport (framework-agnostic; React wraps it).
 *
 * Input meshes are in the AeroForge structural frame and are converted exactly once, by
 * `structBufferToThree` (src/lib/frames.ts), when buffers are created. Nothing else in the
 * viewport knows about the structural frame except the axes indicator labels, which use the
 * same mapping.
 */
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { structBufferToThree, structToThree } from '../lib/frames';

export interface ComponentMesh {
  /** Unique component name within the mesh. */
  id: string;
  label: string;
  kind: string;
  /** JSON pointer of the model object it was built from (selection target), if known. */
  path: string | null;
  parent: string | null;
  /** Packed xyz vertex positions, structural frame, metres. */
  positions: ArrayLike<number>;
  /** Triangle vertex indices. */
  indices: ArrayLike<number>;
}

export interface SceneColors {
  bg: string;
  grid: string;
  surface: string;
  control: string;
  selected: string;
  edge: string;
}

type Projection = 'perspective' | 'orthographic';

export class ViewportScene {
  readonly renderer: THREE.WebGLRenderer;
  private scene = new THREE.Scene();
  private persp = new THREE.PerspectiveCamera(35, 1, 0.01, 1e5);
  private ortho = new THREE.OrthographicCamera(-1, 1, 1, -1, -1e5, 1e5);
  private camera: THREE.PerspectiveCamera | THREE.OrthographicCamera = this.persp;
  private controls: OrbitControls;
  private root = new THREE.Group();
  private grid: THREE.GridHelper | null = null;
  private meshes = new Map<string, THREE.Mesh>();
  private edges = new Map<string, THREE.LineSegments>();
  private raycaster = new THREE.Raycaster();
  private gizmoScene = new THREE.Scene();
  private gizmoCam = new THREE.OrthographicCamera(-1.6, 1.6, 1.6, -1.6, -10, 10);
  private selected: string | null = null;
  private frame = 0;
  private dirty = true;
  private resizeObs: ResizeObserver;
  private colors: SceneColors;
  private bounds = new THREE.Box3();
  onPick: ((id: string | null) => void) | null = null;

  constructor(
    private host: HTMLElement,
    colors: SceneColors,
  ) {
    this.colors = colors;
    this.renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.renderer.autoClear = false;
    host.appendChild(this.renderer.domElement);
    this.renderer.domElement.tabIndex = 0;
    this.renderer.domElement.setAttribute('aria-label', '3-D viewport');

    this.scene.add(this.root);
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x666670, 1.6));
    const sun = new THREE.DirectionalLight(0xffffff, 1.4);
    sun.position.set(4, 8, 6);
    this.scene.add(sun);

    this.persp.position.set(10, 6, 12);
    this.controls = new OrbitControls(this.persp, this.renderer.domElement);
    this.controls.enableDamping = false;
    this.controls.addEventListener('change', () => (this.dirty = true));
    this.buildGizmo();
    this.applyColors();

    this.resizeObs = new ResizeObserver(() => this.resize());
    this.resizeObs.observe(host);
    this.resize();

    let down: { x: number; y: number } | null = null;
    this.renderer.domElement.addEventListener('pointerdown', (e) => (down = { x: e.clientX, y: e.clientY }));
    this.renderer.domElement.addEventListener('pointerup', (e) => {
      if (down && Math.hypot(e.clientX - down.x, e.clientY - down.y) < 4) this.pick(e);
      down = null;
    });

    const loop = () => {
      this.frame = requestAnimationFrame(loop);
      if (!this.dirty) return;
      this.dirty = false;
      this.render();
    };
    loop();
  }

  dispose(): void {
    cancelAnimationFrame(this.frame);
    this.resizeObs.disconnect();
    this.controls.dispose();
    this.clearMeshes();
    this.renderer.dispose();
    this.renderer.domElement.remove();
  }

  setColors(c: SceneColors): void {
    this.colors = c;
    this.applyColors();
  }

  private applyColors() {
    this.renderer.setClearColor(new THREE.Color(this.colors.bg), 1);
    for (const m of this.meshes.values()) (m.material as THREE.MeshStandardMaterial).color.set(this.surfaceColor(m));
    this.setSelected(this.selected);
    for (const e of this.edges.values()) (e.material as THREE.LineBasicMaterial).color.set(this.colors.edge);
    this.rebuildGrid();
    this.dirty = true;
  }

  private rebuildGrid() {
    if (this.grid) {
      this.scene.remove(this.grid);
      this.grid.geometry.dispose();
      (this.grid.material as THREE.Material).dispose();
    }
    const size = Math.max(2, Math.ceil(this.bounds.isEmpty() ? 10 : this.bounds.getSize(new THREE.Vector3()).length() * 1.5));
    this.grid = new THREE.GridHelper(size, Math.min(100, size), this.colors.grid, this.colors.grid);
    const y = this.bounds.isEmpty() ? 0 : this.bounds.min.y - 0.01 * size;
    this.grid.position.y = y;
    (this.grid.material as THREE.Material).transparent = true;
    (this.grid.material as THREE.Material).opacity = 0.6;
    this.scene.add(this.grid);
  }

  private clearMeshes() {
    for (const m of this.meshes.values()) {
      m.geometry.dispose();
      (m.material as THREE.Material).dispose();
    }
    for (const e of this.edges.values()) {
      e.geometry.dispose();
      (e.material as THREE.Material).dispose();
    }
    this.root.clear();
    this.meshes.clear();
    this.edges.clear();
  }

  /** Replace all geometry. Returns the number of triangles loaded. */
  setMeshes(list: ComponentMesh[], refit: boolean): number {
    this.clearMeshes();
    let tris = 0;
    for (const c of list) {
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.BufferAttribute(structBufferToThree(c.positions), 3));
      g.setIndex(Array.from(c.indices));
      g.computeVertexNormals();
      tris += c.indices.length / 3;
      const mat = new THREE.MeshStandardMaterial({
        color: c.kind === 'control_surface' ? this.colors.control : this.colors.surface,
        metalness: 0.05,
        roughness: 0.75,
        side: THREE.DoubleSide,
        polygonOffset: true,
        polygonOffsetFactor: 1,
        polygonOffsetUnits: 1,
      });
      const mesh = new THREE.Mesh(g, mat);
      mesh.userData.id = c.id;
      mesh.userData.path = c.path;
      mesh.userData.kind = c.kind;
      this.root.add(mesh);
      this.meshes.set(c.id, mesh);
      const e = new THREE.LineSegments(new THREE.EdgesGeometry(g, 25), new THREE.LineBasicMaterial({ color: this.colors.edge, transparent: true, opacity: 0.55 }));
      this.root.add(e);
      this.edges.set(c.id, e);
    }
    this.bounds.setFromObject(this.root);
    this.rebuildGrid();
    this.setSelected(this.selected);
    if (refit) this.fit();
    this.dirty = true;
    return tris;
  }

  /** Highlight every component built from `path` or from an object below it. */
  setSelected(path: string | null): void {
    this.selected = path;
    for (const m of this.meshes.values()) {
      const p = m.userData.path as string | null;
      const on = !!path && !!p && (p === path || p.startsWith(path + '/'));
      const mat = m.material as THREE.MeshStandardMaterial;
      mat.color.set(on ? this.colors.selected : this.surfaceColor(m));
      mat.emissive.set(on ? this.colors.selected : '#000000');
      mat.emissiveIntensity = on ? 0.25 : 0;
    }
    this.dirty = true;
  }

  private surfaceColor(m: THREE.Mesh): string {
    return m.userData.kind === 'control_surface' ? this.colors.control : this.colors.surface;
  }

  setProjection(p: Projection): void {
    const prev = this.camera;
    const next = p === 'perspective' ? this.persp : this.ortho;
    if (prev === next) return;
    next.position.copy(prev.position);
    next.quaternion.copy(prev.quaternion);
    this.camera = next;
    this.controls.object = next;
    this.resize();
    this.fit();
  }

  get projection(): Projection {
    return this.camera === this.persp ? 'perspective' : 'orthographic';
  }

  /** Standard views, named in the structural frame. */
  view(name: 'iso' | 'front' | 'top' | 'side'): void {
    const dirStruct: Record<typeof name, [number, number, number]> = {
      iso: [-1, 0.9, 0.7], // from ahead-right-above (−x is forward)
      front: [-1, 0, 0], // looking aft from ahead of the nose
      top: [0, 0, 1],
      side: [0, 1, 0], // from starboard
    };
    const d = new THREE.Vector3(...structToThree(dirStruct[name])).normalize();
    this.fit(d);
  }

  fit(direction?: THREE.Vector3): void {
    const box = this.bounds.isEmpty() ? new THREE.Box3(new THREE.Vector3(-1, -1, -1), new THREE.Vector3(1, 1, 1)) : this.bounds;
    const center = box.getCenter(new THREE.Vector3());
    const radius = Math.max(1e-3, box.getSize(new THREE.Vector3()).length() / 2);
    const dir = direction ?? this.camera.position.clone().sub(this.controls.target).normalize();
    if (dir.lengthSq() < 1e-12) dir.set(1, 0.6, 1).normalize();
    const dist = radius / Math.sin(THREE.MathUtils.degToRad(this.persp.fov / 2));
    this.camera.up.set(0, 1, 0);
    if (Math.abs(dir.y) > 0.999) this.camera.up.set(...structToThree([-1, 0, 0])); // top view: nose up on screen
    this.camera.position.copy(center).addScaledVector(dir, dist * 1.05);
    this.controls.target.copy(center);
    this.persp.near = dist / 100;
    this.persp.far = dist * 100;
    this.persp.updateProjectionMatrix();
    this.orthoHalf = radius * 1.1;
    this.resize();
    this.camera.lookAt(center);
    this.controls.update();
    this.dirty = true;
  }

  private orthoHalf = 5;

  private resize() {
    const w = Math.max(1, this.host.clientWidth);
    const h = Math.max(1, this.host.clientHeight);
    this.renderer.setSize(w, h, false);
    this.renderer.domElement.style.width = '100%';
    this.renderer.domElement.style.height = '100%';
    const a = w / h;
    this.persp.aspect = a;
    this.persp.updateProjectionMatrix();
    this.ortho.left = -this.orthoHalf * a;
    this.ortho.right = this.orthoHalf * a;
    this.ortho.top = this.orthoHalf;
    this.ortho.bottom = -this.orthoHalf;
    this.ortho.updateProjectionMatrix();
    this.dirty = true;
  }

  private pick(e: PointerEvent) {
    const r = this.renderer.domElement.getBoundingClientRect();
    const ndc = new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
    this.raycaster.setFromCamera(ndc, this.camera);
    const hit = this.raycaster.intersectObjects([...this.meshes.values()], false)[0];
    this.onPick?.((hit?.object.userData.path as string | null | undefined) ?? null);
  }

  /** Axes indicator: structural +x (aft), +y (right), +z (up), drawn with the frame mapping. */
  private buildGizmo() {
    const axes: [string, [number, number, number], number][] = [
      ['x', [1, 0, 0], 0xd9534f],
      ['y', [0, 1, 0], 0x4caf50],
      ['z', [0, 0, 1], 0x4a7bd0],
    ];
    for (const [label, v, color] of axes) {
      const dir = new THREE.Vector3(...structToThree(v));
      this.gizmoScene.add(new THREE.ArrowHelper(dir, new THREE.Vector3(), 1, color, 0.25, 0.14));
      const c = document.createElement('canvas');
      c.width = c.height = 64;
      const ctx = c.getContext('2d');
      if (ctx) {
        ctx.fillStyle = `#${color.toString(16).padStart(6, '0')}`;
        ctx.font = 'bold 44px ui-monospace, monospace';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText(label, 32, 34);
      }
      const sprite = new THREE.Sprite(new THREE.SpriteMaterial({ map: new THREE.CanvasTexture(c), depthTest: false }));
      sprite.position.copy(dir.multiplyScalar(1.35));
      sprite.scale.setScalar(0.45);
      this.gizmoScene.add(sprite);
    }
  }

  private render() {
    const r = this.renderer;
    // setViewport/setScissor take CSS pixels (three.js applies the pixel ratio itself)
    const size = r.getSize(new THREE.Vector2());
    const w = size.x;
    const h = size.y;
    r.setViewport(0, 0, w, h);
    r.setScissorTest(false);
    r.clear();
    r.render(this.scene, this.camera);
    // axes indicator in the lower-right corner, rotated with the main camera
    const s = Math.round(Math.min(w, h) * 0.18);
    r.setViewport(w - s - 8, 8, s, s);
    r.setScissor(w - s - 8, 8, s, s);
    r.setScissorTest(true);
    r.clearDepth();
    this.gizmoCam.position.copy(this.camera.position).sub(this.controls.target).normalize().multiplyScalar(5);
    this.gizmoCam.up.copy(this.camera.up);
    this.gizmoCam.lookAt(0, 0, 0);
    r.render(this.gizmoScene, this.gizmoCam);
    r.setScissorTest(false);
  }

  /** PNG data URL of the current view (used for report snapshots / screenshots). */
  snapshot(): string {
    this.render();
    return this.renderer.domElement.toDataURL('image/png');
  }
}
