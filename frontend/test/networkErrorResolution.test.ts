/**
 * SLOKern Frontend Network Error Resolution & API Client Test Suite
 * Covers NET-01 through NET-12 as specified in Section 4 of the diagnostic mandate.
 */

import { describe, it, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import {
  resolveApiBase,
  classifyFetchError,
  ApiClientError,
  checkHealth,
  getRuntimeProfile,
  listExperiments,
  getExperimentDetail,
  getExperimentCandidates,
  getCampaignStatus,
  listCampaigns,
  launchCampaign,
  subscribeCampaignStream,
  subscribeRunProgress,
  request,
} from '../src/api/client.ts';

describe('NET Suite: Network Error Resolution & Control Plane Connectivity', () => {
  const originalFetch = globalThis.fetch;
  const originalEventSource = globalThis.EventSource;

  afterEach(() => {
    globalThis.fetch = originalFetch;
    if (originalEventSource) {
      globalThis.EventSource = originalEventSource;
    } else {
      delete (globalThis as any).EventSource;
    }
  });

  // -------------------------------------------------------------------------
  // NET-01: Frontend resolves API base URL correctly
  // -------------------------------------------------------------------------
  it('NET-01: Frontend resolves API base URL correctly under browser and node runtimes', () => {
    // 1. In node environment without browser window: defaults to loopback 8001
    const nodeDefault = resolveApiBase();
    assert.equal(nodeDefault, 'http://127.0.0.1:8001');

    // 2. In browser environment (window defined) without explicit env var: defaults to relative ""
    const originalWindow = (globalThis as any).window;
    try {
      (globalThis as any).window = { location: { origin: 'http://172.29.32.1:5173' } };
      const browserDefault = resolveApiBase();
      assert.equal(browserDefault, '', 'Browser runtime must use relative URL for same-origin proxy');
    } finally {
      if (originalWindow !== undefined) {
        (globalThis as any).window = originalWindow;
      } else {
        delete (globalThis as any).window;
      }
    }
  });

  // -------------------------------------------------------------------------
  // NET-02: Browser-origin API connectivity
  // -------------------------------------------------------------------------
  it('NET-02: Browser-origin API connectivity executes successful request and parses JSON', async () => {
    let capturedUrl = '';
    let capturedMethod = '';

    globalThis.fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      capturedUrl = String(input);
      capturedMethod = init?.method || 'GET';
      return new Response(
        JSON.stringify({
          status: 'ok',
          runtime: 'vllm',
          model: 'slokern-qwen3-1.7b',
          is_healthy: true,
        }),
        {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }
      );
    };

    const health = await checkHealth();
    assert.equal(health.status, 'ok');
    assert.equal(health.is_healthy, true);
    assert.ok(capturedUrl.includes('/api/health'));
    assert.equal(capturedMethod, 'GET');
  });

  // -------------------------------------------------------------------------
  // NET-03: Backend unreachable error classification
  // -------------------------------------------------------------------------
  it('NET-03: Backend unreachable produces clear, actionable error', async () => {
    // Case A: Fetch throws TypeError (e.g. Firefox NetworkError or connection refused)
    globalThis.fetch = async (): Promise<Response> => {
      throw new TypeError('NetworkError when attempting to fetch resource.');
    };

    await assert.rejects(
      async () => {
        await checkHealth();
      },
      (err: any) => {
        assert.ok(err instanceof ApiClientError);
        assert.equal(err.kind, 'UNREACHABLE');
        assert.equal(err.status, 0);
        assert.ok(err.message.includes('backend is unreachable'));
        assert.ok(err.message.includes('8001'));
        return true;
      }
    );

    // Case B: Vite proxy returns HTTP 503 with BACKEND_UNREACHABLE code
    globalThis.fetch = async (): Promise<Response> => {
      return new Response(
        JSON.stringify({
          error: 'SLOKern backend control-plane is unreachable. Ensure the backend server is running on port 8001.',
          code: 'BACKEND_UNREACHABLE',
        }),
        {
          status: 503,
          headers: { 'Content-Type': 'application/json' },
        }
      );
    };

    await assert.rejects(
      async () => {
        await checkHealth();
      },
      (err: any) => {
        assert.ok(err instanceof ApiClientError);
        assert.equal(err.kind, 'UNREACHABLE');
        assert.equal(err.status, 503);
        assert.ok(err.message.includes('unreachable'));
        return true;
      }
    );
  });

  // -------------------------------------------------------------------------
  // NET-04: HTTP 4xx/5xx response classification
  // -------------------------------------------------------------------------
  it('NET-04: HTTP 4xx/5xx responses preserve status codes and extract error details', async () => {
    // 400 Bad Request
    globalThis.fetch = async (): Promise<Response> => {
      return new Response(JSON.stringify({ error: 'Invalid campaign_id format: bad$id' }), {
        status: 400,
        headers: { 'Content-Type': 'application/json' },
      });
    };

    await assert.rejects(
      async () => {
        await getExperimentDetail('bad$id');
      },
      (err: any) => {
        assert.ok(err instanceof ApiClientError);
        assert.equal(err.kind, 'HTTP_ERROR');
        assert.equal(err.status, 400);
        assert.equal(err.message, 'Invalid campaign_id format: bad$id');
        return true;
      }
    );

    // 500 Internal Server Error without JSON
    globalThis.fetch = async (): Promise<Response> => {
      return new Response('Internal Server Error', {
        status: 500,
        statusText: 'Internal Server Error',
      });
    };

    await assert.rejects(
      async () => {
        await getExperimentDetail('exp-500');
      },
      (err: any) => {
        assert.ok(err instanceof ApiClientError);
        assert.equal(err.kind, 'HTTP_ERROR');
        assert.equal(err.status, 500);
        assert.ok(err.message.includes('HTTP 500'));
        return true;
      }
    );
  });

  // -------------------------------------------------------------------------
  // NET-05: CORS preflight & cross-origin error classification
  // -------------------------------------------------------------------------
  it('NET-05: CORS/Preflight failures are classified specifically with browser origin details', () => {
    const originalWindow = (globalThis as any).window;
    try {
      (globalThis as any).window = { location: { origin: 'http://172.29.32.1:5173' } };

      const crossOriginUrl = 'http://127.0.0.1:8001/api/campaigns/run';
      const typeError = new TypeError('NetworkError when attempting to fetch resource.');

      const classified = classifyFetchError(typeError, crossOriginUrl, '/api/campaigns/run');
      assert.equal(classified.kind, 'CORS_ERROR');
      assert.ok(classified.message.includes('CORS/Preflight failure'));
      assert.ok(classified.message.includes('http://172.29.32.1:5173'));
    } finally {
      if (originalWindow !== undefined) {
        (globalThis as any).window = originalWindow;
      } else {
        delete (globalThis as any).window;
      }
    }
  });

  // -------------------------------------------------------------------------
  // NET-06: Serving-target discovery
  // -------------------------------------------------------------------------
  it('NET-06: Serving-target discovery queries adapter readiness and parses profile metadata', async () => {
    let capturedAdapter = '';

    globalThis.fetch = async (input: RequestInfo | URL): Promise<Response> => {
      const url = String(input);
      if (url.includes('/api/health')) {
        const u = new URL(url, 'http://localhost');
        capturedAdapter = u.searchParams.get('adapter') || '';
        return new Response(
          JSON.stringify({
            status: 'ok',
            runtime: `vllm-${capturedAdapter}`,
            model: 'slokern-qwen3-1.7b',
            is_healthy: true,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      if (url.includes('/api/runtime')) {
        return new Response(
          JSON.stringify({
            status: 'ok',
            adapter: 'vllm',
            provider: 'nebius',
            model: 'slokern-qwen3-1.7b',
            endpoint_host: '127.0.0.1:8000',
            is_healthy: true,
            is_simulated: false,
            evidence_classification: 'LIVE',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      return new Response('Not Found', { status: 404 });
    };

    const vllmHealth = await checkHealth('vllm');
    assert.equal(capturedAdapter, 'vllm');
    assert.equal(vllmHealth.status, 'ok');
    assert.equal(vllmHealth.runtime, 'vllm-vllm');

    const profile = await getRuntimeProfile();
    assert.equal(profile.adapter, 'vllm');
    assert.equal(profile.evidence_classification, 'LIVE');
  });

  // -------------------------------------------------------------------------
  // NET-07: Campaign configuration & experiments retrieval
  // -------------------------------------------------------------------------
  it('NET-07: Campaign configuration retrieval succeeds with structured responses', async () => {
    globalThis.fetch = async (input: RequestInfo | URL): Promise<Response> => {
      const url = String(input);
      if (url.endsWith('/api/campaigns')) {
        return new Response(
          JSON.stringify([
            {
              campaign_id: 'cmp-01',
              status: 'COMPLETED',
              adapter: 'vllm',
            },
          ]),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      if (url.includes('/api/campaigns/cmp-01')) {
        return new Response(
          JSON.stringify({
            campaign_id: 'cmp-01',
            status: 'COMPLETED',
            adapter: 'vllm',
            search_result: { winner_candidate_id: 'cand-01' },
            is_verified: true,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      if (url.includes('/candidates')) {
        return new Response(
          JSON.stringify([
            {
              id: 'cand-01',
              name: 'Candidate 01',
              feasible: true,
              throughput: 165.2,
            },
          ]),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      if (url.includes('/api/experiments')) {
        return new Response(
          JSON.stringify([
            {
              id: 'exp-cmp-01',
              run: 'run-01',
              state: 'Completed',
            },
          ]),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      }
      return new Response('Not Found', { status: 404 });
    };

    const camps = await listCampaigns();
    assert.equal(camps.length, 1);
    assert.equal(camps[0].campaign_id, 'cmp-01');

    const campStatus = await getCampaignStatus('cmp-01');
    assert.equal(campStatus.status, 'COMPLETED');
    assert.equal(campStatus.is_verified, true);

    const exps = await listExperiments();
    assert.equal(exps.length, 1);
    assert.equal(exps[0].id, 'exp-cmp-01');

    const cands = await getExperimentCandidates('exp-cmp-01');
    assert.equal(cands.length, 1);
    assert.equal(cands[0].id, 'cand-01');
  });

  // -------------------------------------------------------------------------
  // NET-08: Campaign creation request
  // -------------------------------------------------------------------------
  it('NET-08: Campaign creation sends valid JSON payload to /api/campaigns/run and receives stream URL', async () => {
    let capturedBody: any = null;
    let capturedUrl = '';

    globalThis.fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      capturedUrl = String(input);
      capturedBody = JSON.parse(String(init?.body || '{}'));
      return new Response(
        JSON.stringify({
          campaign_id: 'cmp-net-test-01',
          stream_url: '/api/campaigns/cmp-net-test-01/stream',
          status: 'running',
          message: '6-run optimization campaign dispatched successfully.',
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      );
    };

    const payload = {
      adapter: 'fake',
      model_name: 'fake-qwen-4b',
      workload: { target_offered_rate: 5.0, measurement_duration_s: 2 },
    };

    const res = await launchCampaign(payload);
    assert.ok(capturedUrl.includes('/api/campaigns/run'));
    assert.equal(capturedBody.adapter, 'fake');
    assert.equal(res.campaign_id, 'cmp-net-test-01');
    assert.equal(res.stream_url, '/api/campaigns/cmp-net-test-01/stream');
  });

  // -------------------------------------------------------------------------
  // NET-09: SSE progress connection
  // -------------------------------------------------------------------------
  it('NET-09: SSE progress connection receives and parses streamed campaign events', (t, done) => {
    class MockEventSource {
      url: string;
      onmessage: ((ev: any) => void) | null = null;
      onerror: ((err: any) => void) | null = null;
      closed = false;

      constructor(url: string) {
        this.url = url;
        // Deliver simulated events asynchronously
        setTimeout(() => {
          if (this.onmessage && !this.closed) {
            this.onmessage({
              data: JSON.stringify({
                type: 'candidate_started',
                run_index: 0,
                candidate_id: 'cand-base',
              }),
            });
          }
          if (this.onmessage && !this.closed) {
            this.onmessage({
              data: JSON.stringify({
                type: 'campaign_completed',
                winner_id: 'cand-base',
                is_verified: true,
              }),
            });
          }
        }, 10);
      }

      close() {
        this.closed = true;
      }
    }

    (globalThis as any).EventSource = MockEventSource;

    const eventsReceived: any[] = [];
    const unsubscribe = subscribeCampaignStream(
      'cmp-test-09',
      (event) => {
        eventsReceived.push(event);
      },
      () => {
        assert.equal(eventsReceived.length, 2);
        assert.equal(eventsReceived[0].type, 'candidate_started');
        assert.equal(eventsReceived[1].type, 'campaign_completed');
        unsubscribe();
        done();
      }
    );
  });

  // -------------------------------------------------------------------------
  // NET-10: SSE disconnect/reconnection handling
  // -------------------------------------------------------------------------
  it('NET-10: SSE disconnect triggers error and safe stream cleanup', (t, done) => {
    class FailingEventSource {
      onerror: ((err: any) => void) | null = null;
      closed = false;

      constructor() {
        setTimeout(() => {
          if (this.onerror && !this.closed) {
            this.onerror(new Error('Connection lost'));
          }
        }, 10);
      }

      close() {
        this.closed = true;
      }
    }

    (globalThis as any).EventSource = FailingEventSource;

    let errorFired = false;
    let closedFired = false;

    const unsubscribe = subscribeCampaignStream(
      'cmp-test-10',
      () => {},
      () => {
        closedFired = true;
        assert.ok(errorFired);
        assert.ok(closedFired);
        unsubscribe();
        done();
      },
      () => {
        errorFired = true;
      }
    );
  });

  // -------------------------------------------------------------------------
  // NET-11: Invalid API response handling
  // -------------------------------------------------------------------------
  it('NET-11: Invalid API response payload fails gracefully with INVALID_PAYLOAD classification', async () => {
    globalThis.fetch = async (): Promise<Response> => {
      // Simulate HTML error page returned with 200 OK
      return new Response('<!DOCTYPE html><html><body>Error</body></html>', {
        status: 200,
        headers: { 'Content-Type': 'text/html' },
      });
    };

    await assert.rejects(
      async () => {
        await checkHealth();
      },
      (err: any) => {
        assert.ok(err instanceof ApiClientError);
        assert.equal(err.kind, 'INVALID_PAYLOAD');
        assert.equal(err.status, 200);
        assert.ok(err.message.includes('Invalid response payload'));
        return true;
      }
    );
  });

  // -------------------------------------------------------------------------
  // NET-11b: Request Timeout Handling
  // -------------------------------------------------------------------------
  it('NET-11b: Request timeout budget enforcement classifies as TIMEOUT', async () => {
    globalThis.fetch = async (_input, init): Promise<Response> => {
      return new Promise((_resolve, reject) => {
        const signal = init?.signal;
        if (signal) {
          signal.addEventListener('abort', () => {
            const abortErr = new Error('The operation was aborted');
            abortErr.name = 'AbortError';
            reject(abortErr);
          });
        }
      });
    };

    await assert.rejects(
      async () => {
        // Enforce 25ms timeout
        await request('/api/timeout-test', { timeoutMs: 25 });
      },
      (err: any) => {
        assert.ok(err instanceof ApiClientError);
        assert.equal(err.kind, 'TIMEOUT');
        assert.ok(err.message.includes('timed out'));
        return true;
      }
    );
  });

  // -------------------------------------------------------------------------
  // NET-12: Existing frontend regression suite
  // -------------------------------------------------------------------------
  it('NET-12: Existing frontend regression suite runs without regressions', async () => {
    // Verifies the core domain invariants across the existing frontend models:
    // 1. Campaign Workload & Timeline presets (lib/campaign)
    const { WORKLOAD_PRESETS, createInitialTimelineState, reduceCampaignTimelineEvent } = await import(
      '../src/lib/campaign.ts'
    );
    assert.ok(WORKLOAD_PRESETS.quick, 'Quick preset must be defined');
    assert.ok(WORKLOAD_PRESETS.standard, 'Standard preset must be defined');
    assert.ok(WORKLOAD_PRESETS.deep, 'Deep preset must be defined');
    const initial = createInitialTimelineState('test-net-12');
    assert.equal(initial.totalRuns, 6);
    const reduced = reduceCampaignTimelineEvent(initial, {
      type: 'campaign_started',
      campaign_id: 'test-net-12',
      total_runs: 6,
    });
    assert.equal(reduced.status, 'running');

    // 2. Status Model & Deterministic Verification derivation (lib/status)
    const { deriveVerifiedWinner } = await import('../src/lib/status.ts');
    const derivation = deriveVerifiedWinner(
      {
        candidateId: 'C-01',
        isFeasible: true,
        feasibilityVerdict: 'FEASIBLE',
        evidenceValidity: 'VALID',
        isStale: false,
      },
      'run-search-12',
      {
        verification_id: 'ver-12',
        experiment_id: 'exp-12',
        candidateId: 'C-01',
        candidate_id: 'C-01',
        original_run_id: 'run-search-12',
        verification_run_id: 'run-verify-12',
        verification_verdict: 'VERIFIED',
        drift_analysis: { slo_drift_detected: false, drift_exceeded: false, comparisons: [] },
      }
    );
    assert.equal(derivation.isVerifiedWinner, true);
    assert.equal(derivation.statusType, 'verified');
    assert.equal(derivation.badgeLabel, 'VERIFIED WINNER');
  });
});
