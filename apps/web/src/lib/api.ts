import type {
  AgentRunResponse,
  AnalyzeIncidentRequest,
  AnalyzeIncidentResponse,
  AuditVerifyResponse,
  HealthResponse,
  ResolveHitlRequest,
  ResolveHitlResponse,
  RunStateEventPayload,
  StateResponse,
  TraceResponse,
} from "./types";

const RAW_API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
export const API_URL = RAW_API_URL.replace(/\/+$/, "");

export class ApiError extends Error {
  status: number;
  retryAfterSeconds: number | null;
  detail: string;

  constructor(
    status: number,
    detail: string,
    retryAfterSeconds: number | null = null
  ) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.retryAfterSeconds = retryAfterSeconds;
    this.detail = detail;
  }
}

function buildFriendlyErrorMessage(
  status: number,
  backendDetail: string | null,
  retryAfterSeconds: number | null
): string {
  if (status === 429) {
    if (retryAfterSeconds && retryAfterSeconds > 0) {
      return `Terlalu banyak permintaan atau antrean analisis penuh. Silakan coba lagi dalam ${retryAfterSeconds} detik.`;
    }
    return (
      backendDetail ||
      "Terlalu banyak permintaan analisis bersamaan. Silakan tunggu beberapa detik lalu coba lagi."
    );
  }
  if (status === 409) {
    return (
      backendDetail ||
      "Konflik status operasi terdeteksi. Data mungkin sudah diperbarui — silakan muat ulang status."
    );
  }
  if (status === 503) {
    return (
      backendDetail ||
      "Layanan backend atau basis data sedang sibuk sementara. Silakan coba lagi sebentar."
    );
  }
  if (status === 404) {
    return backendDetail || "Data yang diminta tidak ditemukan di workspace ini.";
  }
  if (status === 422 || status === 400) {
    return backendDetail || "Data input tidak valid. Periksa kembali isian Anda.";
  }
  return (
    backendDetail || `Terjadi kendala saat menghubungi server (HTTP ${status}).`
  );
}

async function requestJson<T>(
  path: string,
  workspaceId: string,
  init: RequestInit = {}
): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("X-Workspace-Id", workspaceId);
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      ...init,
      headers,
      cache: "no-store",
    });
  } catch {
    throw new ApiError(
      0,
      `Tidak dapat terhubung ke API Alira (${API_URL}). Pastikan backend FastAPI sedang berjalan.`
    );
  }

  if (!response.ok) {
    const rawRetryAfter = response.headers.get("Retry-After");
    const parsedRetry = rawRetryAfter ? Number.parseInt(rawRetryAfter, 10) : NaN;
    const retryAfterSeconds =
      Number.isFinite(parsedRetry) && parsedRetry > 0 ? parsedRetry : null;

    let backendDetail: string | null = null;
    try {
      const errorBody = (await response.json()) as { detail?: unknown };
      if (typeof errorBody.detail === "string") {
        backendDetail = errorBody.detail;
      } else if (Array.isArray(errorBody.detail) && errorBody.detail.length > 0) {
        const first = errorBody.detail[0] as { msg?: string };
        backendDetail = first?.msg ?? null;
      }
    } catch {
      backendDetail = null;
    }

    throw new ApiError(
      response.status,
      buildFriendlyErrorMessage(response.status, backendDetail, retryAfterSeconds),
      retryAfterSeconds
    );
  }

  return (await response.json()) as T;
}

export function getHealth(workspaceId: string): Promise<HealthResponse> {
  return requestJson<HealthResponse>("/api/health", workspaceId, {
    method: "GET",
  });
}

export function getState(workspaceId: string): Promise<StateResponse> {
  return requestJson<StateResponse>("/api/state", workspaceId, {
    method: "GET",
  });
}

export function resetDemo(workspaceId: string): Promise<StateResponse> {
  return requestJson<StateResponse>("/api/demo/reset", workspaceId, {
    method: "POST",
  });
}

export function analyzeIncident(
  workspaceId: string,
  payload: AnalyzeIncidentRequest
): Promise<AnalyzeIncidentResponse> {
  return requestJson<AnalyzeIncidentResponse>(
    "/api/incidents/analyze",
    workspaceId,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export function getRun(
  workspaceId: string,
  runId: string
): Promise<AgentRunResponse> {
  return requestJson<AgentRunResponse>(
    `/api/runs/${encodeURIComponent(runId)}`,
    workspaceId,
    { method: "GET" }
  );
}

export function resolveRun(
  workspaceId: string,
  runId: string,
  payload: ResolveHitlRequest
): Promise<ResolveHitlResponse> {
  return requestJson<ResolveHitlResponse>(
    `/api/runs/${encodeURIComponent(runId)}/resolve`,
    workspaceId,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export function verifyAudit(workspaceId: string): Promise<AuditVerifyResponse> {
  return requestJson<AuditVerifyResponse>("/api/audit/verify", workspaceId, {
    method: "GET",
  });
}

export function getManifestPdfUrl(runId: string, workspaceId: string): string {
  return `${API_URL}/api/runs/${encodeURIComponent(runId)}/manifest.pdf?workspace_id=${encodeURIComponent(workspaceId)}`;
}

export interface RunStreamHandlers {
  onTrace: (trace: TraceResponse) => void;
  onRunState: (state: RunStateEventPayload) => void;
  onOpen?: () => void;
  onError?: (event: Event) => void;
}

export function subscribeToRunStream(
  runId: string,
  workspaceId: string,
  handlers: RunStreamHandlers
): { close: () => void } {
  const url = `${API_URL}/api/runs/${encodeURIComponent(runId)}/stream?workspace_id=${encodeURIComponent(workspaceId)}`;
  const source = new EventSource(url);
  let closed = false;

  const close = () => {
    if (closed) return;
    closed = true;
    source.close();
  };

  source.addEventListener("open", () => {
    if (!closed) handlers.onOpen?.();
  });

  source.addEventListener("trace", (event) => {
    if (closed) return;
    try {
      const parsed = JSON.parse((event as MessageEvent<string>).data) as TraceResponse;
      handlers.onTrace(parsed);
    } catch {
      // Ignore malformed chunk cleanly.
    }
  });

  source.addEventListener("run_state", (event) => {
    if (closed) return;
    try {
      const parsed = JSON.parse(
        (event as MessageEvent<string>).data
      ) as RunStateEventPayload;
      handlers.onRunState(parsed);
    } catch {
      // Ignore malformed chunk cleanly.
    }
  });

  // Fallback compatibility if a proxy forwards raw status events
  source.addEventListener("status", (event) => {
    if (closed) return;
    try {
      const parsed = JSON.parse(
        (event as MessageEvent<string>).data
      ) as RunStateEventPayload;
      handlers.onRunState(parsed);
    } catch {
      // Ignore malformed chunk cleanly.
    }
  });

  source.addEventListener("error", (event) => {
    if (!closed) {
      handlers.onError?.(event);
    }
  });

  return { close };
}
