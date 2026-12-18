import type { FromPlugin, Item, ToPlugin } from './protocol';

const cube = `solid c
${[[0, 0, 0, 20, 0, 0, 20, 20, 0], [0, 0, 0, 20, 20, 0, 0, 20, 0], [0, 0, 15, 20, 20, 15, 20, 0, 15], [0, 0, 15, 0, 20, 15, 20, 20, 15],
  [0, 0, 0, 0, 0, 15, 20, 0, 15], [0, 0, 0, 20, 0, 15, 20, 0, 0], [0, 20, 0, 20, 20, 0, 20, 20, 15], [0, 20, 0, 20, 20, 15, 0, 20, 15],
  [0, 0, 0, 0, 20, 0, 0, 20, 15], [0, 0, 0, 0, 20, 15, 0, 0, 15], [20, 0, 0, 20, 0, 15, 20, 20, 15], [20, 0, 0, 20, 20, 15, 20, 20, 0]]
  .map((v) => `facet normal 0 0 0\nouter loop\nvertex ${v.slice(0, 3).join(' ')}\nvertex ${v.slice(3, 6).join(' ')}\nvertex ${v.slice(6).join(' ')}\nendloop\nendfacet`).join('\n')}
endsolid c`;

export function install() {
  let handler: (d: unknown) => void = () => {};
  const out = (m: FromPlugin) => setTimeout(() => handler(m), 50);
  const chat = { id: 'c1', title: 'Testwürfel', created: Date.now() / 1000 - 600, updated: Date.now() / 1000 - 60, busy: false, project: { id: 'p1', name: 'Halterungen' } };
  const items: Item[] = [
    { id: 'u1', role: 'user', text: 'Mach mir einen Würfel 20×20×15 mm', files: [], at: chat.created },
    { id: 'a1', role: 'assistant', at: chat.created, done: true, refs: {}, cost: 0.04, parts: [
      { type: 'tool', id: 't1', name: 'Bash', input: '{"command":"printkit export models/wuerfel.py"}', status: 'done', output: 'models/wuerfel.stl' },
      { type: 'text', text: 'Hier ist der **Würfel**:\n\n![Würfel](models/wuerfel.stl)\n\nDateien: [wuerfel.step](models/wuerfel.step)' },
    ] },
  ];
  window.orca = {
    postMessage(raw) {
      const m = raw as ToPlugin;
      if (m.t === 'hello') out({ t: 'state', auth: { state: 'signed_in', email: 'dev@example.com', plan: 'Max' }, setup: { state: 'ready' }, chats: [chat], settings: { instructions: '', model: '', token: '', cleanup_days: 30 }, env: { bash: true, server: true, version: 'dev' }, project: { id: 'p1', name: 'Halterungen' } });
      else if (m.t === 'chat.open' || m.t === 'chat.new') out({ t: 'chat', chat, items, req: m.t === 'chat.new' ? m.req : undefined });
      else if (m.t === 'upload.begin') out({ t: 'upload.ready', uid: m.uid });
      else if (m.t === 'file.resolve') out({ t: 'file', req: m.req, ok: true, id: 'cube', name: (m.path ?? 'x').split('/').pop() ?? 'x', size: cube.length, kind: 'model', ext: 'stl' });
      else if (m.t === 'upload.chunk') out({ t: 'upload.ack', uid: m.uid, seq: m.seq });
      else if (m.t === 'upload.end') out({ t: 'upload.done', uid: m.uid, file: { name: 'upload.stl', path: 'uploads/upload.stl', size: 1 } });
      else if (m.t === 'printables.status' || m.t === 'printables.cancel' || m.t === 'printables.logout') out({ t: 'printables', printables: { connected: false } });
      else if (m.t === 'printables.login') out({ t: 'printables', printables: { connected: false, url: 'https://account.prusa3d.com/o/authorize/?client_id=dev' } });
      else if (m.t === 'printables.code') out({ t: 'printables', printables: { connected: true, user: 'dev' } });
      else if (m.t === 'settings.get' || m.t === 'settings.save') out({ t: 'settings', settings: m.t === 'settings.save' ? m.settings : { instructions: '', model: '', token: '', cleanup_days: 30 } });
      else if (m.t === 'send') {
        const user: Item = { id: `u${Date.now()}`, role: 'user', text: m.text, files: [], at: Date.now() / 1000 };
        out({ t: 'item', chat: chat.id, item: user });
        out({ t: 'busy', chat: chat.id, busy: true });
        setTimeout(() => {
          out({ t: 'item', chat: chat.id, item: { id: `a${Date.now()}`, role: 'assistant', parts: [{ type: 'text', text: `Echo: ${m.text}` }], refs: {}, at: Date.now() / 1000, done: true } });
          out({ t: 'busy', chat: chat.id, busy: false });
        }, 800);
      }
    },
    onMessage(cb) { handler = cb; },
    fetchFile: async () => new TextEncoder().encode(cube).buffer as ArrayBuffer,
    downloadFile: async () => true,
    importFile: async () => true,
  };
}
