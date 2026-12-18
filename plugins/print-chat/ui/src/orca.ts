import type { FromPlugin, ToPlugin } from './protocol';

type Listener = (m: FromPlugin) => void;

const listeners = new Set<Listener>();
let bridge: OrcaBridge | undefined;

export function connect(b: OrcaBridge) {
  bridge = b;
  b.onMessage((raw) => {
    if (!raw || typeof raw !== 'object' || typeof (raw as { t?: unknown }).t !== 'string') return;
    for (const l of [...listeners]) {
      try { l(raw as FromPlugin); } catch (e) { console.error(e); }
    }
  });
}

export const connected = () => !!bridge;

export function send(m: ToPlugin) {
  bridge?.postMessage(m);
}

export function listen(l: Listener) {
  listeners.add(l);
  return () => { listeners.delete(l); };
}

export function waitFor<T>(pick: (m: FromPlugin) => T | undefined, timeout = 30000): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    let off = () => {};
    const timer = setTimeout(() => { off(); reject(new Error('Zeitüberschreitung')); }, timeout);
    off = listen((m) => {
      const v = pick(m);
      if (v === undefined) return;
      clearTimeout(timer);
      off();
      resolve(v);
    });
  });
}

export function request<T>(m: ToPlugin, pick: (m: FromPlugin) => T | undefined, timeout = 30000): Promise<T> {
  const p = waitFor(pick, timeout);
  send(m);
  return p;
}

const need = () => {
  if (!bridge) throw new Error('Keine Verbindung zu PancakeSlicer');
  return bridge;
};

export const fetchFile = async (id: string) => need().fetchFile(id);
export const downloadFile = async (id: string, name: string) => need().downloadFile(id, name);
export const importFile = async (id: string, name: string) => need().importFile(id, name);

export function uid(): string {
  const c = globalThis.crypto;
  if (c && typeof c.randomUUID === 'function') {
    try { return c.randomUUID(); } catch { }
  }
  const b = new Uint8Array(16);
  c.getRandomValues(b);
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = [...b].map((x) => x.toString(16).padStart(2, '0')).join('');
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}
