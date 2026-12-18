import { Suspense, useEffect, useMemo, useState, type CSSProperties, type ReactNode } from 'react';
import { Check } from '../components/Check';
import { Dropdown } from '../components/Dropdown';
import { Choice } from '../components/kit';
import { Skeleton } from '../components/Skeleton';
import { preloadable } from '../preloadable';
import { SEP } from '../separator';
import { setState, useStore } from '../state/store';
import { assignSpool, errorText, measureSpool, patchSpool, readAllPrinterSlots, recordUse, reloadSpools, syncSpoolman, useSpoolman, useSpools, type Spool } from './api';
import { ago, grams, percentOf, spoolSub, stockText } from './format';
import { SpoolSwatch } from './SlotSpool';
import { syncSummary } from './SpoolmanPreferences';
import type { PrinterSlots } from '../printers/slots';
import './spoolman.css';

const SpoolFilamentDialog = preloadable(() => import('./SpoolFilamentDialog'), { idle: false });
type Mode = 'weigh' | 'set' | 'use';
const MODES: { id: Mode; label: string }[] = [{ id: 'weigh', label: 'Weigh' }, { id: 'set', label: 'Set left' }, { id: 'use', label: 'Used' }];
const usePrinterNames = () => {
  const printers = useStore((s) => s.records.printers);
  return useMemo(() => new Map(printers.map((p) => [p.id, p.name])), [printers]);
};

export function SpoolmanOff() {
  const status = useSpoolman((s) => s.status), unsupported = useSpoolman((s) => s.unsupported), failed = useSpoolman((s) => s.statusError);
  const text = unsupported ? 'This PancakeSlicer service doesn\'t support Spoolman yet.'
    : !status ? failed ? `Couldn't check Spoolman: ${failed}` : 'Checking Spoolman…'
    : status.configured ? `Spoolman isn't reachable right now${status.error ? `: ${status.error}` : '.'}` : 'Connect Spoolman to keep track of your spools here.';
  return <div className="spools-off" role="status"><p>{text}</p>{!unsupported && status && <button type="button" className="btn" onClick={() => setState({ appDialog: 'preferences' })}>Spoolman settings</button>}</div>;
}

function Gauge({ spool }: { spool: Spool }) {
  const pct = percentOf(spool);
  return <span className="spool-gauge" aria-hidden><span style={{ width: `${Math.max(0, Math.min(100, pct ?? 0))}%` } as CSSProperties}/></span>;
}

function SlotChoice({ spool, names, slots, busy, assign }: { spool: Spool; names: Map<string, string>; slots: Record<string, PrinterSlots> | null; busy: boolean; assign(printer: string, slot: string, id: number): void }) {
  const current = spool.slot ? `${spool.slot.printer}\n${spool.slot.slot}` : '';
  const options = [{ value: '', label: 'Not in a printer' }, ...Object.entries(slots ?? {}).filter(([printer]) => names.has(printer)).flatMap(([printer, report]) => report.slots.map((r) => ({
    value: `${printer}\n${r.slot}`, label: `${names.get(printer)}${SEP}${r.label}`, sub: r.spool_name && r.spool_id !== spool.id ? r.spool_name : undefined,
  }))), ...(spool.slot && !slots?.[spool.slot.printer]?.slots.some((r) => r.slot === spool.slot!.slot) ? [{ value: current, label: `${names.get(spool.slot.printer) ?? spool.slot.printer}${SEP}${spool.slot.label}` }] : [])];
  return <Dropdown className="combo" aria-label="Printer slot" value={current} disabled={busy || !slots} placeholder={slots ? 'Not in a printer' : 'Loading…'} options={options}
    onValueChange={(v) => { if (v === current) return; if (!v && spool.slot) assign(spool.slot.printer, spool.slot.slot, 0); else if (v) { const [printer, slot] = v.split('\n'); assign(printer, slot, spool.id); } }}/>;
}

