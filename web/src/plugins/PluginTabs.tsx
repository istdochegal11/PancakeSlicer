import { useEffect, useLayoutEffect, useState } from 'react';
import { useTier } from '../breakpoints';
import { Caret } from '../components/Caret';
import { MenuButton, type MenuEntry } from '../components/Menu';
import { setState, useStore } from '../state/store';
import { pageIcon, type Page } from './api';
import { openPluginPage, usePlugins } from './state';
import './plugins.css';

const VISIBLE = 5;

function PageIcon({ page }: { page: Page }) {
  const [broken, setBroken] = useState(false);
  return page.has_icon && !broken ? <img className="plugin-tab-icon" src={pageIcon(page.id)} width={16} height={16} alt="" draggable={false} onError={() => setBroken(true)} /> : null;
}

const pageItems = (pages: Page[], current: string | null): MenuEntry[] =>
  pages.map((p) => ({ label: p.name, icon: <PageIcon page={p} />, role: 'menuitemradio' as const, checked: p.id === current, action: () => openPluginPage(p.id) }));

export function usePluginMenu(): MenuEntry[] {
  const enabled = usePlugins((s) => s.enabled), pages = usePlugins((s) => s.pages), active = usePlugins((s) => s.active);
  const current = useStore((s) => s.tab === 'plugin') ? active : null;
  const phone = useTier() === 'phone';
  if (!enabled) return [];
  return [...(phone && pages.length ? [{ label: 'Plugin pages', sub: pageItems(pages, current) }] : []), { label: 'Plugins…', action: () => setState({ appDialog: 'plugins' }) }];
}

function useFit(pages: Page[]) {
  const [width, setWidth] = useState(innerWidth);
  useEffect(() => { const resize = () => setWidth(innerWidth); window.addEventListener('resize', resize); return () => window.removeEventListener('resize', resize); }, []);
  const [fit, setFit] = useState({ pages, width, n: VISIBLE });
  const n = fit.pages === pages && fit.width === width ? fit.n : VISIBLE;
  useLayoutEffect(() => {
    const bar = document.querySelector<HTMLElement>('.compact-topbar'), title = bar?.querySelector<HTMLElement>('.title-zone');
    if (n > 0 && bar && (bar.scrollWidth > bar.clientWidth + 1 || !!title && title.clientWidth < 96)) setFit({ pages, width, n: n - 1 });
  });
  return n;
}

export function PluginTabs() {
  const enabled = usePlugins((s) => s.enabled), pages = usePlugins((s) => s.pages), active = usePlugins((s) => s.active);
  const current = useStore((s) => s.tab === 'plugin') ? active : null;
  const phone = useTier() === 'phone', limit = useFit(pages);
  if (!enabled || !pages.length || phone) return null;
  const inline = pages.slice(0, limit), rest = pages.slice(limit), picked = rest.find((p) => p.id === current);
  return <>
    {inline.map((p) => <button key={p.id} type="button" aria-label={p.name} aria-pressed={current === p.id} className="view-tab plugin-tab" onClick={() => openPluginPage(p.id)}>
      <PageIcon page={p} /><span>{p.name}</span>
    </button>)}
    {rest.length > 0 && <MenuButton className={`view-tab plugin-tab${picked ? ' on' : ''}`} label={limit ? 'More plugin pages' : 'Plugin pages'}
      items={pageItems(rest, current)}>
      {picked && <PageIcon page={picked} />}<span>{picked?.name ?? (limit ? 'More' : 'Plugins')}</span><Caret />
    </MenuButton>}
  </>;
}
