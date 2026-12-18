<script setup lang="ts">
import { nextTick, onMounted, ref, watch } from 'vue';
import { store } from '../store';
import AssistantMessage from './AssistantMessage.vue';
import Spinner from './Spinner.vue';
import SystemNotice from './SystemNotice.vue';
import TriggerNotice from './TriggerNotice.vue';
import UserMessage from './UserMessage.vue';

const props = defineProps<{ busy: boolean }>();
const scroller = ref<HTMLElement | null>(null);
const stick = ref(true);

function onScroll() {
  const el = scroller.value;
  if (el) stick.value = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
}
function toBottom() {
  const el = scroller.value;
  if (el) el.scrollTop = el.scrollHeight;
}
watch(() => store.current, () => { stick.value = true; void nextTick(toBottom); });
watch(() => [store.items, props.busy], () => { if (stick.value) void nextTick(toBottom); }, { deep: true, flush: 'post' });
onMounted(toBottom);
</script>

<template>
  <div ref="scroller" class="scroller" @scroll.passive="onScroll">
    <div class="list">
      <div v-if="store.loadingChat && !store.items.length" class="loading"><Spinner /></div>
      <template v-for="(item, i) in store.items" :key="item.id">
        <UserMessage v-if="item.role === 'user'" :item="item" />
        <AssistantMessage v-else-if="item.role === 'assistant'" :item="item" :chat="store.current" :last="i === store.items.length - 1" />
        <TriggerNotice v-else-if="item.role === 'trigger'" :item="item" />
        <SystemNotice v-else :item="item" />
      </template>
      <div v-if="busy" class="working"><Spinner />Claude arbeitet…</div>
    </div>
  </div>
</template>

<style scoped>
.scroller { flex: 1; min-height: 0; overflow-y: auto; }
.list { max-width: 860px; margin: 0 auto; padding: 16px 16px 8px; display: flex; flex-direction: column; gap: 14px; }
.loading { display: flex; justify-content: center; padding: 24px; }
.working { display: flex; align-items: center; gap: 8px; color: var(--muted); font-size: 13px; }
</style>
