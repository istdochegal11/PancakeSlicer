import { appUrl } from '../app-url';
import { mutation, responseError } from '../api/access';

export interface Capability { name: string; type: string; enabled: boolean; has_config_ui: boolean; pipeline_active?: boolean }
export interface Plugin {
  key: string; name: string; version: string; description: string; author: string; status: string; error: string;
  permissions: Record<string, string[] | boolean> | null; capabilities: Capability[];
}
export interface Page { id: string; plugin: string; name: string; has_icon: boolean }
export interface Overview { enabled: boolean; running: boolean; error: string; plugins: Plugin[]; pages: Page[] }
export interface Surface { id: string; kind: 'window' | 'dock'; plugin: string; title: string; width: number; height: number; modal: boolean; dock: string }
export interface MessageBox { id: string; text: string; title: string; buttons: string[]; icon: string; plugin: string }
export interface Progress { id: string; title?: string; message?: string; maximum?: number; value?: number; can_abort?: boolean }
export interface CapabilityConfig { config: unknown; default: unknown; version: string; has_ui: boolean; html: string }
export interface ScriptResult { status: string; message: string }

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
  | { kind: 'log'; level: string; plugin: string; text: string };

const seg = encodeURIComponent;
export const pluginUrl = (path = '') => appUrl(`/api/plugins${path}`);
export const pageHtml = (page: string) => `/pages/${seg(page)}/html`;
export const surfaceHtml = (surface: string) => `/surfaces/${seg(surface)}/html`;
export const pageIcon = (page: string) => pluginUrl(`/pages/${seg(page)}/icon`);
const installed = (plugin: string) => `/installed/${seg(plugin)}`;
const capability = (plugin: string, name: string) => `${installed(plugin)}/capabilities/${seg(name)}`;

async function read(path: string): Promise<Response> {
  const r = await fetch(pluginUrl(path));
  if (!r.ok) throw await responseError(r);
  return r;
}
export const readOverview = () => read('').then((r) => r.json() as Promise<Overview>);
export const readHtml = (path: string) => read(path).then((r) => r.text());

async function send<T>(method: string, path: string, body?: unknown): Promise<T> {
  const init: RequestInit = body instanceof FormData ? { method, body } : body === null ? { method }
    : { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body ?? {}) };
  const r = await mutation(pluginUrl(path), init, false, undefined, undefined, true);
  const text = await r.text();
  try { return (text ? JSON.parse(text) : {}) as T; } catch { return {} as T; }
}

export const pageMessage = (page: string, data: unknown) => send('POST', `/pages/${seg(page)}/message`, { data });
export const surfaceEvent = (surface: string, kind: string, data: unknown) => send('POST', `/surfaces/${seg(surface)}/event`, { kind, data });
export const answerDialog = (id: string, answer: string) => send('POST', `/dialogs/${seg(id)}`, { answer });
export const clickNotification = (id: string) => send<{ close?: boolean }>('POST', `/notifications/${seg(id)}/click`);
export const cancelProgress = (id: string) => send('POST', `/progress/${seg(id)}/cancel`);
export const reportContext = (printer: string, process: string) => send('POST', '/context', { printer, process });
export const runScript = (plugin: string, name: string) => send<ScriptResult>('POST', '/scripts/run', { plugin, capability: name });
export const cancelScript = (plugin: string, name: string) => send('POST', '/scripts/cancel', { plugin, capability: name });
export const rescan = () => send('POST', '/rescan');
export const removePlugin = (plugin: string) => send('DELETE', installed(plugin), null);
export const setCapability = (plugin: string, name: string, patch: { enabled?: boolean; pipeline_active?: boolean }) => send('POST', capability(plugin, name), patch);
export const readConfig = (plugin: string, name: string) => read(`${capability(plugin, name)}/config`).then((r) => r.json() as Promise<CapabilityConfig>);
export const saveConfig = (plugin: string, name: string, config: unknown) => send<{ ok?: boolean }>('PUT', `${capability(plugin, name)}/config`, { config });
export function installPlugin(file: File) {
  const form = new FormData();
  form.append('file', file, file.name);
  return send('POST', '/install', form);
}
