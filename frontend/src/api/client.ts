/**
 * SLOKern Frontend API Client
 * Typed fetch client connecting the React UI to the Python control plane.
 * Authority: Aligned with AGENTS.md Section 3, 11, and DEC-0014
 */

import type {
  HealthResponse,
  SmokeTestResponse,
  SmokeTestArtifactResponse,
  RuntimeProfileResponse,
  ReportSummaryResponse,
  SingleRunDispatchResponse,
  RunStatusResponse,
  RunProgressEvent,
  VerificationRecord,
  ReportArtifact,
} from '../types/contracts';
import type { UICandidate, UIExperiment } from '../lib/adapters/viewModel';

export type ApiErrorKind =
  | 'UNREACHABLE'
  | 'HTTP_ERROR'
  | 'CORS_ERROR'
  | 'TIMEOUT'
  | 'INVALID_PAYLOAD'
  | 'UNKNOWN';

export class ApiClientError extends Error {
  readonly kind: ApiErrorKind;
  readonly status: number;
  readonly endpoint?: string;
  readonly details?: unknown;

  constructor(
    message: string,
    kind: ApiErrorKind = 'UNKNOWN',
    status: number = 0,
    endpoint?: string,
    details?: unknown
  ) {
    super(message);
    this.name = 'ApiClientError';
    this.kind = kind;
    this.status = status;
    this.endpoint = endpoint;
    this.details = details;
  }
}

/**
 * Resolves the API base URL centrally without hardcoding machine-specific IP addresses.
 *
 * Rules:
 * 1. In browser environments (window defined):
 *    - Always default to relative paths ("") so requests (/api/...) go through the same-origin reverse proxy.
 *    - If an explicit VITE_API_URL or VITE_API_BASE_URL is provided, guard against:
 *      a) Inference server ports (:8000 or :11434) -> fallback to relative proxy ("").
 *      b) Loopback addresses (localhost or 127.0.0.1) -> fallback to relative proxy ("") because in hybrid
 *         WSL2/Windows or multi-device environments, browser-side loopback refers to the client device,
 *         not the host serving the app.
 *      c) Non-loopback external URLs (e.g. https://api.slokern.ai) are preserved.
 * 2. In non-browser environments (Node.js test runners):
 *    - If explicit VITE_API_URL/VITE_API_BASE_URL is provided, use it (sanitized).
 *    - Otherwise, default to loopback control-plane on port 8001 (http://127.0.0.1:8001).
 */
export function resolveApiBase(): string {
  const runtimeEnv = (typeof import.meta !== 'undefined' ? (import.meta as any).env : null) || {};
  const explicit = runtimeEnv.VITE_API_URL || runtimeEnv.VITE_API_BASE_URL;

  const isBrowser = typeof window !== 'undefined' && Boolean(window.location);

  if (isBrowser) {
    if (explicit && typeof explicit === 'string' && explicit.trim() !== '') {
      const trimmed = explicit.trim().replace(/\/+$/, '');
      // Guard against inference server ports
      if (trimmed.endsWith(':8000') || trimmed.endsWith(':11434')) {
        if (typeof console !== 'undefined' && console.warn) {
          console.warn(
            `[SLOKern API] Warning: VITE_API_URL (${trimmed}) points to an inference server port (8000/11434), not the SLOKern control plane API (port 8001). Defaulting to relative proxy.`
          );
        }
        return '';
      }
      // Guard against loopback in browser: loopback cannot cross WSL2 boundary
      if (trimmed.includes('127.0.0.1') || trimmed.includes('localhost')) {
        return '';
      }
      return trimmed;
    }
    return '';
  }

  // Non-browser / Node.js test environments
  if (explicit && typeof explicit === 'string' && explicit.trim() !== '') {
    const trimmed = explicit.trim().replace(/\/+$/, '');
    if (trimmed.endsWith(':8000') || trimmed.endsWith(':11434')) {
      return '';
    }
    return trimmed;
  }

  return 'http://127.0.0.1:8001';
}

/**
 * Classifies fetch exceptions into actionable error categories:
 * - CORS/preflight rejection
 * - Network failure / backend unreachable
 * - Request timeout
 * - Generic communication failure
 */
