<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { ROLE_COLORS, OPTION_COLORS, RANGE_PALETTE, colorVertices, computeRanges, drawMasks, hexToRgb, type ColorRange, type Ranges, type ViewType, type Visibility } from '@preview/colors';
import type { PreviewData } from '@preview/preview-data';
import { spacedTime } from '@preview/format';
import { SegmentRenderer } from '@preview/renderer';
import type { FileInfo } from '../files';
import { ROLE_LABELS, VIEW_LABELS, VIEW_UNITS, loadGcode, parseParams, type Camera } from '../gcode';
import { claim, unclaim } from '../gl-budget';
import { downloadFile, fetchFile } from '../orca';
import { toast } from '../store';
import { formatMm } from '../util';
import Icon from './Icon.vue';
import Spinner from './Spinner.vue';

const props = defineProps<{ file: FileInfo; name: string; query: string }>();
const emit = defineEmits<{ stale: [] }>();

const BASE_VIEWS: ViewType[] = ['feature', 'filament', 'speed', 'height', 'width', 'flow', 'layer_time', 'fan', 'temperature', 'acceleration'];
const RANGE_OF: Partial<Record<ViewType, keyof Ranges>> = {
  speed: 'speed', actual_speed: 'actualSpeed', height: 'height', width: 'width', flow: 'flow', actual_flow: 'actualFlow', fan: 'fan',
  temperature: 'temperature', acceleration: 'acceleration', jerk: 'jerk', pressure_advance: 'pa', layer_time: 'layerTime', layer_time_log: 'layerTimeLog',
};

const root = ref<HTMLElement | null>(null);
const host = ref<HTMLElement | null>(null);
const state = ref<'idle' | 'loading' | 'ready' | 'error'>('idle');
const progress = ref(0);
const error = ref('');
const awake = ref(false);
const poster = ref('');
const full = ref(false);
const showGrid = ref(true);
const showLegend = ref(true);
const view = ref<ViewType>('feature');
const lo = ref(0);
const hi = ref(0);
const single = ref(false);
const layerCount = ref(0);
const hidden = ref(new Set<number>());
const options = ref({ travel: false, wipe: false, retract: false, unretract: false, seam: false });
const data = shallowRef<PreviewData | null>(null);
const ranges = shallowRef<Ranges | null>(null);

let renderer: THREE.WebGLRenderer | null = null;
let segments: SegmentRenderer | null = null;
let controls: OrbitControls | null = null;
let scene: THREE.Scene | null = null;
let camera: THREE.PerspectiveCamera | null = null;
let grid: THREE.GridHelper | null = null;
let saved: { pos: THREE.Vector3; target: THREE.Vector3 } | null = null;
let observer: IntersectionObserver | null = null;
let resizer: ResizeObserver | null = null;
let loader: { cancel(): void } | null = null;
let visible = false;
let alive = true;

const params = computed(() => parseParams(props.query));
const vis = computed<Visibility>(() => ({ ...options.value, hiddenRoles: hidden.value }));

