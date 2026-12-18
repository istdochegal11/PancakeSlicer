import { useEffect, useMemo, useSyncExternalStore } from 'react';
import { appUrl } from '../app-url';
import { mutation, responseError } from '../api/access';
import { DEMO } from '../demo/config';
import { onLiveEvent } from '../live-events';
import type { PrinterSlots } from '../printers/slots';

export type BookUsage = 'auto' | 'off';
export interface SpoolmanStatus { configured: boolean; url?: string; source?: string; connected: boolean; version?: string; error?: string; low_stock_g: number; margin_pct: number; book_usage: BookUsage; revision: number }
export interface SpoolmanSettings { url?: string; low_stock_g?: number; margin_pct?: number; book_usage?: BookUsage }
export interface SpoolSlot { printer: string; slot: string; label: string }
export interface Spool {
  id: number; filament_id: number; name: string; vendor?: string; material?: string; color?: string; colors?: string[];
  remaining_g?: number; initial_g?: number; used_g: number; remaining_pct?: number; spool_weight_g?: number; price?: number;
  location?: string; lot_nr?: string; comment?: string; archived: boolean; dried?: string; first_used?: string; last_used?: string;
  low: boolean; library_filament?: string; slot?: SpoolSlot;
}
export interface SpoolPatch { remaining_g?: number; archived?: boolean; comment?: string; location?: string; lot_nr?: string; dried?: string | null }
export type SettingValue = string | number | boolean | (string | number)[] | null;
export type FilamentValue = number | [number, number];
export interface SpoolFilament {
  id: number; name: string; vendor?: string; material?: string; color?: string; colors?: string[]; density?: number; diameter?: number;
  weight_g?: number; spool_weight_g?: number; price?: number; profile?: string; values: Record<string, FilamentValue>;
  nozzle_overrides: Record<string, Record<string, SettingValue>>; settings: Record<string, SettingValue>; library_filament?: string; spools: number;
}
export interface SpoolFilamentPatch { values?: Record<string, FilamentValue | null>; settings?: Record<string, SettingValue>; nozzle_overrides?: Record<string, Record<string, SettingValue>>; profile?: string }
export type CheckStatus = 'ok' | 'tight' | 'short' | 'unknown' | 'empty';
export interface CheckSlot { filament: number; slot: string; label: string; needed_g: number; spool: Spool | null; status: CheckStatus }
export interface FilamentCheck { printer: string; margin_pct: number; ok: boolean; slots: CheckSlot[] }
export interface SyncResult { filaments: { spoolman_id: number; library_id: string; name: string }[]; errors: string[] }

interface SpoolmanState {
  status: SpoolmanStatus | null; unsupported: boolean; statusError: string;
  spools: Spool[] | null; spoolsError: string; filaments: SpoolFilament[] | null; filamentsError: string; revision: number;
}

let state: SpoolmanState = { status: null, unsupported: false, statusError: '', spools: null, spoolsError: '', filaments: null, filamentsError: '', revision: 0 };
const listeners = new Set<() => void>();
const set = (patch: Partial<SpoolmanState> | ((s: SpoolmanState) => Partial<SpoolmanState>)) => {
  state = { ...state, ...(typeof patch === 'function' ? patch(state) : patch) };
  listeners.forEach((l) => l());
};
const subscribe = (l: () => void) => { listeners.add(l); return () => void listeners.delete(l); };
export const spoolmanState = () => state;
export const errorText = (e: unknown) => e instanceof Error ? e.message : String(e);

const url = (path: string) => appUrl(`/api/${path}`);
const enc = encodeURIComponent;
async function read<T>(path: string, signal?: AbortSignal): Promise<T> {
  const r = await fetch(url(path), { cache: 'no-store', signal });
  if (!r.ok) throw await responseError(r);
  return await r.json() as T;
}
async function send<T>(path: string, method: string, body?: unknown): Promise<T> {
  const r = await mutation(url(path), { method, headers: { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) }, false, undefined, undefined, true);
  return await r.json() as T;
}

function coalesce(run: () => Promise<void>): () => Promise<void> {
  let busy: Promise<void> | null = null, again = false;
  return () => {
    if (busy) { again = true; return busy; }
    busy = (async () => { try { do { again = false; await run(); } while (again); } finally { busy = null; } })();
    return busy;
  };
}

const want = { spools: false, filaments: false };
const loadSpools = coalesce(async () => {
  try { const r = await read<{ spools: Spool[] }>('spools?archived=1'); set({ spools: r.spools ?? [], spoolsError: '' }); }
  catch (e) { set({ spoolsError: errorText(e) }); }
});
const loadFilaments = coalesce(async () => {
  try { const r = await read<{ filaments: SpoolFilament[] }>('spool-filaments'); set({ filaments: r.filaments ?? [], filamentsError: '' }); }
  catch (e) { set({ filamentsError: errorText(e) }); }
});
const loaders = { spools: loadSpools, filaments: loadFilaments };
const refreshData = () => { if (!state.status?.connected) return; if (want.spools) void loadSpools(); if (want.filaments) void loadFilaments(); };

