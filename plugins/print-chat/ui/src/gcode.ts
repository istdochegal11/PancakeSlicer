import LoaderWorker from '@preview/loader.worker?worker&inline';
import type { WorkerOut } from '@preview/loader.worker';
import { PreviewData } from '@preview/preview-data';
import type { ViewType } from '@preview/colors';

export function loadGcode(file: Blob, onProgress: (d: PreviewData) => void): { done: Promise<PreviewData>; cancel(): void } {
  const d = new PreviewData();
  let worker: Worker;
  try {
    worker = new LoaderWorker();
  } catch (e) {
    return { done: Promise.reject(e), cancel() {} };
  }
  let active = true;
  const cancel = () => { active = false; worker.terminate(); };
  const done = new Promise<PreviewData>((resolve, reject) => {
    const fail = (message: string) => {
      if (!active) return;
      cancel();
      reject(new Error(message));
    };
    worker.onerror = (e) => { e.preventDefault(); fail(e.message || 'Der Vorschau-Worker ist abgestürzt.'); };
    worker.onmessageerror = () => fail('Die Vorschaudaten konnten nicht gelesen werden.');
    worker.onmessage = (e: MessageEvent<WorkerOut>) => {
      if (!active) return;
      try {
        const m = e.data;
        if (m.kind === 'header') d.onHeader(m.header, m.states, m.bytesTotal);
        else if (m.kind === 'chunk') {
          d.onChunk(m.chunk, m.layers, m.lod, m.lodBlocks);
          d.bytes = m.bytes;
          onProgress(d);
          setTimeout(() => { if (active) worker.postMessage({ kind: 'ready' }); }, 0);
        } else if (m.kind === 'done') {
          d.meta = m.meta;
          d.setLayers(m.layers);
          d.loadMs = m.ms;
          d.bytes = m.bytes;
          d.layerTableMatches = m.layerTableMatches;
          d.done = true;
          cancel();
          resolve(d);
        } else fail(m.message);
      } catch (err) {
        fail(err instanceof Error ? err.message : String(err));
      }
    };
  });
  worker.postMessage({ file });
  return { done, cancel };
}

export const ROLE_KEYS = [
  'none', 'inner_wall', 'outer_wall', 'overhang_wall', 'sparse_infill', 'internal_solid_infill', 'top_surface',
  'bottom_surface', 'ironing', 'bridge', 'internal_bridge', 'gap_infill', 'skirt', 'brim', 'support',
  'support_interface', 'support_transition', 'prime_tower', 'custom', 'multiple',
];

export const ROLE_LABELS = [
  'Keine', 'Innenwand', 'Außenwand', 'Überhangwand', 'Füllung', 'Massive Füllung', 'Oberfläche',
  'Unterseite', 'Glätten', 'Brücke', 'Innere Brücke', 'Lückenfüllung', 'Skirt', 'Brim', 'Stützen',
  'Stützen-Kontakt', 'Stützen-Übergang', 'Reinigungsturm', 'Eigener G-Code', 'Mehrere',
];

const ROLE_GROUPS: Record<string, number[]> = {
  walls: [1, 2, 3],
  infill: [4, 5, 11],
  surfaces: [6, 7, 8],
  bridges: [9, 10],
  supports: [14, 15, 16],
  support: [14, 15, 16],
  adhesion: [12, 13],
};

export const VIEW_LABELS: Partial<Record<ViewType, string>> = {
  feature: 'Linientyp',
  filament: 'Filament',
  speed: 'Geschwindigkeit',
  height: 'Schichthöhe',
  width: 'Linienbreite',
  flow: 'Volumenstrom',
  layer_time: 'Schichtzeit',
  fan: 'Lüfter',
  temperature: 'Temperatur',
  acceleration: 'Beschleunigung',
  jerk: 'Ruck',
  pressure_advance: 'Pressure Advance',
  actual_speed: 'Tatsächliche Geschw.',
  actual_flow: 'Tatsächlicher Fluss',
  layer_time_log: 'Schichtzeit (log)',
  clearance: 'Abstand',
  nonplanar: 'Nicht-planar',
};

