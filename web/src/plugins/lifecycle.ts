import { openWithUnsaved, project } from '../flow/project';
import { versionShown } from '../flow/version-view';
import { listedPlates } from '../plater/plates';
import { findProfile } from '../profiles/identity';
import { documentGeneration, onLeaveDocument, subscribeHistory } from '../state/history';
import { getState, subscribeStore, type PlateObject, type State } from '../state/store';
import * as api from './api';
import { pluginEvent, setContextFlusher } from './state';

const stem = (name: string) => name.replace(/\.(stl|obj|3mf|drc|step|stp)$/i, '');
export function projectInfo(s = getState()): api.ProjectInfo {
  const c = project.get().context;
  return { id: c.savedAt ? c.id : '', name: stem(s.projectName ?? ''), dirty: openWithUnsaved(c.id) };
}
const projectContext = () => { const { id, name } = projectInfo(); return { id, name }; };

// starts at the clock so a reloaded tab never repeats a revision the host has already cached a model for
let rev = Date.now(), revKey: unknown[] = [];
function revision(s: State) {
  const key = [documentGeneration(), s.objects, s.projectPlates, s.plateIndex, s.printer, s.process, s.records, s.dirty, s.filamentEdits,
    s.projectPresets, s.projectSlotValues, s.projectSlots, s.projectMaterials, s.projectName];
  if (key.length !== revKey.length || key.some((v, i) => v !== revKey[i])) { rev++; revKey = key; }
  return rev;
}

let reported = '', contextTimer = 0, posted: Promise<void> = Promise.resolve();
function postContext(force: boolean) {
  const s = getState();
  const body = { printer: findProfile(s, 'machine', s.printer)?.id ?? s.printer, process: findProfile(s, 'process', s.process)?.id ?? s.process,
    plate: Math.max(0, s.plateIndex - 1), project: projectInfo(s), rev: revision(s) };
  const key = JSON.stringify(body);
  if (!force && key === reported) return posted;
  reported = key;
  posted = api.reportContext(body).then(() => {}, () => { reported = ''; });
  return posted;
}
export function reportContext(force = false) {
  clearTimeout(contextTimer);
  contextTimer = window.setTimeout(() => void postContext(force), force ? 0 : 400);
}
// A plugin handling ObjectAdded may call orca.host.model() at once, so lifecycle events wait for the context
// (and its revision) to reach the server instead of the 400 ms debounce.
function flushContext() {
  clearTimeout(contextTimer);
  return postContext(false);
}

interface Seen { o: PlateObject; index: number; pose: string; spec: string }
const instanceIds = (o: PlateObject) => o.instances.map((i) => i.id).join();
const pose = (o: PlateObject) => JSON.stringify([o.rotX, o.rotY, o.scale, o.instances.map((i) => [i.x, i.y, i.z ?? 0, i.rotZ]), o.volumes?.map((v) => v.matrix)]);
const spec = (o: PlateObject) => JSON.stringify([o.extruder, o.settings, instanceIds(o), o.instances.map((i) => i.printable !== false),
  o.volumes?.map((v) => [v.id, v.name, v.type, v.extruder, v.settings]), o.ranges?.map((r) => [r.z, r.layer_height, r.settings])]);

let seen = new Map<number, Seen>(), plate = 1, doc = -1, owner = '', switching = false;
function suspend() {
  switching = true;
  queueMicrotask(() => { if (switching) { switching = false; baseline(); } });
}
let last: Pick<State, 'objects' | 'projectPlates' | 'plateIndex' | 'printer' | 'process' | 'records' | 'projectName'> = getState();
const moved = new Map<number, number>();

function collect(s: State) {
  const next = new Map<number, Seen>();
  listedPlates(s).flatMap((p) => p.objects).forEach((o, index) => {
    const was = seen.get(o.id);
    next.set(o.id, was?.o === o ? { ...was, index } : { o, index, pose: pose(o), spec: spec(o) });
  });
  return next;
}

function baseline(s = getState()) {
  for (const t of moved.values()) clearTimeout(t);
  moved.clear();
  seen = collect(s);
  plate = s.plateIndex; doc = documentGeneration(); owner = project.get().context.id; last = s;
}

const objectContext = (x: Seen) => ({ name: x.o.name, index: x.index, id: String(x.o.id) });
function transformed(id: number) {
  clearTimeout(moved.get(id));
  moved.set(id, window.setTimeout(() => {
    moved.delete(id);
    const x = seen.get(id);
    if (x) pluginEvent('ObjectTransformed', objectContext(x));
  }, 500));
}

function diff(s: State) {
  const before = seen, after = collect(s);
  seen = after;
  for (const [id, x] of before) if (!after.has(id)) { clearTimeout(moved.get(id)); moved.delete(id); pluginEvent('ObjectDeleted', objectContext(x)); }
  for (const [id, x] of after) {
    const was = before.get(id);
    if (!was) { pluginEvent('ObjectAdded', objectContext(x)); continue; }
    if (was.o === x.o) continue;
    if (was.o.name !== x.o.name) pluginEvent('ObjectRenamed', { ...objectContext(x), previous_name: was.o.name });
    if (was.spec !== x.spec || was.o.geometry !== x.o.geometry) pluginEvent('ObjectChanged', objectContext(x));
    if (was.pose !== x.pose && instanceIds(was.o) === instanceIds(x.o)) transformed(id);
  }
}

function observe() {
  const s = getState();
  const before = rev;
  if (revision(s) !== before) reportContext();
  if (switching) return;
  if (doc !== documentGeneration()) return baseline(s);
  if (s.objects !== last.objects || s.projectPlates !== last.projectPlates) diff(s);
  if (s.plateIndex !== plate) {
    plate = s.plateIndex;
    pluginEvent('PlateSelected', { index: s.plateIndex - 1, name: listedPlates(s).find((p) => p.index === s.plateIndex)?.name ?? '' });
  }
  last = s;
}

let started = false, dirty = false;
export function startLifecycle() {
  if (started) return;
  started = true;
  setContextFlusher(flushContext);
  baseline();
  dirty = projectInfo().dirty;
  reportContext(true);
  subscribeStore(observe);
  subscribeHistory(() => { if (documentGeneration() !== doc) { switching = false; baseline(); } });
  onLeaveDocument(() => {
    suspend();
    const s = getState(), untouched = !project.get().context.savedAt && !s.objects.length && !s.projectPlates.some((p) => p.objects.length);
    if (!versionShown() && !untouched) pluginEvent('ProjectClosed', projectContext());
  });
  project.subscribe(({ value, context }) => {
    if (context.id !== owner && !switching) { if (value === 'deleted') suspend(); else baseline(); }
    reportContext();
    const info = projectInfo();
    if (info.dirty === dirty) return;
    dirty = info.dirty;
    pluginEvent('ProjectDirtyChanged', { id: info.id, name: info.name, dirty: info.dirty });
  });
}
