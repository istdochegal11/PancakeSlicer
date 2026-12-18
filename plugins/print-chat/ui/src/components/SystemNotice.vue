<script setup lang="ts">
import type { SystemItem } from '../protocol';
import Icon from './Icon.vue';

defineProps<{ item: SystemItem }>();
</script>

<template>
  <div class="notice" :class="item.level"><Icon v-if="item.level === 'error'" name="alert" :size="14" />{{ item.text }}</div>
</template>

<style scoped>
.notice { align-self: center; display: flex; gap: 6px; align-items: center; font-size: 12px; color: var(--muted); background: var(--surface); padding: 4px 10px; border-radius: 999px; max-width: 90%; text-align: center; }
.notice.error { color: var(--danger); background: color-mix(in srgb, var(--danger) 10%, var(--bg)); border-radius: 10px; }
</style>
