import { ref } from 'vue';
import { GCODE_EXT, IMAGE_EXT, MODEL_EXT } from './protocol';
import type { FileKind } from './protocol';

export const now = ref(Date.now());
setInterval(() => { now.value = Date.now(); }, 30000);

const ms = (t: number) => (t < 1e12 ? t * 1000 : t);

export function relativeTime(t: number, current = now.value) {
  const diff = Math.max(0, current - ms(t)) / 1000;
  if (diff < 60) return 'gerade eben';
  if (diff < 3600) return `vor ${Math.floor(diff / 60)} Min.`;
  if (diff < 86400) return `vor ${Math.floor(diff / 3600)} Std.`;
  if (diff < 172800) return 'gestern';
  return new Date(ms(t)).toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit', year: '2-digit' });
}

export function formatSize(n: number) {
  if (!Number.isFinite(n) || n < 0) return '';
  if (n < 1024) return `${n} B`;
  const units = ['KB', 'MB', 'GB'];
  let v = n / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v.toLocaleString('de-DE', { maximumFractionDigits: v < 10 ? 1 : 0 })} ${units[i]}`;
}

export function formatMm(n: number) {
  return n.toLocaleString('de-DE', { maximumFractionDigits: 1, minimumFractionDigits: 0 });
}

export function baseName(p: string) {
  const s = p.replace(/[\\/]+$/, '');
  return s.slice(Math.max(s.lastIndexOf('/'), s.lastIndexOf('\\')) + 1) || s;
}

export function extOf(p: string) {
  const name = baseName(p).toLowerCase();
  if (name.endsWith('.gcode.3mf')) return 'gcode.3mf';
  const i = name.lastIndexOf('.');
  return i > 0 ? name.slice(i + 1) : '';
}

export function kindOf(p: string): FileKind {
  const ext = extOf(p);
  if (MODEL_EXT.includes(ext)) return 'model';
  if (GCODE_EXT.includes(ext)) return 'gcode';
  if (IMAGE_EXT.includes(ext)) return 'image';
  if (ext === 'pdf') return 'pdf';
  return 'other';
}

export const MIME: Record<string, string> = {
  png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', webp: 'image/webp', gif: 'image/gif', svg: 'image/svg+xml', pdf: 'application/pdf',
};

export function storageGet(key: string) {
  try { return window.localStorage.getItem(key); } catch { return null; }
}

export function storageSet(key: string, value: string | null) {
  try {
    if (value === null) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, value);
  } catch { }
}

const PANCAKE: Record<string, string> = {
  status: 'Status', list_printers: 'Drucker', list_profiles: 'Profile', profile_search: 'Profilsuche', slice_model: 'Slicen',
  slice_inspect: 'Slice prüfen', slice_render: 'Slice-Vorschau', printer_preflight: 'Preflight', get_job: 'Job', list_jobs: 'Jobs',
  cancel_job: 'Job abbrechen', download_job: 'Download', printer_status: 'Druckerstatus', send_job: 'Drucken',
  printer_control: 'Druckersteuerung', printer_device: 'Gerät', camera_snapshot: 'Kamera', api: 'API',
};

const PANCAKE_ICON: Record<string, string> = {
  slice_model: 'layers', slice_inspect: 'search', slice_render: 'image', printer_preflight: 'check', send_job: 'printer',
  printer_status: 'printer', printer_control: 'printer', printer_device: 'printer', camera_snapshot: 'camera', list_printers: 'printer',
};

function parseInput(input: string): Record<string, unknown> {
  try {
    const v = JSON.parse(input) as unknown;
    return v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}

const str = (v: unknown) => (typeof v === 'string' ? v : '');
const clip = (s: string, n = 60) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);

export function toolLabel(name: string, input: string): { label: string; detail: string; icon: string } {
  const a = parseInput(input);
  if (name.startsWith('mcp__pancakeslicer__')) {
    const tool = name.slice('mcp__pancakeslicer__'.length);
    const detail = str(a.printer) || str(a.job_id) || str(a.query) || str(a.path) || '';
    return { label: PANCAKE[tool] ?? tool, detail: clip(detail), icon: PANCAKE_ICON[tool] ?? 'cube' };
  }
  switch (name) {
    case 'Bash': return { label: 'Befehl', detail: clip(str(a.description) || str(a.command).split('\n')[0]), icon: 'terminal' };
    case 'BashOutput': case 'KillShell': case 'KillBash': return { label: 'Befehl', detail: '', icon: 'terminal' };
    case 'Read': return { label: 'Lesen', detail: baseName(str(a.file_path)), icon: 'file' };
    case 'Write': return { label: 'Schreiben', detail: baseName(str(a.file_path)), icon: 'pencil' };
    case 'Edit': case 'MultiEdit': return { label: 'Bearbeiten', detail: baseName(str(a.file_path)), icon: 'pencil' };
    case 'NotebookEdit': return { label: 'Notebook', detail: baseName(str(a.notebook_path)), icon: 'pencil' };
    case 'Glob': case 'Grep': return { label: 'Suchen', detail: clip(str(a.pattern)), icon: 'search' };
    case 'WebFetch': {
      let host = str(a.url);
      try { host = new URL(host).host; } catch { }
      return { label: 'Web', detail: host, icon: 'globe' };
    }
    case 'WebSearch': return { label: 'Websuche', detail: clip(str(a.query)), icon: 'globe' };
    case 'Task': case 'Agent': return { label: 'Subagent', detail: clip(str(a.description)), icon: 'spark' };
    case 'TodoWrite': return { label: 'Aufgaben', detail: '', icon: 'check' };
    case 'Skill': return { label: 'Skill', detail: str(a.skill) || str(a.name), icon: 'spark' };
  }
  if (name.startsWith('mcp__chat__wait_')) {
    const label = { wait_register: 'Warten', wait_list: 'Wartende Trigger', wait_cancel: 'Warten abbrechen' }[name.slice('mcp__chat__'.length)] ?? name;
    return { label, detail: clip(str(a.printer) || str(a.slice) || str(a.id) || str(a.note)), icon: 'clock' };
  }
  if (name.startsWith('mcp__')) {
    const parts = name.split('__');
    return { label: parts.slice(2).join('__') || name, detail: parts[1] ?? '', icon: 'cube' };
  }
  return { label: name, detail: '', icon: 'cube' };
}

export function prettyInput(input: string) {
  try { return JSON.stringify(JSON.parse(input), null, 2); } catch { return input; }
}
