<script setup lang="ts">
import { NButton, NInput } from 'naive-ui';

defineProps<{
  provider: string;
  model: string;
  agent: string;
  disabled: boolean;
}>();

const emit = defineEmits<{
  'update:provider': [value: string];
  'update:model': [value: string];
  'update:agent': [value: string];
  refreshSession: [];
}>();
</script>

<template>
  <div class="model-bar">
    <div class="model-bar__fields">
      <label class="model-field">
        <span class="model-field__label">Provider</span>
        <NInput
          :value="provider"
          size="small"
          placeholder="auto"
          :disabled="disabled"
          @update:value="emit('update:provider', $event)"
        />
      </label>
      <label class="model-field">
        <span class="model-field__label">Model</span>
        <NInput
          :value="model"
          size="small"
          placeholder="agent default"
          :disabled="disabled"
          @update:value="emit('update:model', $event)"
        />
      </label>
      <label class="model-field">
        <span class="model-field__label">Agent</span>
        <NInput
          :value="agent"
          size="small"
          placeholder="default agent"
          :disabled="disabled"
          @update:value="emit('update:agent', $event)"
        />
      </label>
    </div>
    <NButton size="small" :disabled="disabled" @click="emit('refreshSession')">Reload</NButton>
  </div>
</template>

<style scoped>
.model-bar {
  height: 100%;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 12px;
  align-items: center;
}

.model-bar__fields {
  min-width: 0;
  display: grid;
  grid-template-columns: repeat(3, minmax(120px, 1fr));
  gap: 12px;
  align-items: center;
}

.model-field {
  min-width: 0;
  display: grid;
  gap: 4px;
}

.model-field__label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
  line-height: 16px;
  font-weight: 650;
  color: #52606d;
}

@media (max-width: 820px) {
  .model-bar,
  .model-bar__fields {
    grid-template-columns: 1fr;
  }

  .model-bar {
    height: auto;
    overflow: visible;
  }
}
</style>
