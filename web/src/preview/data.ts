import { PreviewData } from './preview-data';
import type { WorkerIn, WorkerOut } from './loader.worker';

export { PreviewData, TEX_WIDTH } from './preview-data';

export interface LoadHandlers {
  header(d: PreviewData): void;
  chunk(d: PreviewData, start: number, count: number): void;
  done(d: PreviewData): void;
  error(d: PreviewData, message: string): void;
}

export function supportGrams(d: PreviewData | null, total: number | null): number | null {
  if (!d?.done) return null;
  const mm = d.roleFilament[14] + d.roleFilament[15] + d.roleFilament[16];
  const all = d.filamentMm.reduce((a, b) => a + (b ?? 0), 0);
  return mm <= 0 ? 0 : total != null && all > 0 ? (total * mm) / all : null;
}

const spawnLoader = () => new Worker(new URL('./loader.worker.ts', import.meta.url), { type: 'module' });
let spare: Worker | null = null;
export function prewarmMovesLoader() {
  try { spare ??= spawnLoader(); } catch {  }
}

export function loadMoves(src: WorkerIn, on: LoadHandlers, colours?: string[]): { data: PreviewData; cancel(): void } {
  const d = new PreviewData();
  if (colours?.length) d.meta = { ...d.meta, extruder_colors: colours };
  d.sourceUrl = src.url?.split('?')[0];
  let worker: Worker;
  try {
    worker = spare ?? spawnLoader();
    spare = null;
  } catch (err) {
    d.error = String(err instanceof Error ? err.message : err);
    queueMicrotask(() => on.error(d, d.error!));
    return { data: d, cancel() {} };
  }
  let active = true;
  const cancel = () => { active = false; worker.terminate(); };
  const fail = (message: string) => {
    if (!active) return;
    d.error = message;
    cancel();
    on.error(d, message);
  };
  worker.onerror = (e) => { e.preventDefault(); fail(e.message || 'Oops! The 3D preview worker stopped'); };
  worker.onmessageerror = () => fail('Oops! Couldn\'t load the preview data into the 3D viewer');
  let frameWork = 0, frameWatched = false;
  worker.onmessage = (e: MessageEvent<WorkerOut>) => {
    if (!active) return;
    try {
      const m = e.data;
      if (m.kind === 'header') {
        d.onHeader(m.header, m.states, m.bytesTotal);
        on.header(d);
      } else if (m.kind === 'chunk') {
        const t0 = performance.now();
        d.onChunk(m.chunk, m.layers, m.lod, m.lodBlocks);
        d.bytes = m.bytes;
        on.chunk(d, m.chunk.start, m.chunk.count);
        frameWork += performance.now() - t0;
        if (!frameWatched) {
          frameWatched = true;
          requestAnimationFrame(() => { frameWatched = false; frameWork = 0; });
        }
        let ready = false;
        const ack = () => { if (active && !ready) { ready = true; worker.postMessage({ kind: 'ready' }); } };
        if (frameWork < 8) setTimeout(ack, 0);
        else {
          const timer = setTimeout(ack, 32);
          requestAnimationFrame(() => { clearTimeout(timer); ack(); });
        }
      } else if (m.kind === 'done') {
        d.meta = colours?.length && !m.meta.extruder_colors?.length ? { ...m.meta, extruder_colors: colours } : m.meta;
        d.setLayers(m.layers);
        d.loadMs = m.ms;
        d.bytes = m.bytes;
        d.layerTableMatches = m.layerTableMatches;
        d.done = true;
        on.done(d);
        cancel();
      } else {
        fail(m.message);
      }
    } catch (err) { fail(String(err instanceof Error ? err.message : err)); }
  };
  try { worker.postMessage(src); } catch (err) {
    queueMicrotask(() => fail(String(err instanceof Error ? err.message : err)));
  }
  return { data: d, cancel };
}
