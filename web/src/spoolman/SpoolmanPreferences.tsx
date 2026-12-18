import { useEffect, useState } from 'react';
import { Dropdown } from '../components/Dropdown';
import { InfoTip } from '../components/InfoTip';
import { Skeleton } from '../components/Skeleton';
import { errorText, loadStatus, saveSpoolman, syncSpoolman, useSpoolman, type BookUsage, type SpoolmanSettings } from './api';
import './spoolman.css';

export function Amount({ label, value, unit, min = 0, max, step = 1, disabled, commit }: { label: string; value: number | undefined; unit: string; min?: number; max?: number; step?: number; disabled?: boolean; commit(value: number): void }) {
  const [draft, setDraft] = useState(value == null ? '' : String(value));
  useEffect(() => setDraft(value == null ? '' : String(value)), [value]);
  const done = () => {
    const n = Number(draft);
    if (draft.trim() === '' || !Number.isFinite(n) || n < min || (max != null && n > max)) { setDraft(value == null ? '' : String(value)); return; }
    if (n !== value) commit(n);
  };
  return <span className="spool-amount"><input className="text num" type="number" inputMode="decimal" aria-label={label} min={min} max={max} step={step} disabled={disabled} value={draft}
    onChange={(e) => setDraft(e.target.value)} onBlur={done} onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); done(); } }}/><span className="spool-unit">{unit}</span></span>;
}

export function syncSummary(r: { filaments: unknown[]; errors: string[] }) {
  const n = r.filaments.length;
  return `Synced ${n} filament${n === 1 ? '' : 's'} with your library.${r.errors.length ? ` ${r.errors.join(' ')}` : ''}`;
}

export default function SpoolmanPreferences() {
  const status = useSpoolman((s) => s.status), unsupported = useSpoolman((s) => s.unsupported), failed = useSpoolman((s) => s.statusError);
  const manual = status?.source === 'config' ? status.url ?? '' : '', found = status?.source?.startsWith('printer') ? status.source.slice(8) : undefined;
  const [url, setUrl] = useState(manual), [busy, setBusy] = useState(false), [error, setError] = useState(''), [note, setNote] = useState('');
  useEffect(() => { void loadStatus(); }, []);
  useEffect(() => setUrl(manual), [manual]);
  const run = async (work: () => Promise<unknown>) => {
    setBusy(true); setError(''); setNote('');
    try { await work(); } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  };
  const save = (patch: SpoolmanSettings) => void run(() => saveSpoolman(patch));
  const commitUrl = () => { const next = url.trim(); if (next !== manual) save({ url: next }); };
  if (unsupported) return <p className="opt-note">This PancakeSlicer service doesn't support Spoolman yet.</p>;
  if (!status) return failed ? <p className="warning-text" role="alert">Couldn't check Spoolman: {failed}</p>
    : <div className="form-row" role="status" aria-label="Checking Spoolman…"><span>Status</span><Skeleton width={160} height={12}/></div>;
  const tone = status.connected ? 'online' : status.configured ? 'error' : 'offline';
  const line = status.connected ? `Connected${status.version ? ` to Spoolman ${status.version}` : ''}` : status.configured ? 'Not connected' : 'Not set up';
  return <>
    <div className="form-row spoolman-status-row"><span>Status</span><span className="spoolman-status"><span className="status-text" data-tone={tone}>{line}</span>
      {status.connected && <button type="button" className="btn" disabled={busy} onClick={() => void run(async () => setNote(syncSummary(await syncSpoolman())))}>Sync now</button>}</span></div>
    {!status.connected && <p className="opt-note">{status.error || 'Enter your Spoolman server\'s address, or connect a Klipper printer that uses Spoolman and PancakeSlicer finds it for you.'}</p>}
    <label className="form-row"><span>Server address</span>
      <input className="text" type="url" inputMode="url" spellCheck={false} placeholder="Find it through my printer" value={url} disabled={busy}
        onChange={(e) => setUrl(e.target.value)} onBlur={commitUrl} onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); commitUrl(); } }}/></label>
    {found != null && status.url && <p className="opt-note">Found {status.url} through {found || 'your printer'}.</p>}
    <label className="form-row"><span>Low stock below</span><Amount label="Low stock below" unit="g" value={status.low_stock_g} max={10000} disabled={busy} commit={(v) => save({ low_stock_g: Math.round(v) })}/></label>
    <div className="form-row"><span>Safety margin<InfoTip label="Safety margin">{'Extra filament a print should have on the spool before PancakeSlicer calls it enough.'}</InfoTip></span>
      <Amount label="Safety margin" unit="%" value={status.margin_pct} max={100} disabled={busy} commit={(v) => save({ margin_pct: Math.round(v) })}/></div>
    <div className="form-row"><span>Book filament use<InfoTip label="Book filament use">{'Automatically books the filament each print uses on its spool. Printers that report usage to Spoolman themselves are skipped.'}</InfoTip></span>
      <Dropdown className="combo" aria-label="Book filament use" value={status.book_usage} disabled={busy} options={[{ value: 'auto', label: 'Automatically' }, { value: 'off', label: 'Off' }]}
        onValueChange={(v) => v !== status.book_usage && save({ book_usage: v as BookUsage })}/></div>
    {note && <p className="opt-note" role="status">{note}</p>}
    {error && <p className="warning-text" role="alert">{error}</p>}
  </>;
}
