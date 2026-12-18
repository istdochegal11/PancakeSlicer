<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { send } from '../orca';
import { store } from '../store';
import Icon from './Icon.vue';
import Spinner from './Spinner.vue';

const code = ref('');
const state = computed(() => store.printables);

onMounted(() => send({ t: 'printables.status' }));
watch(() => state.value.url, () => { code.value = ''; });

const submit = () => {
  const c = code.value.trim();
  if (c && !state.value.busy) send({ t: 'printables.code', code: c });
};
const selectAll = (e: Event) => (e.target as HTMLInputElement).select();
</script>

<template>
  <section class="field printables">
    <span>Printables</span>
    <template v-if="state.connected">
      <div class="row">
        <Icon name="check" />
        <span class="grow">Verbunden{{ state.user ? ` als ${state.user}` : '' }}. Der Agent kann Modelle von Printables herunterladen.</span>
        <button type="button" @click="send({ t: 'printables.logout' })"><Icon name="logout" />Trennen</button>
      </div>
    </template>
    <template v-else-if="state.url">
      <ol class="steps">
        <li>
          <p>Öffne die Prusa-Anmeldung und wähle dein Konto. Prusa zeigt dabei „PrusaSlicer“ an, das ist richtig so.</p>
          <a class="open" :href="state.url" target="_blank" rel="noopener noreferrer"><Icon name="globe" />Anmeldung öffnen</a>
          <input type="text" readonly :value="state.url" aria-label="Anmelde-Link" class="url" @focus="selectAll">
        </li>
        <li>
          <p>Der Browser will danach einen <code>prusaslicer://</code>-Link öffnen: <strong>Abbrechen</strong> wählen. Öffne die Entwicklertools (F12) → Netzwerk, die Anfrage <code>authorize</code> mit Status 302, und kopiere den Antwort-Header <code>Location</code>.</p>
        </li>
        <li>
          <p>Füge die Adresse sofort ein, der Code gilt nur etwa eine Minute.</p>
          <div class="code">
            <input v-model="code" type="text" placeholder="prusaslicer://login?code=…" autocomplete="off" spellcheck="false" aria-label="Code" @keydown.enter.prevent="submit">
            <button type="button" class="primary" :disabled="!code.trim() || state.busy" @click="submit">
              <Spinner v-if="state.busy" />Verbinden
            </button>
          </div>
        </li>
      </ol>
      <p v-if="state.error" class="error"><Icon name="alert" />{{ state.error }}</p>
      <button type="button" class="ghost cancel" @click="send({ t: 'printables.cancel' })">Abbrechen</button>
    </template>
    <template v-else>
      <div class="row">
        <span class="grow muted">Ohne Verbindung kann der Agent auf Printables suchen, aber die meisten Dateien nicht herunterladen.</span>
        <button type="button" @click="send({ t: 'printables.login' })"><Icon name="link" />Mit Printables verbinden</button>
      </div>
      <p v-if="state.error" class="error"><Icon name="alert" />{{ state.error }}</p>
    </template>
  </section>
</template>

<style scoped>
.printables { gap: 8px; }
.row { display: flex; gap: 8px; align-items: center; }
.row button { display: inline-flex; gap: 6px; align-items: center; white-space: nowrap; }
.grow { flex: 1; font-size: 13px; }
.steps { margin: 0; padding-left: 20px; display: flex; flex-direction: column; gap: 10px; font-size: 13px; }
.steps li { display: flex; flex-direction: column; gap: 6px; }
.steps p { margin: 0; }
.open { display: inline-flex; gap: 6px; align-items: center; align-self: flex-start; padding: 6px 12px; border-radius: 8px; background: var(--accent); color: var(--accent-fg); text-decoration: none; }
.url { font: 11px var(--mono); color: var(--muted); }
.code { display: flex; gap: 8px; }
.code input { flex: 1; font-family: var(--mono); }
.code button { display: inline-flex; gap: 6px; align-items: center; }
.error { margin: 0; color: var(--danger); display: flex; gap: 6px; align-items: flex-start; font-size: 13px; }
.cancel { align-self: flex-start; }
code { font-family: var(--mono); font-size: 12px; }
@media (max-width: 560px) { .row { flex-direction: column; align-items: stretch; } }
</style>
