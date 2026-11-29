import type {
  AnalyticsBundle,
  HealthInfo,
  PublicConfigInfo,
  SessionSnapshot,
  SystemSide,
  TransactionRow,
  ValidatorDetail,
  ValidatorRow,
} from "../types";

const API_BASE = ((import.meta.env.VITE_API_BASE as string | undefined) || "").replace(/\/+$/, "");

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const err = await res.json();
      if (err && typeof err.detail === "string") msg = err.detail;
    } catch {
      // ignore non-JSON body
    }
    throw new Error(msg);
  }
  return (await res.json()) as T;
}

export function buildWebSocketUrl(): string {
  const configured = import.meta.env.VITE_WS_URL as string | undefined;
  if (configured) return configured.replace(/\/+$/, "");
  if (API_BASE.startsWith("http://") || API_BASE.startsWith("https://")) {
    const parsed = new URL(API_BASE);
    const wsProto = parsed.protocol === "https:" ? "wss:" : "ws:";
    const basePath = parsed.pathname.replace(/\/+$/, "");
    return `${wsProto}//${parsed.host}${basePath}/ws/simulation`;
  }
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${window.location.host}/ws/simulation`;
}

export const api = {
  health: () => requestJson<HealthInfo>("/api/health"),
  config: () => requestJson<PublicConfigInfo>("/api/config"),
  snapshot: () => requestJson<SessionSnapshot>("/api/session"),
  start: (scenario?: string, seed?: number) =>
    requestJson("/api/session/start", {
      method: "POST",
      body: JSON.stringify({ scenario, seed }),
    }),
  pause: () => requestJson("/api/session/pause", { method: "POST" }),
  resume: () => requestJson("/api/session/resume", { method: "POST" }),
  step: () => requestJson("/api/session/step", { method: "POST" }),
  reset: (scenario?: string, seed?: number) =>
    requestJson("/api/session/reset", {
      method: "POST",
      body: JSON.stringify({ scenario, seed }),
    }),
  setSpeed: (speed: number) =>
    requestJson("/api/session/speed", {
      method: "POST",
      body: JSON.stringify({ speed }),
    }),
  setScenario: (scenario: string, seed?: number) =>
    requestJson("/api/session/scenario", {
      method: "POST",
      body: JSON.stringify({ scenario, seed }),
    }),
  validators: (params: {
    system: SystemSide;
    search?: string;
    region?: string;
    sort_by?: string;
    descending?: boolean;
    page?: number;
    page_size?: number;
  }) => {
    const q = new URLSearchParams();
    q.set("system", params.system);
    if (params.search) q.set("search", params.search);
    if (params.region && params.region !== "all") q.set("region", params.region);
    if (params.sort_by) q.set("sort_by", params.sort_by);
    if (params.descending !== undefined) q.set("descending", String(params.descending));
    q.set("page", String(params.page ?? 1));
    q.set("page_size", String(params.page_size ?? 50));
    return requestJson<{ system: SystemSide; total: number; page: number; page_size: number; items: ValidatorRow[] }>(
      `/api/validators?${q.toString()}`
    );
  },
  validatorDetail: (validatorId: number, system: SystemSide) =>
    requestJson<ValidatorDetail>(`/api/validators/${validatorId}?system=${system}`),
  transactions: (params: {
    system: SystemSide;
    status?: string;
    search?: string;
    page?: number;
    page_size?: number;
  }) => {
    const q = new URLSearchParams();
    q.set("system", params.system);
    if (params.status) q.set("status", params.status);
    if (params.search) q.set("search", params.search);
    q.set("page", String(params.page ?? 1));
    q.set("page_size", String(params.page_size ?? 50));
    return requestJson<{
      system: SystemSide;
      total: number;
      page: number;
      page_size: number;
      items: TransactionRow[];
      ledger_summary: Record<string, number | boolean>;
    }>(`/api/transactions?${q.toString()}`);
  },
  transactionDetail: (txId: number, system: SystemSide) =>
    requestJson<TransactionRow & { sender_current_balance: number; sender_current_nonce: number; receiver_current_balance: number }>(
      `/api/transactions/${txId}?system=${system}`
    ),
  analytics: () => requestJson<AnalyticsBundle>("/api/analytics"),
};
