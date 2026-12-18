import { useEffect, useMemo, useState } from 'react';
import { EditableDropdown } from '../components/Dropdown';
import { Glyph } from '../components/Glyph';
import { Modal, ModalBody, ModalFooter, ModalTitle } from '../components/Modal';
import { Skeleton } from '../components/Skeleton';
import { listRead, useCatalogRead } from '../catalog/read';
import { openLibrary } from '../navigation';
import { OPTIONS, isHidden, profileHolds } from '../options';
import { SEP } from '../separator';
import { useStore } from '../state/store';
import { errorText, patchSpoolFilament, readSpoolFilament, spoolmanState, syncSpoolman, type FilamentValue, type SettingValue, type SpoolFilament, type SpoolFilamentPatch } from './api';
import { syncSummary } from './SpoolmanPreferences';
import { SpoolSwatch } from './SlotSpool';
import './spoolman.css';

interface Field { key: string; label: string; unit?: string; range?: boolean; step?: number }
const GROUPS: { title: string; fields: Field[] }[] = [
  { title: 'Temperatures', fields: [
    { key: 'nozzle_temp', label: 'Nozzle', unit: '°C' }, { key: 'nozzle_temp_initial', label: 'Nozzle, first layer', unit: '°C' },
    { key: 'nozzle_temp_range', label: 'Nozzle range', unit: '°C', range: true }, { key: 'bed_temp', label: 'Bed', unit: '°C' },
    { key: 'bed_temp_textured', label: 'Textured plate', unit: '°C' }, { key: 'bed_temp_smooth', label: 'Smooth plate', unit: '°C' }, { key: 'bed_temp_cool', label: 'Cool plate', unit: '°C' },
  ] },
  { title: 'Flow', fields: [
    { key: 'flow_ratio', label: 'Flow ratio', step: 0.01 }, { key: 'pressure_advance', label: 'Pressure advance', step: 0.001 },
    { key: 'max_volumetric_speed', label: 'Max volumetric speed', unit: 'mm³/s', step: 0.5 },
  ] },
  { title: 'Cooling and shrinkage', fields: [
    { key: 'fan_range', label: 'Fan speed', unit: '%', range: true }, { key: 'shrinkage_xy', label: 'Shrinkage XY', unit: '%', step: 0.1 }, { key: 'shrinkage_z', label: 'Shrinkage Z', unit: '%', step: 0.1 },
  ] },
  { title: 'Drying', fields: [{ key: 'drying_temp', label: 'Temperature', unit: '°C' }, { key: 'drying_time', label: 'Time', unit: 'h', step: 0.5 }] },
];
const FIELDS = GROUPS.flatMap((g) => g.fields);

interface Row { id: number; key: string; value: string }
interface Nozzle { id: number; size: string; rows: Row[] }
interface Draft { profile: string; values: Record<string, string | [string, string]>; settings: Row[]; nozzles: Nozzle[] }

let ids = 0;
const text = (v: unknown) => v == null ? '' : Array.isArray(v) ? v.join(', ') : String(v);
const rowsOf = (settings: Record<string, SettingValue> | undefined): Row[] => Object.entries(settings ?? {}).map(([key, value]) => ({ id: ++ids, key, value: text(value) }));
function draftOf(f: SpoolFilament): Draft {
  return {
    profile: f.profile ?? '',
    values: Object.fromEntries(FIELDS.map((field) => { const v = f.values?.[field.key]; return [field.key, field.range ? [text(Array.isArray(v) ? v[0] : ''), text(Array.isArray(v) ? v[1] : '')] : text(v)]; })),
    settings: rowsOf(f.settings),
    nozzles: Object.entries(f.nozzle_overrides ?? {}).map(([size, settings]) => ({ id: ++ids, size, rows: rowsOf(settings) })),
  };
}

