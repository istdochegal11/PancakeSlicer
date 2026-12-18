<script setup lang="ts">
import { ref } from 'vue';
import { isBusy, store } from '../store';
import Composer from './Composer.vue';
import Icon from './Icon.vue';
import MessageList from './MessageList.vue';
import WaitBar from './WaitBar.vue';

const composer = ref<InstanceType<typeof Composer> | null>(null);
const dragging = ref(0);
const hasFiles = (e: DragEvent) => !!e.dataTransfer && [...e.dataTransfer.types].includes('Files');
const enter = (e: DragEvent) => { if (hasFiles(e)) { e.preventDefault(); dragging.value++; } };
const over = (e: DragEvent) => { if (hasFiles(e)) { e.preventDefault(); if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy'; } };
const leave = (e: DragEvent) => { if (hasFiles(e)) dragging.value = Math.max(0, dragging.value - 1); };
function drop(e: DragEvent) {
  if (!hasFiles(e)) return;
  e.preventDefault();
  dragging.value = 0;
  const files = [...(e.dataTransfer?.files ?? [])];
  if (files.length) composer.value?.addFiles(files);
}
</script>

<template>
  <section class="chat" @dragenter="enter" @dragover="over" @dragleave="leave" @drop="drop">
    <MessageList v-if="store.current" :busy="isBusy()" />
    <div v-else class="welcome">
      <div class="logo"><Icon name="cube" :size="28" /></div>
      <h2>Was möchtest du drucken?</h2>
      <p class="muted">Lade ein Modell hoch, beschreibe ein Teil zum Konstruieren oder frag nach deinem Drucker.</p>
      <p v-if="store.project" class="project small"><Icon name="folder" :size="13" />Neue Chats gehören zum Projekt „{{ store.project.name }}“</p>
    </div>
    <WaitBar v-if="store.current && store.waits.length" />
    <Composer ref="composer" />
    <div v-if="dragging" class="drop">
      <div class="drop-box"><Icon name="clip" :size="22" />Dateien hier ablegen</div>
    </div>
  </section>
</template>

<style scoped>
.chat { flex: 1; min-height: 0; display: flex; flex-direction: column; position: relative; }
.welcome { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; text-align: center; gap: 8px; padding: 24px; }
.welcome h2 { margin: 6px 0 0; font-size: 18px; }
.welcome p { margin: 0; max-width: 420px; }
.project { display: inline-flex; align-items: center; gap: 5px; margin-top: 4px !important; color: var(--accent); }
.logo { width: 52px; height: 52px; border-radius: 16px; background: var(--accent-soft); color: var(--accent); display: flex; align-items: center; justify-content: center; }
.drop { position: absolute; inset: 0; z-index: 20; background: color-mix(in srgb, var(--accent) 10%, transparent); border: 2px dashed var(--accent); border-radius: 12px; display: flex; align-items: center; justify-content: center; pointer-events: none; margin: 6px; }
.drop-box { display: flex; gap: 10px; align-items: center; padding: 14px 18px; border-radius: 12px; background: var(--bg); font-weight: 600; color: var(--accent); }
</style>
