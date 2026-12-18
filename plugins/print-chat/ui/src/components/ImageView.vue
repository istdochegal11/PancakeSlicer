<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue';
import type { FileInfo } from '../files';
import { downloadFile, fetchFile } from '../orca';
import { MIME } from '../util';
import Icon from './Icon.vue';
import Lightbox from './Lightbox.vue';
import Spinner from './Spinner.vue';

const props = defineProps<{ file: FileInfo; alt: string; compact?: boolean }>();
const emit = defineEmits<{ stale: [] }>();
const url = ref('');
const zoom = ref(false);
const error = ref('');

function release() {
  if (url.value) URL.revokeObjectURL(url.value);
  url.value = '';
}

async function load() {
  release();
  error.value = '';
  try {
    const buf = await fetchFile(props.file.id);
    url.value = URL.createObjectURL(new Blob([buf], { type: MIME[props.file.ext] ?? 'application/octet-stream' }));
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
    emit('stale');
  }
}

watch(() => props.file.id, load, { immediate: true });
onBeforeUnmount(release);
</script>

<template>
  <figure class="imageview" :class="{ compact }">
    <img v-if="url" :src="url" :alt="alt" @click="zoom = true">
    <div v-else-if="error" class="state small muted"><Icon name="alert" :size="14" />{{ error }}</div>
    <div v-else class="state"><Spinner /></div>
    <figcaption v-if="!compact && url" class="bar">
      <span class="muted small cap">{{ alt }}</span>
      <button class="icon" title="Herunterladen" aria-label="Herunterladen" @click="downloadFile(file.id, file.name)"><Icon name="down" :size="14" /></button>
    </figcaption>
    <Lightbox v-if="zoom" :src="url" :alt="alt" @close="zoom = false" />
  </figure>
</template>

<style scoped>
.imageview { margin: 0; display: inline-flex; flex-direction: column; gap: 4px; max-width: 100%; }
img { max-width: min(100%, 640px); max-height: 420px; border-radius: 8px; border: 1px solid var(--border); cursor: zoom-in; object-fit: contain; background: var(--surface); display: block; }
.compact img { max-height: 96px; max-width: 160px; }
.state { min-width: 120px; min-height: 80px; display: flex; gap: 6px; align-items: center; justify-content: center; border-radius: 8px; background: var(--surface); padding: 8px; }
.bar { display: flex; align-items: center; gap: 6px; }
.cap { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bar button { padding: 3px; }
</style>