const vectorType = (key: string) => /s$/.test(OPTIONS[key]?.type ?? '');
function settingValue(key: string, raw: string, before: SettingValue | undefined): SettingValue {
  const shape = Array.isArray(before) ? before : before == null ? null : [before];
  const typed = (t: string, i: number) => typeof (shape?.[i] ?? shape?.[0]) === 'number' && t !== '' && Number.isFinite(Number(t)) ? Number(t) : t;
  const vector = Array.isArray(before) || before === undefined && vectorType(key);
  return vector ? raw.split(',').map((t, i) => typed(t.trim(), i)) : typed(raw.trim(), 0);
}
function settingsOf(rows: Row[], before: Record<string, SettingValue> | undefined): [Record<string, SettingValue>, string] {
  const out: Record<string, SettingValue> = {};
  for (const row of rows) {
    const key = row.key.trim();
    if (!key) continue;
    if (key in out) return [out, `${key} is listed twice.`];
    out[key] = settingValue(key, row.value, before?.[key]);
  }
  return [out, ''];
}
const same = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
const sortKeys = (o: Record<string, unknown>) => Object.fromEntries(Object.entries(o).sort(([a], [b]) => a.localeCompare(b)));
const sizeOf = (size: string) => { const n = Number(size.trim().replace(',', '.')); return size.trim() && Number.isFinite(n) && n > 0 ? String(n) : null; };

function patchOf(f: SpoolFilament, d: Draft): { patch: SpoolFilamentPatch; problem: string } {
  const patch: SpoolFilamentPatch = {}, values: Record<string, FilamentValue | null> = {};
  for (const field of FIELDS) {
    const raw = d.values[field.key];
    let next: FilamentValue | null;
    if (Array.isArray(raw)) {
      const [lo, hi] = raw.map((t) => t.trim());
      if (!lo && !hi) next = null;
      else if (!lo || !hi || !Number.isFinite(Number(lo)) || !Number.isFinite(Number(hi))) return { patch, problem: `Enter both ends of ${field.label.toLowerCase()} as numbers.` };
      else next = [Number(lo), Number(hi)];
    } else {
      const t = raw.trim();
      if (t && !Number.isFinite(Number(t))) return { patch, problem: `${field.label} needs a number.` };
      next = t ? Number(t) : null;
    }
    if (!same(f.values?.[field.key], next)) values[field.key] = next;
  }
  if (Object.keys(values).length) patch.values = values;
  const [settings, twice] = settingsOf(d.settings, f.settings);
  if (twice) return { patch, problem: twice };
  if (!same(sortKeys(settings), sortKeys(f.settings ?? {}))) patch.settings = settings;
  const overrides: Record<string, Record<string, SettingValue>> = {};
  for (const n of d.nozzles) {
    const size = sizeOf(n.size);
    if (!size) { if (n.size.trim() || n.rows.some((r) => r.key.trim())) return { patch, problem: 'Each nozzle override needs a nozzle size, like 0.4.' }; continue; }
    if (size in overrides) return { patch, problem: `The ${size} mm nozzle is listed twice.` };
    const [rows, again] = settingsOf(n.rows, f.nozzle_overrides?.[n.size] ?? f.nozzle_overrides?.[size]);
    if (again) return { patch, problem: `${size} mm nozzle: ${again}` };
    overrides[size] = rows;
  }
  const original = Object.fromEntries(Object.entries(f.nozzle_overrides ?? {}).map(([k, v]) => [sizeOf(k) ?? k, sortKeys(v)]));
  if (!same(sortKeys(Object.fromEntries(Object.entries(overrides).map(([k, v]) => [k, sortKeys(v)]))), sortKeys(original))) patch.nozzle_overrides = overrides;
  if (d.profile.trim() !== (f.profile ?? '')) patch.profile = d.profile.trim();
  return { patch, problem: '' };
}

let filamentKeys: string[] | null = null;
const keysFor = (query: string) => {
  filamentKeys ??= Object.keys(OPTIONS).filter((k) => profileHolds('filament', k) && !isHidden(k)).sort();
  const q = query.trim().toLowerCase();
  return (q ? filamentKeys.filter((k) => k.includes(q) || OPTIONS[k]?.label?.toLowerCase().includes(q)) : filamentKeys).slice(0, 40);
};

