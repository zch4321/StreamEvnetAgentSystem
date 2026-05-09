<script setup lang="ts">
import { ref } from 'vue';
import { Send, StopCircle } from '@vicons/ionicons5';
import { NButton, NIcon, NInput, NSpace, NTooltip } from 'naive-ui';

const props = defineProps<{
  disabled: boolean;
  streaming: boolean;
}>();

const emit = defineEmits<{
  send: [content: string];
  cancel: [];
}>();

const content = ref('');

function sendMessage(): void {
  const value = content.value.trim();
  if (!value || props.disabled) {
    return;
  }
  content.value = '';
  emit('send', value);
}

function handleKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Enter') {
    return;
  }
  if (event.shiftKey) {
    return;
  }
  if (event.isComposing || event.keyCode === 229) {
    return;
  }
  event.preventDefault();
  sendMessage();
}
</script>

<template>
  <div class="composer">
    <NInput
      v-model:value="content"
      type="textarea"
      :autosize="{ minRows: 2, maxRows: 8 }"
      placeholder="Message"
      :disabled="disabled"
      @keydown="handleKeydown"
    />
    <NSpace justify="end" size="small">
      <NTooltip>
        <template #trigger>
          <NButton circle :disabled="!streaming" @click="emit('cancel')">
            <template #icon><NIcon :component="StopCircle" /></template>
          </NButton>
        </template>
        Stop
      </NTooltip>
      <NTooltip>
        <template #trigger>
          <NButton circle type="primary" :disabled="disabled || !content.trim()" @click="sendMessage">
            <template #icon><NIcon :component="Send" /></template>
          </NButton>
        </template>
        Send
      </NTooltip>
    </NSpace>
  </div>
</template>

<style scoped>
.composer {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 12px;
  align-items: end;
}

@media (max-width: 640px) {
  .composer {
    grid-template-columns: 1fr;
  }
}
</style>
