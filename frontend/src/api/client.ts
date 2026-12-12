import { useEffect, useState } from "react";

export interface Account {
  id: number;
  name: string;
  balance: number;
  tx_count?: number;
}

export interface Config { min_amount: number; max_amount: number; transfer_fee: number }

export interface Transfer {
  tx_id: number;
  sender: number;
  receiver: number;
  sender_name: string;
  receiver_name: string;
  amount: number;
  seed: number;
}

export interface History extends Transfer {
  timestamp: number;
  validity: boolean;
  settled: boolean;
  traditional_outcome: string;
  trustchain_outcome: string;
}

export interface Ballot {
  v_id: number;
  raw_stake: number;
  trust: number;
  new_stake: number;
  latency_ms: number | null;
  vote: string;
}

export interface Decision {
  outcome: string;
  yes_share: number;
  yes_votes: number;
  no_votes: number;
  nota_votes: number;
  votes?: Ballot[];
  yes_weight?: number | null;
  no_weight?: number | null;
  decided_weight?: number | null;
  threshold?: number | null;
  final_reason?: string;
  decision_ms?: number | null;
}

export interface Receipt extends Transfer {
  timestamp?: number;
  ml_scored_voters?: number;
  settled: boolean;
  validity: boolean;
  overdraft: boolean;
  sender_balance: number;
  receiver_balance?: number;
  model_version?: string;
  traditional: Decision;
  trustchain: Decision;
}

export const errorText = (error: unknown) => error instanceof Error ? error.message : "Request failed.";

export async function request<T>(path: string, body?: object): Promise<T> {
  const response = await fetch("/api" + path, body === undefined ? undefined : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) throw new Error(data?.error || "Service unavailable (HTTP " + response.status + ").");
  return data as T;
}

export function useApi<T>(path: string | null) {
  const [result, setResult] = useState<{ path: string; data?: T; error?: string }>();
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    if (!path) return;
    let active = true;
    request<T>(path).then(
      data => { if (active) setResult({ path, data }); },
      error => { if (active) setResult({ path, error: errorText(error) }); },
    );
    return () => { active = false; };
  }, [path, revision]);
  return {
    data: result?.path === path ? result.data : undefined,
    error: result?.path === path ? result.error : undefined,
    reload: () => setRevision(value => value + 1),
  };
}

const amountFormat = new Intl.NumberFormat("en", { maximumFractionDigits: 6 });
export const units = (number: number) => amountFormat.format(number) + " units";
export const fixed = (number: number) => number.toFixed(4);

export interface CustomerPayment extends Omit<Transfer, "seed"> {
  timestamp: number | null;
  settled: boolean;
  balance_after: number | null;
  fee: number | null;
}

export const paymentDate = (timestamp: number) =>
  new Date(timestamp * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
