<script setup lang="ts">
import { computed, nextTick, ref } from 'vue';
import type { ChatSummary } from '../protocol';
import { bindChat, deleteChat, newChat, openChat, renameChat, setScope, store, toast, visibleChats } from '../store';
import { now, relativeTime } from '../util';
import Icon from './Icon.vue';

defineProps<{ open: boolean }>();
const emit = defineEmits<{ close: [] }>();
const editing = ref('');
const draft = ref('');
const confirming = ref('');
const input = ref<HTMLInputElement[] | null>(null);
const chats = computed(() => visibleChats());
const filtered = computed(() => !!store.project && store.scope === 'project');
const bound = (c: ChatSummary) => !!store.project && c.project?.id === store.project.id;
const otherProject = (c: ChatSummary) => !!c.project && !bound(c);

async function create() {
  try { await newChat(); emit('close'); } catch (e) { toast('error', `Neuer Chat fehlgeschlagen: ${e instanceof Error ? e.message : String(e)}`); }
}
function pick(id: string) {
  if (editing.value === id) return;
  openChat(id);
  emit('close');
}
async function edit(id: string, title: string) {
  editing.value = id;
  draft.value = title;
  await nextTick();
  input.value?.[0]?.select();
}
function commit() {
  const id = editing.value;
  const title = draft.value.trim();
  editing.value = '';
  if (id && title) renameChat(id, title);
}
function remove(id: string) {
  confirming.value = '';
  deleteChat(id);
}
</script>

<template>
  <div v-if="open" class="scrim" @click="emit('close')" />
  <aside class="sidebar" :class="{ open }">
    <div class="head">
      <button class="primary new" @click="create"><Icon name="plus" />Neuer Chat</button>
      <div v-if="store.project" class="scope" role="tablist" aria-label="Chats anzeigen">
        <button role="tab" :aria-selected="store.scope === 'project'" :class="{ on: store.scope === 'project' }" :title="store.project.name" @click="setScope('project')">
          <Icon name="folder" :size="14" /><span class="ellipsis">{{ store.project.name }}</span>
        </button>
        <button role="tab" :aria-selected="store.scope === 'all'" :class="{ on: store.scope === 'all' }" @click="setScope('all')">Alle</button>
      </div>
      <p v-else class="muted small hint">Kein gespeichertes Projekt geöffnet: neue Chats gehören zu keinem Projekt.</p>
    </div>
    <nav class="list" aria-label="Chats">
      <p v-if="!chats.length" class="muted small empty">{{ filtered ? 'Noch keine Chats in diesem Projekt.' : 'Noch keine Chats.' }}</p>
      <div v-for="c in chats" :key="c.id" class="row" :class="{ active: c.id === store.current }" @click="pick(c.id)">
        <template v-if="editing === c.id">
          <input ref="input" v-model="draft" type="text" class="rename" aria-label="Titel" @click.stop @keydown.enter.prevent="commit" @keydown.esc.prevent="editing = ''" @blur="commit">
        </template>
        <template v-else-if="confirming === c.id">
          <span class="grow small">Chat löschen?</span>
          <button class="ghost small danger" @click.stop="remove(c.id)">Löschen</button>
          <button class="ghost small" @click.stop="confirming = ''">Nein</button>
        </template>
        <template v-else>
          <span v-if="c.busy" class="dot" title="Claude arbeitet" />
          <span class="grow text">
            <span class="title">{{ c.title || 'Neuer Chat' }}</span>
            <span class="muted small meta">
              <span>{{ relativeTime(c.updated, now) }}</span>
              <span v-if="!filtered && c.project" class="tag" :class="{ other: otherProject(c) }" :title="`Projekt: ${c.project.name}`"><Icon name="folder" :size="11" /><span class="ellipsis">{{ c.project.name }}</span></span>
            </span>
          </span>
          <span class="actions">
            <button v-if="bound(c)" class="icon" aria-label="Vom Projekt lösen" title="Vom Projekt lösen" @click.stop="bindChat(c.id, false)"><Icon name="unlink" :size="14" /></button>
            <button v-else-if="store.project" class="icon" :aria-label="`Mit ${store.project.name} verknüpfen`" :title="`Mit ${store.project.name} verknüpfen`" @click.stop="bindChat(c.id, true)"><Icon name="link" :size="14" /></button>
            <button class="icon" aria-label="Umbenennen" @click.stop="edit(c.id, c.title)"><Icon name="pencil" :size="14" /></button>
            <button class="icon" aria-label="Löschen" @click.stop="confirming = c.id"><Icon name="trash" :size="14" /></button>
          </span>
        </template>
      </div>
    </nav>
    <div class="foot muted small">Druck-Chat<span v-if="store.env.version"> · v{{ store.env.version }}</span></div>
  </aside>
</template>

<style scoped>
.sidebar { width: 260px; flex: none; border-right: 1px solid var(--border); display: flex; flex-direction: column; background: var(--surface); height: 100%; }
.head { padding: 10px; }
.new { width: 100%; justify-content: center; }
.scope { display: flex; gap: 2px; margin-top: 8px; padding: 2px; border-radius: 8px; background: var(--surface-2); }
.scope button { flex: 1; min-width: 0; display: flex; align-items: center; justify-content: center; gap: 5px; padding: 5px 8px; border: 0; border-radius: 6px; background: transparent; color: var(--muted); font-size: 12px; cursor: pointer; }
.scope button:first-child { flex: 2; }
.scope button.on { background: var(--bg); color: var(--fg); box-shadow: 0 1px 2px rgba(0, 0, 0, 0.12); }
.hint { margin: 8px 2px 0; }
.ellipsis { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
.meta { display: flex; gap: 6px; align-items: center; min-width: 0; }
.tag { display: inline-flex; align-items: center; gap: 3px; min-width: 0; max-width: 60%; color: var(--accent); }
.tag.other { color: var(--muted); }
.list { flex: 1; overflow-y: auto; padding: 0 6px 8px; display: flex; flex-direction: column; gap: 2px; }
.empty { padding: 8px 10px; }
.row { display: flex; align-items: center; gap: 8px; padding: 7px 8px 7px 10px; border-radius: 8px; cursor: pointer; min-height: 44px; }
.row:hover { background: var(--surface-2); }
.row.active { background: var(--accent-soft); }
.grow { flex: 1; min-width: 0; }
.text { display: flex; flex-direction: column; }
.title { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.actions { display: none; gap: 2px; }
.row:hover .actions, .row.active .actions { display: flex; }
.actions button { padding: 4px; }
.dot { width: 8px; height: 8px; border-radius: 50%; background: var(--accent); flex: none; animation: pulse 1.2s ease-in-out infinite; }
@keyframes pulse { 50% { opacity: 0.35; } }
.rename { padding: 4px 8px; }
.foot { padding: 8px 12px; border-top: 1px solid var(--border); }
.scrim { display: none; }
@media (max-width: 720px) {
  .sidebar { position: absolute; z-index: 30; left: 0; top: 0; bottom: 0; transform: translateX(-100%); transition: transform 0.18s ease; box-shadow: 0 0 24px rgba(0, 0, 0, 0.2); background: var(--bg); }
  .sidebar.open { transform: none; }
  .scrim { display: block; position: absolute; inset: 0; z-index: 25; background: rgba(0, 0, 0, 0.3); }
  .actions { display: flex; }
}
</style>
