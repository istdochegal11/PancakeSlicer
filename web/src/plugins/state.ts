import { useSyncExternalStore } from 'react';
import { DEMO } from '../demo/config';
import { subscribeAccess } from '../api/access';
import { getState, setState, toast } from '../state/store';
import * as api from './api';
import { deliver, dropFrame, reply, type FrameHandler } from './bridge';
import type { FileOffer, Lifecycle, LifecycleContext, MessageBox, Overview, PluginEvent, Progress, Surface } from './api';

export interface LogLine { at: number; level: string; plugin: string; text: string }
export type OpenSurface = Surface & { shown: boolean };
export interface PluginsState extends Overview {
  active: string | null; opened: string[]; reload: number;
  surfaces: OpenSurface[]; dialogs: MessageBox[]; progress: (Progress & { canceling?: boolean })[]; logs: LogLine[]; offers: FileOffer[];
}

let state: PluginsState = { enabled: false, running: false, error: '', plugins: [], pages: [], active: null, opened: [], reload: 0, surfaces: [], dialogs: [], progress: [], logs: [], offers: [] };
const listeners = new Set<() => void>();
const set = (patch: Partial<PluginsState> | ((s: PluginsState) => Partial<PluginsState>)) => {
  state = { ...state, ...(typeof patch === 'function' ? patch(state) : patch) };
  listeners.forEach((l) => l());
};
const subscribe = (l: () => void) => { listeners.add(l); return () => void listeners.delete(l); };
export const usePlugins = <T>(sel: (s: PluginsState) => T) => useSyncExternalStore(subscribe, () => sel(state));

export const pluginName = (key: string) => state.plugins.find((p) => p.key === key)?.name || key || 'Plugin';
const errorText = (e: unknown) => e instanceof Error ? e.message : String(e);

export function addLog(level: string, plugin: string, text: string) {
  set((s) => ({ logs: [...s.logs.slice(-199), { at: Date.now(), level, plugin, text }] }));
}
const failed = (plugin: string) => (e: unknown) => {
  addLog('error', plugin, errorText(e));
  toast('plugin_error', { plugin: pluginName(plugin), text: errorText(e) });
};

let loading = false, again = false;
export async function refresh() {
  if (loading) { again = true; return; }
  loading = true;
  try {
    do { again = false; apply(await api.readOverview()); } while (again);
  } finally { loading = false; }
}
function apply(o: Overview) {
  const pages = o.pages ?? [], ids = new Set(pages.map((p) => p.id));
  for (const id of state.opened) if (!ids.has(id)) dropFrame(`page:${id}`);
  set((s) => ({ enabled: !!o.enabled, running: !!o.running, error: o.error ?? '', plugins: o.plugins ?? [], pages,
    opened: s.opened.filter((id) => ids.has(id)), active: s.active && ids.has(s.active) ? s.active : null }));
  if (getState().tab === 'plugin' && (!state.active || !state.enabled)) setState({ tab: 'prepare' });
}

export function openPluginPage(id: string) {
  set((s) => ({ active: id, opened: s.opened.includes(id) ? s.opened : [...s.opened, id] }));
  setState({ tab: 'plugin' });
}
export const reloadPages = () => set((s) => ({ reload: s.reload + 1 }));

export function offerUrl(url: unknown, plugin: string) {
  let target: URL;
  try { target = new URL(String(url)); } catch { return addLog('warning', plugin, `Ignored invalid URL ${String(url)}`); }
  if (target.protocol !== 'http:' && target.protocol !== 'https:') return addLog('warning', plugin, `Ignored URL ${target.href}`);
  toast('plugin_open_url', { plugin: pluginName(plugin), url: target.href }, { action: { label: 'Open', urgent: true, run: () => void window.open(target.href, '_blank', 'noopener,noreferrer') } });
}

