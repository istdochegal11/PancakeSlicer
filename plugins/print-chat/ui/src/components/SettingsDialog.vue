<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue';
import { request } from '../orca';
import { store, toast } from '../store';
import type { Settings } from '../protocol';
import Icon from './Icon.vue';
import PrintablesConnect from './PrintablesConnect.vue';

const emit = defineEmits<{ close: [] }>();
const PRESETS = ['', 'sonnet', 'opus', 'haiku'];
const form = reactive<Settings>({ ...store.settings });
const custom = ref(!PRESETS.includes(form.model));
const saving = ref(false);
const modelChoice = computed({
  get: () => (custom.value ? '__custom' : form.model),
  set: (v: string) => {
    if (v === '__custom') { custom.value = true; return; }
    custom.value = false;
    form.model = v;
  },
});

onMounted(() => {
  void request({ t: 'settings.get' }, (m) => (m.t === 'settings' ? m.settings : undefined), 10000).then((s) => {
    Object.assign(form, s);
    custom.value = !PRESETS.includes(s.model);
  }).catch(() => {});
  window.addEventListener('keydown', key);
});
onBeforeUnmount(() => window.removeEventListener('keydown', key));
function key(e: KeyboardEvent) { if (e.key === 'Escape') emit('close'); }

async function save() {
  saving.value = true;
  const settings: Settings = { ...form, cleanup_days: Number.isFinite(Number(form.cleanup_days)) && String(form.cleanup_days) !== '' ? Math.max(0, Math.round(Number(form.cleanup_days))) : 30, model: form.model.trim() };
  try {
    const p = request({ t: 'settings.save', settings }, (m) => (m.t === 'settings' ? m.settings : undefined), 10000);
    store.settings = await p;
    emit('close');
  } catch (e) {
    toast('error', `Speichern fehlgeschlagen: ${e instanceof Error ? e.message : String(e)}`);
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <Teleport to="body">
    <div class="overlay" @mousedown.self="emit('close')">
      <form class="dialog card" role="dialog" aria-label="Einstellungen" @submit.prevent="save">
        <header>
          <h2>Einstellungen</h2>
          <button type="button" class="icon" aria-label="Schließen" @click="emit('close')"><Icon name="x" /></button>
        </header>
        <label class="field">
          <span>Eigene Anweisungen</span>
          <textarea v-model="form.instructions" rows="9" spellcheck="false" placeholder="z. B. U1: T0–T2 haben 0.4er Düsen, T3 die 0.2er …" />
          <small class="muted">Wird an den System-Prompt angehängt und gilt ab der nächsten Nachricht.</small>
        </label>
        <div class="two">
          <label class="field">
            <span>Modell</span>
            <select v-model="modelChoice">
              <option value="">Standard</option>
              <option value="sonnet">Sonnet</option>
              <option value="opus">Opus</option>
              <option value="haiku">Haiku</option>
              <option value="__custom">Andere…</option>
            </select>
            <input v-if="custom" v-model="form.model" type="text" placeholder="Modell-ID" spellcheck="false">
          </label>
          <label class="field">
            <span>Chats löschen nach (Tagen, 0 = nie)</span>
            <input v-model.number="form.cleanup_days" type="number" min="0" step="1">
          </label>
        </div>
        <label class="field">
          <span>PancakeSlicer-Token (optional)</span>
          <input v-model="form.token" type="password" autocomplete="off" spellcheck="false">
          <small class="muted">Nur nötig, wenn der Server Zugriffstokens verlangt (Scopes read, slice, print).</small>
        </label>
        <PrintablesConnect />
        <footer>
          <button type="button" @click="emit('close')">Abbrechen</button>
          <button type="submit" class="primary" :disabled="saving">{{ saving ? 'Speichere…' : 'Speichern' }}</button>
        </footer>
      </form>
    </div>
  </Teleport>
</template>

<style scoped>
.overlay { position: fixed; inset: 0; z-index: 80; background: rgba(0, 0, 0, 0.4); display: flex; align-items: center; justify-content: center; padding: 16px; }
.dialog { width: min(620px, 100%); max-height: 100%; overflow: auto; padding: 18px; display: flex; flex-direction: column; gap: 14px; }
header { display: flex; align-items: center; justify-content: space-between; }
h2 { margin: 0; font-size: 16px; }
.field { display: flex; flex-direction: column; gap: 5px; }
.field > span { font-weight: 600; font-size: 13px; }
textarea { resize: vertical; font-family: var(--mono); font-size: 12.5px; }
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
@media (max-width: 560px) { .two { grid-template-columns: 1fr; } }
footer { display: flex; justify-content: flex-end; gap: 8px; }
</style>
