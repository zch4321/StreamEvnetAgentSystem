<script setup lang="ts">
import { Add, Close, Refresh } from '@vicons/ionicons5';
import { NButton, NEmpty, NIcon, NScrollbar, NSpace, NSpin, NTooltip } from 'naive-ui';
import type { SessionSummary } from '../lib/types';

defineProps<{
  sessions: SessionSummary[];
  currentSessionId: string | null;
  loading: boolean;
}>();

const emit = defineEmits<{
  create: [];
  refresh: [];
  select: [sessionId: string];
  close: [sessionId: string];
}>();

function formatTime(value: number): string {
  const date = new Date(value * 1000);
  if (Number.isNaN(date.getTime())) {
    return '';
  }
  return date.toLocaleString();
}
</script>

<template>
  <aside class="sidebar-panel">
    <div class="sidebar-panel__header">
      <div>
        <div class="sidebar-panel__title">Sessions</div>
        <div class="sidebar-panel__subtitle">{{ sessions.length }} total</div>
      </div>
      <NSpace size="small">
        <NTooltip>
          <template #trigger>
            <NButton size="small" circle quaternary :disabled="loading" @click="emit('refresh')">
              <template #icon><NIcon :component="Refresh" /></template>
            </NButton>
          </template>
          Refresh
        </NTooltip>
        <NTooltip>
          <template #trigger>
            <NButton size="small" circle type="primary" :disabled="loading" @click="emit('create')">
              <template #icon><NIcon :component="Add" /></template>
            </NButton>
          </template>
          New session
        </NTooltip>
      </NSpace>
    </div>

    <NSpin :show="loading" class="sidebar-panel__body">
      <NScrollbar class="session-scroll">
        <NEmpty v-if="!sessions.length" description="No sessions" class="session-empty" />
        <button
          v-for="session in sessions"
          :key="session.id"
          type="button"
          class="session-item"
          :class="{ 'session-item--active': session.id === currentSessionId }"
          @click="emit('select', session.id)"
        >
          <div class="session-item__main">
            <div class="session-item__id">{{ session.id }}</div>
            <div class="session-item__meta">
              {{ session.agent_name }} · {{ session.message_count }} messages
            </div>
            <div class="session-item__time">{{ formatTime(session.create_time) }}</div>
          </div>
          <NTooltip>
            <template #trigger>
              <NButton
                size="tiny"
                circle
                quaternary
                :disabled="session.status === 'closed'"
                @click.stop="emit('close', session.id)"
              >
                <template #icon><NIcon :component="Close" /></template>
              </NButton>
            </template>
            Close
          </NTooltip>
        </button>
      </NScrollbar>
    </NSpin>
  </aside>
</template>

<style scoped>
.sidebar-panel {
  min-height: 0;
  height: 100%;
  overflow: hidden;
  display: grid;
  grid-template-rows: var(--topbar-height) minmax(0, 1fr);
}

.sidebar-panel__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  height: var(--topbar-height);
  min-height: var(--topbar-height);
  padding: 10px 14px;
  overflow: hidden;
  border-bottom: 1px solid #e1e5ea;
}

.sidebar-panel__title {
  font-size: 15px;
  font-weight: 700;
  color: #1f2933;
}

.sidebar-panel__subtitle {
  margin-top: 2px;
  font-size: 12px;
  color: #7b8794;
}

.sidebar-panel__body,
.session-scroll {
  min-height: 0;
  height: 100%;
  overflow: hidden;
}

.sidebar-panel__body :deep(.n-spin-container),
.sidebar-panel__body :deep(.n-spin-content) {
  min-height: 0;
  height: 100%;
}

.session-empty {
  margin-top: 36px;
}

.session-item {
  width: calc(100% - 16px);
  min-height: 84px;
  margin: 8px;
  padding: 10px 8px 10px 12px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: inherit;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 8px;
  text-align: left;
  cursor: pointer;
}

.session-item:hover {
  background: #f2f5f8;
}

.session-item--active {
  border-color: #6b8fb3;
  background: #eef4fa;
}

.session-item__main {
  min-width: 0;
}

.session-item__id {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 650;
  color: #1f2933;
}

.session-item__meta,
.session-item__time {
  margin-top: 4px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
  color: #697586;
}
</style>
