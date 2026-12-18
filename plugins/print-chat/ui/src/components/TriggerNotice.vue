<script setup lang="ts">
import type { TriggerItem } from '../protocol';
import Icon from './Icon.vue';

defineProps<{ item: TriggerItem }>();
</script>

<template>
  <div class="trigger" :title="item.note"><Icon name="clock" :size="14" />{{ item.text }}</div>
</template>

<style scoped>
.trigger { align-self: center; display: flex; gap: 6px; align-items: center; font-size: 12px; color: var(--accent); background: var(--accent-soft); padding: 4px 10px; border-radius: 999px; max-width: 90%; text-align: center; }
</style>
