import type {
  AnalyticsBundle,
  HealthInfo,
  LabAccount,
  LabMode,
  LabState,
  PaymentReceipt,
  PaymentVote,
  PublicConfigInfo,
  SessionSnapshot,
  SystemSide,
  TransactionRow,
  ValidatorDetail,
  ValidatorRow,
} from "../types";

const API_BASE = ((import.meta.env.VITE_API_BASE as string | undefined) || "").replace(/\/+$/, "");
const OWNER_KEY = "trustchain-owner";
const RESEARCH_KEY = "trustchain-research";
export type LiveNetwork = "research" | "banking";
let liveNetwork: LiveNetwork = "research";
let claimPending: Promise<string> | null = null;
let researchPending: Promise<string> | null = null;

export const hasOwnerSession = () => Boolean(sessionStorage.getItem(OWNER_KEY));
export const setLiveNetwork = (network: LiveNetwork) => { liveNetwork = network; };
export const clearOwnerSession = () => sessionStorage.removeItem(OWNER_KEY);

export function claimResearchSession(): Promise<string> {
  const prior = sessionStorage.getItem(RESEARCH_KEY);
  if (prior) return Promise.resolve(prior);
  if (researchPending) return researchPending;
  researchPending = requestJson<{ token: string }>("/api/research/claim", { method: "POST" })
    .then(({ token }) => {
      sessionStorage.setItem(RESEARCH_KEY, token);
      return token;
    }).finally(() => { researchPending = null; });
  return researchPending;
}

export async function releaseResearchSession() {
  const token = sessionStorage.getItem(RESEARCH_KEY);
  if (token) {
    await requestJson("/api/research/session", { method: "DELETE", headers: { Authorization: `Bearer ${token}` } });
  }
  sessionStorage.removeItem(RESEARCH_KEY);
}

export function claimLiveSession(adminCode?: string, progress?: (value: string) => void, signal?: AbortSignal): Promise<string> {
  if (claimPending) return claimPending;
  const prior = sessionStorage.getItem(OWNER_KEY);
  const options = {
    method: "POST",
    headers: {
      ...(prior && { Authorization: `Bearer ${prior}` }),
      ...(adminCode && { "X-TrustChain-Admin": adminCode }),
    },
  };
  claimPending = (progress
    ? recoverBanking<{ token: string }>("/api/session/claim", options, progress, signal)
    : requestJson<{ token: string }>("/api/session/claim", options)).then(({ token }) => {
    sessionStorage.setItem(OWNER_KEY, token);
    return token;
  }).finally(() => { claimPending = null; });
  return claimPending;
}

export class HttpRequestError extends Error {
  constructor(readonly status: number, message: string, readonly code?: string) {
    super(message);
  }
}

export async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const live = /^\/api\/(session|validators|transactions|lab|bank\/admin)(?:\/|\?|$)/.test(path)
    && !/^\/api\/session\/claim(?:\?|$)/.test(path);
  const headers = new Headers(init?.headers);
  headers.set("Content-Type", "application/json");
  const bank = /^\/api\/bank\/admin/.test(path) || liveNetwork === "banking";
  let token: string | null = null;
  if (live) {
    token = bank ? sessionStorage.getItem(OWNER_KEY) : sessionStorage.getItem(RESEARCH_KEY);
    if (!token) throw new HttpRequestError(401, bank ? "Open administrator access in Banking." : "Start a new research session.");
    headers.set("Authorization", `Bearer ${token}`);
    headers.set("X-TrustChain-Network", bank ? "banking" : "research");
  }
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers,
  });
  if (live && res.status === 401) {
    const storage = sessionStorage;
    const key = bank ? OWNER_KEY : RESEARCH_KEY;
    if (storage.getItem(key) === token) {
      storage.removeItem(key);
      window.dispatchEvent(new CustomEvent("trustchain-session-expired", { detail: bank ? "banking" : "research" }));
    }
    throw new HttpRequestError(401, bank ? "Administrator access expired. Sign in again in Banking." : "Research session expired. Start a new session.");
  }
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    let code: string | undefined;
    try {
      const err = await res.json();
      if (err && typeof err.detail === "string") msg = err.detail;
      if (typeof err?.detail?.message === "string") msg = err.detail.message;
      if (typeof err?.detail?.code === "string") code = err.detail.code;
    } catch {
      // ignore non-JSON body
    }
    throw new HttpRequestError(res.status, msg, code);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export async function recoverBanking<T>(path: string, init: RequestInit, progress: (value: string) => void, signal?: AbortSignal): Promise<T> {
  const deadline = performance.now() + 8 * 60 * 1000;
  progress("Checking access…");
  while (performance.now() < deadline) {
    signal?.throwIfAborted();
    const timeout = AbortSignal.timeout(25_000);
    try {
      return await requestJson<T>(`${path}?defer=true`, { ...init, signal: signal ? AbortSignal.any([signal, timeout]) : timeout });
    } catch (err) {
      if (!(err instanceof HttpRequestError) || err.code !== "bank_recovering") throw err;
      progress(err.message);
      await new Promise<void>((done) => window.setTimeout(done, 5_000));
    }
  }
  throw new Error("Banking is still recovering. Wait briefly and retry sign-in to check its status.");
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
  lab: () => requestJson<LabState>("/api/lab"),
  labAccount: (sessionId: string, accountId: number) =>
    requestJson<LabAccount>(`/api/lab/accounts/${accountId}?session_id=${sessionId}`),
  labMode: (mode: LabMode) => requestJson<LabState>("/api/lab/mode", {
    method: "POST", body: JSON.stringify({ mode }),
  }),
  endLab: (session_id: string) => requestJson<LabState>("/api/lab/end", {
    method: "POST", body: JSON.stringify({ session_id }),
  }),
  submitPayment: (session_id: string, key: string, sender: number, receiver: number, amount_minor: number) =>
    requestJson<{ id: number }>("/api/lab/payments", {
      method: "POST", body: JSON.stringify({ session_id, key, sender, receiver, amount_minor }),
    }),
  paymentSubmission: (sessionId: string, key: string) =>
    requestJson<{ id: number | null }>(`/api/lab/payment-submission?session_id=${encodeURIComponent(sessionId)}&key=${encodeURIComponent(key)}`),
  runLab: (session_id: string, target: "payment" | "trust" | "prepare", payment_id?: number) =>
    requestJson<LabState>("/api/lab/run", {
      method: "POST", body: JSON.stringify({ session_id, target, payment_id }),
    }),
  receipt: (sessionId: string, id: number) =>
    requestJson<PaymentReceipt>(`/api/lab/payments/${id}?session_id=${sessionId}`),
  paymentVotes: (sessionId: string, id: number, system: SystemSide, attempt: number, offset: number) =>
    requestJson<{ items: PaymentVote[]; total: number }>(
      `/api/lab/payments/${id}/validators?session_id=${sessionId}&system=${system}&attempt=${attempt}&offset=${offset}`,
    ),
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
    return requestJson<{ system: SystemSide; total: number; page: number; page_size: number; items: ValidatorRow[]; observation_window?: number | null; trust_version?: number }>(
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
  analytics: (version?: "2.0" | "2.1") =>
    requestJson<AnalyticsBundle>(`/api/analytics${version ? `?version=${version}` : ""}`),
};
