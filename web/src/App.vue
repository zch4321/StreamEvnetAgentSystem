<script setup lang="ts">
import { NConfigProvider, NMessageProvider, NNotificationProvider } from 'naive-ui';
import ChatShell from './ChatShell.vue';
</script>

<template>
  <NConfigProvider>
    <NNotificationProvider>
      <NMessageProvider>
        <ChatShell />
      </NMessageProvider>
    </NNotificationProvider>
  </NConfigProvider>
</template>
