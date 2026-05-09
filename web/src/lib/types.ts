export interface ToolCallFunction {
  name: string;
  arguments: string;
}

export interface ToolCall {
  id: string;
  type: string;
  function: ToolCallFunction;
}

export interface Message {
  role: 'user' | 'assistant' | 'system' | 'function' | 'tool';
  content: string | unknown[];
  tool_calls?: ToolCall[] | null;
  reasoning_content?: string | null;
  name?: string | null;
  tool_call_id?: string | null;
}

export interface Session {
  id: string;
  agent_name: string;
  messages: Message[];
  run_token: number;
  create_time: number;
}

export interface SessionSummary {
  id: string;
  agent_name: string;
  message_count: number;
  run_token: number;
  create_time: number;
  status: string;
}

export interface PromptRequest {
  content: string;
  agent_name?: string | null;
  provider?: string | null;
  model?: string | null;
  metadata?: Record<string, unknown>;
}

export interface PromptResponse {
  session: Session;
  assistant_message: Message | null;
}

export interface TokenEvent {
  content?: string | null;
  reasoning_content?: string | null;
}

export interface ToolCallStartEvent {
  tool_call_id: string;
  name: string;
  arguments: string;
}

export interface ToolCallResultEvent {
  tool_call_id: string;
  name: string;
  content: string;
}

export interface MessageCompleteEvent {
  message: Message;
}

export interface TurnEndEvent {
  session_id: string;
  message_count: number;
}

export interface ErrorEventPayload {
  message: string;
}

export interface ToolCallView {
  id: string;
  name: string;
  arguments: string;
  content: string;
  status: 'running' | 'done' | 'error';
}

export interface ChatMessageView {
  id: string;
  role: Message['role'];
  content: string;
  reasoning: string;
  toolCalls: ToolCallView[];
  pending?: boolean;
}
