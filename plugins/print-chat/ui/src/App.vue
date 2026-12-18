<script setup lang="ts">
import { computed, ref } from 'vue';
import AccountMenu from './components/AccountMenu.vue';
import AuthGate from './components/AuthGate.vue';
import ChatView from './components/ChatView.vue';
import Icon from './components/Icon.vue';
import SettingsDialog from './components/SettingsDialog.vue';
import SetupBanner from './components/SetupBanner.vue';
import Sidebar from './components/Sidebar.vue';
import Spinner from './components/Spinner.vue';
import Toasts from './components/Toasts.vue';
import { currentChat, store } from './store';

const sidebar = ref(false);
const settings = ref(false);
const title = computed(() => currentChat()?.title || (store.current ? 'Neuer Chat' : 'Druck-Chat'));
</script>

<template>
  <div class="app">
    <div v-if="!store.bridge" class="center"><Icon name="alert" :size="22" /><p>Diese Seite läuft nur innerhalb von PancakeSlicer.</p></div>
    <div v-else-if="!store.ready" class="center"><Spinner large /><span class="muted">Verbinde…</span></div>
    <template v-else-if="store.auth.state !== 'signed_in'">
      <AuthGate />
    </template>
    <template v-else>
      <Sidebar :open="sidebar" @close="sidebar = false" />
      <main class="main">
        <header class="topbar">
          <button class="icon burger" aria-label="Chats" @click="sidebar = true"><Icon name="menu" :size="18" /></button>
          <span class="title">{{ title }}</span>
          <button class="icon" title="Einstellungen" aria-label="Einstellungen" @click="settings = true"><Icon name="gear" :size="18" /></button>
          <AccountMenu />
        </header>
        <SetupBanner />
        <ChatView />
      </main>
    </template>
    <SettingsDialog v-if="settings" @close="settings = false" />
    <Toasts />
  </div>
</template>

<style>
@media (max-width: 720px) { .burger { display: inline-flex !important; } }
</style>
