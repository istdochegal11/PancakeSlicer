import { useEffect, useState } from 'react';
import { errorText, readFilamentCheck, useSpoolman, useSpoolmanOn, type CheckSlot, type FilamentCheck } from './api';
import { grams } from './format';
import './spoolman.css';

export interface SpoolCheckLines { short: string[]; tight: string[]; ok: string; error: string }
const NONE: SpoolCheckLines = { short: [], tight: [], ok: '', error: '' };

const where = (row: CheckSlot) => `Filament ${row.filament + 1} → ${row.label || row.slot}`;
function linesOf(check: FilamentCheck): SpoolCheckLines {
  const short = check.slots.filter((r) => r.status === 'short').map((r) => r.spool
    ? `${where(r)}: needs ${grams(r.needed_g)}, but ${r.spool.name} only has ${grams(r.spool.remaining_g)} left.`
    : `${where(r)}: needs ${grams(r.needed_g)}, more than its spool has left.`);
  const tight = check.slots.filter((r) => r.status === 'tight').map((r) => r.spool
    ? `${where(r)}: needs ${grams(r.needed_g)} of the ${grams(r.spool.remaining_g)} left on ${r.spool.name}, inside the ${check.margin_pct}% safety margin.`
    : `${where(r)}: needs ${grams(r.needed_g)}, inside the ${check.margin_pct}% safety margin.`);
  const counted = check.slots.filter((r) => r.status === 'ok');
  const total = counted.reduce((n, r) => n + r.needed_g, 0);
  return { short, tight, error: '', ok: !short.length && !tight.length && counted.length ? `The spools have enough filament for this print (${grams(total)}).` : '' };
}

export function useSpoolCheck(job: string | undefined, printer: string, map: [number, number][] | null, wait: boolean): SpoolCheckLines {
  const on = useSpoolmanOn(), revision = useSpoolman((s) => s.revision);
  const [lines, setLines] = useState<{ base: string; value: SpoolCheckLines }>({ base: '', value: NONE });
  const base = on && job && !wait ? JSON.stringify([job, printer, map]) : '';
  useEffect(() => {
    if (!base || !job) return;
    const abort = new AbortController();
    const timer = setTimeout(() => readFilamentCheck(job, printer, map, abort.signal).then((check) => setLines({ base, value: linesOf(check) }),
      (e: unknown) => { if (!abort.signal.aborted) setLines({ base, value: (e as { status?: number })?.status === 404 ? NONE : { ...NONE, error: `Couldn't check the spools: ${errorText(e)}` } }); }), 250);
    return () => { clearTimeout(timer); abort.abort(); };
  }, [base, revision]); // eslint-disable-line react-hooks/exhaustive-deps
  return base && lines.base === base ? lines.value : NONE;
}

export function SpoolCheckNotes({ lines }: { lines: SpoolCheckLines }) {
  return <>
    {lines.short.map((line) => <div key={line} className="warning-text" role="alert">{line}</div>)}
    {lines.tight.map((line) => <p key={line} className="send-note send-spool-text" data-tone="tight">{line}</p>)}
    {lines.ok && <p className="send-note send-spool-text">{lines.ok}</p>}
    {lines.error && <p className="send-note send-spool-text">{lines.error}</p>}
  </>;
}
