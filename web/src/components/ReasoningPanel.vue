<script setup lang="ts">
import { NCollapse, NCollapseItem } from 'naive-ui';
import MarkdownContent from './MarkdownContent.vue';

defineProps<{
  content: string;
}>();
</script>

<template>
  <NCollapse v-if="content" class="reasoning" arrow-placement="right">
    <NCollapseItem title="Reasoning" name="reasoning">
      <MarkdownContent class="reasoning__content" :content="content" />
    </NCollapseItem>
  </NCollapse>
</template>

<style scoped>
.reasoning {
  border-left: 3px solid #8aa0b8;
  padding-left: 10px;
}

.reasoning__content {
  color: #52606d;
}
</style>
