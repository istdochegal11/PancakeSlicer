<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { send } from '../orca';
import { store } from '../store';
import Icon from './Icon.vue';
import SetupBanner from './SetupBanner.vue';
import Spinner from './Spinner.vue';

const code = ref('');
const auth = computed(() => store.auth);
const setupPending = computed(() => store.setup.state !== 'ready');
const waiting = computed(() => ['unknown', 'checking', 'starting', 'verifying'].includes(auth.value.state));
const waitText = computed(() => ({ unknown: 'Prüfe Anmeldung…', checking: 'Prüfe Anmeldung…', starting: 'Starte Anmeldung…', verifying: 'Prüfe Code…' } as Record<string, string>)[auth.value.state] ?? '');

watch(() => auth.value.state, (s) => { if (s !== 'login_url') code.value = ''; });

const submit = () => {
  const c = code.value.trim();
  if (c) send({ t: 'auth.code', code: c });
};
const selectAll = (e: Event) => (e.target as HTMLInputElement).select();
</script>

<template>
  <div class="gate">
    <div class="card box">
      <div class="logo"><Icon name="spark" :size="26" /></div>
      <h1>Mit Claude anmelden</h1>
      <template v-if="setupPending">
        <SetupBanner />
        <p class="muted small">Die Anmeldung ist möglich, sobald die Einrichtung fertig ist.</p>
      </template>
      <template v-else-if="waiting">
        <div class="row"><Spinner /><span class="muted">{{ waitText }}</span></div>
      </template>
      <template v-else-if="auth.state === 'login_url' && auth.url">
        <ol class="steps">
          <li>
            <p>Öffne die Anmeldeseite und melde dich mit deinem Claude-Abo an. PancakeSlicer zeigt dazu oben einen „Öffnen“-Hinweis.</p>
            <a class="open" :href="auth.url" target="_blank" rel="noopener noreferrer"><Icon name="globe" />Anmeldeseite öffnen</a>
            <input type="text" readonly :value="auth.url" aria-label="Anmelde-Link" class="url" @focus="selectAll">
          </li>
          <li>
            <p>Kopiere den Code, den claude.ai dir anzeigt, und füge ihn hier ein.</p>
            <form class="code" @submit.prevent="submit">
              <input v-model="code" type="text" placeholder="Code einfügen" autocomplete="off" spellcheck="false" aria-label="Code">
              <button class="primary" type="submit" :disabled="!code.trim()">Anmelden</button>
            </form>
          </li>
        </ol>
        <button class="ghost" @click="send({ t: 'auth.cancel' })">Abbrechen</button>
      </template>
      <template v-else-if="auth.state === 'error'">
        <p class="error"><Icon name="alert" />{{ auth.message || 'Die Anmeldung ist fehlgeschlagen.' }}</p>
        <button class="primary" @click="send({ t: 'auth.login' })">Erneut versuchen</button>
      </template>
      <template v-else>
        <p class="muted">Melde dich mit deinem Claude-Abo (Pro oder Max) an, damit der Agent für dich modellieren, slicen und drucken kann.</p>
        <button class="primary big" @click="send({ t: 'auth.login' })">Mit Claude anmelden</button>
      </template>
    </div>
  </div>
</template>

<style scoped>
.gate { flex: 1; display: flex; align-items: center; justify-content: center; padding: 16px; overflow: auto; }
.box { width: min(460px, 100%); padding: 28px 24px; display: flex; flex-direction: column; gap: 14px; align-items: center; text-align: center; }
.logo { width: 48px; height: 48px; border-radius: 14px; background: var(--accent-soft); color: var(--accent); display: flex; align-items: center; justify-content: center; }
h1 { font-size: 18px; margin: 0; }
p { margin: 0; }
.row { display: flex; gap: 10px; align-items: center; }
.big { padding: 10px 18px; }
.steps { text-align: left; margin: 0; padding-left: 20px; display: flex; flex-direction: column; gap: 14px; width: 100%; }
.steps li { display: flex; flex-direction: column; gap: 8px; }
.open { display: inline-flex; gap: 6px; align-items: center; align-self: flex-start; padding: 7px 12px; border-radius: 8px; background: var(--accent); color: var(--accent-fg); text-decoration: none; }
.url { font: 11px var(--mono); color: var(--muted); }
.code { display: flex; gap: 8px; }
.code input { flex: 1; font-family: var(--mono); }
.error { color: var(--danger); display: flex; gap: 6px; align-items: flex-start; text-align: left; }
</style>
