import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';
import { viteSingleFile } from 'vite-plugin-singlefile';

const preview = fileURLToPath(new URL('../../../web/src/preview', import.meta.url));

export default defineConfig({
  base: './',
  plugins: [vue(), viteSingleFile({ removeViteModuleLoader: true })],
  resolve: {
    alias: { '@preview': preview },
    dedupe: ['three', 'fflate'],
  },
  server: { fs: { allow: ['.', fileURLToPath(new URL('../../../web/src', import.meta.url))] } },
  worker: { format: 'es' },
  build: {
    outDir: '../print_chat',
    emptyOutDir: false,
    target: 'es2022',
    cssCodeSplit: false,
    assetsInlineLimit: 100_000_000,
    chunkSizeWarningLimit: 5000,
    rollupOptions: { input: 'ui.html' },
  },
});
