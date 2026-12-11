import { useState, type CSSProperties, type PointerEvent as ReactPointerEvent } from 'react';
import { createPortal } from 'react-dom';
import { useStore } from '../state/store';
import { Glyph } from '../components/Glyph';
import { InTopLayer, Modal, ModalBody, ModalFooter, ModalTitle } from '../components/Modal';
import { pageHtml, surfaceHtml, type MessageBox, type Surface } from './api';
import { PluginFrame } from './PluginFrame';
import { answer, cancelProgress, frameHandler, requestClose, usePlugins, type OpenSurface } from './state';
import './plugins.css';

type Side = 'left' | 'right' | 'bottom' | 'float';
const sideOf = (s: Surface): Side => s.dock === 'left' || s.dock === 'bottom' || s.dock === 'float' ? s.dock : 'right';
const floating = (s: Surface) => s.kind !== 'dock' || sideOf(s) === 'float';
const BAR = 36, EDGE = 8;
const clamp = (v: number, lo: number, hi: number) => Math.min(Math.max(v, lo), Math.max(lo, hi));

export function PluginPages() {
  const shown = useStore((s) => s.tab === 'plugin');
  const pages = usePlugins((s) => s.pages), opened = usePlugins((s) => s.opened), active = usePlugins((s) => s.active), reload = usePlugins((s) => s.reload);
  return <main className="plugin-pages" aria-label="Plugin page" hidden={!shown}>
    {opened.map((id) => {
      const page = pages.find((p) => p.id === id);
      return page && <section key={id} className="plugin-page" aria-label={page.name} hidden={id !== active}>
        <PluginFrame frameKey={`page:${id}`} path={pageHtml(id)} title={page.name} reload={reload} onEvent={frameHandler(page.plugin, { page: id })} />
      </section>;
    })}
  </main>;
}

function SurfaceBar({ surface, onPointerDown }: { surface: Surface; onPointerDown?(e: ReactPointerEvent<HTMLElement>): void }) {
  return <div className="plugin-surface-bar" onPointerDown={onPointerDown}>
    <strong>{surface.title}</strong>
    <button type="button" className="icon-btn" aria-label={`Close ${surface.title}`} onClick={() => requestClose(surface)}><Glyph name="close" size={14} /></button>
  </div>;
}

function SurfaceFrame({ surface }: { surface: Surface }) {
  return <PluginFrame frameKey={`surface:${surface.id}`} path={surfaceHtml(surface.id)} title={surface.title} onEvent={frameHandler(surface.plugin, { surface: surface.id })} />;
}

export function PluginDocks({ side }: { side: 'left' | 'right' | 'bottom' }) {
  const docks = usePlugins((s) => s.surfaces).filter((s) => s.kind === 'dock' && sideOf(s) === side);
  if (!docks.length) return null;
  const size = Math.max(...docks.map((s) => side === 'bottom' ? s.height : s.width));
  return <div className="plugin-docks" data-side={side} style={size > 0 ? { '--dock-size': `${size + (side === 'bottom' ? BAR : 0)}px` } as CSSProperties : undefined}>
    {docks.map((s) => <section key={s.id} className="plugin-dock" aria-label={s.title} hidden={!s.shown}>
      <SurfaceBar surface={s} />
      <SurfaceFrame surface={s} />
    </section>)}
  </div>;
}

function place(s: Surface, index: number) {
  const width = Math.min(s.width > 0 ? s.width : 640, innerWidth - 2 * EDGE), height = Math.min((s.height > 0 ? s.height : 480) + BAR, innerHeight - 2 * EDGE);
  const shift = s.modal ? 0 : (index % 6) * 24;
  return { width, height, left: Math.max(EDGE, (innerWidth - width) / 2 + shift), top: Math.max(EDGE, (innerHeight - height) / 2 + shift) };
}