function SettingRows({ label, rows, change }: { label: string; rows: Row[]; change(rows: Row[]): void }) {
  const [query, setQuery] = useState('');
  const edit = (id: number, patch: Partial<Row>) => change(rows.map((r) => r.id === id ? { ...r, ...patch } : r));
  return <div className="spf-table" role="group" aria-label={label}>
    {rows.map((r) => <div key={r.id} className="spf-row">
      <EditableDropdown className="text spf-key" aria-label="Setting" placeholder="Orca setting" value={r.key} spellCheck={false}
        options={keysFor(query).map((k) => ({ value: k, label: k }))} onInputValueChange={setQuery} onValueChange={(key) => { setQuery(''); edit(r.id, { key: key.trim() }); }}/>
      <input className="text spf-value" aria-label={`Value of ${r.key || 'setting'}`} placeholder="Value" value={r.value} spellCheck={false} onChange={(e) => edit(r.id, { value: e.target.value })}/>
      <button type="button" className="icon-btn" aria-label={`Remove ${r.key || 'setting'}`} onClick={() => change(rows.filter((x) => x.id !== r.id))}><Glyph name="trash"/></button>
      {OPTIONS[r.key]?.label && <span className="spf-hint">{OPTIONS[r.key].label}</span>}
    </div>)}
    <button type="button" className="btn-ghost spf-add" onClick={() => change([...rows, { id: ++ids, key: '', value: '' }])}><Glyph name="plus"/>Add setting</button>
  </div>;
}

function ProfilePick({ value, change }: { value: string; change(v: string): void }) {
  const read = useCatalogRead(listRead('filaments')), [query, setQuery] = useState(value);
  const options = useMemo(() => {
    const q = query.trim().toLowerCase(), entries = read.value?.entries ?? [];
    return (q && q !== value.toLowerCase() ? entries.filter((e) => `${e.id} ${e.brand ?? ''} ${e.type ?? ''}`.toLowerCase().includes(q)) : entries).slice(0, 50).map((e) => ({ value: e.id, label: e.id }));
  }, [read.value, query, value]);
  return <EditableDropdown className="text spf-profile" aria-label="Base profile" placeholder={read.value ? 'Pick a catalog filament' : 'Loading the catalog…'} value={value} spellCheck={false}
    options={options} onInputValueChange={setQuery} onValueChange={(v) => { setQuery(v); change(v.trim()); }}/>;
}

