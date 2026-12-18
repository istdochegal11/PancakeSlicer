<script setup lang="ts">
import { dismissToast, store } from '../store';
import Icon from './Icon.vue';
</script>

<template>
  <div class="toasts" aria-live="polite">
    <div v-for="t in store.toasts" :key="t.id" class="toast" :class="t.level">
      <Icon :name="t.level === 'error' ? 'alert' : 'check'" />
      <span class="text">{{ t.text }}</span>
      <button class="icon" aria-label="Schließen" @click="dismissToast(t.id)"><Icon name="x" :size="14" /></button>
    </div>
  </div>
</template>

<style scoped>
.toasts { position: fixed; right: 12px; bottom: 12px; display: flex; flex-direction: column; gap: 8px; z-index: 100; max-width: min(380px, calc(100vw - 24px)); }
.toast { display: flex; align-items: flex-start; gap: 8px; padding: 10px 10px 10px 12px; border-radius: var(--radius); background: var(--bg); border: 1px solid var(--border); box-shadow: 0 6px 24px rgba(0, 0, 0, 0.15); }
.toast.error { border-color: color-mix(in srgb, var(--danger) 50%, var(--border)); color: var(--danger); }
.text { flex: 1; color: var(--fg); overflow-wrap: anywhere; }
.toast button { padding: 2px; }
</style>
