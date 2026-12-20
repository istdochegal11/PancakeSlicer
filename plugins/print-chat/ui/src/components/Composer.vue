<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, reactive, ref, watch } from 'vue';
import { send } from '../orca';
import { ensureChat, isBusy, store, toast } from '../store';
import type { Upload } from '../uploads';
import { cancelUpload, makeUpload, releaseUpload, runUpload } from '../uploads';
import { formatSize, kindOf } from '../util';
import Icon from './Icon.vue';
import Spinner from './Spinner.vue';

const text = ref('');
const uploads = reactive<Upload[]>([]);
const area = ref<HTMLTextAreaElement | null>(null);
const picker = ref<HTMLInputElement | null>(null);
const camera = ref<HTMLInputElement | null>(null);
const touchQuery = window.matchMedia('(pointer: coarse)');
const compactQuery = window.matchMedia('(pointer: coarse), (max-width: 600px)');
const touch = ref(touchQuery.matches);
const compact = ref(compactQuery.matches);
const onTouch = () => (touch.value = touchQuery.matches);
const onCompact = () => (compact.value = compactQuery.matches);
touchQuery.addEventListener('change', onTouch);
compactQuery.addEventListener('change', onCompact);
onBeforeUnmount(() => {
  touchQuery.removeEventListener('change', onTouch);
  compactQuery.removeEventListener('change', onCompact);
});
let queue: Promise<void> = Promise.resolve();

const busy = computed(() => isBusy());
const ready = computed(() => store.setup.state === 'ready');
const uploading = computed(() => uploads.some((u) => u.state === 'queued' || u.state === 'uploading'));
const doneUploads = computed(() => uploads.filter((u) => u.state === 'done'));
const canSend = computed(() => ready.value && !uploading.value && (!!text.value.trim() || doneUploads.value.length > 0));
const placeholder = computed(() => {
  if (!ready.value) return compact.value ? 'Wird vorbereitet …' : 'Werkzeuge werden vorbereitet …';
  if (busy.value) return compact.value ? 'Claude umlenken …' : 'Nachricht an Claude, wird beim nächsten Schritt berücksichtigt …';
  return compact.value ? 'Nachricht an Claude …' : 'Nachricht an Claude … (Dateien per Drag & Drop oder Einfügen)';
});

function grow() {
  const el = area.value;
  if (!el) return;
  el.style.height = 'auto';
  el.style.height = `${Math.min(el.scrollHeight, 260)}px`;
}
watch(text, () => void nextTick(grow));

watch(() => store.current, (now, before) => {
  if (before && now !== before) clearUploads();
});

function clearUploads() {
  for (const u of uploads.splice(0)) cancelUpload(u);
}

async function addFiles(files: File[]) {
  if (!files.length) return;
  let chat: string;
  try {
    chat = await ensureChat();
  } catch (e) {
    toast('error', `Kein Chat verfügbar: ${e instanceof Error ? e.message : String(e)}`);
    return;
  }
  for (const f of files) {
    const u = makeUpload(f, chat);
    uploads.push(u);
    const item = uploads[uploads.length - 1];
    queue = queue.then(() => runUpload(item)).then(() => {
      if (item.state === 'error') toast('error', `${item.name}: ${item.error}`);
    });
  }
}

function remove(u: Upload) {
  cancelUpload(u);
  const i = uploads.indexOf(u);
  if (i >= 0) uploads.splice(i, 1);
}

function pick(e: Event) {
  const input = e.target as HTMLInputElement;
  void addFiles([...(input.files ?? [])]);
  input.value = '';
}

const stamp = () => new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-');

function photoExt(f: File) {
  const fromName = /\.([a-z0-9]{1,5})$/i.exec(f.name)?.[1];
  const fromType = /^image\/([a-z0-9]+)/i.exec(f.type)?.[1];
  return (fromName || fromType || 'jpg').toLowerCase().replace('jpeg', 'jpg');
}

function shoot(e: Event) {
  const input = e.target as HTMLInputElement;
  const files = [...(input.files ?? [])];
  input.value = '';
  const at = stamp();
  void addFiles(files.map((f, i) => new File([f], `foto-${at}${i ? `-${i}` : ''}.${photoExt(f)}`, { type: f.type, lastModified: f.lastModified })));
}

function paste(e: ClipboardEvent) {
  const files = [...(e.clipboardData?.files ?? [])];
  if (!files.length) return;
  e.preventDefault();
  const at = stamp();
  void addFiles(files.map((f, i) => (f.name && f.name !== 'image.png' ? f : new File([f], `einfuegen-${at}${i ? `-${i}` : ''}.${(f.type.split('/')[1] || 'png').replace('jpeg', 'jpg')}`, { type: f.type }))));
}