let live = false, events: Promise<unknown> = Promise.resolve(), flushContext: () => Promise<unknown> = () => Promise.resolve();
export function setContextFlusher(flush: () => Promise<unknown>) { flushContext = flush; }
export function pluginEvent(event: Lifecycle, ctx: LifecycleContext = {}) {
  if (live) events = events.then(() => flushContext()).then(() => api.lifecycleEvent(event, ctx)).catch(() => {});
}

const fileKind = (k: unknown): FileOffer['kind'] => k === 'model' || k === 'gcode' ? k : 'other';
async function fetchOffer(o: FileOffer) {
  try { return await api.readFile(o.id, o.plugin); } catch (e) { failed(o.plugin)(e); return null; }
}
function saveBlob(blob: Blob, name: string) {
  const href = URL.createObjectURL(blob), a = document.createElement('a');
  a.href = href; a.download = name; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(href), 60000);
}
async function importBlob(blob: Blob, name: string) {
  await (await import('../actions')).importFiles([new File([blob], name, { type: blob.type })]);
}
export async function downloadOffer(o: FileOffer) {
  const blob = await fetchOffer(o);
  if (blob) saveBlob(blob, o.name);
}
export async function addOffer(o: FileOffer) {
  const blob = await fetchOffer(o);
  if (blob) await importBlob(blob, o.name);
}
export async function runPluginScript(plugin: string, name: string) {
  try {
    const r = await api.runScript(plugin, name);
    const ok = /^success/i.test(r.status);
    toast(ok ? 'plugin_info' : 'plugin_warning', { plugin: pluginName(plugin), text: r.message || `${name}: ${r.status}` });
  } catch (e) { failed(plugin)(e); }
}

export const isProjectOffer = (o: FileOffer) => o.kind === 'model' && /\.3mf$/i.test(o.name);
export async function openOffer(o: FileOffer) {
  const blob = await fetchOffer(o);
  if (!blob) return;
  const [actions, { importObjects }] = await Promise.all([import('../actions'), import('../plater/import-project')]);
  if (!await actions.newProject(true)) return;
  if (await importObjects(new File([blob], o.name, { type: blob.type }))) pluginEvent('ProjectOpened', { name: o.name.replace(/\.3mf$/i, '') });
}
function offerFile(o: FileOffer) {
  set((s) => ({ offers: [...s.offers.filter((x) => x.id !== o.id), o].slice(-20) }));
  const add = o.kind === 'model' ? { label: 'Add to plate', run: () => void addOffer(o) } : undefined;
  const action = isProjectOffer(o) ? { label: 'Open project', urgent: true, run: () => void openOffer(o), extra: add }
    : { label: 'Download', urgent: true, run: () => void downloadOffer(o), extra: add };
  toast('plugin_file_offer', { plugin: pluginName(o.plugin), name: o.name }, { action });
}

function closeSurface(id: string) {
  dropFrame(`surface:${id}`);
  set((s) => ({ surfaces: s.surfaces.filter((x) => x.id !== id) }));
}
export function requestClose(surface: Surface) {
  void api.surfaceEvent(surface.id, 'close', null).catch((e) => { failed(surface.plugin)(e); closeSurface(surface.id); });
}
const closedDialogs = new Set<string>();
export function answer(box: MessageBox, value: string) {
  set((s) => ({ dialogs: s.dialogs.filter((d) => d.id !== box.id) }));
  void api.answerDialog(box.id, value).catch((e: unknown) => {
    failed(box.plugin)(e);
    if (!closedDialogs.has(box.id)) set((s) => ({ dialogs: [box, ...s.dialogs.filter((d) => d.id !== box.id)] }));
  });
}
export function cancelProgress(id: string) {
  set((s) => ({ progress: s.progress.map((p) => p.id === id ? { ...p, canceling: true } : p) }));
  void api.cancelProgress(id).catch(failed(''));
}

