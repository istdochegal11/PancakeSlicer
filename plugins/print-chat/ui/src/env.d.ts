declare module '*.vue' {
  import type { DefineComponent } from 'vue';
  const component: DefineComponent<object, object, unknown>;
  export default component;
}

interface OrcaBridge {
  postMessage(data: unknown): void;
  onMessage(callback: (data: unknown) => void): void;
  fetchFile(id: string): Promise<ArrayBuffer>;
  downloadFile(id: string, name: string): Promise<unknown>;
  importFile(id: string, name: string): Promise<unknown>;
}

interface Window {
  orca?: OrcaBridge;
}
