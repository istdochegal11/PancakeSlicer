<script setup lang="ts">
import { computed } from 'vue';
import type { AssistantItem, Part, ToolPart } from '../protocol';
import MarkdownBlock from './MarkdownBlock.vue';
import ThinkingBlock from './ThinkingBlock.vue';
import ToolChip from './ToolChip.vue';

const props = defineProps<{ item: AssistantItem; chat: string }>();

type Group = { kind: 'text'; key: string; text: string } | { kind: 'thinking'; key: string; text: string } | { kind: 'tools'; key: string; tools: ToolPart[] };

const groups = computed<Group[]>(() => {
  const out: Group[] = [];
  props.item.parts.forEach((p: Part, i: number) => {
    if (p.type === 'tool') {
      const last = out[out.length - 1];
      if (last?.kind === 'tools') last.tools.push(p);
      else out.push({ kind: 'tools', key: `t${i}`, tools: [p] });
    } else out.push({ kind: p.type, key: `${p.type[0]}${i}`, text: p.text });
  });
  return out;
});
const cost = computed(() => (props.item.cost ? `${props.item.cost.toLocaleString('de-DE', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} $` : ''));
</script>

<template>
  <div class="assistant">
    <template v-for="g in groups" :key="g.key">
      <MarkdownBlock v-if="g.kind === 'text'" :text="g.text" :chat="chat" :refs="item.refs" />
      <ThinkingBlock v-else-if="g.kind === 'thinking'" :text="g.text" />
      <div v-else class="tools">
        <ToolChip v-for="t in g.tools" :key="t.id" :part="t" :chat="chat" />
      </div>
    </template>
    <p v-if="item.error" class="error">{{ item.error }}</p>
    <div v-if="item.done && cost" class="meta muted small">{{ cost }}</div>
  </div>
</template>

<style scoped>
.assistant { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.tools { display: flex; flex-direction: column; gap: 4px; align-items: flex-start; }
.error { margin: 0; color: var(--danger); background: color-mix(in srgb, var(--danger) 8%, var(--bg)); border-radius: 8px; padding: 8px 10px; white-space: pre-wrap; overflow-wrap: anywhere; }
.meta { align-self: flex-start; }
</style>