async function submit() {
  if (!canSend.value) return;
  let chat: string;
  try {
    chat = await ensureChat();
  } catch (e) {
    toast('error', `Senden fehlgeschlagen: ${e instanceof Error ? e.message : String(e)}`);
    return;
  }
  const ids = doneUploads.value.filter((u) => u.chat === chat).map((u) => u.uid);
  send({ t: 'send', chat, text: text.value.trim(), uploads: ids });
  text.value = '';
  for (const u of uploads.splice(0)) releaseUpload(u);
}

function stop() {
  if (store.current) send({ t: 'interrupt', chat: store.current });
}

function key(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    void submit();
  }
}

const icon = (name: string) => ({ model: 'cube', gcode: 'layers', image: 'image', pdf: 'file', other: 'file' })[kindOf(name)];
const pct = (u: Upload) => (u.size ? Math.round((u.sent / u.size) * 100) : 100);

defineExpose({ addFiles });
</script>

<template>
  <div class="composer">
    <div class="box card">
      <div v-if="uploads.length" class="chips">
        <div v-for="u in uploads" :key="u.uid" class="chip" :class="u.state" :title="u.error || u.name">
          <img v-if="u.preview" :src="u.preview" alt="" class="thumb">
          <Icon v-else :name="icon(u.name)" :size="14" />
          <span class="nm">{{ u.name }}</span>
          <span class="muted small">
            <template v-if="u.state === 'uploading'">{{ pct(u) }} %</template>
            <template v-else-if="u.state === 'queued'">wartet</template>
            <template v-else-if="u.state === 'error'">Fehler</template>
            <template v-else>{{ formatSize(u.size) }}</template>
          </span>
          <Spinner v-if="u.state === 'uploading'" />
          <button class="icon" aria-label="Entfernen" @click="remove(u)"><Icon name="x" :size="12" /></button>
          <span v-if="u.state === 'uploading'" class="bar" :style="{ width: `${pct(u)}%` }" />
        </div>
      </div>
      <div class="row">
        <button class="icon" title="Dateien anhängen" aria-label="Dateien anhängen" @click="picker?.click()"><Icon name="clip" :size="18" /></button>
        <input ref="picker" type="file" multiple hidden @change="pick">
        <button v-if="touch" class="icon" title="Foto aufnehmen" aria-label="Foto aufnehmen" @click="camera?.click()"><Icon name="camera" :size="18" /></button>
        <input v-if="touch" ref="camera" type="file" accept="image/*" capture="environment" hidden @change="shoot">
        <textarea ref="area" v-model="text" rows="1" :placeholder="placeholder" aria-label="Nachricht" @keydown="key" @paste="paste" />
        <button v-if="busy" class="stop" title="Stopp" @click="stop"><Icon name="stop" :size="14" />Stopp</button>
        <button v-if="!busy || canSend" class="primary send" :disabled="!canSend" :title="busy ? 'Während der Arbeit senden' : 'Senden'" aria-label="Senden" @click="submit"><Icon name="send" :size="16" /></button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.composer { padding: 8px 16px 14px; }
.box { max-width: 860px; margin: 0 auto; padding: 6px; display: flex; flex-direction: column; gap: 6px; box-shadow: 0 2px 10px rgba(0, 0, 0, 0.05); }
.box:focus-within { border-color: var(--accent); }
.row { display: flex; align-items: flex-end; gap: 4px; }
.row > button { flex: none; height: 34px; min-width: 34px; justify-content: center; }
textarea { flex: 1; min-width: 0; border: none !important; box-shadow: none !important; resize: none; padding: 7px 4px; max-height: 260px; min-height: 34px; line-height: 20px; background: transparent; }
textarea::placeholder { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.send { padding: 0 10px; }
.stop { color: var(--danger); border-color: color-mix(in srgb, var(--danger) 40%, var(--border)); padding: 0 10px; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; padding: 2px 2px 0; }
.chip { position: relative; overflow: hidden; display: inline-flex; align-items: center; gap: 6px; padding: 4px 4px 4px 8px; border: 1px solid var(--border); border-radius: 8px; background: var(--surface); font-size: 12.5px; max-width: 280px; }
.chip.error { border-color: color-mix(in srgb, var(--danger) 50%, var(--border)); color: var(--danger); }
.chip .nm { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
.chip button { padding: 3px; }
.thumb { width: 22px; height: 22px; object-fit: cover; border-radius: 4px; }
.bar { position: absolute; left: 0; bottom: 0; height: 2px; background: var(--accent); transition: width 0.2s; }
@media (pointer: coarse), (max-width: 600px) {
  .composer { padding: 6px 8px calc(8px + env(safe-area-inset-bottom)); }
  .box { padding: 4px; gap: 4px; }
  .row > button { height: 40px; min-width: 40px; }
  textarea { min-height: 40px; padding: 9px 4px; font-size: 16px; line-height: 22px; }
}
</style>
