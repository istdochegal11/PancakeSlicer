import type { CSSProperties } from 'react';
import { SEP } from '../separator';
import type { Spool } from './api';

const HEX = /^#[\da-f]{6}$/i;
export const grams = (n: number | undefined | null) => n == null ? '–' : `${Math.round(n)} g`;
export const percentOf = (s: Pick<Spool, 'remaining_pct' | 'remaining_g' | 'initial_g'>) =>
  s.remaining_pct ?? (s.remaining_g != null && s.initial_g ? Math.round(100 * s.remaining_g / s.initial_g) : undefined);
export const stockText = (s: Pick<Spool, 'remaining_pct' | 'remaining_g' | 'initial_g'>) => {
  const pct = percentOf(s);
  return s.remaining_g == null ? pct == null ? 'Unknown' : `${pct}%` : `${grams(s.remaining_g)}${pct == null ? '' : ` (${pct}%)`}`;
};
export const spoolColours = (s: { color?: string; colors?: string[] }) => (s.colors?.length ? s.colors : s.color ? [s.color] : []).map((c) => c.startsWith('#') ? c : `#${c}`).filter((c) => HEX.test(c));
export function swatchStyle(s: { color?: string; colors?: string[] }): CSSProperties | undefined {
  const list = spoolColours(s);
  if (list.length < 2) return list[0] ? { background: list[0] } : undefined;
  return { background: `linear-gradient(135deg, ${list.map((c, i) => `${c} ${100 * i / list.length}% ${100 * (i + 1) / list.length}%`).join(', ')})` };
}
export const spoolSub = (s: Pick<Spool, 'vendor' | 'material'>) => [s.vendor, s.material].filter(Boolean).join(SEP);
export const spoolLabel = (s: Pick<Spool, 'id' | 'name'>) => `#${s.id} ${s.name}`;

const RELATIVE = new Intl.RelativeTimeFormat('en', { numeric: 'auto' });
export function ago(iso: string | undefined): string {
  if (!iso) return '';
  const at = new Date(iso).getTime();
  if (!Number.isFinite(at)) return '';
  const days = Math.round((at - Date.now()) / 86_400_000);
  if (Math.abs(days) < 1) return 'today';
  if (Math.abs(days) < 45) return RELATIVE.format(days, 'day');
  if (Math.abs(days) < 540) return RELATIVE.format(Math.round(days / 30), 'month');
  return RELATIVE.format(Math.round(days / 365), 'year');
}