export function classifyFetchError(err: any, url: string, endpoint: string): ApiClientError {
  if (err instanceof ApiClientError) return err;

  if (err?.name === 'AbortError' || err?.name === 'TimeoutError') {
    return new ApiClientError(
      `Request to ${endpoint} timed out. The backend server may be busy or overloaded.`,
      'TIMEOUT',
      0,
      endpoint
    );
  }

  const msg = err?.message || '';
  const isNetworkFailure =
    msg.includes('NetworkError') ||
    msg.includes('Failed to fetch') ||
    msg.includes('Network request failed') ||
    msg.includes('fetch failed') ||
    err?.name === 'TypeError';

  const isBrowser = typeof window !== 'undefined' && Boolean(window.location);
  const isCrossOrigin =
    isBrowser &&
    url.startsWith('http') &&
    !url.startsWith(window.location.origin);

  if (isCrossOrigin && isNetworkFailure) {
    return new ApiClientError(
      `CORS/Preflight failure communicating with backend at ${url}. Browser origin '${window.location.origin}' could not complete the request. Ensure the backend CORS configuration allows this origin.`,
      'CORS_ERROR',
      0,
      endpoint,
      { originalError: msg, origin: window.location.origin, targetUrl: url }
    );
  }

  if (isNetworkFailure) {
    return new ApiClientError(
      `SLOKern backend is unreachable at ${endpoint}. Ensure the control-plane API is running on port 8001.`,
      'UNREACHABLE',
      0,
      endpoint,
      { originalError: msg, targetUrl: url }
    );
  }

  return new ApiClientError(
    msg || `Communication failed with ${endpoint}`,
    'UNKNOWN',
    0,
    endpoint,
    { originalError: msg }
  );
}

export interface RequestOptions extends RequestInit {
  timeoutMs?: number;
}

export async function request<T>(endpoint: string, options: RequestOptions = {}): Promise<T> {
  const apiBase = resolveApiBase();
  const url = `${apiBase}${endpoint}`;
  const timeoutMs = options.timeoutMs ?? 30000;

  const controller = new AbortController();
  const userSignal = options.signal;
  let timer: any = null;

  if (userSignal) {
    userSignal.addEventListener('abort', () => controller.abort());
  }

  timer = setTimeout(() => {
    controller.abort(new Error(`Request timeout after ${timeoutMs}ms`));
  }, timeoutMs);

  const headers = {
    'Content-Type': 'application/json',
    ...(options.headers || {}),
  };

  try {
    const res = await fetch(url, {
      ...options,
      headers,
      signal: controller.signal,
    });

    if (!res.ok) {
      let errMsg = `HTTP ${res.status} ${res.statusText}`;
      let errPayload: any = null;
      try {
        errPayload = await res.json();
        if (errPayload?.error) errMsg = errPayload.error;
      } catch {
        // Response body is not JSON
      }

      // Handle reverse proxy 502/503/504 backend-unreachable response
      if (
        (res.status === 502 || res.status === 503 || res.status === 504) &&
        (errPayload?.code === 'BACKEND_UNREACHABLE' ||
          errMsg.toLowerCase().includes('unreachable') ||
          errMsg.toLowerCase().includes('bad gateway') ||
          errMsg.toLowerCase().includes('gateway timeout'))
      ) {
        throw new ApiClientError(
          `SLOKern backend control-plane is unreachable. Ensure the backend server is running on port 8001.`,
          'UNREACHABLE',
          res.status,
          endpoint,
          errPayload
        );
      }

      throw new ApiClientError(errMsg, 'HTTP_ERROR', res.status, endpoint, errPayload);
    }

    try {
      return (await res.json()) as T;
    } catch (parseErr: any) {
      throw new ApiClientError(
        `Invalid response payload from ${endpoint}: expected JSON but received unparseable response.`,
        'INVALID_PAYLOAD',
        res.status,
        endpoint,
        { parseError: parseErr?.message }
      );
    }
  } catch (err: any) {
    if (err instanceof ApiClientError) throw err;
    throw classifyFetchError(err, url, endpoint);
  } finally {
    if (timer) clearTimeout(timer);
  }
}

