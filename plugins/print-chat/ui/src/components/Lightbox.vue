<script setup lang="ts">
import { onBeforeUnmount, onMounted } from 'vue';
import Icon from './Icon.vue';

defineProps<{ src: string; alt: string }>();
const emit = defineEmits<{ close: [] }>();
const key = (e: KeyboardEvent) => { if (e.key === 'Escape') emit('close'); };
onMounted(() => window.addEventListener('keydown', key));
onBeforeUnmount(() => window.removeEventListener('keydown', key));
</script>

<template>
  <Teleport to="body">
    <div class="lightbox" role="dialog" :aria-label="alt" @click="emit('close')">
      <img :src="src" :alt="alt" @click.stop>
      <button class="icon close" aria-label="Schließen" @click="emit('close')"><Icon name="x" :size="20" /></button>
    </div>
  </Teleport>
</template>

<style scoped>
.lightbox { position: fixed; inset: 0; z-index: 90; background: rgba(0, 0, 0, 0.78); display: flex; align-items: center; justify-content: center; padding: 24px; }
img { max-width: 100%; max-height: 100%; border-radius: 8px; background: #fff; }
.close { position: absolute; top: 12px; right: 12px; color: #fff; }
.close:hover { background: rgba(255, 255, 255, 0.15) !important; }
</style>
