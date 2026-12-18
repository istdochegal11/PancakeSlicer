<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { send } from '../orca';
import { store } from '../store';
import Icon from './Icon.vue';

const open = ref(false);
const root = ref<HTMLElement | null>(null);
const label = computed(() => [store.auth.plan, store.auth.org].filter(Boolean).join(' · '));
const initial = computed(() => (store.auth.email || '?').slice(0, 1).toUpperCase());
const outside = (e: MouseEvent) => { if (root.value && !root.value.contains(e.target as Node)) open.value = false; };
onMounted(() => document.addEventListener('mousedown', outside));
onBeforeUnmount(() => document.removeEventListener('mousedown', outside));
const logout = () => { open.value = false; send({ t: 'auth.logout' }); };
const swap = () => { open.value = false; send({ t: 'auth.logout' }); send({ t: 'auth.login' }); };
</script>

<template>
  <div ref="root" class="account">
    <button class="icon avatar" :aria-expanded="open" aria-label="Konto" @click="open = !open">{{ initial }}</button>
    <div v-if="open" class="menu card" role="menu">
      <div class="who">
        <strong>{{ store.auth.email || 'Angemeldet' }}</strong>
        <span v-if="label" class="muted small">{{ label }}</span>
      </div>
      <button class="ghost" role="menuitem" @click="swap"><Icon name="swap" />Konto wechseln</button>
      <button class="ghost" role="menuitem" @click="logout"><Icon name="logout" />Abmelden</button>
    </div>
  </div>
</template>

<style scoped>
.account { position: relative; }
.avatar { width: 30px; height: 30px; border-radius: 50%; justify-content: center; background: var(--accent-soft) !important; color: var(--accent); font-weight: 700; }
.menu { position: absolute; right: 0; top: calc(100% + 6px); z-index: 40; min-width: 220px; padding: 6px; display: flex; flex-direction: column; box-shadow: 0 8px 28px rgba(0, 0, 0, 0.16); }
.menu button { justify-content: flex-start; width: 100%; }
.who { display: flex; flex-direction: column; padding: 6px 10px 8px; border-bottom: 1px solid var(--border); margin-bottom: 4px; overflow-wrap: anywhere; }
</style>
