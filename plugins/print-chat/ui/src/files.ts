import { request, uid } from './orca';
import type { FromPlugin } from './protocol';

export type FileInfo = Extract<FromPlugin, { t: 'file'; ok: true }>;

const cache = new Map<string, Promise<FileInfo>>();

const keyOf = (chat: string, path?: string, snap?: string) => `${chat}\u0000${path ?? ''}\u0000${snap ?? ''}`;

export function resolveFile(chat: string, path?: string, snap?: string, fresh = false): Promise<FileInfo> {
  const key = keyOf(chat, path, snap);
  if (fresh) cache.delete(key);
  const hit = cache.get(key);
  if (hit) return hit;
  const req = uid();
  const msg = { t: 'file.resolve' as const, req, chat, ...(path !== undefined ? { path } : {}), ...(snap ? { snap } : {}) };
  const p = request(msg, (m) => (m.t === 'file' && m.req === req ? m : undefined), 120000).then((m) => {
    if (!m.ok) throw new Error(m.message);
    return m;
  });
  cache.set(key, p);
  p.catch(() => { if (cache.get(key) === p) cache.delete(key); });
  return p;
}
