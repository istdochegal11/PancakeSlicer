export type FrameHandler = (kind: string, data: unknown, id: unknown) => void;
interface Frame { el: HTMLIFrameElement | null; ready: boolean; trusted: boolean; loads: number; queue: unknown[]; handler: FrameHandler | null }

const QUEUE_MAX = 200;
const frames = new Map<string, Frame>();
const frame = (key: string) => {
  let f = frames.get(key);
  if (!f) frames.set(key, (f = { el: null, ready: false, trusted: true, loads: 0, queue: [], handler: null }));
  return f;
};
const post = (f: Frame, message: object) => { if (f.trusted) f.el?.contentWindow?.postMessage(message, '*'); };

export function deliver(key: string, data: unknown) {
  const f = frame(key);
  if (!f.trusted) return;
  if (f.ready && f.el) return post(f, { __orcaDispatch: 1, data });
  f.queue.push(data);
  if (f.queue.length > QUEUE_MAX) f.queue.shift();
}

export const dropFrame = (key: string) => void frames.delete(key);
export function reply(key: string, id: unknown, answer: { result: unknown } | { error: string }) {
  const f = frames.get(key);
  if (f) post(f, { __orcaReply: 1, id, ...answer });
}

export function frameLoaded(key: string, el: HTMLIFrameElement) {
  const f = frames.get(key);
  if (f?.el === el && ++f.loads > 1) Object.assign(f, { trusted: false, ready: false, queue: [] });
}

function receive(event: MessageEvent) {
  const m = event.data as { __orca?: unknown; kind?: unknown; data?: unknown; id?: unknown } | null;
  if (event.origin !== 'null' || !m || typeof m !== 'object' || !m.__orca || typeof m.kind !== 'string') return;
  for (const f of frames.values()) {
    if (!f.el || f.el.contentWindow !== event.source) continue;
    if (!f.trusted) return;
    if (m.kind === '__leaving') return void Object.assign(f, { trusted: false, ready: false, queue: [] });
    if (m.kind === '__ready') {
      f.ready = true;
      for (const data of f.queue.splice(0)) post(f, { __orcaDispatch: 1, data });
    } else f.handler?.(m.kind, m.data ?? null, m.id);
    return;
  }
}

let listening = false;
export function attachFrame(key: string, el: HTMLIFrameElement, handler: FrameHandler) {
  if (!listening) { listening = true; window.addEventListener('message', receive); }
  const f = frame(key);
  Object.assign(f, { el, ready: false, trusted: true, loads: 0, handler });
  return () => { if (f.el === el) Object.assign(f, { el: null, ready: false, handler: null }); };
}
