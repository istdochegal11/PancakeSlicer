import { useMemo, useState } from 'react';
import { Dropdown } from '../components/Dropdown';
import { toast } from '../state/store';
import type { PrinterSlots, SlotReport } from '../printers/slots';
import { applyPrinterSpools, assignSpool, errorText, useSpoolmanOn, useSpools } from './api';
import { grams, stockText, swatchStyle } from './format';
import './spoolman.css';

export function SpoolSwatch({ spool, className = 'spool-swatch' }: { spool: { color?: string; colors?: string[] }; className?: string }) {
  const style = swatchStyle(spool);
  return <span className={`${className}${style ? '' : ' is-empty'}`} style={style} aria-hidden/>;
}

export const isHeadSlot = (slot: string) => /^head\d+$/.test(slot);
export const slotKeyOf = (swap: string | undefined, tray: string | undefined, i: number) => swap === 'toolheads' ? `head${i}` : tray;

export function spoolLeft(r: Pick<SlotReport, 'remaining' | 'remaining_g'> | undefined): string {
  if (!r) return '';
  const pct = r.remaining != null && r.remaining >= 0 ? `${Math.min(100, r.remaining)}%` : '';
  return r.remaining_g != null ? `${grams(r.remaining_g)}${pct ? ` (${pct})` : ''}` : pct;
}

export function SlotSpool({ printer, slot, where, report, disabled, onSlots }: { printer: string; slot: string; where: string; report?: SlotReport; disabled?: boolean; onSlots?(slots: PrinterSlots): void }) {
  const on = useSpoolmanOn(), spools = useSpools(), [busy, setBusy] = useState(false);
  const current = report?.spool_id ?? 0;
  const options = useMemo(() => {
    const list = (spools ?? []).filter((s) => !s.archived || s.id === current)
      .sort((a, b) => Number(b.id === current) - Number(a.id === current) || Number(!!a.slot) - Number(!!b.slot) || a.name.localeCompare(b.name) || a.id - b.id);
    const rows = list.map((s) => ({ value: String(s.id), short: s.name, search: `${s.id} ${s.name} ${s.vendor ?? ''} ${s.material ?? ''}`,
      label: <span className="slot-spool-pick"><SpoolSwatch spool={s}/><span>{s.name}</span><span className="slot-spool-sub">{[stockText(s), s.slot && !(s.slot.printer === printer && s.slot.slot === slot) ? `in ${s.slot.label}` : ''].filter(Boolean).join(', ')}</span></span> }));
    if (current && !list.some((s) => s.id === current)) rows.unshift({ value: String(current), short: report?.spool_name ?? `Spool ${current}`, search: report?.spool_name ?? '', label: <span>{report?.spool_name ?? `Spool ${current}`}</span> });
    return [{ value: '0', label: 'No spool', short: 'No spool', search: 'none' }, ...rows];
  }, [spools, current, report?.spool_name, printer, slot]);
  if (!on) return null;
  const left = spoolLeft(report);
  const pick = (v: string) => {
    if (Number(v) === current) return;
    setBusy(true);
    assignSpool(printer, slot, Number(v)).then((r) => onSlots?.(r), (e) => toast('failed', { action: 'Choosing the spool', message: errorText(e) })).finally(() => setBusy(false));
  };
  return <span className="slot-spool">
    <Dropdown className="combo" aria-label={`Spool in ${where}`} value={String(current)} disabled={disabled || busy || !spools} placeholder={spools ? 'No spool' : 'Loading spools…'} options={options} onValueChange={pick}/>
    {current > 0 && left && <span className="slot-spool-left" data-tone={report?.low ? 'low' : undefined}>{left}</span>}
  </span>;
}

export function useApplySpools(printer: string | undefined, onSlots?: (slots: PrinterSlots) => void) {
  const [busy, setBusy] = useState(false);
  const run = () => {
    if (!printer) return;
    setBusy(true);
    applyPrinterSpools(printer).then((r) => onSlots?.(r), (e) => toast('failed', { action: 'Using the printer\'s filaments', message: errorText(e) })).finally(() => setBusy(false));
  };
  return { busy, run };
}
