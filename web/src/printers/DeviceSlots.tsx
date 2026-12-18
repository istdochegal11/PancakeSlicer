import { useMemo } from 'react';
import { Dropdown } from '../components/Dropdown';
import { FilamentColourMenu } from '../profiles/FilamentColourMenu';
import { toast, useStore } from '../state/store';
import { editSetup, setUnits, setupOf } from './device-slots';
import { feedOf, slotLabels, unitsOf } from './feeds';
import { NozzleSize } from '../profiles/NozzleSize';
import { ExtruderRows } from '../profiles/ExtruderRows';
import { useAskedValues } from '../profiles/view';
import { usePrinterSlots, type PrinterSlots, type SlotReport } from './slots';
import { connectionOf } from './connections';
import { useSpoolmanOn } from '../spoolman/api';
import { isHeadSlot, SlotSpool, useApplySpools } from '../spoolman/SlotSpool';
import '../spoolman/spoolman.css';

const edit = (...args: Parameters<typeof editSetup>) => { editSetup(...args).catch((e: Error) => toast('deviceslots_failed', { detail: e.message })); };

export function NozzleBar({ printer }: { printer: string }) {
  useAskedValues({ type: 'machine', id: printer });
  return <div className="device-nozzles"><NozzleSize printerId={printer}/><ExtruderRows printerId={printer}/></div>;
}

function SlotLive({ printer, slot, where, report, set }: { printer: string; slot: string; where: string; report?: SlotReport; set(slots: PrinterSlots): void }) {
  const colour = report?.tray.type && /^#[\da-f]{6}/i.test(report.tray.colour) ? report.tray.colour.slice(0, 7) : undefined;
  return <span className="device-slot-live">
    <span className="device-slot-report" title={report?.tray.name || undefined}>{colour && <span className="device-bar-chip" style={{ backgroundColor: colour }} aria-hidden="true"/>}{report?.tray.type ? [report.tray.type, report.tray.name].filter(Boolean).join(' ') : 'Empty'}</span>
    <SlotSpool printer={printer} slot={slot} where={where} report={report} onSlots={set}/>
  </span>;
}

export function SlotsCard({ printer, live }: { printer: string; live: boolean }) {
  const setup = useStore((s) => setupOf(s, printer)), library = useStore((s) => s.records.filaments);
  const filaments = useMemo(() => library.filter((f) => !f.archived).map((f) => ({ value: f.id, label: f.name })).sort((a, b) => a.label.localeCompare(b.label)), [library]);
  const heads = useStore((s) => connectionOf(s.printerConnections, printer)?.kind === 'moonraker') && setup?.swap === 'toolheads';
  const read = usePrinterSlots(heads ? printer : undefined), reports = read.slots, spoolman = useSpoolmanOn();
  const headed = heads && !!reports?.slots.some((r) => isHeadSlot(r.slot)), apply = useApplySpools(printer, read.set);
  if (!setup) return null;
  const model = setup.model, feed = feedOf(model), labels = slotLabels(setup, model, setup.slots.length);
  const units = feed ? unitsOf(feed, setup).length : 0;
  return <section className="device-card device-slot-map"><div className="device-slots-head"><h2>Slots</h2>
    {headed && spoolman && <button type="button" className="btn" disabled={apply.busy || !reports?.online} onClick={apply.run}>Use printer's filaments</button>}<NozzleBar printer={printer}/></div>
    <div className="device-slot-grid" data-live={headed || undefined}>
    {feed && live && <span className="device-slots-units"><span>{feed.unit}</span><span>{units ? `${units} attached` : 'None'}</span></span>}
    {feed && !live && <label className="device-slots-units"><span>{feed.unit}</span>
      <Dropdown className="combo" aria-label={`${feed.unit} units`} value={String(units)} onValueChange={(v) => setUnits(printer, Array.from({ length: Number(v) }, () => ({ nozzle: 0 })), feed.unit).catch((e: Error) => toast('deviceslots_failed_2', { detail: e.message }))}
        options={Array.from({ length: feed.maxUnits + 1 }, (_, n) => ({ value: String(n), label: n === 0 ? 'None' : feed.maxUnits === 1 ? 'Attached' : `${n} attached` }))}/></label>}
    {setup.slots.map((slot, i) => <div key={slot.id} className="device-slot-row">
      {labels[i].group && labels[i].group !== labels[i - 1]?.group && <div className="device-slot-group">{labels[i].group}</div>}
      <span className="device-slot-label"><FilamentColourMenu printer={printer} slot={i}/></span>
      <Dropdown className="combo" aria-label={`${labels[i].label} filament`} value={slot.filament} placeholder="Pick a filament…"
        options={[{ value: '', label: 'Pick a filament…' }, ...filaments]}
        onValueChange={(v) => edit(printer, (x) => ({ ...x, slots: x.slots.map((s) => s.id === slot.id ? { ...s, filament: v } : s) }))}/>
      {headed && <SlotLive printer={printer} slot={`head${i}`} where={labels[i].label} report={reports?.slots.find((r) => r.slot === `head${i}`)} set={read.set}/>}
    </div>)}
    </div>
  </section>;
}
