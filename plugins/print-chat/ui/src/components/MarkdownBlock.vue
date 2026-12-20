<script setup lang="ts">
import { computed } from 'vue';
import { downloadFile } from '../orca';
import { resolveFile } from '../files';
import { segment } from '../markdown';
import { toast } from '../store';
import Embed from './Embed.vue';
import PromptButtons from './PromptButtons.vue';

const props = defineProps<{ text: string; chat: string; refs: Record<string, string>; active?: boolean }>();
const segments = computed(() => segment(props.text));
const snapFor = (p: string) => props.refs[p] ?? props.refs[`./${p}`];

async function click(e: MouseEvent) {
  const a = (e.target as HTMLElement | null)?.closest?.('a.file-link') as HTMLAnchorElement | null;
  if (!a) return;
  e.preventDefault();
  const path = a.dataset.path ?? '';
  if (!path) return;
  try {
    const f = await resolveFile(props.chat, path, snapFor(path));
    await downloadFile(f.id, f.name);
  } catch (err) {
    toast('error', `${path}: ${err instanceof Error ? err.message : String(err)}`);
  }
}
</script>

<template>
  <div class="mdblock" @click="click">
    <template v-for="s in segments" :key="s.key">
      <div v-if="s.kind === 'html'" class="md" v-html="s.html" />
      <PromptButtons v-else-if="s.kind === 'buttons'" :buttons="s.buttons" :chat="chat" :active="!!active" />
      <Embed v-else :chat="chat" :path="s.path" :query="s.query" :snap="snapFor(s.path)" :alt="s.alt" :card="s.link" />
    </template>
  </div>
</template>

<style scoped>
.mdblock { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
</style>