export const VIEW_UNITS: Partial<Record<ViewType, string>> = {
  speed: 'mm/s', actual_speed: 'mm/s', height: 'mm', width: 'mm', flow: 'mm³/s', actual_flow: 'mm³/s', layer_time: 's',
  layer_time_log: 's', fan: '%', temperature: '°C', acceleration: 'mm/s²', jerk: 'mm/s', clearance: 'mm',
};

const VIEW_ALIASES: Record<string, ViewType> = {
  type: 'feature', line_type: 'feature', role: 'feature', features: 'feature', color: 'filament', colour: 'filament',
  layer_height: 'height', line_width: 'width', volumetric: 'flow', layertime: 'layer_time', temp: 'temperature', accel: 'acceleration',
  pa: 'pressure_advance',
};

export type Camera = 'iso' | 'top' | 'bottom' | 'front' | 'back' | 'left' | 'right';
const CAMERAS: Camera[] = ['iso', 'top', 'bottom', 'front', 'back', 'left', 'right'];

export interface ViewParams {
  layers?: [number, number | null];
  view?: ViewType;
  camera?: Camera;
  show: Set<string>;
  roles?: Set<number>;
  hidden: Set<number>;
  focus?: [number, number, number | null];
  zoom?: number;
}

const OPTIONS: Record<string, string> = {
  travel: 'travel', travels: 'travel', wipe: 'wipe', wipes: 'wipe', retract: 'retract', retracts: 'retract', retractions: 'retract',
  unretract: 'unretract', unretracts: 'unretract', seam: 'seam', seams: 'seam',
};

function roleSet(value: string): Set<number> {
  const out = new Set<number>();
  for (const raw of value.split(',')) {
    const k = raw.trim().toLowerCase().replace(/[\s-]+/g, '_');
    if (!k) continue;
    const group = ROLE_GROUPS[k];
    if (group) group.forEach((r) => out.add(r));
    else {
      const i = ROLE_KEYS.indexOf(k) >= 0 ? ROLE_KEYS.indexOf(k) : ROLE_KEYS.indexOf(k.replace(/s$/, ''));
      if (i > 0) out.add(i);
    }
  }
  return out;
}

export function parseParams(query: string): ViewParams {
  const q = new URLSearchParams(query);
  const out: ViewParams = { show: new Set(), hidden: new Set() };
  const layer = q.get('layer') ?? q.get('layers');
  if (layer) {
    const m = /^\s*(\d+)\s*(?:(-|\.\.)\s*(\d+)?)?\s*$/.exec(layer);
    if (m) {
      const a = Number(m[1]);
      out.layers = m[2] ? [a, m[3] ? Number(m[3]) : null] : [1, a];
      if (m[2] && m[3] && Number(m[3]) < a) out.layers = [Number(m[3]), a];
    }
  }
  const view = q.get('view')?.trim().toLowerCase().replace(/[\s-]+/g, '_');
  if (view) {
    const v = (VIEW_ALIASES[view] ?? view) as ViewType;
    if (v in VIEW_LABELS) out.view = v;
  }
  const camera = q.get('camera')?.trim().toLowerCase() as Camera | undefined;
  if (camera && CAMERAS.includes(camera)) out.camera = camera;
  for (const s of (q.get('show') ?? '').split(',')) {
    const o = OPTIONS[s.trim().toLowerCase()];
    if (o) out.show.add(o);
  }
  const only = q.get('roles') ?? q.get('only');
  if (only) {
    const r = roleSet(only);
    if (r.size) out.roles = r;
  }
  const hide = q.get('hide');
  if (hide) {
    for (const s of hide.split(',')) {
      const o = OPTIONS[s.trim().toLowerCase()];
      if (o) out.show.delete(o);
    }
    roleSet(hide).forEach((r) => out.hidden.add(r));
  }
  const focus = q.get('focus')?.split(',').map((v) => Number(v.trim()));
  if (focus && focus.length >= 2 && focus.slice(0, 3).every(Number.isFinite)) out.focus = [focus[0], focus[1], focus.length > 2 ? focus[2] : null];
  const zoom = Number(q.get('zoom'));
  if (Number.isFinite(zoom) && zoom > 0) out.zoom = Math.min(Math.max(zoom, 0.2), 50);
  return out;
}
