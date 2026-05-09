import type { PromptRequest, PromptResponse, Session, SessionSummary } from './types';

const API_BASE = import.meta.env.VITE_API_BASE || '/api';

function endpoint(path: string): string {
  return `${API_BASE}${path}`.replace(/([^:]\/)\/+/g, '$1');
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(endpoint(path), {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...init?.headers,
    },
  });
  if (!response.ok) {
    const text = await response.text();
    throw new Error(text || `HTTP ${response.status}`);
  }
  return response.json() as Promise<T>;
}

export function listSessions(): Promise<SessionSummary[]> {
  return requestJson<SessionSummary[]>('/sessions?limit=100');
}

export function createSession(agentName?: string | null): Promise<Session> {
  return requestJson<Session>('/sessions', {
    method: 'POST',
    body: JSON.stringify({ agent_name: agentName || null }),
  });
}

export function getSession(sessionId: string): Promise<Session> {
  return requestJson<Session>(`/sessions/${encodeURIComponent(sessionId)}`);
}

export function closeSession(sessionId: string): Promise<Session> {
  return requestJson<Session>(`/sessions/${encodeURIComponent(sessionId)}/close`, { method: 'POST' });
}

export function cancelSession(sessionId: string, agentName?: string | null): Promise<{ ok: boolean }> {
  return requestJson<{ ok: boolean }>(`/sessions/${encodeURIComponent(sessionId)}/cancel`, {
    method: 'POST',
    body: JSON.stringify({ agent_name: agentName || null }),
  });
}

export function sendMessage(sessionId: string, payload: PromptRequest): Promise<PromptResponse> {
  return requestJson<PromptResponse>(`/sessions/${encodeURIComponent(sessionId)}/messages`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export { endpoint };