function adopt(status: SpoolmanStatus) {
  const was = state.status?.connected;
  set({ status, unsupported: false, statusError: '' });
  if (status.connected && !was) refreshData();
}
export const loadStatus = coalesce(async () => {
  try {
    const r = await fetch(url('spoolman'), { cache: 'no-store' });
    if (r.status === 404 || r.status === 405 || r.ok && !(r.headers.get('content-type') ?? '').includes('json')) { set({ unsupported: true, status: null, statusError: '' }); return; }
    if (!r.ok) throw await responseError(r);
    adopt(await r.json() as SpoolmanStatus);
  } catch (e) { set({ statusError: errorText(e) }); }
});

let started = false;
function start() {
  if (started || DEMO) return;
  started = true;
  void loadStatus();
  onLiveEvent('spoolman', (data) => {
    let revision = state.revision + 1;
    try { const n = Number(JSON.parse(data)?.revision); if (Number.isFinite(n)) revision = n; } catch { }
    if (revision === state.revision) return;
    set({ revision });
    void loadStatus();
    refreshData();
  });
}

export function useSpoolman<T>(select: (s: SpoolmanState) => T): T {
  start();
  return useSyncExternalStore(subscribe, () => select(state));
}
export const useSpoolmanOn = () => useSpoolman((s) => !!s.status?.connected);
function useNeed(kind: 'spools' | 'filaments') {
  useEffect(() => {
    if (want[kind]) return;
    want[kind] = true;
    if (state.status?.connected) void loaders[kind]();
  }, [kind]);
}
export function useSpools() { useNeed('spools'); return useSpoolman((s) => s.spools); }
export function useSpoolFilaments() { useNeed('filaments'); return useSpoolman((s) => s.filaments); }
export function useLinkedFilaments(): ReadonlyMap<string, SpoolFilament> {
  const list = useSpoolFilaments();
  return useMemo(() => new Map((list ?? []).flatMap((f) => f.library_filament ? [[f.library_filament, f] as const] : [])), [list]);
}
export const reloadSpools = () => loadSpools();

const keepSpool = (spool: Spool) => { set((s) => ({ spools: s.spools ? s.spools.some((x) => x.id === spool.id) ? s.spools.map((x) => x.id === spool.id ? spool : x) : [...s.spools, spool] : s.spools })); return spool; };
const keepFilament = (filament: SpoolFilament) => { set((s) => ({ filaments: s.filaments?.map((x) => x.id === filament.id ? filament : x) ?? s.filaments })); return filament; };

export const saveSpoolman = (patch: SpoolmanSettings) => send<SpoolmanStatus>('spoolman', 'PUT', patch).then((status) => { adopt(status); return status; });
export const syncSpoolman = () => send<SyncResult>('spoolman/sync', 'POST').then((r) => { if (want.filaments) void loadFilaments(); return r; });
export const patchSpool = (id: number, patch: SpoolPatch) => send<Spool>(`spools/${id}`, 'PATCH', patch).then(keepSpool);
export const measureSpool = (id: number, weight_g: number) => send<Spool>(`spools/${id}/measure`, 'POST', { weight_g }).then(keepSpool);
export const recordUse = (id: number, grams: number) => send<Spool>(`spools/${id}/use`, 'POST', { grams }).then(keepSpool);
export const readSpoolFilament = (id: number) => read<SpoolFilament>(`spool-filaments/${id}`).then(keepFilament);
export const patchSpoolFilament = (id: number, patch: SpoolFilamentPatch) => send<SpoolFilament>(`spool-filaments/${id}`, 'PATCH', patch).then(keepFilament);
export const assignSpool = (printer: string, slot: string, spool: number, apply = true) =>
  send<PrinterSlots>(`printer-slots/${enc(printer)}/${enc(slot)}/spool`, 'PUT', { spool_id: spool, apply_profile: apply }).then((r) => { void loadSpools(); return r; });
export const applyPrinterSpools = (printer: string) => send<PrinterSlots>(`printer-slots/${enc(printer)}/apply`, 'POST');
export const readAllPrinterSlots = () => read<{ printers: Record<string, PrinterSlots> }>('printer-slots').then((r) => r.printers ?? {});
export const readFilamentCheck = (job: string, printer: string, map: [number, number][] | null, signal?: AbortSignal) =>
  read<FilamentCheck>(`slices/${enc(job)}/filament-check?printer=${enc(printer)}${map ? `&map=${map.map(([f, h]) => `${f}:${h}`).join(',')}` : ''}`, signal);
