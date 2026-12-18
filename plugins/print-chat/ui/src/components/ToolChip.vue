<script setup lang="ts">
import { computed, ref } from 'vue';
import type { ToolPart } from '../protocol';
import { prettyInput, toolLabel } from '../util';
import Embed from './Embed.vue';
import Icon from './Icon.vue';
import Spinner from './Spinner.vue';

const props = defineProps<{ part: ToolPart; chat: string }>();
const open = ref(false);
const meta = computed(() => toolLabel(props.part.name, props.part.input));
const clip = (s: string, n: number) => (s.length > n ? `${s.slice(0, n)}\n…` : s);
const input = computed(() => clip(prettyInput(props.part.input), 4000));
const output = computed(() => clip(props.part.output ?? '', 6000));
</script>

<template>
  <div class="tool" :class="[part.status, { open }]">
    <button class="chip" :aria-expanded="open" @click="open = !open">
      <Icon :name="meta.icon" :size="14" />
      <span class="label">{{ meta.label }}</span>
      <span v-if="meta.detail" class="detail">{{ meta.detail }}</span>
      <Spinner v-if="part.status === 'running'" />
      <Icon v-else-if="part.status === 'done'" name="check" :size="14" class="ok" />
      <Icon v-else name="x" :size="14" class="bad" />
      <span v-if="part.images?.length" class="count"><Icon name="image" :size="12" />{{ part.images.length }}</span>
    </button>
    <div v-if="open" class="details">
      <div class="muted small name">{{ part.name }}</div>
      <pre v-if="part.input && part.input !== '{}'">{{ input }}</pre>
      <pre v-if="output" class="out">{{ output }}</pre>
    </div>
    <div v-if="part.images?.length" class="images" :class="{ full: open }">
      <Embed v-for="s in part.images" :key="s" :chat="chat" :snap="s" :alt="meta.label" :compact="!open" />
    </div>
  </div>
</template>

<style scoped>
.tool { max-width: 100%; display: flex; flex-direction: column; gap: 4px; }
.tool.open { width: 100%; }
.chip { border-radius: 999px; padding: 3px 10px; font-size: 12.5px; background: var(--surface); max-width: 100%; }
.label { font-weight: 600; }
.detail { color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; max-width: 360px; font-family: var(--mono); font-size: 11.5px; }
.ok { color: var(--ok); }
.bad { color: var(--danger); }
.tool.error .chip { border-color: color-mix(in srgb, var(--danger) 45%, var(--border)); }
.count { display: inline-flex; gap: 2px; align-items: center; color: var(--muted); }
.details { border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px; display: flex; flex-direction: column; gap: 6px; background: var(--surface); }
.name { font-family: var(--mono); }
pre { margin: 0; font: 11.5px/1.45 var(--mono); white-space: pre-wrap; overflow-wrap: anywhere; max-height: 320px; overflow: auto; }
.out { border-top: 1px dashed var(--border); padding-top: 6px; }
.images { display: flex; flex-wrap: wrap; gap: 6px; }
.images.full { flex-direction: column; }
</style>
