<script setup lang="ts">
import type { Wait } from '../protocol';
import { cancelWait, store } from '../store';
import { now } from '../util';
import Icon from './Icon.vue';

function until(w: Wait) {
  if (w.status === 'due') return 'ausgelöst';
  const target = w.at ?? w.expires;
  if (!target) return '';
  const min = Math.max(0, Math.round((target * 1000 - now.value) / 60000));
  const span = min < 60 ? `${min} Min.` : `${Math.floor(min / 60)} Std. ${min % 60} Min.`;
  return w.at ? `in ${span}` : `max. ${span}`;
}

function value(w: Wait) {
  if (w.error) return `Abfrage fehlgeschlagen: ${w.error}`;
  if (w.last === undefined || w.last === null) return '';
  return `aktuell ${typeof w.last === 'string' ? w.last : JSON.stringify(w.last)}`;
}
</script>

<template>
  <div class="waits">
    <div v-for="w in store.waits" :key="w.id" class="wait" :class="{ error: !!w.error }" :title="w.note">
      <Icon name="clock" :size="13" />
      <span class="text">{{ w.text }}</span>
      <span v-if="value(w)" class="muted">· {{ value(w) }}</span>
      <span class="muted">· {{ until(w) }}</span>
      <button class="ghost" title="Warten abbrechen" @click="cancelWait(w.id)"><Icon name="x" :size="12" /></button>
    </div>
  </div>
</template>

<style scoped>
.waits { max-width: 892px; width: 100%; margin: 0 auto; padding: 6px 16px 0; box-sizing: border-box; display: flex; flex-wrap: wrap; gap: 6px; }
.wait { display: inline-flex; align-items: center; gap: 6px; padding: 3px 4px 3px 10px; border: 1px solid var(--border); border-radius: 999px; background: var(--surface); font-size: 12px; max-width: 100%; }
.wait.error { border-color: color-mix(in srgb, var(--danger) 45%, var(--border)); }
.text { font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
.wait .muted { white-space: nowrap; }
.wait button { padding: 3px; border-radius: 999px; }
</style>
