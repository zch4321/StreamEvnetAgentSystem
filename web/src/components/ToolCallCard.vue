<script setup lang="ts">
import { computed } from 'vue';
import { NCode, NCollapse, NCollapseItem, NTag } from 'naive-ui';
import type { ToolCallView } from '../lib/types';

const props = defineProps<{
  tool: ToolCallView;
}>();

const tagType = computed(() => {
  if (props.tool.status === 'done') {
    return 'success';
  }
  if (props.tool.status === 'error') {
    return 'error';
  }
  return 'warning';
});
</script>

<template>
  <div class="tool-card">
    <div class="tool-card__header">
      <span class="tool-card__name">{{ tool.name }}</span>
      <NTag size="small" :type="tagType" round>{{ tool.status }}</NTag>
    </div>
    <NCollapse arrow-placement="right">
      <NCollapseItem title="Arguments" name="arguments">
        <NCode :code="tool.arguments || '{}'" language="json" word-wrap />
      </NCollapseItem>
      <NCollapseItem v-if="tool.content" title="Result" name="result">
        <NCode :code="tool.content" language="json" word-wrap />
      </NCollapseItem>
    </NCollapse>
  </div>
</template>

<style scoped>
.tool-card {
  border: 1px solid #d8dee8;
  border-radius: 6px;
  background: #ffffff;
  padding: 10px 12px;
}

.tool-card__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 24px;
}

.tool-card__name {
  min-width: 0;
  overflow-wrap: anywhere;
  font-weight: 600;
  color: #263238;
}
</style>
