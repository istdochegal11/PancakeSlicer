import { createApp } from 'vue';
import App from './App.vue';
import { connect, listen, send } from './orca';
import { handle, store } from './store';
import './styles.css';

async function boot() {
  if (import.meta.env.DEV && !window.orca) (await import('./devmock')).install();
  createApp(App).mount('#app');
  const bridge = window.orca;
  if (!bridge) {
    store.bridge = false;
    return;
  }
  connect(bridge);
  listen(handle);
  send({ t: 'hello' });
}

void boot();
