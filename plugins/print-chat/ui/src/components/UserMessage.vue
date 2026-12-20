<script setup lang="ts">
import type { UserItem } from '../protocol';
import { formatSize, kindOf } from '../util';
import Icon from './Icon.vue';

defineProps<{ item: UserItem }>();
const icon = (p: string) => ({ model: 'cube', gcode: 'layers', image: 'image', pdf: 'file', other: 'file' })[kindOf(p)];
</script>

<template>
  <div class="user">
    <div class="bubble">
      <div v-if="item.files.length" class="files">
        <span v-for="f in item.files" :key="f.path" class="chip" :title="f.path"><Icon :name="icon(f.name)" :size="14" />{{ f.name }}<span class="muted">{{ formatSize(f.size) }}</span></span>
      </div>
      <div v-if="item.text" class="text">{{ item.text }}</div>
    </div>
  </div>
</template>

<style scoped>
.user { display: flex; justify-content: flex-end; }
.bubble { max-width: min(78%, 640px); background: var(--accent-soft); border-radius: 14px 14px 4px 14px; padding: 9px 13px; display: flex; flex-direction: column; gap: 6px; }
.text { white-space: pre-wrap; overflow-wrap: anywhere; }
.files { display: flex; flex-wrap: wrap; gap: 6px; }
.chip { display: inline-flex; align-items: center; gap: 5px; padding: 3px 8px; border-radius: 6px; background: var(--bg); border: 1px solid var(--border); font-size: 12px; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>