const cssVar = (name: string, fallback: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
const color = (value: string, fallback: string) => {
  const c = new THREE.Color();
  try { c.setStyle(value); } catch { c.setStyle(fallback); }
  return c;
};
const rgb = (c: number[]) => `rgb(${c[0]}, ${c[1]}, ${c[2]})`;

function applyParams() {
  const d = data.value;
  const p = params.value;
  view.value = p.view ?? 'feature';
  options.value = { travel: p.show.has('travel'), wipe: p.show.has('wipe'), retract: p.show.has('retract'), unretract: p.show.has('unretract'), seam: p.show.has('seam') };
  const h = new Set<number>(p.hidden);
  if (p.roles) for (let r = 1; r < ROLE_LABELS.length; ++r) if (!p.roles.has(r)) h.add(r);
  hidden.value = h;
  const n = d?.layers.length ?? 0;
  const clamp = (v: number) => Math.min(Math.max(v, 0), Math.max(0, n - 1));
  if (p.layers) {
    lo.value = clamp(p.layers[0] - 1);
    hi.value = clamp((p.layers[1] ?? n) - 1);
  } else {
    lo.value = 0;
    hi.value = Math.max(0, n - 1);
  }
  single.value = n > 1 && lo.value === hi.value;
}

async function load() {
  if (state.value !== 'idle') return;
  state.value = 'loading';
  error.value = '';
  progress.value = 0;
  let buf: ArrayBuffer;
  try {
    buf = await fetchFile(props.file.id);
  } catch (e) {
    if (!alive) return;
    state.value = 'error';
    error.value = e instanceof Error ? e.message : String(e);
    emit('stale');
    return;
  }
  if (!alive) return;
  try {
    const job = loadGcode(new Blob([buf]), (d) => { progress.value = d.n ? d.loaded / d.n : 0; });
    loader = job;
    const d = await job.done;
    loader = null;
    if (!alive) return;
    if (!d.layers.length || !Number.isFinite(d.bbox.min[0])) throw new Error('Im G-Code wurden keine Druckbewegungen gefunden.');
    data.value = d;
    layerCount.value = d.layers.length;
    applyParams();
    ranges.value = computeRanges(d, vis.value);
    state.value = 'ready';
    if (visible || full.value) wake();
  } catch (e) {
    loader = null;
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
  const d = data.value!;
  scene = new THREE.Scene();
  camera = new THREE.PerspectiveCamera(35, 4 / 3, 0.1, 1e6);
  camera.up.set(0, 0, 1);
  const sx = d.bbox.max[0] - d.bbox.min[0], sy = d.bbox.max[1] - d.bbox.min[1];
  const step = niceStep(Math.max(sx, sy));
  const cells = Math.max(4, Math.ceil((Math.max(sx, sy) * 1.6) / step));
  const even = cells + (cells % 2);
  grid = new THREE.GridHelper(even * step, even, color(cssVar('--orca-muted', '#888888'), '#888888'), color(cssVar('--orca-border', '#cccccc'), '#cccccc'));
  grid.rotation.x = Math.PI / 2;
  grid.position.set((d.bbox.min[0] + d.bbox.max[0]) / 2, (d.bbox.min[1] + d.bbox.max[1]) / 2, 0);
  grid.visible = showGrid.value;
  scene.add(grid);
}

const DIRECTIONS: Record<Camera, [number, number, number]> = {
  iso: [1, -1.3, 0.9], top: [0, -1e-3, 1], bottom: [0, 1e-3, -1], front: [0, -1, 0], back: [0, 1, 0], left: [-1, 0, 0], right: [1, 0, 0],
};

function fit() {
  const d = data.value;
  if (!camera || !d) return;
  const p = params.value;
  const zTop = d.layers[hi.value]?.z ?? d.bbox.max[2];
  const zBottom = lo.value > 0 ? (d.layers[lo.value - 1]?.z ?? d.bbox.min[2]) : Math.min(d.bbox.min[2], 0);
  const min = new THREE.Vector3(d.bbox.min[0], d.bbox.min[1], zBottom);
  const max = new THREE.Vector3(d.bbox.max[0], d.bbox.max[1], Math.max(zTop, zBottom + 0.1));
  const size = max.clone().sub(min);
  const t = min.clone().add(max).multiplyScalar(0.5);
  if (p.focus) {
    t.x = p.focus[0];
    t.y = p.focus[1];
    t.z = p.focus[2] ?? zTop;
  }
  const r = Math.max(size.length() / 2, 1);
  const dist = ((r / Math.sin((camera.fov * Math.PI) / 360)) * 1.08) / (p.zoom ?? 1);
  camera.position.copy(t).add(new THREE.Vector3(...DIRECTIONS[p.camera ?? 'iso']).normalize().multiplyScalar(dist));
  camera.near = dist / 500;
  camera.far = dist * 60;
  camera.updateProjectionMatrix();
  camera.lookAt(t);
  if (controls) {
    controls.target.copy(t);
    controls.update();
  }
  saved = { pos: camera.position.clone(), target: t };
  render();
}

function render() {
  const d = data.value;
  if (!renderer || !scene || !camera || !segments || !d) return;
  renderer.render(scene, camera);
  const range = d.layers.length ? d.layerSpan(lo.value, hi.value) as [number, number] : [1, d.loaded] as [number, number];
  segments.render(camera, { range, ...drawMasks(vis.value) }, renderer.domElement.height);
}

function recolor() {
  const d = data.value;
  if (!d || !segments) return;
  const r = computeRanges(d, vis.value);
  ranges.value = r;
  const extruderColors = (d.meta.extruder_colors ?? []).map(hexToRgb);
  const colorPrintColors = (d.meta.color_print_colors ?? []).map(hexToRgb);
  colorVertices(d, { view: view.value, nonplanar: 'shell', ranges: r, extruderColors, colorPrintColors }, segments.colors, 0, d.loaded);
  segments.uploadColors(0, d.loaded);
  render();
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
  const d = data.value;
  if (awake.value || !d || !el || state.value !== 'ready') return;
  claim(sleepFn);
  try {
    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    if (!renderer.capabilities.isWebGL2) throw new Error('WebGL 2 wird benötigt.');
    segments = new SegmentRenderer(renderer);
    segments.reset(d);
    segments.addChunk(0, d.loaded);
  } catch (e) {
    segments?.dispose();
    segments = null;
    renderer?.dispose();
    renderer = null;
    unclaim(sleepFn);
    state.value = 'error';
    error.value = `WebGL nicht verfügbar: ${e instanceof Error ? e.message : String(e)}`;
    return;
  }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.domElement.className = 'gl';
  el.appendChild(renderer.domElement);
  if (!scene) buildScene();
  controls = new OrbitControls(camera!, renderer.domElement);
  controls.zoomToCursor = true;
  controls.addEventListener('change', render);
  if (saved) {
    camera!.position.copy(saved.pos);
    controls.target.copy(saved.target);
    controls.update();
  } else fit();
  resizer = new ResizeObserver(resize);
  resizer.observe(el);
  awake.value = true;
  recolor();
  resize();
}

function sleep() {
  if (!renderer) return;
  render();
  try { poster.value = renderer.domElement.toDataURL('image/png'); } catch { }
  if (controls && camera) {
    saved = { pos: camera.position.clone(), target: controls.target.clone() };
    controls.dispose();
    controls = null;
  }
  resizer?.disconnect();
  resizer = null;
  segments?.dispose();
  segments = null;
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

function setLayer(v: number) {
  hi.value = v;
  if (single.value || lo.value > v) lo.value = v;
}

function toggleSingle() {
  single.value = !single.value;
  lo.value = single.value ? hi.value : 0;
}

function toggleRole(r: number) {
  const h = new Set(hidden.value);
  if (h.has(r)) h.delete(r);
  else h.add(r);
  hidden.value = h;
}

const key = (e: KeyboardEvent) => { if (e.key === 'Escape' && full.value) full.value = false; };

const layerLabel = computed(() => {
  const d = data.value;
  if (!d || !layerCount.value) return '';
  const z = d.layers[hi.value]?.z ?? 0;
  const span = single.value || lo.value === 0 ? `Schicht ${hi.value + 1}` : `Schicht ${lo.value + 1}–${hi.value + 1}`;
  return `${span} / ${layerCount.value} · ${formatMm(z)} mm`;
});

const stats = computed(() => {
  const d = data.value;
  if (!d) return '';
  const out: string[] = [];
  const t = d.totalTime();
  if (t > 0) out.push(spacedTime(t));
  const grams = d.statistics()?.total_weight_g;
  const mm = d.filamentMm.reduce((a, b) => a + (b ?? 0), 0);
  if (grams) out.push(`${formatMm(grams)} g`);
  else if (mm > 0) out.push(`${(mm / 1000).toLocaleString('de-DE', { maximumFractionDigits: 2 })} m`);
  return out.join(' · ');
});

const views = computed(() => {
  const d = data.value;
  const list = [...BASE_VIEWS];
  if (d?.actual.length) list.push('actual_speed', 'actual_flow');
  if (!list.includes(view.value)) list.push(view.value);
  return list.map((v) => ({ key: v, label: VIEW_LABELS[v] ?? v }));
});

const legend = computed(() => {
  const d = data.value;
  if (!d) return null;
  if (view.value === 'feature') {
    const rows = [];
    for (let r = 1; r < ROLE_LABELS.length; ++r) if (d.roleTime[r] > 0) rows.push({ role: r, label: ROLE_LABELS[r], color: rgb(ROLE_COLORS[r]), off: hidden.value.has(r) });
    if (options.value.travel) rows.push({ role: -1, label: 'Leerfahrt', color: rgb(OPTION_COLORS.travel), off: false });
    return { kind: 'roles' as const, rows };
  }
  if (view.value === 'filament') {
    const colors = d.meta.color_print_colors?.length ? d.meta.color_print_colors : d.meta.extruder_colors ?? [];
    const names = d.meta.filament_names ?? [];
    return { kind: 'filament' as const, rows: colors.map((c, i) => ({ color: rgb(hexToRgb(c)), label: names[i] || `Filament ${i + 1}` })) };
  }
  const k = RANGE_OF[view.value];
  const range: ColorRange | undefined = k && ranges.value ? ranges.value[k] : undefined;
  if (!range || !(range.max >= range.min)) return null;
  const unit = VIEW_UNITS[view.value] ?? '';
  const fmt = (v: number) => `${v.toLocaleString('de-DE', { maximumFractionDigits: v < 10 ? 2 : 0 })}${unit ? ` ${unit}` : ''}`;
  return { kind: 'range' as const, min: fmt(range.min), max: fmt(range.max), gradient: `linear-gradient(to right, ${RANGE_PALETTE.map(rgb).join(', ')})` };
});

watch(showGrid, (v) => { if (grid) grid.visible = v; render(); });
watch([view, vis], () => recolor());
watch([lo, hi], () => render());
watch(full, (v) => { if (!v && !visible) sleep(); });
watch(() => props.query, () => {
  if (state.value !== 'ready') return;
  applyParams();
  fit();
});
watch(() => props.file.id, () => {
  sleep();
  loader?.cancel();
  loader = null;
  scene = null;
  camera = null;
  saved = null;
  data.value = null;
  poster.value = '';
  state.value = 'idle';
  if (visible) void load();
});

onMounted(() => {
  observer = new IntersectionObserver((entries) => {
    for (const e of entries) {
      visible = e.isIntersecting;
      if (visible) {
        if (state.value === 'idle') void load();
        else wake();
      } else if (!full.value) sleep();
    }
  }, { rootMargin: '300px 0px' });
  if (root.value) observer.observe(root.value);
  window.addEventListener('keydown', key);
});

onBeforeUnmount(() => {
  alive = false;
  observer?.disconnect();
  window.removeEventListener('keydown', key);
  loader?.cancel();
  sleep();
  data.value = null;
  scene = null;
});

async function download() {
  try {
    await downloadFile(props.file.id, props.file.name);
  } catch (e) {
    toast('error', `${props.file.name}: ${e instanceof Error ? e.message : String(e)}`);
  }
}
</script>

<template>
  <div ref="root" class="viewer card" :class="{ full }">
    <div ref="host" class="stage" @dblclick="fit">
      <img v-if="!awake && poster" :src="poster" class="poster" alt="">
      <div v-if="state === 'loading' || state === 'idle'" class="overlay"><Spinner />Lädt G-Code…<span v-if="progress > 0">{{ Math.round(progress * 100) }} %</span></div>
      <div v-else-if="state === 'error'" class="overlay err"><Icon name="alert" />{{ error }}</div>
      <div v-else-if="!awake && !poster" class="overlay"><Icon name="layers" :size="28" /></div>
      <div v-if="stats && state === 'ready'" class="stats">{{ stats }}</div>
      <div v-if="legend && showLegend && state === 'ready'" class="legend">
        <template v-if="legend.kind === 'roles'">
          <button v-for="r in legend.rows" :key="r.role" class="row" :class="{ off: r.off }" :disabled="r.role < 0" :title="r.off ? 'Einblenden' : 'Ausblenden'" @click="toggleRole(r.role)">
            <i :style="{ background: r.color }" />{{ r.label }}
          </button>
        </template>
        <template v-else-if="legend.kind === 'filament'">
          <div v-for="(r, i) in legend.rows" :key="i" class="row"><i :style="{ background: r.color }" />{{ r.label }}</div>
        </template>
        <template v-else>
          <div class="bar" :style="{ background: legend.gradient }" />
          <div class="ends"><span>{{ legend.min }}</span><span>{{ legend.max }}</span></div>
        </template>
      </div>
    </div>
    <div v-if="state === 'ready' && layerCount > 1" class="layers">
      <input type="range" min="0" :max="layerCount - 1" :value="hi" aria-label="Schicht" @input="setLayer(Number(($event.target as HTMLInputElement).value))">
      <span class="label">{{ layerLabel }}</span>
    </div>
    <div class="toolbar">
      <span class="name" :title="file.name">{{ name }}</span>
      <select v-if="state === 'ready'" v-model="view" class="views" aria-label="Farbe nach">
        <option v-for="v in views" :key="v.key" :value="v.key">{{ v.label }}</option>
      </select>
      <button class="icon" :class="{ on: single }" title="Nur eine Schicht" aria-label="Nur eine Schicht" :aria-pressed="single" @click="toggleSingle"><Icon name="layers" :size="15" /></button>
      <button class="icon" :class="{ on: showLegend }" title="Legende" aria-label="Legende" :aria-pressed="showLegend" @click="showLegend = !showLegend"><Icon name="menu" :size="15" /></button>
      <button class="icon" :class="{ on: showGrid }" title="Gitter" aria-label="Gitter" :aria-pressed="showGrid" @click="showGrid = !showGrid"><Icon name="grid" :size="15" /></button>
      <button class="icon" :title="full ? 'Vollbild verlassen' : 'Vollbild'" :aria-label="full ? 'Vollbild verlassen' : 'Vollbild'" @click="toggleFull"><Icon :name="full ? 'shrink' : 'expand'" :size="15" /></button>
      <span class="sep" />
      <button class="small" title="Herunterladen" @click="download"><Icon name="down" :size="14" />Download</button>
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
.stats { position: absolute; left: 8px; bottom: 8px; font: 11.5px var(--mono); background: color-mix(in srgb, var(--bg) 85%, transparent); border: 1px solid var(--border); padding: 2px 7px; border-radius: 6px; pointer-events: none; }
.legend { position: absolute; right: 8px; top: 8px; max-height: calc(100% - 16px); overflow: auto; display: flex; flex-direction: column; gap: 1px; font-size: 11.5px; background: color-mix(in srgb, var(--bg) 85%, transparent); border: 1px solid var(--border); padding: 4px 6px; border-radius: 6px; cursor: default; min-width: 120px; }
.legend .row { display: flex; align-items: center; gap: 6px; padding: 1px 2px; border: 0; background: none; text-align: left; font-size: 11.5px; line-height: 1.35; white-space: nowrap; border-radius: 4px; }
.legend button.row:disabled { opacity: 1; cursor: default; }
.legend .row.off { opacity: 0.4; text-decoration: line-through; }
.legend i { width: 10px; height: 10px; border-radius: 2px; flex: none; }
.legend .bar { height: 8px; border-radius: 3px; min-width: 140px; }
.legend .ends { display: flex; justify-content: space-between; gap: 12px; font: 11px var(--mono); }
.layers { display: flex; align-items: center; gap: 10px; padding: 4px 10px; border-top: 1px solid var(--border); }
.layers input { flex: 1; min-width: 0; accent-color: var(--accent); }
.layers .label { font: 11.5px var(--mono); white-space: nowrap; color: var(--muted); }
.toolbar { display: flex; align-items: center; gap: 2px; padding: 5px 6px 5px 10px; border-top: 1px solid var(--border); }
.name { flex: 1; min-width: 0; font-weight: 600; font-size: 13px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-right: 4px; }
.views { font-size: 12px; padding: 2px 4px; margin-right: 4px; max-width: 140px; }
.toolbar .icon { padding: 5px; }
.toolbar .on { color: var(--accent); }
.toolbar .small { padding: 4px 8px; font-size: 12px; margin-left: 4px; }
.sep { width: 1px; height: 18px; background: var(--border); margin: 0 4px; }
.viewer.full { position: fixed; inset: 8px; z-index: 70; max-width: none; box-shadow: 0 12px 40px rgba(0, 0, 0, 0.3); }
.viewer.full .stage { aspect-ratio: auto; max-height: none; flex: 1; }
@media (max-width: 480px) { .toolbar .small { padding: 4px 6px; } .views { max-width: 100px; } }
</style>