function SpoolDetail({ spool, names, locations, edit }: { spool: Spool; names: Map<string, string>; locations: string[]; edit(filament: number): void }) {
  const [mode, setMode] = useState<Mode>('weigh'), [amount, setAmount] = useState(''), [busy, setBusy] = useState(false), [error, setError] = useState('');
  const [location, setLocation] = useState(spool.location ?? ''), [comment, setComment] = useState(spool.comment ?? '');
  const [slots, setSlots] = useState<Record<string, PrinterSlots> | null>(null);
  useEffect(() => setLocation(spool.location ?? ''), [spool.location]);
  useEffect(() => setComment(spool.comment ?? ''), [spool.comment]);
  useEffect(() => { let live = true; readAllPrinterSlots().then((r) => live && setSlots(r), () => live && setSlots({})); return () => { live = false; }; }, [spool.slot?.printer, spool.slot?.slot]);
  const run = async (work: () => Promise<unknown>) => {
    setBusy(true); setError('');
    try { await work(); return true; } catch (e) { setError(errorText(e)); return false; } finally { setBusy(false); }
  };
  const n = Number(amount), valid = amount.trim() !== '' && Number.isFinite(n) && (mode === 'use' ? n !== 0 : n >= 0);
  const apply = () => valid && void run(() => mode === 'weigh' ? measureSpool(spool.id, n) : mode === 'set' ? patchSpool(spool.id, { remaining_g: n }) : recordUse(spool.id, n)).then((ok) => ok && setAmount(''));
  const hint = mode === 'weigh' ? `Put the spool on a scale and enter the total${spool.spool_weight_g != null ? `; the empty spool weighs ${grams(spool.spool_weight_g)}` : ''}.`
    : mode === 'set' ? 'How much filament is left on the spool.' : 'Filament used outside PancakeSlicer, like a failed print or a test.';
  const id = `spool-${spool.id}`;
  return <div className="spool-detail" id={`${id}-detail`}>
    <div className="spool-adjust" role="group" aria-label="Update filament left">
      <Choice label="Update by" value={mode} options={MODES} onChange={(m) => { setMode(m); setAmount(''); }} disabled={busy}/>
      <span className="spool-amount"><input className="text num" type="number" inputMode="decimal" aria-label={mode === 'weigh' ? 'Total weight' : mode === 'set' ? 'Filament left' : 'Filament used'} min={mode === 'use' ? undefined : 0} step={1} value={amount} disabled={busy}
        onChange={(e) => setAmount(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); apply(); } }}/><span className="spool-unit">g</span></span>
      <button type="button" className="btn primary" disabled={busy || !valid} onClick={apply}>{mode === 'weigh' ? 'Save weight' : mode === 'set' ? 'Save' : 'Book'}</button>
      <p className="spool-hint">{hint}</p>
    </div>
    <div className="spool-fields">
      <label className="spool-field"><span>Location</span><input className="text" list={`${id}-locations`} value={location} disabled={busy} onChange={(e) => setLocation(e.target.value)}
        onBlur={() => location.trim() !== (spool.location ?? '') && void run(() => patchSpool(spool.id, { location: location.trim() }))} onKeyDown={(e) => e.key === 'Enter' && (e.target as HTMLInputElement).blur()}/>
        <datalist id={`${id}-locations`}>{locations.map((l) => <option key={l} value={l}/>)}</datalist></label>
      <div className="spool-field"><span>Printer slot</span><SlotChoice spool={spool} names={names} slots={slots} busy={busy} assign={(printer, slot, to) => void run(() => assignSpool(printer, slot, to))}/></div>
      <label className="spool-field spool-comment"><span>Comment</span><textarea className="text" rows={2} value={comment} disabled={busy} onChange={(e) => setComment(e.target.value)}
        onBlur={() => comment !== (spool.comment ?? '') && void run(() => patchSpool(spool.id, { comment }))}/></label>
    </div>
    <dl className="spool-facts">
      {spool.initial_g != null && <><dt>Full</dt><dd>{grams(spool.initial_g)}</dd></>}
      <dt>Used</dt><dd>{grams(spool.used_g)}</dd>
      {spool.lot_nr && <><dt>Lot</dt><dd>{spool.lot_nr}</dd></>}
      {spool.first_used && <><dt>First used</dt><dd>{ago(spool.first_used)}</dd></>}
      {spool.last_used && <><dt>Last used</dt><dd>{ago(spool.last_used)}</dd></>}
      {spool.price != null && <><dt>Price</dt><dd>{spool.price.toFixed(2)}</dd></>}
    </dl>
    <div className="spool-buttons">
      <button type="button" className="btn" disabled={busy} onClick={() => void run(() => patchSpool(spool.id, { dried: 'now' }))}>Dried now</button>
      <button type="button" className="btn" disabled={busy} onClick={() => edit(spool.filament_id)}>Filament settings</button>
      <button type="button" className="btn" disabled={busy} onClick={() => void run(() => patchSpool(spool.id, { archived: !spool.archived }))}>{spool.archived ? 'Unarchive' : 'Archive'}</button>
    </div>
    {error && <p className="warning-text" role="alert">{error}</p>}
  </div>;
}

function SpoolRow({ spool, names, open, toggle, children }: { spool: Spool; names: Map<string, string>; open: boolean; toggle(): void; children?: ReactNode }) {
  const where = spool.slot ? `${names.get(spool.slot.printer) ?? spool.slot.printer} ${spool.slot.label}` : spool.location;
  const sub = [`#${spool.id}`, spoolSub(spool)].filter(Boolean).join(SEP);
  return <li className="spool" data-low={spool.low || undefined} data-archived={spool.archived || undefined} data-open={open || undefined}>
    <button type="button" className="spool-head" aria-expanded={open} aria-controls={open ? `spool-${spool.id}-detail` : undefined} onClick={toggle}>
      <SpoolSwatch spool={spool}/>
      <span className="spool-main"><strong className="spool-name">{spool.name}</strong><span className="spool-sub">{sub}</span></span>
      <span className="spool-stock"><span className="spool-left">{stockText(spool)}{spool.low && <span className="spool-tag" data-tone="low">Low</span>}{spool.archived && <span className="spool-tag">Archived</span>}</span><Gauge spool={spool}/></span>
      <span className="spool-where">{where && <span className={spool.slot ? 'spool-in' : undefined}>{where}</span>}{spool.dried && <span>Dried {ago(spool.dried)}</span>}</span>
    </button>
    {children}
  </li>;
}

