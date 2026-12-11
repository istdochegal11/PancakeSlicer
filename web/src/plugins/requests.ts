import type { Config } from '../api/types';
import { normalizeConfig } from '../config-values';
import { DESKTOP_ONLY, isHidden, loadTab, OPTIONS, profileHolds } from '../options';
import { belowProject, selectionValues } from '../profiles/view';
import { submitProject } from '../saveProject';
import { undoable } from '../state/history';
import { PRESET_META, effectiveConfig, getState, resetOption, setOption, toast } from '../state/store';
import { sameValue } from '../state/value-equality';
import * as api from './api';
import { addLog, pluginName } from './state';

const errorText = (e: unknown) => e instanceof Error ? e.message : String(e);

const visible = () => new Promise<void>((resolve) => {
  if (document.visibilityState === 'visible') return resolve();
  const done = () => { clearTimeout(timer); document.removeEventListener('visibilitychange', check); resolve(); };
  const check = () => { if (document.visibilityState === 'visible') done(); };
  const timer = setTimeout(done, 3000);
  document.addEventListener('visibilitychange', check);
});

export async function answerExport(id: string) {
  await visible();
  const s = getState();
  let reply: { job: string } | { error: string };
  try {
    if (!s.api || s.api.mock) throw new Error('The slicing service isn\'t connected.');
    if (!s.objects.length && !s.projectPlates.some((p) => p.objects.length)) throw new Error('There\'s nothing on the plate to export.');
    reply = { job: await submitProject(s) };
  } catch (e) { reply = { error: errorText(e) || 'The project couldn\'t be exported.' }; }
  await api.exportReply(id, reply).catch(() => {});
}

const TYPES = { process: 'process', printer: 'machine' } as const;
const SHOWN = 10;

export async function applyPresetEdit(e: { plugin?: string; category: string; values?: Record<string, unknown> | null }) {
  const type = TYPES[e.category as keyof typeof TYPES];
  if (!type || !e.values) return;
  await loadTab(type === 'machine' ? 'printer' : 'process').catch(() => {});
  const values: Config = {};
  for (const [key, value] of Object.entries(e.values)) {
    if (typeof value !== 'string' || !OPTIONS[key] || OPTIONS[key].readonly || isHidden(key) || DESKTOP_ONLY.has(key) || PRESET_META.test(key) || !profileHolds(type, key)) continue;
    try { values[key] = normalizeConfig({ [key]: value }, true)[key]; } catch { addLog('warning', e.plugin ?? '', `Ignored ${key}: ${value}`); }
  }
  const s = getState(), current = effectiveConfig(s, type), below = belowProject(selectionValues(s, type).layers);
  const keys = Object.keys(values).filter((key) => !sameValue(key, values[key], current[key]));
  if (!keys.length) return;
  const plugin = pluginName(e.plugin ?? '');
  undoable(`${plugin} settings`, () => {
    for (const key of keys) {
      try {
        if (below[key] !== undefined && sameValue(key, values[key], below[key])) resetOption(type, key);
        else setOption(type, key, values[key]);
      } catch (error) { addLog('error', e.plugin ?? '', `${key}: ${errorText(error)}`); }
    }
  });
  const more = keys.length > SHOWN ? ` and ${keys.length - SHOWN} more` : '';
  toast('plugin_preset_edit', { plugin, n: keys.length, category: e.category, keys: `${keys.slice(0, SHOWN).join(', ')}${more}` });
}
