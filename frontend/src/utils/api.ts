import { QueryRequest, QueryResponse, MessageMeta } from '../types';

const DEFAULT_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? '').trim();

function buildApiUrl(baseUrl: string, path: string): string {
  const normalizedBase = baseUrl.trim().replace(/\/+$/, '');
  return `${normalizedBase}${path}`;
}

function extractErrorDetail(payload: unknown, fallback: string): string {
  if (typeof payload !== 'object' || payload === null) return fallback;
  const detail = (payload as { detail?: unknown }).detail;
  if (typeof detail === 'string' && detail.trim()) return detail;
  return fallback;
}

/** Extract the primary answer from a backend response. */
export function extractAnswer(response: QueryResponse): string {
  if (response.answer) return response.answer;
  if (response.result) return response.result;
  if (response.generated_answer) return response.generated_answer;
  return '응답을 처리할 수 없습니다.';
}

/** Extract optional agent metadata for the chat UI. */
export function extractMeta(response: QueryResponse): MessageMeta {
  return {
    task_route: response.task_route,
    query_type: response.query_type,
    used_agent_query: response.used_agent_query,
    drift_detected: response.drift_detected,
    agent_query: response.agent_query,
  };
}

/** Send a query to the backend API. */
export async function sendQuery(
  message: string,
  options: {
    baseUrl?: string;
    trace?: boolean;
    signal?: AbortSignal;
  } = {}
): Promise<QueryResponse> {
  const { baseUrl = DEFAULT_BASE_URL, trace = false, signal } = options;
  const url = buildApiUrl(baseUrl, '/api/finance/qa');

  const request: QueryRequest = {
    user_id: 'chat-ui',
    original_query: message,
    locale: 'ko-KR',
  };

  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
  };
  if (trace) headers['X-Agent-Trace'] = '1';

  const response = await fetch(url, {
    method: 'POST',
    headers,
    body: JSON.stringify(request),
    signal,
  });

  if (!response.ok) {
    const errorData: unknown = await response.json().catch(() => undefined);
    throw new Error(
      extractErrorDetail(
        errorData,
        `HTTP ${response.status}: ${response.statusText || 'request failed'}`
      )
    );
  }

  return (await response.json()) as QueryResponse;
}

/** Liveness check. */
export async function checkHealth(baseUrl: string = DEFAULT_BASE_URL): Promise<boolean> {
  try {
    const response = await fetch(buildApiUrl(baseUrl, '/api/finance/health'), {
      method: 'GET',
    });
    return response.ok;
  } catch {
    return false;
  }
}

