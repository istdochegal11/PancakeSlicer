// Expands an OrcaSlicer filename_format template the way the engine's placeholder
// parser does for the expressions profiles use in file names, e.g. Snapmaker's
// "{input_filename_base}_{filament_type[initial_no_support_extruder]}_{int(total_weight*10) / 10.0}g_{print_time}".
// Supported: [key], {expression} with variables, indexes, numbers, strings, + - * / %,
// unary minus, parentheses and int/round/min/max. Anything else marks the name unknown.

type Value = { kind: 'int' | 'double'; v: number } | { kind: 'string'; v: string };
type Vars = Record<string, unknown>;

class Unknown extends Error {}

const listOf = (v: unknown): unknown[] =>
  Array.isArray(v) ? v : typeof v === 'string' && v.includes(';') ? v.split(';') : [v];

function valueOf(raw: unknown): Value {
  if (typeof raw === 'number') return { kind: Number.isInteger(raw) ? 'int' : 'double', v: raw };
  if (typeof raw === 'boolean') return { kind: 'int', v: raw ? 1 : 0 };
  if (typeof raw === 'string') {
    const t = raw.trim();
    if (/^-?\d+$/.test(t)) return { kind: 'int', v: Number(t) };
    if (/^-?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?$/i.test(t)) return { kind: 'double', v: Number(t) };
    return { kind: 'string', v: raw };
  }
  throw new Unknown();
}

// std::ostream << double: six significant digits, no trailing zeros.
const formatDouble = (v: number) => String(Number(v.toPrecision(6)));
export const valueText = (x: Value) => x.kind === 'double' ? formatDouble(x.v) : String(x.v);

function num(x: Value): number {
  if (x.kind === 'string') throw new Unknown();
  return x.v;
}

function arith(op: string, a: Value, b: Value): Value {
  if (op === '+' && (a.kind === 'string' || b.kind === 'string')) return { kind: 'string', v: valueText(a) + valueText(b) };
  const x = num(a), y = num(b), ints = a.kind === 'int' && b.kind === 'int';
  switch (op) {
    case '+': return { kind: ints ? 'int' : 'double', v: x + y };
    case '-': return { kind: ints ? 'int' : 'double', v: x - y };
    case '*': return { kind: ints ? 'int' : 'double', v: x * y };
    case '/': if (y === 0) throw new Unknown(); return ints ? { kind: 'int', v: Math.trunc(x / y) } : { kind: 'double', v: x / y };
    default: if (y === 0) throw new Unknown(); return { kind: ints ? 'int' : 'double', v: x % y };
  }
}

function evaluate(src: string, vars: Vars): Value {
  let i = 0;
  const space = () => { while (i < src.length && /\s/.test(src[i])) i++; };
  const eat = (c: string) => { space(); if (src[i] === c) { i++; return true; } return false; };
  const need = (c: string) => { if (!eat(c)) throw new Unknown(); };
  const lookup = (name: string, index?: Value): Value => {
    if (!(name in vars) || vars[name] === undefined || vars[name] === '') throw new Unknown();
    if (index === undefined) {
      const raw = vars[name];
      return valueOf(Array.isArray(raw) ? raw[0] : raw);
    }
    const list = listOf(vars[name]);
    return valueOf(list[Math.max(0, Math.min(Math.trunc(num(index)), list.length - 1))]);
  };
  const call = (name: string, args: Value[]): Value => {
    const [a, b] = args;
    switch (name) {
      case 'int': if (args.length !== 1) break; return { kind: 'int', v: Math.trunc(num(a)) };
      case 'round': if (args.length !== 1) break; return { kind: 'int', v: Math.sign(num(a)) * Math.round(Math.abs(num(a))) };
      case 'min': case 'max': {
        if (args.length !== 2) break;
        const pick = (name === 'min') === (num(a) <= num(b)) ? a : b;
        return a.kind === 'int' && b.kind === 'int' ? pick : { kind: 'double', v: num(pick) };
      }
    }
    throw new Unknown();
  };
  const primary = (): Value => {
    space();
    if (eat('(')) { const v = additive(); need(')'); return v; }
    if (src[i] === '"') {
      const end = src.indexOf('"', i + 1);
      if (end < 0) throw new Unknown();
      const s = src.slice(i + 1, end); i = end + 1;
      return { kind: 'string', v: s };
    }
    const number = /^(\d+\.\d*|\.\d+|\d+)(e[+-]?\d+)?/i.exec(src.slice(i));
    if (number) { i += number[0].length; return { kind: /[.e]/i.test(number[0]) ? 'double' : 'int', v: Number(number[0]) }; }
    const ident = /^[a-z_][a-z_0-9]*/i.exec(src.slice(i));
    if (!ident) throw new Unknown();
    i += ident[0].length;
    if (eat('(')) {
      const args: Value[] = [];
      if (!eat(')')) { do args.push(additive()); while (eat(',')); need(')'); }
      return call(ident[0], args);
    }
    if (eat('[')) { const index = additive(); need(']'); return lookup(ident[0], index); }
    return lookup(ident[0]);
  };
  const unary = (): Value => eat('-') ? arith('-', { kind: 'int', v: 0 }, unary()) : (eat('+'), primary());
  const multiplicative = (): Value => {
    let v = unary();
    for (;;) { space(); const op = src[i]; if (op !== '*' && op !== '/' && op !== '%') return v; i++; v = arith(op, v, unary()); }
  };
  const additive = (): Value => {
    let v = multiplicative();
    for (;;) { space(); const op = src[i]; if (op !== '+' && op !== '-') return v; i++; v = arith(op, v, multiplicative()); }
  };
  const v = additive();
  space();
  if (i !== src.length) throw new Unknown();
  return v;
}

/** Expands template; returns null when a placeholder can't be expanded. */
export function expandFilename(template: string, vars: Vars): string | null {
  try {
    return template.replace(/\{([^{}]*)\}|\[([a-z_][a-z_0-9]*)\]/gi, (_, expr: string | undefined, legacy: string | undefined) =>
      valueText(legacy !== undefined ? evaluate(legacy, vars) : evaluate(expr!, vars)));
  } catch (e) {
    if (e instanceof Unknown) return null;
    throw e;
  }
}
