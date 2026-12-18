<script setup lang="ts">
import { ref } from 'vue';
import Icon from './Icon.vue';

defineProps<{ text: string }>();
const open = ref(false);
</script>

<template>
  <div class="thinking">
    <button class="ghost small toggle" :aria-expanded="open" @click="open = !open">
      <Icon name="brain" :size="14" />Gedanken<Icon name="chevron" :size="12" :class="{ rot: open }" />
    </button>
    <div v-if="open" class="body">{{ text }}</div>
  </div>
</template>

<style scoped>
.toggle { color: var(--muted); padding: 2px 6px; }
.rot { transform: rotate(90deg); }
.body { white-space: pre-wrap; color: var(--muted); font-size: 13px; border-left: 2px solid var(--border); padding: 4px 0 4px 10px; margin: 4px 0 0 6px; }
</style>
