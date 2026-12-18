import { useEffect, useLayoutEffect, useState, type ReactNode } from 'react';
import { useTier } from '../breakpoints';
import { Caret } from '../components/Caret';
import { Glyph } from '../components/Glyph';
import { MenuButton, type MenuEntry } from '../components/Menu';
import { setState, useStore } from '../state/store';
import { pageIcon, type Page } from './api';
import { openPluginPage, runPluginScript, usePlugins } from './state';
import './plugins.css';

const VISIBLE = 5;

function PageIcon({ page, fallback = null }: { page: Page; fallback?: ReactNode }) {
  const [broken, setBroken] = useState(false);
  return page.has_icon && !broken ? <img className="plugin-tab-icon" src={pageIcon(page.id)} width={16} height={16} alt="" draggable={false} onError={() => setBroken(true)} /> : fallback;
}

const pageItems = (pages: Page[], current: string | null): MenuEntry[] =>
  pages.map((p) => ({ label: p.name, icon: <PageIcon key={p.id} page={p} />, role: 'menuitemradio' as const, checked: p.id === current, action: () => openPluginPage(p.id) }));

export function usePluginMenu(): MenuEntry[] {
  const enabled = usePlugins((s) => s.enabled), pages = usePlugins((s) => s.pages), active = usePlugins((s) => s.active), plugins = usePlugins((s) => s.plugins);
  const current = useStore((s) => s.tab === 'plugin') ? active : null;
  const phone = useTier() === 'phone';
  if (!enabled) return [];
  const scripts: MenuEntry[] = plugins.filter((p) => p.status === 'Activated').flatMap((p) => p.capabilities.filter((c) => c.type === 'Script' && c.enabled)
    .map((c) => ({ label: c.name, action: () => void runPluginScript(p.key, c.name) })));
  return [...(phone && pages.length ? [{ label: 'Plugin pages', sub: pageItems(pages, current) }] : []),
    ...(scripts.length ? [{ label: 'Plugin scripts', sub: scripts }] : []), { label: 'Plugins…', action: () => setState({ appDialog: 'plugins' }) }];
}

function useFit(pages: Page[]) {
  const [epoch, setEpoch] = useState(0);
  useEffect(() => {
    const bar = document.querySelector<HTMLElement>('.compact-topbar');
    if (!bar) return;
    const observer = new ResizeObserver(() => setEpoch((n) => n + 1));
    for (const el of [bar, ...bar.querySelectorAll<HTMLElement>('.topbar-project-context, .tabbar-actions')]) observer.observe(el);
    return () => observer.disconnect();
  }, []);
  const [fit, setFit] = useState({ pages, epoch, n: VISIBLE });
  const n = fit.pages === pages && fit.epoch === epoch ? fit.n : VISIBLE;
  useLayoutEffect(() => {
    const bar = document.querySelector<HTMLElement>('.compact-topbar'), title = bar?.querySelector<HTMLElement>('.title-zone');
    const squeezed = !!title && getComputedStyle(title).flexGrow !== '0' && title.clientWidth < 96;
    if (n > 0 && bar && (bar.scrollWidth > bar.clientWidth + 1 || squeezed)) setFit({ pages, epoch, n: n - 1 });
  });
  return n;
}

export function PluginTabs() {
  const enabled = usePlugins((s) => s.enabled), pages = usePlugins((s) => s.pages), active = usePlugins((s) => s.active);
  const current = useStore((s) => s.tab === 'plugin') ? active : null;
  const phone = useTier() === 'phone', limit = useFit(pages);
  if (!enabled || !pages.length) return null;
  if (phone && pages.length === 1) {
    const only = pages[0];
    return <button type="button" aria-label={only.name} aria-pressed={current === only.id} className="view-tab plugin-tab plugin-tab-compact" onClick={() => openPluginPage(only.id)}>
      <PageIcon key={only.id} page={only} fallback={<Glyph name="plugins"/>}/>
    </button>;
  }
  if (phone) {
    const picked = pages.find((p) => p.id === current);
    return <MenuButton className={`view-tab plugin-tab plugin-tab-compact${picked ? ' on' : ''}`} label={picked ? `Plugin pages: ${picked.name}` : 'Plugin pages'} items={pageItems(pages, current)}>
      {picked ? <PageIcon key={picked.id} page={picked} fallback={<Glyph name="plugins"/>}/> : <Glyph name="plugins"/>}<Caret/>
    </MenuButton>;
  }
  const inline = pages.slice(0, limit), rest = pages.slice(limit), picked = rest.find((p) => p.id === current);
  return <>
    {inline.map((p) => <button key={p.id} type="button" aria-label={p.name} aria-pressed={current === p.id} className="view-tab plugin-tab" onClick={() => openPluginPage(p.id)}>
      <PageIcon key={p.id} page={p} /><span>{p.name}</span>
    </button>)}
    {rest.length > 0 && <MenuButton className={`view-tab plugin-tab${picked ? ' on' : ''}`} label={limit ? 'More plugin pages' : 'Plugin pages'}
      items={pageItems(rest, current)}>
      {picked && <PageIcon key={picked.id} page={picked} />}<span>{picked?.name ?? (limit ? 'More' : 'Plugins')}</span><Caret />
    </MenuButton>}
  </>;
}
