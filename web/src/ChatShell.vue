<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { useMessage } from 'naive-ui';
import MessageComposer from './components/MessageComposer.vue';
import MessageList from './components/MessageList.vue';
import ProviderModelBar from './components/ProviderModelBar.vue';
import SessionSidebar from './components/SessionSidebar.vue';
import { cancelSession, closeSession, createSession, getSession, listSessions } from './lib/api';
import { streamMessage } from './lib/stream';
import type {
  ChatMessageView,
  Message,
  MessageCompleteEvent,
  Session,
  SessionSummary,
  TokenEvent,
  ToolCallResultEvent,
  ToolCallStartEvent,
  ToolCallView,
} from './lib/types';

const storagePrefix = 'stream-event-agent-web';
const messageApi = useMessage();

const sessions = ref<SessionSummary[]>([]);
const currentSession = ref<Session | null>(null);
const messages = ref<ChatMessageView[]>([]);
const loadingSessions = ref(false);
const loadingSession = ref(false);
const streaming = ref(false);
const provider = ref(localStorage.getItem(`${storagePrefix}:provider`) || '');
const model = ref(localStorage.getItem(`${storagePrefix}:model`) || '');
const agent = ref(localStorage.getItem(`${storagePrefix}:agent`) || '');
const abortController = ref<AbortController | null>(null);

const currentSessionId = computed(() => currentSession.value?.id || null);
const disabled = computed(() => loadingSession.value || streaming.value);

watch(provider, (value) => localStorage.setItem(`${storagePrefix}:provider`, value));
watch(model, (value) => localStorage.setItem(`${storagePrefix}:model`, value));
watch(agent, (value) => localStorage.setItem(`${storagePrefix}:agent`, value));

function contentToText(content: Message['content']): string {
  if (typeof content === 'string') {
    return content;
  }
  return JSON.stringify(content, null, 2);
}

function messageToView(message: Message, fallbackId: string): ChatMessageView {
  return {
    id: fallbackId,
    role: message.role,
    content: contentToText(message.content),
    reasoning: message.reasoning_content || '',
    toolCalls: (message.tool_calls || []).map((toolCall): ToolCallView => ({
      id: toolCall.id,
      name: toolCall.function.name,
      arguments: toolCall.function.arguments,
      content: '',
      status: 'running',
    })),
  };
}

function sessionMessagesToViews(session: Session): ChatMessageView[] {
  const views: ChatMessageView[] = [];
  for (const [index, message] of session.messages.entries()) {
    if (message.role === 'system') {
      continue;
    }
    if (message.role === 'tool' && message.tool_call_id) {
      const owner = [...views].reverse().find((item) => item.toolCalls.some((tool) => tool.id === message.tool_call_id));
      const tool = owner?.toolCalls.find((item) => item.id === message.tool_call_id);
      if (tool) {
        tool.content = contentToText(message.content);
        tool.status = 'done';
        continue;
      }
    }
    views.push(messageToView(message, `${session.id}-${index}`));
  }
  return views;
}

function mergeToolCalls(finalMessage: ChatMessageView, draftMessage: ChatMessageView): ChatMessageView {
  const mergedTools = finalMessage.toolCalls.map((tool) => {
    const existing = draftMessage.toolCalls.find((item) => item.id === tool.id);
    return existing ? { ...tool, content: existing.content, status: existing.status } : tool;
  });
  for (const tool of draftMessage.toolCalls) {
    if (!mergedTools.some((item) => item.id === tool.id)) {
      mergedTools.push(tool);
    }
  }
  return { ...finalMessage, id: draftMessage.id, toolCalls: mergedTools, pending: false };
}

function createLocalMessage(role: ChatMessageView['role'], content = ''): ChatMessageView {
  return {
    id: `local-${crypto.randomUUID()}`,
    role,
    content,
    reasoning: '',
    toolCalls: [],
  };
}

async function refreshSessions(): Promise<void> {
  loadingSessions.value = true;
  try {
    sessions.value = await listSessions();
  } catch (error) {
    messageApi.error(error instanceof Error ? error.message : String(error));
  } finally {
    loadingSessions.value = false;
  }
}

async function loadSession(sessionId: string): Promise<void> {
  loadingSession.value = true;
  try {
    const session = await getSession(sessionId);
    currentSession.value = session;
    messages.value = sessionMessagesToViews(session);
  } catch (error) {
    messageApi.error(error instanceof Error ? error.message : String(error));
  } finally {
    loadingSession.value = false;
  }
}

async function createAndSelectSession(): Promise<Session> {
  const session = await createSession(agent.value || null);
  currentSession.value = session;
  messages.value = sessionMessagesToViews(session);
  await refreshSessions();
  return session;
}

async function closeCurrentSession(sessionId: string): Promise<void> {
  try {
    await closeSession(sessionId);
    await refreshSessions();
    if (currentSession.value?.id === sessionId) {
      currentSession.value = null;
      messages.value = [];
    }
  } catch (error) {
    messageApi.error(error instanceof Error ? error.message : String(error));
  }
}