function PluginWindow({ surface, index }: { surface: OpenSurface; index: number }) {
  const [box, setBox] = useState(() => place(surface, index));
  const drag = (e: ReactPointerEvent<HTMLElement>) => {
    if (e.button !== 0 || (e.target as Element).closest('button')) return;
    const bar = e.currentTarget, start = { x: e.clientX, y: e.clientY, left: box.left, top: box.top };
    bar.setPointerCapture(e.pointerId);
    const move = (m: PointerEvent) => setBox((b) => ({ ...b,
      left: clamp(start.left + m.clientX - start.x, 64 - b.width, innerWidth - 64), top: clamp(start.top + m.clientY - start.y, 0, innerHeight - BAR) }));
    const up = () => { bar.removeEventListener('pointermove', move); bar.removeEventListener('pointerup', up); bar.removeEventListener('pointercancel', up); };
    bar.addEventListener('pointermove', move);
    bar.addEventListener('pointerup', up);
    bar.addEventListener('pointercancel', up);
  };
  const win = <section className="plugin-window" role="dialog" aria-modal={surface.modal || undefined} aria-label={surface.title} hidden={!surface.shown}
    style={box} onKeyDown={(e) => e.stopPropagation()}>
    <SurfaceBar surface={surface} onPointerDown={drag} />
    <SurfaceFrame surface={surface} />
  </section>;
  return surface.modal ? <div className="plugin-window-backdrop" hidden={!surface.shown}>{win}</div> : win;
}

const LABELS: Record<string, string> = { ok: 'OK', cancel: 'Cancel', yes: 'Yes', no: 'No' };
const ICONS: Record<string, string> = { info: 'i', warning: '!', error: '×', question: '?' };

function MessageBoxDialog({ box }: { box: MessageBox }) {
  const plugin = usePlugins((s) => s.plugins.find((p) => p.key === box.plugin)?.name || box.plugin);
  const buttons = box.buttons.length ? box.buttons : ['ok'];
  const escape = ['cancel', 'no', 'ok'].find((b) => buttons.includes(b)) ?? 'ok';
  const primary = buttons.find((b) => b === 'ok' || b === 'yes') ?? buttons[0];
  const icon = ICONS[box.icon] ? box.icon : 'info', title = box.title || plugin;
  return <Modal size="s" alert label={title} onClose={() => answer(box, escape)}>
    <ModalTitle title={title} onClose={() => answer(box, escape)} />
    <ModalBody>
      <div className="plugin-message" data-icon={icon}><span className="plugin-message-icon" aria-hidden>{ICONS[icon]}</span><p>{box.text}</p></div>
    </ModalBody>
    <ModalFooter lead={plugin}>
      {buttons.map((b) => <button key={b} type="button" className={b === primary ? 'btn-primary' : 'btn'} onClick={() => answer(box, b)}>{LABELS[b] ?? b}</button>)}
    </ModalFooter>
  </Modal>;
}

function ProgressCards() {
  const list = usePlugins((s) => s.progress);
  if (!list.length) return null;
  return <InTopLayer><div className="plugin-progress-stack">
    {list.map((p) => {
      const max = p.maximum && p.maximum > 0 ? p.maximum : undefined;
      return <div key={p.id} className="plugin-progress" role="status" aria-label={p.title || 'Plugin progress'}>
        <strong>{p.title || 'Working…'}</strong>
        {p.message && <span>{p.message}</span>}
        <progress max={max} value={max ? clamp(p.value ?? 0, 0, max) : undefined} />
        {p.can_abort && <button type="button" className="btn" disabled={p.canceling} onClick={() => cancelProgress(p.id)}>{p.canceling ? 'Canceling…' : 'Cancel'}</button>}
      </div>;
    })}
  </div></InTopLayer>;
}

export default function PluginLayer() {
  const windows = usePlugins((s) => s.surfaces).filter(floating);
  const box = usePlugins((s) => s.dialogs[0]);
  return <>
    {createPortal(windows.map((s, i) => <PluginWindow key={s.id} surface={s} index={i} />), document.body)}
    {box && <MessageBoxDialog key={box.id} box={box} />}
    <ProgressCards />
  </>;
}