export async function checkHealth(adapter?: string): Promise<HealthResponse> {
  const query = adapter ? `?adapter=${encodeURIComponent(adapter)}` : '';
  return request<HealthResponse>(`/api/health${query}`, { method: 'GET' });
}

export async function getRuntimeProfile(): Promise<RuntimeProfileResponse> {
  return request<RuntimeProfileResponse>('/api/runtime', { method: 'GET' });
}

export async function getLatestSmokeTest(): Promise<SmokeTestArtifactResponse> {
  return request<SmokeTestArtifactResponse>('/api/smoke-test/latest', { method: 'GET' });
}

export async function listExperiments(): Promise<UIExperiment[]> {
  return request<UIExperiment[]>('/api/experiments', { method: 'GET' });
}

export async function getExperimentDetail(experimentId: string): Promise<any> {
  return request<any>(`/api/experiments/${encodeURIComponent(experimentId)}`, { method: 'GET' });
}

export async function getExperimentCandidates(experimentId: string): Promise<UICandidate[]> {
  return request<UICandidate[]>(`/api/experiments/${encodeURIComponent(experimentId)}/candidates`, {
    method: 'GET',
  });
}

export async function getExperimentVerification(experimentId: string): Promise<VerificationRecord> {
  return request<VerificationRecord>(
    `/api/experiments/${encodeURIComponent(experimentId)}/verification`,
    { method: 'GET' }
  );
}

export async function listReports(): Promise<ReportSummaryResponse[]> {
  return request<ReportSummaryResponse[]>('/api/reports', { method: 'GET' });
}

export async function runSmokeProbe(
  adapter?: string,
  prompt: string = 'SLOKern preflight smoke test probe.'
): Promise<SmokeTestResponse> {
  return request<SmokeTestResponse>('/api/smoke-test', {
    method: 'POST',
    body: JSON.stringify({ adapter, prompt }),
  });
}

