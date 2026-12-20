<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue';
import { resolveFile } from '../files';
import type { FileInfo } from '../files';
import { baseName, kindOf } from '../util';
import FileCard from './FileCard.vue';
import GcodeViewer from './GcodeViewer.vue';
import Icon from './Icon.vue';
import ImageView from './ImageView.vue';
import ModelViewer from './ModelViewer.vue';
import Spinner from './Spinner.vue';

const props = defineProps<{ chat: string; path?: string; query?: string; snap?: string; alt?: string; card?: boolean; compact?: boolean }>();

const file = shallowRef<FileInfo | null>(null);
const error = ref('');
const retried = ref(false);
const source = computed(() => props.path ?? props.snap ?? '');
const name = computed(() => (props.path ? baseName(props.path) : file.value?.name ?? baseName(source.value)));
const kind = computed(() => (props.card ? 'other' : kindOf(props.path ?? props.snap ?? '')));

async function load(fresh = false) {
  error.value = '';
  try {
    file.value = await resolveFile(props.chat, props.path, props.snap, fresh);
  } catch (e) {
    file.value = null;
    error.value = e instanceof Error ? e.message : String(e);
  }
}

function stale() {
  if (retried.value) return;
  retried.value = true;
  file.value = null;
  void load(true);
}

watch(() => [props.chat, props.path, props.snap], () => { retried.value = false; void load(); }, { immediate: true });
</script>

<template>
  <div v-if="error" class="failed card">
    <Icon name="alert" :size="16" />
    <div class="grow">
      <div class="name">{{ name }}</div>
      <div class="small muted">{{ error }}</div>
    </div>
    <button class="ghost small" @click="load(true)">Neu laden</button>
  </div>
  <FileCard v-else-if="kind !== 'model' && kind !== 'gcode' && kind !== 'image'" :file="file" :name="name" :path="source" />
  <div v-else-if="!file" class="pending card" :class="kind">
    <Spinner />
    <span class="muted small">{{ name }}</span>
  </div>
  <ModelViewer v-else-if="kind === 'model'" :file="file" :name="name" @stale="stale" />
  <GcodeViewer v-else-if="kind === 'gcode'" :file="file" :name="name" :query="query ?? ''" @stale="stale" />
  <ImageView v-else :file="file" :alt="alt || name" :compact="compact" @stale="stale" />
</template>

<style scoped>
.failed { display: flex; gap: 10px; align-items: center; padding: 10px 12px; color: var(--danger); max-width: 520px; }
.failed .grow { flex: 1; min-width: 0; }
.failed .name { color: var(--fg); font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pending { display: flex; gap: 10px; align-items: center; justify-content: center; min-height: 120px; max-width: 520px; background: var(--surface); }
.pending.model, .pending.gcode { aspect-ratio: 4 / 3; max-height: 360px; width: 100%; }
</style>
