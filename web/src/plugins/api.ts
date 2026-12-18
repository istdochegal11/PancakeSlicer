import { appUrl } from '../app-url';
import { sessionId } from '../api/session';

export interface Capability { name: string; type: string; enabled: boolean; has_config_ui: boolean; pipeline_active?: boolean }
export interface Plugin {
  key: string; name: string; version: string; description: string; author: string; status: string; error: string;
  permissions: Record<string, string[] | boolean> | null; capabilities: Capability[];
}
export interface Page { id: string; plugin: string; name: string; has_icon: boolean }
export interface Overview { enabled: boolean; running: boolean; error: string; plugins: Plugin[]; pages: Page[] }
export interface Surface { id: string; kind: 'window' | 'dock'; plugin: string; title: string; width: number; height: number; modal: boolean; dock: string; hidden?: boolean }
export interface MessageBox { id: string; text: string; title: string; buttons: string[]; icon: string; plugin: string }
export interface Progress { id: string; title?: string; message?: string; maximum?: number; value?: number; can_abort?: boolean }
export interface CapabilityConfig { config: unknown; default: unknown; version: string; has_ui: boolean; html: string }
export interface ScriptResult { status: string; message: string }
export interface ProjectInfo { id: string; name: string; dirty: boolean }
export interface FileOffer { id: string; plugin: string; name: string; size: number; kind: 'model' | 'gcode' | 'other'; at: number }
export type Lifecycle = 'NewProject' | 'ProjectOpened' | 'ProjectBeforeSave' | 'ProjectAfterSave' | 'ProjectClosed' | 'ProjectDirtyChanged'
  | 'PlateCreated' | 'PlateDeleted' | 'PlateSelected' | 'PlateRenamed' | 'ObjectAdded' | 'ObjectDeleted' | 'ObjectRenamed' | 'ObjectChanged' | 'ObjectTransformed';
export interface LifecycleContext { name?: string; index?: number; id?: string; previous_name?: string; dirty?: boolean; msg?: string }

export type PluginEvent =
  | { kind: 'hello'; surfaces?: Surface[] | null; dialogs?: MessageBox[] | null; progress?: Progress[] | null }
  | { kind: 'page_post'; page: string; data: unknown }
  | { kind: 'surface_open'; surface: Surface }
  | { kind: 'surface_post'; surface: string; data: unknown }
  | { kind: 'surface_close'; surface: string }
  | { kind: 'surface_show'; surface: string; show: boolean }
  | ({ kind: 'message_box' } & MessageBox)
  | { kind: 'dialog_closed'; id: string }
  | { kind: 'notification'; id: string; level: string; text: string; hyper_text?: string; clickable?: boolean; plugin: string }
  | ({ kind: 'progress'; state: 'open' | 'update' | 'close' } & Progress)
  | { kind: 'open_url'; url: string; plugin: string }
  | { kind: 'plugins' }
  | { kind: 'select_printer'; printer: string }
  | { kind: 'log'; level: string; plugin: string; text: string }
  | { kind: 'project_export'; id: string }
  | { kind: 'file_offer'; id: string; plugin: string; name: string; size: number; file_kind?: string; type?: string }
  | { kind: 'preset_edit'; plugin?: string; category: string; slot?: number; target?: string; keys?: string[]; values?: Record<string, unknown> | null };

const seg = encodeURIComponent;
export const pluginUrl = (path = '') => appUrl(`/api/plugins${path}`);
export const pageHtml = (page: string) => `/pages/${seg(page)}/html`;
export const surfaceHtml = (surface: string) => `/surfaces/${seg(surface)}/html`;
export const pageIcon = (page: string) => pluginUrl(`/pages/${seg(page)}/icon`);
const installed = (plugin: string) => `/installed/${seg(plugin)}`;
const capability = (plugin: string, name: string) => `${installed(plugin)}/capabilities/${seg(name)}`;

export interface PluginError extends Error { status: number; code?: string }
async function request(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  headers.set('X-Orca-Session', sessionId);
  const r = await fetch(pluginUrl(path), { ...init, headers });
  if (r.ok) return r;
  const text = await r.text().catch(() => '');
  let message = text.trim() && !/^\s*</.test(text) ? text.trim().slice(0, 300) : `${r.status} ${r.statusText}`.trim(), code: string | undefined;
  try {
    const j = JSON.parse(text) as { error?: unknown; code?: unknown };
    if (typeof j.error === 'string' && j.error) message = j.error;
    if (typeof j.code === 'string') code = j.code;
  } catch {
  }
  throw Object.assign(new Error(message), { status: r.status, code }) as PluginError;
}
export const failure = (what: string, e: unknown) => `${what}: ${e instanceof TypeError ? 'the service is unreachable.' : e instanceof Error ? e.message : String(e)}`;

export const readOverview = () => request('').then((r) => r.json() as Promise<Overview>);
export const readHtml = (path: string) => request(path).then((r) => r.text());

async function send<T>(method: string, path: string, body?: unknown): Promise<T> {
  const init: RequestInit = body instanceof FormData ? { method, body } : body === null ? { method }
    : { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body ?? {}) };
  const text = await (await request(path, init)).text();
  try { return (text ? JSON.parse(text) : {}) as T; } catch { return {} as T; }
}

export const pageMessage = (page: string, data: unknown) => send('POST', `/pages/${seg(page)}/message`, { data });
export const surfaceEvent = (surface: string, kind: string, data: unknown) => send('POST', `/surfaces/${seg(surface)}/event`, { kind, data });
export const answerDialog = (id: string, answer: string) => send('POST', `/dialogs/${seg(id)}`, { answer });
export const clickNotification = (id: string) => send<{ close?: boolean }>('POST', `/notifications/${seg(id)}/click`);
export const cancelProgress = (id: string) => send('POST', `/progress/${seg(id)}/cancel`);
export const reportContext = (context: { printer: string; process: string; plate: number; project: ProjectInfo; rev: number }) => send('POST', '/context', context);
export const lifecycleEvent = (event: Lifecycle, ctx: LifecycleContext) => send('POST', '/event', { event, ctx });
export const exportReply = (id: string, reply: { job: string } | { error: string }) => send('POST', `/project-export/${seg(id)}`, reply);
export const readFile = (id: string, plugin = '') => request(`/files/${seg(id)}${plugin ? `?plugin=${encodeURIComponent(plugin)}` : ''}`, { credentials: 'same-origin' }).then((r) => r.blob());
export const runScript = (plugin: string, name: string) => send<ScriptResult>('POST', '/scripts/run', { plugin, capability: name });
export const cancelScript = (plugin: string, name: string) => send('POST', '/scripts/cancel', { plugin, capability: name });
export const rescan = () => send('POST', '/rescan');
export const removePlugin = (plugin: string) => send('DELETE', installed(plugin), null);
export const setCapability = (plugin: string, name: string, patch: { enabled?: boolean; pipeline_active?: boolean }) => send('POST', capability(plugin, name), patch);
export const readConfig = (plugin: string, name: string) => request(`${capability(plugin, name)}/config`).then((r) => r.json() as Promise<CapabilityConfig>);
export const saveConfig = (plugin: string, name: string, config: unknown) => send<{ ok?: boolean }>('PUT', `${capability(plugin, name)}/config`, { config });
export function installPlugin(file: File) {
  const form = new FormData();
  form.append('file', file, file.name);
  return send('POST', '/install', form);
}