export async function launchSingleRun(payload: Record<string, any>): Promise<SingleRunDispatchResponse> {
  return request<SingleRunDispatchResponse>('/api/runs/single', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function getRunStatus(runId: string): Promise<RunStatusResponse> {
  return request<RunStatusResponse>(`/api/runs/${encodeURIComponent(runId)}`, {
    method: 'GET',
  });
}

export async function listRecentRuns(): Promise<RunStatusResponse[]> {
  return request<RunStatusResponse[]>('/api/runs', { method: 'GET' });
}

export async function runVerification(payload: Record<string, any>): Promise<VerificationRecord> {
  return request<VerificationRecord>('/api/runs/verify', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function getReport(
  experimentId: string
): Promise<{ experiment_id: string; markdown: string; artifact: ReportArtifact | null }> {
  return request<{ experiment_id: string; markdown: string; artifact: ReportArtifact | null }>(
    `/api/reports/${encodeURIComponent(experimentId)}`,
    { method: 'GET' }
  );
}

export function getRunTraceUrl(runId: string): string {
  return `${resolveApiBase()}/api/runs/${encodeURIComponent(runId)}/trace`;
}

export async function fetchRunTrace(runId: string): Promise<string> {
  const url = getRunTraceUrl(runId);
  try {
    const res = await fetch(url);
    if (!res.ok) {
      let errMsg = `Failed to fetch raw trace: HTTP ${res.status}`;
      try {
        const errJson = await res.json();
        if (errJson.error) errMsg = errJson.error;
      } catch {
        // ignore
      }
      throw new ApiClientError(errMsg, 'HTTP_ERROR', res.status, url);
    }
    return res.text();
  } catch (err: any) {
    if (err instanceof ApiClientError) throw err;
    throw classifyFetchError(err, url, `/api/runs/${runId}/trace`);
  }
}

/**
 * Subscribes to live SSE events from /api/runs/<run_id>/events.
 * Includes automatic polling fallback in case SSE is blocked or disconnects.
 */
export function subscribeRunProgress(
  runId: string,
  onProgress: (event: RunProgressEvent) => void,
  onComplete: (res: RunStatusResponse) => void,
  onError: (err: string) => void
): () => void {
  let isCancelled = false;
  let pollInterval: any = null;

  const startPolling = () => {
    if (pollInterval || isCancelled) return;
    pollInterval = setInterval(async () => {
      if (isCancelled) {
        clearInterval(pollInterval);
        return;
      }
      try {
        const status = await getRunStatus(runId);
        if (status.is_completed) {
          clearInterval(pollInterval);
          onComplete(status);
        } else if (status.execution_status === 'FAILED') {
          clearInterval(pollInterval);
          onError(status.error || 'Execution failed');
        } else {
          const totalReqs = status.workload
            ? Math.max(
                1,
                Math.round(
                  (status.workload.warmup_duration_s + status.workload.measurement_duration_s) *
                    status.workload.target_offered_rate
                )
              )
            : 10;
          onProgress({
            type: 'progress',
            run_id: runId,
            completed_requests: status.raw_measurements_count || 0,
            total_requests: totalReqs,
            current_ttft_ms: status.metric_set?.ttft_ms?.p50 ?? null,
          });
        }
      } catch {
        // keep polling
      }
    }, 600);
  };

  try {
    const sseUrl = `${resolveApiBase()}/api/runs/${encodeURIComponent(runId)}/events`;
    const eventSource = new EventSource(sseUrl);

    eventSource.onmessage = (e) => {
      if (isCancelled) return;
      try {
        const data = JSON.parse(e.data);
        if (data.type === 'completed' && data.run_result) {
          eventSource.close();
          onComplete(data.run_result);
        } else if (data.type === 'failed') {
          eventSource.close();
          onError(data.error || 'Execution failed');
        } else {
          onProgress(data);
        }
      } catch {
        // ignore parse error
      }
    };

    eventSource.onerror = () => {
      eventSource.close();
      if (!isCancelled) {
        startPolling();
      }
    };

    return () => {
      isCancelled = true;
      if (eventSource) eventSource.close();
      if (pollInterval) clearInterval(pollInterval);
    };
  } catch {
    startPolling();
    return () => {
      isCancelled = true;
      if (pollInterval) clearInterval(pollInterval);
    };
  }
}

export interface CampaignDispatchResponse {
  campaign_id: string;
  stream_url: string;
  status: string;
  message: string;
}

export interface CampaignStatusResponse {
  campaign_id: string;
  status: string;
  adapter?: string;
  model_name?: string;
  workload?: Record<string, any>;
  slo?: Record<string, any>;
  search_space?: Record<string, any>;
  search_result?: Record<string, any>;
  is_verified?: boolean;
  artifact_paths?: Record<string, string | null>;
  error?: string;
}

export async function launchCampaign(payload: Record<string, any>): Promise<CampaignDispatchResponse> {
  return request<CampaignDispatchResponse>('/api/campaigns/run', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function getCampaignStatus(campaignId: string): Promise<CampaignStatusResponse> {
  return request<CampaignStatusResponse>(`/api/campaigns/${encodeURIComponent(campaignId)}`, {
    method: 'GET',
  });
}

export async function listCampaigns(): Promise<CampaignStatusResponse[]> {
  return request<CampaignStatusResponse[]>('/api/campaigns', { method: 'GET' });
}

export function subscribeCampaignStream(
  campaignId: string,
  onEvent: (event: any) => void,
  onClose?: () => void,
  onError?: (err: any) => void
): () => void {
  let isClosed = false;
  const sseUrl = `${resolveApiBase()}/api/campaigns/${encodeURIComponent(campaignId)}/stream`;
  let eventSource: EventSource | null = null;

  try {
    eventSource = new EventSource(sseUrl);

    eventSource.onmessage = (e) => {
      if (isClosed) return;
      try {
        const data = JSON.parse(e.data);
        onEvent(data);
        if (data.type === 'campaign_completed' || data.type === 'campaign_failed') {
          isClosed = true;
          eventSource?.close();
          onClose?.();
        }
      } catch {
        // ignore parse error
      }
    };

    eventSource.onerror = (err) => {
      if (!isClosed) {
        isClosed = true;
        eventSource?.close();
        onError?.(err);
        onClose?.();
      }
    };
  } catch (err) {
    isClosed = true;
    onError?.(err);
    onClose?.();
  }

  return () => {
    isClosed = true;
    if (eventSource) eventSource.close();
  };
}