export function SpoolsView({ focus }: { focus?: number }) {
  const on = useSpoolman((s) => !!s.status?.connected), spools = useSpools(), failed = useSpoolman((s) => s.spoolsError);
  const names = usePrinterNames();
  const [query, setQuery] = useState(''), [materials, setMaterials] = useState<string[]>([]), [places, setPlaces] = useState<string[]>([]);
  const [low, setLow] = useState(false), [archived, setArchived] = useState(false), [open, setOpen] = useState<number | null>(focus ?? null);
  const [editing, setEditing] = useState<number | null>(null), [syncing, setSyncing] = useState(false), [note, setNote] = useState('');
  useEffect(() => { if (focus != null) setOpen(focus); }, [focus]);
  const all = spools ?? [];
  const facets = useMemo(() => {
    const unique = (values: (string | undefined)[]) => [...new Set(values.filter((v): v is string => !!v))].sort((a, b) => a.localeCompare(b));
    return { materials: unique(all.map((s) => s.material)), locations: unique(all.map((s) => s.location)) };
  }, [all]);
  const q = query.trim().toLocaleLowerCase();
  const shown = useMemo(() => all.filter((s) => (archived || !s.archived) && (!low || s.low)
    && (!materials.length || materials.includes(s.material ?? '')) && (!places.length || places.includes(s.location ?? ''))
    && (!q || [`#${s.id}`, s.name, s.vendor, s.material, s.location, s.comment, s.lot_nr, s.slot?.label].some((t) => t?.toLocaleLowerCase().includes(q))))
    .sort((a, b) => Number(a.archived) - Number(b.archived) || Number(!a.slot) - Number(!b.slot) || a.name.localeCompare(b.name) || a.id - b.id), [all, archived, low, materials, places, q]);
  const sync = async () => {
    setSyncing(true); setNote('');
    try { setNote(syncSummary(await syncSpoolman())); await reloadSpools(); } catch (e) { setNote(`Couldn't sync: ${errorText(e)}`); } finally { setSyncing(false); }
  };
  if (!on) return <section className="spools" aria-label="Spools"><SpoolmanOff/></section>;
  const filtered = !!(q || materials.length || places.length || low);
  return <section className="spools" aria-label="Spools">
    <div className="spools-tools">
      <input className="text spools-search" type="search" aria-label="Search spools" placeholder="Search" value={query} onChange={(e) => setQuery(e.target.value)}/>
      {facets.materials.length > 1 && <Dropdown multiple className="combo spools-filter" aria-label="Material" placeholder="Material" value={materials} options={facets.materials.map((m) => ({ value: m, label: m }))} onValueChange={setMaterials}/>}
      {facets.locations.length > 1 && <Dropdown multiple className="combo spools-filter" aria-label="Location" placeholder="Location" value={places} options={facets.locations.map((m) => ({ value: m, label: m }))} onValueChange={setPlaces}/>}
      <label className="modal-check spools-check"><Check checked={low} onCheckedChange={setLow}/>Low stock</label>
      <label className="modal-check spools-check"><Check checked={archived} onCheckedChange={setArchived}/>Archived</label>
      <span className="spools-count">{spools ? `${shown.length} spool${shown.length === 1 ? '' : 's'}` : ''}</span>
      <button type="button" className="btn" disabled={syncing} onClick={() => void sync()}>{syncing ? 'Syncing…' : 'Sync now'}</button>
    </div>
    {note && <p className="spools-note" role="status">{note}</p>}
    {failed && <p className="warning-text spools-note" role="alert">Couldn't load spools: {failed}</p>}
    <ul className="spools-list" aria-busy={!spools}>
      {!spools ? [0, 1, 2, 3].map((i) => <li key={i} className="spool"><span className="spool-head"><Skeleton width={28} height={28}/><span className="spool-main"><Skeleton width={`${60 - i * 8}%`} height={12}/><Skeleton width="30%" height={10}/></span></span></li>)
        : shown.map((s) => <SpoolRow key={s.id} spool={s} names={names} open={open === s.id} toggle={() => setOpen(open === s.id ? null : s.id)}>
          {open === s.id && <SpoolDetail spool={s} names={names} locations={facets.locations} edit={setEditing}/>}</SpoolRow>)}
    </ul>
    {spools && !shown.length && <div className="spools-empty"><span>{filtered ? 'No spools match' : archived ? 'No spools in Spoolman yet' : 'No active spools'}</span>
      {filtered && <button type="button" className="btn-ghost" onClick={() => { setQuery(''); setMaterials([]); setPlaces([]); setLow(false); }}>Clear filters</button>}</div>}
    {editing != null && <Suspense fallback={null}><SpoolFilamentDialog id={editing} close={() => setEditing(null)}/></Suspense>}
  </section>;
}