// Orca hands bridge messages to the plugin one after another; separate requests could overtake each other
// (a large upload chunk followed by a small "done"), so each frame sends its next message only after the last one.
const outbox = new Map<string, Promise<void>>();
function sendInOrder(key: string, send: () => Promise<unknown>, onError: (e: unknown) => void) {
  const run = (outbox.get(key) ?? Promise.resolve()).then(() => send().then(() => {}, onError));
  outbox.set(key, run);
  void run.then(() => { if (outbox.get(key) === run) outbox.delete(key); });
}

function fileRequest(plugin: string, key: string, kind: string, data: unknown, id: unknown) {
  const req = (data ?? {}) as { id?: unknown; name?: unknown };
  const file = String(req.id ?? ''), name = String(req.name || 'file');
  const done = (task: Promise<unknown>) => void task.then((result) => reply(key, id, { result }), (e: unknown) => reply(key, id, { error: e instanceof Error ? e.message : String(e) }));
  if (!file) return reply(key, id, { error: 'missing file id' });
  const blob = api.readFile(file, plugin);
  if (kind === 'fetchFile') return done(blob.then((b) => b.arrayBuffer()));
  if (kind === 'downloadFile') return done(blob.then((b) => { saveBlob(b, name); return true; }));
  return done(blob.then((b) => importBlob(b, name)).then(() => true));
}

export function frameHandler(plugin: string, target: { page: string } | { surface: string }): FrameHandler {
  return (kind, data, id) => {
    if (kind === '__open_url') return offerUrl(data, plugin);
    if (kind === 'fetchFile' || kind === 'downloadFile' || kind === 'importFile') return fileRequest(plugin, 'page' in target ? `page:${target.page}` : `surface:${target.surface}`, kind, data, id);
    if (kind === '__error') { console.warn(`[plugin ${plugin}]`, data); return addLog('error', plugin, String(data)); }
    if ('page' in target) { if (kind === 'message') sendInOrder(`page:${target.page}`, () => api.pageMessage(target.page, data), failed(plugin)); return; }
    if (kind === 'message' || kind === 'submit' || kind === 'close') sendInOrder(`surface:${target.surface}`, () => api.surfaceEvent(target.surface, kind, data), failed(plugin));
  };
}

function clickNotification(id: string, plugin: string) {
  const msg = getState().toastAction?.msg;
  void api.clickNotification(id).then((r) => {
    const s = getState();
    if (r.close === false && msg && !s.toast && s.toastAction?.msg === msg) setState({ toast: msg, toastSeq: s.toastSeq + 1 });
  }, failed(plugin));
}

const levelCode = (level: string) => /error/i.test(level) ? 'plugin_error' : /warning/i.test(level) ? 'plugin_warning' : 'plugin_info';