function ensureDraftMessage(): string {
  const draft = createLocalMessage('assistant');
  draft.pending = true;
  messages.value.push(draft);
  return draft.id;
}

function updateDraft(draftId: string, updater: (draft: ChatMessageView) => ChatMessageView): ChatMessageView | null {
  const index = messages.value.findIndex((item) => item.id === draftId);
  if (index < 0) {
    return null;
  }
  const nextDraft = updater(messages.value[index]);
  messages.value[index] = nextDraft;
  return nextDraft;
}

function applyToken(draftId: string, payload: TokenEvent): void {
  updateDraft(draftId, (draft) => ({
    ...draft,
    content: draft.content + (payload.content || ''),
    reasoning: draft.reasoning + (payload.reasoning_content || ''),
  }));
}

function applyToolStart(draftId: string, payload: ToolCallStartEvent): void {
  updateDraft(draftId, (draft) => {
    const existingIndex = draft.toolCalls.findIndex((tool) => tool.id === payload.tool_call_id);
    const nextToolCalls = [...draft.toolCalls];
    if (existingIndex >= 0) {
      nextToolCalls[existingIndex] = {
        ...nextToolCalls[existingIndex],
        name: payload.name,
        arguments: payload.arguments,
        status: 'running',
      };
    } else {
      nextToolCalls.push({
        id: payload.tool_call_id,
        name: payload.name,
        arguments: payload.arguments,
        content: '',
        status: 'running',
      });
    }
    return { ...draft, toolCalls: nextToolCalls };
  });
}

function applyToolResult(draftId: string, payload: ToolCallResultEvent): void {
  updateDraft(draftId, (draft) => {
    const existingIndex = draft.toolCalls.findIndex((tool) => tool.id === payload.tool_call_id);
    const nextToolCalls = [...draft.toolCalls];
    if (existingIndex >= 0) {
      nextToolCalls[existingIndex] = {
        ...nextToolCalls[existingIndex],
        content: payload.content,
        status: 'done',
      };
    } else {
      nextToolCalls.push({
        id: payload.tool_call_id,
        name: payload.name,
        arguments: '{}',
        content: payload.content,
        status: 'done',
      });
    }
    return { ...draft, toolCalls: nextToolCalls };
  });
}

function applyComplete(draftId: string, payload: MessageCompleteEvent): void {
  const index = messages.value.findIndex((item) => item.id === draftId);
  if (index < 0) {
    return;
  }
  const draft = messages.value[index];
  messages.value[index] = mergeToolCalls(messageToView(payload.message, draft.id), draft);
}

async function send(content: string): Promise<void> {
  let session = currentSession.value;
  if (!session) {
    session = await createAndSelectSession();
  }

  const userMessage = createLocalMessage('user', content);
  messages.value.push(userMessage);
  const draftId = ensureDraftMessage();
  streaming.value = true;
  abortController.value = new AbortController();

  try {
    await streamMessage(
      session.id,
      {
        content,
        provider: provider.value || null,
        model: model.value || null,
        agent_name: agent.value || null,
      },
      {
        token: (payload) => applyToken(draftId, payload),
        tool_call_start: (payload) => applyToolStart(draftId, payload),
        tool_call_result: (payload) => applyToolResult(draftId, payload),
        message_complete: (payload) => applyComplete(draftId, payload),
        error: (payload) => messageApi.error(payload.message),
      },
      abortController.value.signal,
    );
    await loadSession(session.id);
    await refreshSessions();
  } catch (error) {
    if (!(error instanceof DOMException && error.name === 'AbortError')) {
      messageApi.error(error instanceof Error ? error.message : String(error));
    }
    updateDraft(draftId, (draft) => ({ ...draft, pending: false }));
  } finally {
    streaming.value = false;
    abortController.value = null;
  }
}

async function cancel(): Promise<void> {
  abortController.value?.abort();
  if (currentSession.value) {
    try {
      await cancelSession(currentSession.value.id, agent.value || null);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : String(error));
    }
  }
}

onMounted(async () => {
  await refreshSessions();
  if (sessions.value.length) {
    await loadSession(sessions.value[0].id);
  }
});
</script>

<template>
  <div class="app-shell">
    <SessionSidebar
      class="sidebar"
      :sessions="sessions"
      :current-session-id="currentSessionId"
      :loading="loadingSessions"
      @create="createAndSelectSession"
      @refresh="refreshSessions"
      @select="loadSession"
      @close="closeCurrentSession"
    />
    <main class="main-pane">
      <ProviderModelBar
        class="toolbar"
        v-model:provider="provider"
        v-model:model="model"
        v-model:agent="agent"
        :disabled="disabled"
        @refresh-session="currentSessionId && loadSession(currentSessionId)"
      />
      <MessageList class="message-area" :messages="messages" :loading="loadingSession" />
      <MessageComposer class="composer-area" :disabled="disabled" :streaming="streaming" @send="send" @cancel="cancel" />
    </main>
  </div>
</template>
