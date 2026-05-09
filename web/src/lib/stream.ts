import { endpoint } from './api';
import type {
  ErrorEventPayload,
  MessageCompleteEvent,
  PromptRequest,
  TokenEvent,
  ToolCallResultEvent,
  ToolCallStartEvent,
  TurnEndEvent,
} from './types';

export interface StreamHandlers {
  token?: (payload: TokenEvent) => void;
  tool_call_start?: (payload: ToolCallStartEvent) => void;
  tool_call_result?: (payload: ToolCallResultEvent) => void;
  message_complete?: (payload: MessageCompleteEvent) => void;
  turn_end?: (payload: TurnEndEvent) => void;
  error?: (payload: ErrorEventPayload) => void;
}

interface ParsedSseEvent {
  event: string;
  data: unknown;
}

function parseSseBlock(block: string): ParsedSseEvent | null {
  let event = 'message';
  const dataLines: string[] = [];
  for (const line of block.split(/\r?\n/)) {
    if (!line || line.startsWith(':')) {
      continue;
    }
    if (line.startsWith('event:')) {
      event = line.slice('event:'.length).trim();
      continue;
    }
    if (line.startsWith('data:')) {
      dataLines.push(line.slice('data:'.length).trimStart());
    }
  }
  if (!dataLines.length) {
    return null;
  }
  const rawData = dataLines.join('\n');
  try {
    return { event, data: JSON.parse(rawData) };
  } catch {
    return { event, data: rawData };
  }
}

function dispatchEvent(parsed: ParsedSseEvent, handlers: StreamHandlers): void {
  switch (parsed.event) {
    case 'token':
      handlers.token?.(parsed.data as TokenEvent);
      break;
    case 'tool_call_start':
      handlers.tool_call_start?.(parsed.data as ToolCallStartEvent);
      break;
    case 'tool_call_result':
      handlers.tool_call_result?.(parsed.data as ToolCallResultEvent);
      break;
    case 'message_complete':
      handlers.message_complete?.(parsed.data as MessageCompleteEvent);
      break;
    case 'turn_end':
      handlers.turn_end?.(parsed.data as TurnEndEvent);
      break;
    case 'error':
      handlers.error?.(parsed.data as ErrorEventPayload);
      break;
  }
}

export async function streamMessage(
  sessionId: string,
  payload: PromptRequest,
  handlers: StreamHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const response = await fetch(endpoint(`/sessions/${encodeURIComponent(sessionId)}/messages/stream`), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal,
  });
  if (!response.ok || !response.body) {
    const text = await response.text();
    throw new Error(text || `HTTP ${response.status}`);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  while (true) {
    const { done, value } = await reader.read();
    if (done) {
      break;
    }
    buffer += decoder.decode(value, { stream: true });
    const blocks = buffer.split(/\r?\n\r?\n/);
    buffer = blocks.pop() || '';
    for (const block of blocks) {
      const parsed = parseSseBlock(block);
      if (parsed) {
        dispatchEvent(parsed, handlers);
      }
    }
  }

  buffer += decoder.decode();
  const parsed = parseSseBlock(buffer.trim());
  if (parsed) {
    dispatchEvent(parsed, handlers);
  }
}