function FilamentForm({ filament, close, reload }: { filament: SpoolFilament; close(): void; reload(f: SpoolFilament): void }) {
  const [draft, setDraft] = useState(() => draftOf(filament)), [busy, setBusy] = useState(false), [error, setError] = useState(''), [note, setNote] = useState('');
  const library = useStore((s) => filament.library_filament ? s.records.filaments.find((f) => f.id === filament.library_filament && !f.archived)?.name : undefined);
  const { patch, problem } = patchOf(filament, draft), changed = Object.keys(patch).length > 0;
  const setValue = (key: string, v: string | [string, string]) => setDraft({ ...draft, values: { ...draft.values, [key]: v } });
  const save = async () => {
    if (!changed || problem) return;
    setBusy(true); setError('');
    try { await patchSpoolFilament(filament.id, patch); close(); } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  };
  const sync = async () => {
    setBusy(true); setError(''); setNote('');
    try { setNote(syncSummary(await syncSpoolman())); if (!changed) reload(await readSpoolFilament(filament.id)); } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  };
  const sub = [filament.vendor, filament.material, filament.diameter && `${filament.diameter} mm`, `${filament.spools} spool${filament.spools === 1 ? '' : 's'}`].filter(Boolean).join(SEP);
  return <>
    <ModalBody className="spf-body">
      <div className="spf-identity"><SpoolSwatch spool={filament}/><span><strong>{filament.name}</strong><span className="spf-sub">{sub}</span></span></div>
      <p className="spf-note">These values live in Spoolman and flow into {library ? <button type="button" className="link" onClick={() => { close(); openLibrary('filament', { name: filament.library_filament }); }}>{library}</button> : 'your library'} on every sync.</p>
      <div className="form-row"><span>Base profile</span><ProfilePick value={draft.profile} change={(profile) => setDraft({ ...draft, profile })}/></div>
      {GROUPS.map((g) => <section key={g.title} className="spf-group" aria-label={g.title}><h3 className="modal-group">{g.title}</h3>
        <div className="spf-grid">{g.fields.map((field) => {
          const v = draft.values[field.key];
          return <div key={field.key} className="spf-field" role="group" aria-label={field.label}><span className="spf-label">{field.label}</span>
            <span className="spool-amount">{Array.isArray(v) ? <>
              <input className="text num" type="number" inputMode="decimal" aria-label={`${field.label} from`} step={field.step ?? 1} value={v[0]} onChange={(e) => setValue(field.key, [e.target.value, v[1]])}/><span className="spool-unit">–</span>
              <input className="text num" type="number" inputMode="decimal" aria-label={`${field.label} to`} step={field.step ?? 1} value={v[1]} onChange={(e) => setValue(field.key, [v[0], e.target.value])}/>
            </> : <input className="text num" type="number" inputMode="decimal" aria-label={field.label} step={field.step ?? 1} placeholder="–" value={v} onChange={(e) => setValue(field.key, e.target.value)}/>}
              <span className="spool-unit">{field.unit}</span></span></div>;
        })}</div></section>)}
      <section className="spf-group" aria-label="Extra settings"><h3 className="modal-group">Extra settings</h3>
        <p className="spf-note">Any other OrcaSlicer filament setting, applied on top of the base profile.</p>
        <SettingRows label="Extra settings" rows={draft.settings} change={(settings) => setDraft({ ...draft, settings })}/></section>
      <section className="spf-group" aria-label="Nozzle overrides"><h3 className="modal-group">Nozzle overrides</h3>
        <p className="spf-note">Settings that only apply with one nozzle size.</p>
        {draft.nozzles.map((n) => <div key={n.id} className="spf-nozzle">
          <div className="spf-nozzle-head"><span className="spool-amount"><input className="text num" inputMode="decimal" aria-label="Nozzle size" placeholder="0.4" value={n.size}
            onChange={(e) => setDraft({ ...draft, nozzles: draft.nozzles.map((x) => x.id === n.id ? { ...x, size: e.target.value } : x) })}/><span className="spool-unit">mm nozzle</span></span>
            <button type="button" className="icon-btn" aria-label={`Remove ${n.size || 'nozzle'} override`} onClick={() => setDraft({ ...draft, nozzles: draft.nozzles.filter((x) => x.id !== n.id) })}><Glyph name="trash"/></button></div>
          <SettingRows label={`${n.size || 'Nozzle'} mm settings`} rows={n.rows} change={(rows) => setDraft({ ...draft, nozzles: draft.nozzles.map((x) => x.id === n.id ? { ...x, rows } : x) })}/>
        </div>)}
        <button type="button" className="btn-ghost spf-add" onClick={() => setDraft({ ...draft, nozzles: [...draft.nozzles, { id: ++ids, size: '', rows: [{ id: ++ids, key: '', value: '' }] }] })}><Glyph name="plus"/>Add nozzle size</button>
      </section>
      {(problem || error) && <p className="warning-text" role="alert">{problem || error}</p>}
      {note && <p className="spf-note" role="status">{note}</p>}
    </ModalBody>
    <ModalFooter lead={<button type="button" className="btn" disabled={busy} onClick={() => void sync()}>Sync now</button>}>
      <button type="button" className="btn" onClick={close}>Cancel</button>
      <button type="button" className="btn-primary" disabled={busy || !changed || !!problem} onClick={() => void save()}>{busy ? 'Saving…' : 'Save'}</button>
    </ModalFooter>
  </>;
}

export default function SpoolFilamentDialog({ id, close }: { id: number; close(): void }) {
  const [filament, setFilament] = useState<SpoolFilament | null>(null), [failed, setFailed] = useState(''), [version, setVersion] = useState(0);
  const known = spoolmanState().filaments?.find((f) => f.id === id)?.name;
  useEffect(() => {
    let live = true;
    readSpoolFilament(id).then((f) => { if (live) { setFilament(f); setVersion((v) => v + 1); } }, (e) => live && setFailed(errorText(e)));
    return () => { live = false; };
  }, [id]);
  const name = filament?.name ?? known, title = name ? `${name} in Spoolman` : 'Spoolman filament';
  return <Modal size="l" className="spf-dialog" label={title} onClose={close}>
    <ModalTitle title={title} onClose={close}/>
    {filament ? <FilamentForm key={`${filament.id}:${version}`} filament={filament} close={close} reload={(f) => { setFilament(f); setVersion((v) => v + 1); }}/>
      : <><ModalBody className="spf-body">{failed ? <p className="warning-text" role="alert">Couldn't load this filament from Spoolman: {failed}</p>
        : <div role="status" aria-busy="true" aria-label="Loading the filament…" className="spf-loading"><Skeleton width="50%" height={14}/><Skeleton width="80%" height={12}/><Skeleton width="70%" height={12}/></div>}</ModalBody>
        <ModalFooter><button type="button" className="btn" onClick={close}>Close</button></ModalFooter></>}
  </Modal>;
}