function receive(e: PluginEvent) {
  switch (e.kind) {
    case 'hello': {
      if (fresh) fresh = false; else void refresh().catch(() => {});
      link?.reportContext(true);
      const listed = e.surfaces ?? [];
      for (const s of state.surfaces) if (!listed.some((x) => x.id === s.id)) dropFrame(`surface:${s.id}`);
      return set({ surfaces: listed.map((x) => ({ ...x, shown: !x.hidden })), dialogs: e.dialogs ?? [], progress: e.progress ?? [] });
    }
    case 'page_post': return deliver(`page:${e.page}`, e.data);
    case 'surface_open': return set((s) => ({ surfaces: [...s.surfaces.filter((x) => x.id !== e.surface.id), { ...e.surface, shown: !e.surface.hidden }] }));
    case 'surface_post': return deliver(`surface:${e.surface}`, e.data);
    case 'surface_close': return closeSurface(e.surface);
    case 'surface_show': return set((s) => ({ surfaces: s.surfaces.map((x) => x.id === e.surface ? { ...x, shown: e.show } : x) }));
    case 'message_box': {
      const box: MessageBox = { id: e.id, text: e.text, title: e.title, buttons: e.buttons ?? ['ok'], icon: e.icon, plugin: e.plugin };
      return set((s) => ({ dialogs: [...s.dialogs.filter((d) => d.id !== box.id), box] }));
    }
    case 'dialog_closed': closedDialogs.add(e.id); return set((s) => ({ dialogs: s.dialogs.filter((d) => d.id !== e.id) }));
    case 'notification': {
      const click = e.hyper_text && e.clickable ? { action: { label: e.hyper_text, urgent: true, run: () => clickNotification(e.id, e.plugin) } } : undefined;
      return toast(levelCode(e.level) as 'plugin_info', { plugin: pluginName(e.plugin), text: e.hyper_text && !e.clickable ? `${e.text} ${e.hyper_text}` : e.text }, click);
    }
    case 'progress': {
      const { kind: _kind, state: step, ...p } = e;
      if (step === 'close') return set((s) => ({ progress: s.progress.filter((x) => x.id !== p.id) }));
      return set((s) => {
        const was = s.progress.find((x) => x.id === p.id);
        const next = { ...was, ...p, message: p.message || was?.message, title: p.title || was?.title };
        return { progress: was ? s.progress.map((x) => x.id === p.id ? next : x) : [...s.progress, next] };
      });
    }
    case 'open_url': return offerUrl(e.url, e.plugin);
    case 'plugins': return void refresh().catch(() => {});
    case 'select_printer': return void import('../components/PresetCombo').then((m) => m.requestPreset('machine', 0, e.printer));
    case 'log': return addLog(e.level, e.plugin, e.text);
    case 'project_export': return void import('./requests').then((m) => m.answerExport(e.id));
    case 'file_offer': return offerFile({ id: e.id, plugin: e.plugin, name: e.name, size: e.size, kind: fileKind(e.file_kind ?? e.type), at: Date.now() });
    case 'preset_edit': return void import('./requests').then((m) => m.applyPresetEdit(e)).catch((error: unknown) => addLog('error', e.plugin ?? '', errorText(error)));
  }
}

const BACKOFF = [1000, 1000, 1000, 2000, 4000, 8000];
let source: EventSource | null = null, attempt = 0, retry = 0;
function connect() {
  clearTimeout(retry);
  source?.close();
  const es = new EventSource(api.pluginUrl('/events'));
  source = es;
  es.addEventListener('plugin', (m) => {
    attempt = 0;
    try { receive(JSON.parse((m as MessageEvent<string>).data) as PluginEvent); } catch (error) { console.error(error); }
  });
  es.onerror = () => {
    if (source !== es) return;
    es.close();
    source = null;
    retry = window.setTimeout(connect, BACKOFF[Math.min(attempt++, BACKOFF.length - 1)]);
  };
}

let fresh = false, link: typeof import('./lifecycle') | null = null;
function begin() {
  fresh = true;
  live = true;
  connect();
  window.addEventListener('pageshow', (e) => { if (e.persisted) connect(); });
  window.addEventListener('online', () => { if (!source) connect(); });
  void import('./lifecycle').then((m) => { link = m; m.startLifecycle(); });
}

let phase: 'idle' | 'loading' | 'waiting' | 'done' = 'idle', wait = 2000, retryTimer = 0;
async function load() {
  if (phase === 'loading' || phase === 'done') return;
  phase = 'loading';
  clearTimeout(retryTimer);
  try {
    await refresh();
  } catch (e) {
    const status = (e as { status?: number }).status ?? 0;
    phase = status === 404 ? 'done' : 'waiting';
    if (status !== 401 && status !== 403 && status !== 404) retryTimer = window.setTimeout(load, wait = Math.min(wait * 2, 30_000));
    return;
  }
  phase = 'done';
  if (state.enabled) begin();
}

let started = false;
export function startPlugins() {
  if (started || DEMO) return;
  started = true;
  const retry = () => { if (phase === 'waiting') void load(); };
  subscribeAccess(retry);
  window.addEventListener('online', retry);
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') retry(); });
  void load();
}
