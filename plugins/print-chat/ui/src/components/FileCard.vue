<script setup lang="ts">
import { computed, ref } from 'vue';
import type { FileInfo } from '../files';
import { downloadFile, importFile } from '../orca';
import { toast } from '../store';
import { formatSize, kindOf } from '../util';
import Icon from './Icon.vue';

const props = defineProps<{ file: FileInfo | null; name: string; path: string }>();
const kind = computed(() => (props.file?.kind === 'model' || kindOf(props.path) === 'model' ? 'model' : kindOf(props.path)));
const icon = computed(() => ({ model: 'cube', gcode: 'layers', image: 'image', pdf: 'file', other: 'file' })[kind.value]);
const busy = ref('');

async function run(what: 'download' | 'import') {
  if (!props.file) return;
  busy.value = what;
  try {
    if (what === 'download') await downloadFile(props.file.id, props.file.name);
    else {
      await importFile(props.file.id, props.file.name);
      toast('info', `${props.file.name} wurde zum Slicer hinzugefügt.`);
    }
  } catch (e) {
    toast('error', `${props.file.name}: ${e instanceof Error ? e.message : String(e)}`);
  } finally {
    busy.value = '';
  }
}
</script>

<template>
  <div class="filecard card">
    <div class="badge"><Icon :name="icon" :size="18" /></div>
    <div class="info">
      <div class="name" :title="path">{{ file?.name || name }}</div>
      <div class="muted small">{{ file ? formatSize(file.size) : 'Lädt…' }}<span v-if="path && path !== (file?.name || name)"> · {{ path }}</span></div>
    </div>
    <div class="buttons">
      <button v-if="kind === 'model'" :disabled="!file || !!busy" title="Zum Slicer hinzufügen" @click="run('import')"><Icon name="plate" :size="14" />Zum Slicer</button>
      <button :disabled="!file || !!busy" title="Herunterladen" @click="run('download')"><Icon name="down" :size="14" />Download</button>
    </div>
  </div>
</template>

<style scoped>
.filecard { display: flex; align-items: center; gap: 10px; padding: 8px 10px; max-width: 560px; }
.badge { width: 36px; height: 36px; border-radius: 8px; background: var(--accent-soft); color: var(--accent); display: flex; align-items: center; justify-content: center; flex: none; }
.info { flex: 1; min-width: 0; }
.name { font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.info .small { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.buttons { display: flex; gap: 6px; flex-wrap: wrap; justify-content: flex-end; }
.buttons button { padding: 5px 9px; font-size: 12.5px; }
</style>
