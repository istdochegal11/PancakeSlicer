import type { FromPlugin, Item, ToPlugin } from './protocol';

const cube = `solid c
${[[0, 0, 0, 20, 0, 0, 20, 20, 0], [0, 0, 0, 20, 20, 0, 0, 20, 0], [0, 0, 15, 20, 20, 15, 20, 0, 15], [0, 0, 15, 0, 20, 15, 20, 20, 15],
  [0, 0, 0, 0, 0, 15, 20, 0, 15], [0, 0, 0, 20, 0, 15, 20, 0, 0], [0, 20, 0, 20, 20, 0, 20, 20, 15], [0, 20, 0, 20, 20, 15, 0, 20, 15],
  [0, 0, 0, 0, 20, 0, 0, 20, 15], [0, 0, 0, 0, 20, 15, 0, 0, 15], [20, 0, 0, 20, 0, 15, 20, 20, 15], [20, 0, 0, 20, 20, 15, 20, 20, 0]]
  .map((v) => `facet normal 0 0 0\nouter loop\nvertex ${v.slice(0, 3).join(' ')}\nvertex ${v.slice(3, 6).join(' ')}\nvertex ${v.slice(6).join(' ')}\nendloop\nendfacet`).join('\n')}
endsolid c`;

function sampleGcode() {
  const out = ['; filament_colour = #F28C28', '; total estimated time: 14m 20s', 'M83', 'G28', 'M104 S215', 'M109 S215'];
  const cx = 128, cy = 128, h = 0.2, layers = 60;
  const ring = (r: number, z: number, feed: number) => {
    const n = 72;
    out.push(`G1 X${(cx + r).toFixed(3)} Y${cy} Z${z.toFixed(2)} F12000`);
    for (let i = 1; i <= n; i++) {
      const a = (i / n) * Math.PI * 2;
      out.push(`G1 X${(cx + r * Math.cos(a)).toFixed(3)} Y${(cy + r * Math.sin(a)).toFixed(3)} E${((2 * Math.PI * r) / n * 0.033).toFixed(5)} F${feed}`);
    }
  };
  for (let l = 1; l <= layers; l++) {
    const z = l * h;
    const r = 15 + 4 * Math.sin((l / layers) * Math.PI);
    out.push(';LAYER_CHANGE', `;Z:${z.toFixed(2)}`, `;HEIGHT:${h}`);
    if (l === 4) out.push('M106 S255');
    out.push(';TYPE:Outer wall', ';WIDTH:0.45');
    ring(r, z, l === 1 ? 1200 : 3000);
    out.push(';TYPE:Inner wall');
    ring(r - 0.42, z, l === 1 ? 1200 : 6000);
    const solid = l <= 3 || l > layers - 3;
    out.push(`;TYPE:${l <= 3 ? 'Bottom surface' : l > layers - 3 ? 'Top surface' : 'Sparse infill'}`);
    const step = solid ? 0.45 : 3;
    const ri = r - 0.9;
    let flip = false;
    for (let t = -ri + step / 2; t < ri; t += step) {
      const w = Math.sqrt(ri * ri - t * t);
      const [x0, y0, x1, y1] = l % 2 ? [cx - w, cy + t, cx + w, cy + t] : [cx + t, cy - w, cx + t, cy + w];
      const [a, b, c, d] = flip ? [x1, y1, x0, y0] : [x0, y0, x1, y1];
      out.push(`G1 X${a.toFixed(3)} Y${b.toFixed(3)} F12000`, `G1 X${c.toFixed(3)} Y${d.toFixed(3)} E${(2 * w * 0.033).toFixed(5)} F${solid ? 4800 : 9000}`);
      flip = !flip;
    }
    out.push('G1 E-0.8 F2400', 'G1 E0.8 F2400');
  }
  return out.join('\n');
}

export function install() {
  let handler: (d: unknown) => void = () => {};
  const out = (m: FromPlugin) => setTimeout(() => handler(m), 50);
  const chat = { id: 'c1', title: 'Testwürfel', created: Date.now() / 1000 - 600, updated: Date.now() / 1000 - 60, busy: false, project: { id: 'p1', name: 'Halterungen' } };
  const items: Item[] = [
    { id: 'u1', role: 'user', text: 'Mach mir einen Würfel 20×20×15 mm', files: [], at: chat.created },
    { id: 'a1', role: 'assistant', at: chat.created, done: true, refs: {}, parts: [
      { type: 'tool', id: 't1', name: 'Bash', input: '{"command":"printkit export models/wuerfel.py"}', status: 'done', output: 'models/wuerfel.stl' },
      { type: 'text', text: 'Hier ist der **Würfel**:\n\n![Würfel](models/wuerfel.stl)\n\nDateien: [wuerfel.step](models/wuerfel.step)' },
      { type: 'text', text: 'Geslict:\n\n![Vase](slices/vase.gcode)\n\nSchicht 30 von oben, nach Geschwindigkeit:\n\n![Schicht 30](slices/vase.gcode?layer=30-30&view=speed&camera=top)\n\nNur Wände bis Schicht 40, mit Leerfahrten:\n\n![Wände](slices/vase.gcode?layer=40&roles=walls&show=travel,retract&focus=143,128&zoom=3)' },
    ] },
  ];
  window.orca = {
    postMessage(raw) {
      const m = raw as ToPlugin;
      if (m.t === 'hello') out({ t: 'state', auth: { state: 'signed_in', email: 'dev@example.com', plan: 'Max' }, setup: { state: 'ready' }, chats: [chat], settings: { instructions: '', model: '', token: '', cleanup_days: 30 }, env: { bash: true, server: true, version: 'dev' }, project: { id: 'p1', name: 'Halterungen' } });
      else if (m.t === 'chat.open' || m.t === 'chat.new') out({ t: 'chat', chat, items, req: m.t === 'chat.new' ? m.req : undefined });
      else if (m.t === 'upload.begin') out({ t: 'upload.ready', uid: m.uid });
      else if (m.t === 'file.resolve') {
        const gcode = (m.path ?? '').endsWith('.gcode');
        out({ t: 'file', req: m.req, ok: true, id: gcode ? 'gcode' : 'cube', name: (m.path ?? 'x').split('/').pop() ?? 'x', size: cube.length, kind: gcode ? 'gcode' : 'model', ext: gcode ? 'gcode' : 'stl' });
      }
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
    fetchFile: async (id: string) => new TextEncoder().encode(id === 'gcode' ? sampleGcode() : cube).buffer as ArrayBuffer,
    downloadFile: async () => true,
    importFile: async () => true,
  };
}
