<script lang="ts">
const MAX_AWAKE = 6;
const awakeQueue: Array<() => void> = [];

function claim(fn: () => void) {
  const i = awakeQueue.indexOf(fn);
  if (i >= 0) awakeQueue.splice(i, 1);
  awakeQueue.push(fn);
  while (awakeQueue.length > MAX_AWAKE) awakeQueue.shift()?.();
}

function unclaim(fn: () => void) {
  const i = awakeQueue.indexOf(fn);
  if (i >= 0) awakeQueue.splice(i, 1);
}
</script>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { ThreeMFLoader } from 'three/examples/jsm/loaders/3MFLoader.js';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import type { GLTF } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { OBJLoader } from 'three/examples/jsm/loaders/OBJLoader.js';
import { PLYLoader } from 'three/examples/jsm/loaders/PLYLoader.js';
import { STLLoader } from 'three/examples/jsm/loaders/STLLoader.js';
import type { FileInfo } from '../files';
import { downloadFile, fetchFile, importFile } from '../orca';
import { toast } from '../store';
import { extOf, formatMm } from '../util';
import Icon from './Icon.vue';
import Spinner from './Spinner.vue';

const props = defineProps<{ file: FileInfo; name: string }>();
const emit = defineEmits<{ stale: [] }>();

const root = ref<HTMLElement | null>(null);
const host = ref<HTMLElement | null>(null);
const state = ref<'loading' | 'ready' | 'error'>('loading');
const error = ref('');
const awake = ref(false);
const poster = ref('');
const dims = ref('');
const showGrid = ref(true);
const wire = ref(false);
const full = ref(false);

let model: THREE.Group | null = null;
const size = new THREE.Vector3();
let renderer: THREE.WebGLRenderer | null = null;
let controls: OrbitControls | null = null;
let scene: THREE.Scene | null = null;
let camera: THREE.PerspectiveCamera | null = null;
let grid: THREE.GridHelper | null = null;
let target: THREE.Vector3 | null = null;
let observer: IntersectionObserver | null = null;
let resizer: ResizeObserver | null = null;
let visible = false;
let alive = true;

