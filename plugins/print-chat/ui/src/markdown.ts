import MarkdownIt from 'markdown-it';
import type { Token } from 'markdown-it';

export type Segment =
  | { kind: 'html'; key: string; html: string }
  | { kind: 'embed'; key: string; path: string; query: string; alt: string; link: boolean }
  | { kind: 'buttons'; key: string; buttons: PromptButton[] };

export type PromptButton = { label: string; prompt: string };

function parseButtons(body: string): PromptButton[] {
  return body.split('\n').map((line) => {
    const i = line.indexOf('|');
    const label = (i < 0 ? line : line.slice(0, i)).trim();
    const prompt = (i < 0 ? line : line.slice(i + 1)).trim();
    return { label, prompt: prompt || label };
  }).filter((b) => b.label);
}

const md = new MarkdownIt({ html: false, linkify: true, breaks: false, typographer: false });

const remote = (s: string) => /^[a-z][a-z0-9+.-]*:/i.test(s) || s.startsWith('//');

export function localPath(raw: string | null | undefined): string | null {
  if (!raw || raw.startsWith('#') || remote(raw)) return null;
  let p = raw.split('?', 1)[0];
  try { p = decodeURI(p); } catch { }
  p = p.replace(/^\.\/+/, '');
  return p || null;
}

export function refQuery(raw: string | null | undefined): string {
  const i = raw?.indexOf('?') ?? -1;
  return i < 0 ? '' : raw!.slice(i + 1);
}

const escapeHtml = (s: string) => s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c] as string);

const defaultImage = md.renderer.rules.image!;
md.renderer.rules.image = (tokens, idx, options, env, self) => {
  const t = tokens[idx];
  const p = localPath(t.attrGet('src'));
  if (p === null) return defaultImage(tokens, idx, options, env, self);
  const alt = t.children?.map((c) => c.content).join('') || p;
  return `<a href="#" class="file-link" data-path="${escapeHtml(p)}">${escapeHtml(alt)}</a>`;
};

md.renderer.rules.link_open = (tokens, idx, options, _env, self) => {
  const t = tokens[idx];
  const p = localPath(t.attrGet('href'));
  if (p !== null) {
    t.attrSet('href', '#');
    t.attrJoin('class', 'file-link');
    t.attrSet('data-path', p);
  } else {
    t.attrSet('target', '_blank');
    t.attrSet('rel', 'noopener noreferrer');
  }
  return self.renderToken(tokens, idx, options);
};

const blank = (c: Token) => c.type === 'softbreak' || c.type === 'hardbreak' || (c.type === 'text' && !c.content.trim());
const isEmbed = (c: Token) => c.type === 'image' && localPath(c.attrGet('src')) !== null;

function soleLink(children: Token[]): { path: string; query: string; alt: string } | null {
  const real = children.filter((c) => !blank(c));
  if (real.length < 2 || real[0].type !== 'link_open' || real[real.length - 1].type !== 'link_close') return null;
  if (real.slice(1, -1).some((c) => c.type === 'link_open' || c.type === 'image')) return null;
  const href = real[0].attrGet('href');
  const path = localPath(href);
  if (path === null) return null;
  return { path, query: refQuery(href), alt:  real.slice(1, -1).map((c) => c.content).join('') };
}

export function segment(text: string): Segment[] {
  const env = {};
  const tokens = md.parse(text, env);
  const out: Segment[] = [];
  const seen = new Map<string, number>();
  let buf: Token[] = [];
  let h = 0;
  const html = (s: string) => { if (s.trim()) out.push({ kind: 'html', key: `h${h++}`, html: s }); };
  const flush = () => {
    if (buf.length) html(md.renderer.render(buf, md.options, env));
    buf = [];
  };
  const embed = (path: string, query: string, alt: string, link: boolean) => {
    const id = query ? `${path}?${query}` : path;
    const n = seen.get(id) ?? 0;
    seen.set(id, n + 1);
    out.push({ kind: 'embed', key: `e:${id}:${n}`, path, query, alt, link });
  };
  for (let i = 0; i < tokens.length; i++) {
    const t = tokens[i];
    if (t.type === 'fence' && t.level === 0 && t.info.trim().toLowerCase() === 'buttons') {
      const buttons = parseButtons(t.content);
      if (buttons.length) {
        flush();
        out.push({ kind: 'buttons', key: `b${i}`, buttons });
        continue;
      }
    }
    const inline = tokens[i + 1];
    if (t.type === 'paragraph_open' && t.level === 0 && inline?.type === 'inline' && tokens[i + 2]?.type === 'paragraph_close') {
      const children = inline.children ?? [];
      const sole = soleLink(children);
      if (children.some(isEmbed) || sole) {
        flush();
        if (sole) embed(sole.path, sole.query, sole.alt, true);
        else {
          let run: Token[] = [];
          const push = () => {
            if (run.some((c) => !blank(c))) html(`<p>${md.renderer.renderInline(run, md.options, env)}</p>`);
            run = [];
          };
          for (const c of children) {
            if (isEmbed(c)) {
              push();
              embed(localPath(c.attrGet('src')) as string, refQuery(c.attrGet('src')), c.children?.map((x) => x.content).join('') ?? '', false);
            } else run.push(c);
          }
          push();
        }
        i += 2;
        continue;
      }
    }
    buf.push(t);
  }
  flush();
  return out;
}
