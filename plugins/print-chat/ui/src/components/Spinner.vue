<script setup lang="ts">
defineProps<{ large?: boolean }>();
</script>

<template>
  <span class="spinner" :class="{ lg: large }" role="status" aria-label="Lädt" />
</template>