const cssVar = (name: string, fallback: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
const color = (value: string, fallback: string) => {
  const c = new THREE.Color();
  try { c.setStyle(value); } catch { c.setStyle(fallback); }
  return c;
};

function material(vertexColors = false) {
  return new THREE.MeshStandardMaterial({ color: vertexColors ? 0xffffff : color(cssVar('--orca-accent', '#26a69a'), '#26a69a'), vertexColors, metalness: 0.05, roughness: 0.55, side: THREE.DoubleSide });
}

async function parse(fmt: string, buf: ArrayBuffer): Promise<THREE.Object3D> {
  if (fmt === 'stl') {
    const g = new STLLoader().parse(buf);
    g.computeVertexNormals();
    return new THREE.Mesh(g, material(g.hasAttribute('color')));
  }
  if (fmt === 'ply') {
    const g = new PLYLoader().parse(buf);
    if (!g.hasAttribute('normal')) g.computeVertexNormals();
    return new THREE.Mesh(g, material(g.hasAttribute('color')));
  }
  if (fmt === 'obj') {
    const o = new OBJLoader().parse(new TextDecoder().decode(buf));
    o.traverse((c) => {
      const m = c as THREE.Mesh;
      if (!m.isMesh) return;
      m.geometry.computeVertexNormals();
      m.material = material();
    });
    return o;
  }
  if (fmt === '3mf') {
    const o = new ThreeMFLoader().parse(buf);
    const meshes: THREE.Mesh[] = [];
    o.traverse((c) => { if ((c as THREE.Mesh).isMesh) meshes.push(c as THREE.Mesh); });
    const plain = meshes.every((m) => {
      const mats = Array.isArray(m.material) ? m.material : [m.material];
      return mats.every((x) => !(x as THREE.MeshPhongMaterial).vertexColors && (x as THREE.MeshPhongMaterial).color?.getHex() === 0xffffff);
    });
    for (const m of meshes) {
      if (plain) m.material = material();
      else (Array.isArray(m.material) ? m.material : [m.material]).forEach((x) => { x.side = THREE.DoubleSide; });
    }
    return o;
  }
  if (fmt === 'glb' || fmt === 'gltf') {
    const gltf = await new Promise<GLTF>((resolve, reject) => new GLTFLoader().parse(buf, '', resolve, reject));
    const g = new THREE.Group();
    g.add(gltf.scene);
    g.rotation.x = Math.PI / 2;
    return g;
  }
  throw new Error(`Das Format .${fmt} kann nicht angezeigt werden.`);
}

function prepare(obj: THREE.Object3D) {
  const wrap = new THREE.Group();
  wrap.add(obj);
  wrap.updateMatrixWorld(true);
  const box = new THREE.Box3().setFromObject(wrap);
  if (box.isEmpty()) throw new Error('Das Modell ist leer.');
  const c = box.getCenter(new THREE.Vector3());
  obj.position.x -= c.x;
  obj.position.y -= c.y;
  obj.position.z -= box.min.z;
  box.getSize(size);
  dims.value = `${formatMm(size.x)} × ${formatMm(size.y)} × ${formatMm(size.z)} mm`;
  model = wrap;
}

async function load() {
  state.value = 'loading';
  error.value = '';
  let buf: ArrayBuffer;
  try {
    buf = await fetchFile(props.file.previewId ?? props.file.id);
  } catch (e) {
    if (!alive) return;
    state.value = 'error';
    error.value = e instanceof Error ? e.message : String(e);
    emit('stale');
    return;
  }
  try {
    const fmt = props.file.previewId ? 'stl' : props.file.ext || extOf(props.name);
    const obj = await parse(fmt.toLowerCase(), buf);
    if (!alive) return;
    prepare(obj);
    state.value = 'ready';
    if (visible || full.value) wake();
  } catch (e) {
    if (!alive) return;
    state.value = 'error';
    error.value = e instanceof Error ? e.message : String(e);
  }
}

function niceStep(span: number) {
  const raw = Math.max(span, 1) / 12;
  const p = 10 ** Math.floor(Math.log10(raw));
  const n = raw / p;
  return (n < 1.5 ? 1 : n < 3.5 ? 2 : n < 7.5 ? 5 : 10) * p;
}

function buildScene() {
  if (!model) return;
  scene = new THREE.Scene();
  camera = new THREE.PerspectiveCamera(35, 4 / 3, 0.1, 1e6);
  camera.up.set(0, 0, 1);
  const hemi = new THREE.HemisphereLight(0xffffff, 0x777777, 1.7);
  hemi.position.set(0, 0, 1);
  scene.add(hemi);
  const dir = new THREE.DirectionalLight(0xffffff, 1.7);
  dir.position.set(1, 1.5, 2);
  camera.add(dir);
  scene.add(camera);
  const step = niceStep(Math.max(size.x, size.y));
  const cells = Math.max(4, Math.ceil((Math.max(size.x, size.y) * 1.6) / step));
  const even = cells + (cells % 2);
  grid = new THREE.GridHelper(even * step, even, color(cssVar('--orca-muted', '#888888'), '#888888'), color(cssVar('--orca-border', '#cccccc'), '#cccccc'));
  grid.rotation.x = Math.PI / 2;
  grid.visible = showGrid.value;
  scene.add(grid);
  scene.add(model);
  fit();
}

function fit() {
  if (!camera) return;
  const r = Math.max(size.length() / 2, 1);
  const dist = (r / Math.sin((camera.fov * Math.PI) / 360)) * 1.08;
  const t = new THREE.Vector3(0, 0, size.z / 2);
  camera.position.copy(t).add(new THREE.Vector3(1, -1.3, 0.9).normalize().multiplyScalar(dist));
  camera.near = dist / 500;
  camera.far = dist * 60;
  camera.updateProjectionMatrix();
  target = t;
  if (controls) {
    controls.target.copy(t);
    controls.update();
  }
  render();
}

function render() {
  if (renderer && scene && camera) renderer.render(scene, camera);
}

function resize() {
  const el = host.value;
  if (!renderer || !el || !camera) return;
  const w = el.clientWidth;
  const h = el.clientHeight;
  if (!w || !h) return;
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
  render();
}

const sleepFn = () => sleep();

function wake() {
  const el = host.value;
  if (awake.value || !model || !el || state.value !== 'ready') return;
  claim(sleepFn);
  try {
    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  } catch (e) {
    unclaim(sleepFn);
    state.value = 'error';
    error.value = `WebGL nicht verfügbar: ${e instanceof Error ? e.message : String(e)}`;
    return;
  }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.domElement.className = 'gl';
  el.appendChild(renderer.domElement);
  if (!scene) buildScene();
  if (!camera) return;
  controls = new OrbitControls(camera, renderer.domElement);
  controls.target.copy(target ?? new THREE.Vector3(0, 0, size.z / 2));
  controls.update();
  controls.addEventListener('change', render);
  resizer = new ResizeObserver(resize);
  resizer.observe(el);
  awake.value = true;
  resize();
}

function sleep() {
  if (!renderer) return;
  render();
  try { poster.value = renderer.domElement.toDataURL('image/png'); } catch { }
  if (controls) {
    target = controls.target.clone();
    controls.dispose();
    controls = null;
  }
  resizer?.disconnect();
  resizer = null;
  renderer.dispose();
  renderer.forceContextLoss();
  renderer.domElement.remove();
  renderer = null;
  awake.value = false;
  unclaim(sleepFn);
}

function toggleFull() {
  full.value = !full.value;
  if (full.value) wake();
}

const key = (e: KeyboardEvent) => { if (e.key === 'Escape' && full.value) full.value = false; };

watch(showGrid, (v) => { if (grid) grid.visible = v; render(); });
watch(wire, (v) => {
  model?.traverse((c) => {
    const m = c as THREE.Mesh;
    if (!m.isMesh) return;
    (Array.isArray(m.material) ? m.material : [m.material]).forEach((x) => { (x as THREE.MeshStandardMaterial).wireframe = v; });
  });
  render();
});
watch(full, (v) => { if (!v && !visible) sleep(); });
watch(() => props.file.previewId ?? props.file.id, () => {
  sleep();
  scene = null;
  camera = null;
  model = null;
  target = null;
  poster.value = '';
  void load();
});

onMounted(() => {
  observer = new IntersectionObserver((entries) => {
    for (const e of entries) {
      visible = e.isIntersecting;
      if (visible) wake();
      else if (!full.value) sleep();
    }
  }, { rootMargin: '300px 0px' });
  if (root.value) observer.observe(root.value);
  window.addEventListener('keydown', key);
  void load();
});

onBeforeUnmount(() => {
  alive = false;
  observer?.disconnect();
  window.removeEventListener('keydown', key);
  sleep();
  model?.traverse((c) => {
    const m = c as THREE.Mesh;
    if (!m.isMesh) return;
    m.geometry.dispose();
    (Array.isArray(m.material) ? m.material : [m.material]).forEach((x) => x.dispose());
  });
  model = null;
  scene = null;
});

async function act(what: 'download' | 'import') {
  try {
    if (what === 'download') await downloadFile(props.file.id, props.file.name);
    else {
      await importFile(props.file.id, props.file.name);
      toast('info', `${props.file.name} wurde zum Slicer hinzugefügt.`);
    }
  } catch (e) {
    toast('error', `${props.file.name}: ${e instanceof Error ? e.message : String(e)}`);
  }
}
</script>

<template>
  <div ref="root" class="viewer card" :class="{ full }">
    <div ref="host" class="stage" @dblclick="fit">
      <img v-if="!awake && poster" :src="poster" class="poster" alt="">
      <div v-if="state === 'loading'" class="overlay"><Spinner />Lädt Modell…</div>
      <div v-else-if="state === 'error'" class="overlay err"><Icon name="alert" />{{ error }}</div>
      <div v-else-if="!awake && !poster" class="overlay"><Icon name="cube" :size="28" /></div>
      <div v-if="dims && state === 'ready'" class="dims">{{ dims }}</div>
    </div>
    <div class="toolbar">
      <span class="name" :title="file.name">{{ name }}</span>
      <button class="icon" :class="{ on: showGrid }" title="Gitter" aria-label="Gitter" :aria-pressed="showGrid" @click="showGrid = !showGrid"><Icon name="grid" :size="15" /></button>
      <button class="icon" :class="{ on: wire }" title="Drahtgitter" aria-label="Drahtgitter" :aria-pressed="wire" @click="wire = !wire"><Icon name="wire" :size="15" /></button>
      <button class="icon" :title="full ? 'Vollbild verlassen' : 'Vollbild'" :aria-label="full ? 'Vollbild verlassen' : 'Vollbild'" @click="toggleFull"><Icon :name="full ? 'shrink' : 'expand'" :size="15" /></button>
      <span class="sep" />
      <button class="small" title="Zum Slicer hinzufügen" @click="act('import')"><Icon name="plate" :size="14" />Zum Slicer</button>
      <button class="small" title="Herunterladen" @click="act('download')"><Icon name="down" :size="14" />Download</button>
    </div>
  </div>
</template>

<style scoped>
.viewer { width: 100%; max-width: 560px; overflow: hidden; display: flex; flex-direction: column; }
.stage { position: relative; width: 100%; aspect-ratio: 4 / 3; max-height: 360px; background: var(--surface); cursor: grab; touch-action: none; }
.stage:active { cursor: grabbing; }
.stage :deep(canvas.gl) { position: absolute; inset: 0; width: 100%; height: 100%; display: block; }
.poster { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; }
.overlay { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; gap: 8px; color: var(--muted); font-size: 13px; padding: 12px; text-align: center; }
.overlay.err { color: var(--danger); }
.dims { position: absolute; left: 8px; bottom: 8px; font: 11.5px var(--mono); background: color-mix(in srgb, var(--bg) 85%, transparent); border: 1px solid var(--border); padding: 2px 7px; border-radius: 6px; pointer-events: none; }
.toolbar { display: flex; align-items: center; gap: 2px; padding: 5px 6px 5px 10px; border-top: 1px solid var(--border); }
.name { flex: 1; min-width: 0; font-weight: 600; font-size: 13px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-right: 4px; }
.toolbar .icon { padding: 5px; }
.toolbar .on { color: var(--accent); }
.toolbar .small { padding: 4px 8px; font-size: 12px; margin-left: 4px; }
.sep { width: 1px; height: 18px; background: var(--border); margin: 0 4px; }
.viewer.full { position: fixed; inset: 8px; z-index: 70; max-width: none; box-shadow: 0 12px 40px rgba(0, 0, 0, 0.3); }
.viewer.full .stage { aspect-ratio: auto; max-height: none; flex: 1; }
@media (max-width: 480px) { .toolbar .small { padding: 4px 6px; } }
</style>
