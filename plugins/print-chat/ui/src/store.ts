import { reactive } from 'vue';
import { send, uid, waitFor } from './orca';
import type { AuthState, ChatSummary, Env, FromPlugin, Item, PrintablesState, ProjectRef, Settings, SetupState, Wait } from './protocol';
import { storageGet, storageSet } from './util';

export type Toast = { id: number; level: 'info' | 'error'; text: string };

export const store = reactive({
  ready: false,
  bridge: true,
  auth: { state: 'unknown' } as AuthState,
  setup: { state: 'idle' } as SetupState,
  env: { bash: true, server: true, version: '' } as Env,
  settings: { instructions: '', model: '', token: '', cleanup_days: 30 } as Settings,
  chats: [] as ChatSummary[],
  project: null as ProjectRef | null,
  printables: { connected: false } as PrintablesState,
  scope: (storageGet('print-chat:scope') === 'all' ? 'all' : 'project') as 'project' | 'all',
  current: '',
  items: [] as Item[],
  waits: [] as Wait[],
  loadingChat: false,
  toasts: [] as Toast[],
});

const LAST = 'print-chat:last';
let pendingOpen = '';
const pendingNew = new Set<string>();
let toastSeq = 0;

const sortChats = (list: ChatSummary[]) => [...list].sort((a, b) => b.updated - a.updated);

export function inScope(chat: ChatSummary) {
  return store.scope === 'all' || !store.project || chat.project?.id === store.project.id;
}

export function visibleChats() {
  return store.chats.filter(inScope);
}

export function setScope(scope: 'project' | 'all') {
  store.scope = scope;
  storageSet('print-chat:scope', scope);
  followScope();
}

function followScope() {
  const current = currentChat();
  if (current && inScope(current)) return;
  if (store.current && !current) return;
  const last = storageGet(LAST);
  const next = store.chats.find((c) => c.id === last && inScope(c)) ?? (store.project && store.scope === 'project' ? visibleChats()[0] : undefined);
  if (next) openChat(next.id);
  else if (store.current) clearCurrent();
}

export function currentChat() {
  return store.chats.find((c) => c.id === store.current);
}

export function isBusy(id = store.current) {
  return !!store.chats.find((c) => c.id === id)?.busy;
}

export function toast(level: Toast['level'], text: string) {
  const id = ++toastSeq;
  store.toasts.push({ id, level, text });
  setTimeout(() => dismissToast(id), level === 'error' ? 8000 : 5000);
}

export function dismissToast(id: number) {
  const i = store.toasts.findIndex((t) => t.id === id);
  if (i >= 0) store.toasts.splice(i, 1);
}

function upsertChat(chat: ChatSummary) {
  const i = store.chats.findIndex((c) => c.id === chat.id);
  if (i >= 0) store.chats[i] = { ...store.chats[i], ...chat };
  else store.chats.push(chat);
  store.chats = sortChats(store.chats);
}

function upsertItem(item: Item) {
  const i = store.items.findIndex((x) => x.id === item.id);
  if (i >= 0) store.items[i] = item;
  else store.items.push(item);
}

function select(chat: ChatSummary, items: Item[], waits: Wait[] = []) {
  upsertChat(chat);
  store.current = chat.id;
  store.items = items;
  store.waits = waits;
  store.loadingChat = false;
  storageSet(LAST, chat.id);
}

export function handle(m: FromPlugin) {
  switch (m.t) {
    case 'state': {
      store.auth = m.auth;
      store.setup = m.setup;
      store.env = m.env;
      store.settings = m.settings;
      store.chats = sortChats(m.chats);
      store.project = m.project;
      if (m.printables) store.printables = m.printables;
      store.ready = true;
      if (store.current && !store.chats.some((c) => c.id === store.current)) clearCurrent();
      const cur = currentChat();
      if (cur && inScope(cur)) openChat(cur.id);
      else followScope();
      break;
    }
    case 'project': {
      const changed = store.project?.id !== m.project?.id;
      store.project = m.project;
      if (changed) followScope();
      break;
    }
    case 'auth': store.auth = m.auth; break;
    case 'setup': store.setup = m.setup; break;
    case 'settings': store.settings = m.settings; break;
    case 'printables': store.printables = m.printables; break;
    case 'chats':
      store.chats = sortChats(m.chats);
      if (store.current && !store.chats.some((c) => c.id === store.current)) clearCurrent();
      break;
    case 'chat':
      if (m.req && pendingNew.has(m.req)) {
        pendingNew.delete(m.req);
        pendingOpen = '';
        select(m.chat, m.items, m.waits);
      } else if (pendingOpen === m.chat.id) {
        pendingOpen = '';
        select(m.chat, m.items, m.waits);
      } else upsertChat(m.chat);
      break;
    case 'item':
      if (m.chat === store.current) upsertItem(m.item);
      break;
    case 'waits':
      if (m.chat === store.current) store.waits = m.waits;
      break;
    case 'busy': {
      const c = store.chats.find((x) => x.id === m.chat);
      if (c) c.busy = m.busy;
      break;
    }
    case 'toast': toast(m.level, m.text); break;
  }
}

function clearCurrent() {
  store.current = '';
  store.items = [];
  store.waits = [];
  storageSet(LAST, null);
}

export function openChat(id: string) {
  if (!id) return;
  pendingOpen = id;
  store.loadingChat = true;
  if (store.current !== id) {
    store.items = [];
    store.waits = [];
  }
  store.current = id;
  send({ t: 'chat.open', chat: id });
}

export async function newChat(): Promise<string> {
  const req = uid();
  pendingNew.add(req);
  const p = waitFor((m) => (m.t === 'chat' && m.req === req ? m.chat.id : undefined), 20000);
  send({ t: 'chat.new', req });
  try {
    return await p;
  } catch (e) {
    pendingNew.delete(req);
    throw e;
  }
}

export async function ensureChat(): Promise<string> {
  return store.current || newChat();
}

export function deleteChat(id: string) {
  send({ t: 'chat.delete', chat: id });
  store.chats = store.chats.filter((c) => c.id !== id);
  if (store.current === id) clearCurrent();
}

export function bindChat(id: string, bind: boolean) {
  const c = store.chats.find((x) => x.id === id);
  if (c) c.project = bind ? store.project : null;
  send({ t: 'chat.project', chat: id, bind });
}

export function renameChat(id: string, title: string) {
  const c = store.chats.find((x) => x.id === id);
  if (c) c.title = title;
  send({ t: 'chat.rename', chat: id, title });
}

export function cancelWait(id: string) {
  if (!store.current) return;
  store.waits = store.waits.filter((w) => w.id !== id);
  send({ t: 'wait.cancel', chat: store.current, id });
}
