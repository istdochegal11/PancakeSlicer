<script setup lang="ts">
import { computed } from 'vue';
import type { PromptButton } from '../markdown';
import { send } from '../orca';
import { store } from '../store';

const props = defineProps<{ buttons: PromptButton[]; chat: string; active: boolean }>();
const enabled = computed(() => props.active && !!props.chat && store.setup.state === 'ready');

function press(b: PromptButton) {
  if (!enabled.value) return;
  send({ t: 'send', chat: props.chat, text: b.prompt, uploads: [] });
}
</script>

<template>
  <div class="buttons">
    <button v-for="(b, i) in buttons" :key="i" :class="{ primary: i === 0 }" :disabled="!enabled" :title="b.prompt" @click="press(b)">{{ b.label }}</button>
  </div>
</template>

<style scoped>
.buttons { display: flex; flex-wrap: wrap; gap: 6px; }
.buttons button { max-width: 100%; white-space: normal; text-align: left; }
</style>
