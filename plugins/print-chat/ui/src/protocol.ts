export type AuthState = {
  state: 'unknown' | 'checking' | 'signed_out' | 'starting' | 'login_url' | 'verifying' | 'signed_in' | 'error';
  url?: string;
  email?: string;
  org?: string;
  plan?: string;
  expires?: string | null;
  message?: string;
};

export type SetupState = {
  state: 'idle' | 'installing' | 'ready' | 'error';
  message?: string;
  log?: string;
};

export type ProjectRef = { id: string; name: string };

export type ChatSummary = { id: string; title: string; created: number; updated: number; busy: boolean; project: ProjectRef | null };

export type FileRef = { name: string; path: string; size: number };

export type ToolPart = {
  type: 'tool';
  id: string;
  name: string;
  input: string;
  status: 'running' | 'done' | 'error';
  output?: string;
  images?: string[];
};

export type Part = { type: 'text'; text: string } | { type: 'thinking'; text: string } | ToolPart;

export type UserItem = { id: string; role: 'user'; text: string; files: FileRef[]; at: number };
export type AssistantItem = {
  id: string;
  role: 'assistant';
  parts: Part[];
  refs: Record<string, string>;
  at: number;
  done: boolean;
  error?: string;
};
export type SystemItem = { id: string; role: 'system'; text: string; level: 'info' | 'error'; at: number };
export type TriggerItem = { id: string; role: 'trigger'; text: string; wait: string; note: string; at: number };
export type Item = UserItem | AssistantItem | SystemItem | TriggerItem;

export type Wait = {
  id: string;
  text: string;
  note: string;
  status: 'pending' | 'due';
  created: number;
  at?: number;
  not_before?: number;
  expires?: number;
  last?: unknown;
  error?: string;
};

export type Settings = { instructions: string; model: string; token: string; cleanup_days: number };

export type Env = { bash: boolean; server: boolean; version: string };

export type PrintablesState = { connected: boolean; user?: string; url?: string; busy?: boolean; error?: string };

export type FileKind = 'model' | 'gcode' | 'image' | 'pdf' | 'other';

export type ToPlugin =
  | { t: 'hello' }
  | { t: 'auth.status' }
  | { t: 'auth.login' }
  | { t: 'auth.code'; code: string }
  | { t: 'auth.cancel' }
  | { t: 'auth.logout' }
  | { t: 'setup.retry' }
  | { t: 'chat.new'; project?: boolean; req?: string }
  | { t: 'chat.open'; chat: string }
  | { t: 'chat.delete'; chat: string }
  | { t: 'chat.rename'; chat: string; title: string }
  | { t: 'chat.project'; chat: string; bind: boolean }
  | { t: 'send'; chat: string; text: string; uploads: string[] }
  | { t: 'interrupt'; chat: string }
  | { t: 'wait.cancel'; chat: string; id: string }
  | { t: 'upload.begin'; chat: string; uid: string; name: string; size: number }
  | { t: 'upload.chunk'; uid: string; seq: number; data: string }
  | { t: 'upload.end'; uid: string }
  | { t: 'upload.cancel'; uid: string }
  | { t: 'file.resolve'; req: string; chat: string; path?: string; snap?: string }
  | { t: 'settings.get' }
  | { t: 'settings.save'; settings: Settings }
  | { t: 'printables.status' }
  | { t: 'printables.login' }
  | { t: 'printables.code'; code: string }
  | { t: 'printables.cancel' }
  | { t: 'printables.logout' };

export type FromPlugin =
  | { t: 'state'; auth: AuthState; setup: SetupState; chats: ChatSummary[]; settings: Settings; env: Env; project: ProjectRef | null; printables?: PrintablesState }
  | { t: 'project'; project: ProjectRef | null }
  | { t: 'auth'; auth: AuthState }
  | { t: 'setup'; setup: SetupState }
  | { t: 'chats'; chats: ChatSummary[] }
  | { t: 'chat'; chat: ChatSummary; items: Item[]; waits?: Wait[]; req?: string }
  | { t: 'waits'; chat: string; waits: Wait[] }
  | { t: 'item'; chat: string; item: Item }
  | { t: 'busy'; chat: string; busy: boolean }
  | { t: 'upload.ready'; uid: string }
  | { t: 'upload.ack'; uid: string; seq: number }
  | { t: 'upload.done'; uid: string; file: FileRef }
  | { t: 'upload.error'; uid: string; message: string }
  | { t: 'file'; req: string; ok: true; id: string; name: string; size: number; kind: FileKind; ext: string; previewId?: string }
  | { t: 'file'; req: string; ok: false; message: string }
  | { t: 'settings'; settings: Settings }
  | { t: 'printables'; printables: PrintablesState }
  | { t: 'toast'; level: 'info' | 'error'; text: string };

export const UPLOAD_CHUNK = 4 * 1024 * 1024;
export const MODEL_EXT = ['stl', '3mf', 'obj', 'ply', 'glb', 'gltf', 'step', 'stp'];
export const GCODE_EXT = ['gcode', 'gcode.3mf'];
export const IMAGE_EXT = ['png', 'jpg', 'jpeg', 'webp', 'gif', 'svg'];
