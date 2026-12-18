<script setup lang="ts">
import { ref } from 'vue';
import { send } from '../orca';
import { store } from '../store';
import Icon from './Icon.vue';
import Spinner from './Spinner.vue';

const showLog = ref(false);
</script>

<template>
  <div v-if="store.setup.state === 'installing' || store.setup.state === 'idle'" class="banner">
    <Spinner />
    <span class="grow">{{ store.setup.message || 'Werkzeuge werden vorbereitet…' }}</span>
  </div>
  <div v-else-if="store.setup.state === 'error'" class="banner error">
    <Icon name="alert" />
    <div class="grow">
      <div>{{ store.setup.message || 'Die Einrichtung ist fehlgeschlagen.' }}</div>
      <button v-if="store.setup.log" class="ghost small" @click="showLog = !showLog">{{ showLog ? 'Log ausblenden' : 'Log anzeigen' }}</button>
      <pre v-if="showLog && store.setup.log">{{ store.setup.log }}</pre>
    </div>
    <button @click="send({ t: 'setup.retry' })">Erneut versuchen</button>
  </div>
  <div v-if="!store.env.bash" class="banner warn">
    <Icon name="alert" />
    <span class="grow">Keine Shell im Container: Der Agent kann nur die PancakeSlicer-Werkzeuge nutzen.</span>
  </div>
</template>
