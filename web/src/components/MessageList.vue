<script setup lang="ts">
import { nextTick, ref, watch } from 'vue';
import { NEmpty, NScrollbar, NSpin, NTag } from 'naive-ui';
import type { ChatMessageView } from '../lib/types';
import MarkdownContent from './MarkdownContent.vue';
import ReasoningPanel from './ReasoningPanel.vue';
import ToolCallCard from './ToolCallCard.vue';

const props = defineProps<{
  messages: ChatMessageView[];
  loading: boolean;
}>();

const bottomRef = ref<HTMLElement | null>(null);

watch(
  () => props.messages.map((message) => `${message.id}:${message.content.length}:${message.reasoning.length}:${message.toolCalls.length}`).join('|'),
  async () => {
    await nextTick();
    bottomRef.value?.scrollIntoView({ block: 'end' });
  },
);

function roleLabel(role: ChatMessageView['role']): string {
  if (role === 'assistant') {
    return 'assistant';
  }
  if (role === 'tool') {
    return 'tool';
  }
  if (role === 'system') {
    return 'system';
  }
  return 'user';
}
</script>

<template>
  <NScrollbar class="message-list">
    <div class="message-list__inner">
      <NEmpty v-if="!messages.length && !loading" description="No messages" class="message-list__empty" />
      <article
        v-for="message in messages"
        :key="message.id"
        class="message"
        :class="[`message--${message.role}`, { 'message--pending': message.pending }]"
      >
        <div class="message__meta">
          <NTag size="small" :bordered="false">{{ roleLabel(message.role) }}</NTag>
          <NSpin v-if="message.pending" size="small" />
        </div>
        <ReasoningPanel :content="message.reasoning" />
        <MarkdownContent v-if="message.content" class="message__content" :content="message.content" />
        <div v-if="message.toolCalls.length" class="message__tools">
          <ToolCallCard v-for="tool in message.toolCalls" :key="tool.id" :tool="tool" />
        </div>
      </article>
      <div ref="bottomRef" class="message-list__bottom" />
    </div>
  </NScrollbar>
</template>

<style scoped>
.message-list {
  min-height: 0;
  height: 100%;
  overflow: hidden;
}

.message-list__inner {
  max-width: 980px;
  min-height: 100%;
  margin: 0 auto;
  padding: 20px 18px 28px;
}

.message-list__empty {
  margin-top: 80px;
}

.message {
  display: grid;
  gap: 10px;
  margin-bottom: 16px;
  padding: 14px 16px;
  border: 1px solid #dde3ea;
  border-radius: 6px;
  background: #ffffff;
}

.message--user {
  margin-left: min(18%, 180px);
  background: #eef6f1;
  border-color: #c8dfd0;
}

.message--assistant {
  margin-right: min(10%, 120px);
}

.message--tool {
  background: #f8fafc;
}

.message--pending {
  border-color: #9eb4ca;
}

.message__meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  min-height: 24px;
}

.message__content {
  color: #1f2933;
}

.message__tools {
  display: grid;
  gap: 8px;
}

.message-list__bottom {
  height: 1px;
}

@media (max-width: 720px) {
  .message-list__inner {
    padding: 14px 10px 22px;
  }

  .message,
  .message--user,
  .message--assistant {
    margin-left: 0;
    margin-right: 0;
  }
}
</style>
