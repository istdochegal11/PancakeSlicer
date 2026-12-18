import { reactive } from 'vue';
import { send, uid, waitFor } from './orca';
import type { FileRef, FromPlugin } from './protocol';
import { UPLOAD_CHUNK } from './protocol';

export type Upload = {
  uid: string;
  name: string;
  size: number;
  sent: number;
  state: 'queued' | 'uploading' | 'done' | 'error' | 'cancelled';
  error?: string;
  file?: FileRef;
  preview?: string;
  source: File;
  chat: string;
};

function base64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onerror = () => reject(r.error ?? new Error('Lesefehler'));
    r.onload = () => {
      const s = String(r.result ?? '');
      resolve(s.slice(s.indexOf(',') + 1));
    };
    r.readAsDataURL(blob);
  });
}

export function makeUpload(file: File, chat: string): Upload {
  const u = reactive<Upload>({ uid: uid(), name: file.name || 'datei', size: file.size, sent: 0, state: 'queued', source: file, chat });
  if (file.type.startsWith('image/')) {
    try { u.preview = URL.createObjectURL(file); } catch { }
  }
  return u;
}

export function releaseUpload(u: Upload) {
  if (u.preview) URL.revokeObjectURL(u.preview);
}

export async function runUpload(u: Upload) {
  if (u.state !== 'queued') return;
  u.state = 'uploading';
  const stopped = () => (u.state as Upload['state']) === 'cancelled';
  const failed = (m: FromPlugin) => (m.t === 'upload.error' && m.uid === u.uid ? new Error(m.message) : undefined);
  try {
    const ready = waitFor<true | Error>((m) => (m.t === 'upload.ready' && m.uid === u.uid ? true : failed(m)), 30000);
    send({ t: 'upload.begin', chat: u.chat, uid: u.uid, name: u.name, size: u.size });
    const begun = await ready;
    if (begun instanceof Error) throw begun;
    for (let off = 0, seq = 0; off < u.size; off += UPLOAD_CHUNK, seq++) {
      if (stopped()) return;
      const data = await base64(u.source.slice(off, off + UPLOAD_CHUNK));
      const n = seq;
      const ack = waitFor<true | Error>((m) => (m.t === 'upload.ack' && m.uid === u.uid && m.seq === n ? true : failed(m)), 120000);
      send({ t: 'upload.chunk', uid: u.uid, seq: n, data });
      const r = await ack;
      if (r instanceof Error) throw r;
      u.sent = Math.min(u.size, off + UPLOAD_CHUNK);
    }
    if (stopped()) return;
    const done = waitFor<FileRef | Error>((m) => (m.t === 'upload.done' && m.uid === u.uid ? m.file : failed(m)), 120000);
    send({ t: 'upload.end', uid: u.uid });
    const r = await done;
    if (r instanceof Error) throw r;
    u.file = r;
    u.sent = u.size;
    u.state = 'done';
  } catch (e) {
    if (stopped()) return;
    u.state = 'error';
    u.error = e instanceof Error ? e.message : String(e);
  }
}

export function cancelUpload(u: Upload) {
  const was = u.state;
  if (was === 'uploading' || was === 'queued' || was === 'done') {
    u.state = 'cancelled';
    if (was !== 'queued') send({ t: 'upload.cancel', uid: u.uid });
  }
  releaseUpload(u);
}
