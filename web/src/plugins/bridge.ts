export type FrameHandler = (kind: string, data: unknown, id: unknown) => void;
interface Frame { el: HTMLIFrameElement | null; ready: boolean; queue: unknown[]; handler: FrameHandler | null }

const QUEUE_MAX = 200;
const frames = new Map<string, Frame>();
const frame = (key: string) => {
  let f = frames.get(key);
  if (!f) frames.set(key, (f = { el: null, ready: false, queue: [], handler: null }));
  return f;
};
const post = (f: Frame, data: unknown) => f.el?.contentWindow?.postMessage({ __orcaDispatch: 1, data }, '*');

export function deliver(key: string, data: unknown) {
  const f = frame(key);
  if (f.ready && f.el) return void post(f, data);
  f.queue.push(data);
  if (f.queue.length > QUEUE_MAX) f.queue.shift();
}

export const dropFrame = (key: string) => void frames.delete(key);
export const reply = (key: string, id: unknown, answer: { result: unknown } | { error: string }) =>
  void frames.get(key)?.el?.contentWindow?.postMessage({ __orcaReply: 1, id, ...answer }, '*');

function receive(event: MessageEvent) {
  const m = event.data as { __orca?: unknown; kind?: unknown; data?: unknown; id?: unknown } | null;
  if (event.origin !== 'null' || !m || typeof m !== 'object' || !m.__orca || typeof m.kind !== 'string') return;
  for (const f of frames.values()) {
    if (!f.el || f.el.contentWindow !== event.source) continue;
    if (m.kind === '__ready') {
      f.ready = true;
      for (const data of f.queue.splice(0)) post(f, data);
    } else f.handler?.(m.kind, m.data ?? null, m.id);
    return;
  }
}

let listening = false;
export function attachFrame(key: string, el: HTMLIFrameElement, handler: FrameHandler) {
  if (!listening) { listening = true; window.addEventListener('message', receive); }
  const f = frame(key);
  Object.assign(f, { el, ready: false, handler });
  return () => { if (f.el === el) Object.assign(f, { el: null, ready: false, handler: null }); };
}
