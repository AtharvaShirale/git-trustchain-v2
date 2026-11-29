export type NavSection =
  | "home"
  | "simulation"
  | "validators"
  | "transactions"
  | "analytics"
  | "methodology";

export type SystemSide = "traditional" | "trustchain";

export interface ScenarioInfo {
  id: string;
  label: string;
  description: string;
}

export interface HealthInfo {
  status: string;
  schema_version: string;
  model_available: boolean;
  model_version: string | null;
  model_error: string | null;
  analytics_available: boolean;
  analytics_status: string | null;
}

export interface PublicConfigInfo {
  schema_version: string;
  slot_duration_ms: number;
  max_block_size: number;
  arrival_rate_per_sec: number;
  voting_deadline_ms: number;
  warmup_windows: number;
  warmup_attempts_target: number;
  trust_ewma_alpha: number;
  trust_floor: number;
  scenarios: ScenarioInfo[];
  speed_options: number[];
}

export interface FeaturedTimeline {
  tx_id: number;
  sender: number;
  receiver: number;
  amount: number;
  outcome: number;
  decision_ms: number;
  deadline_ms: number;
  broadcast_offset_ms: number;
  validator_id: number[];
  reply_ms: number[];
  vote: boolean[];
  cum_yes_share: number[];
  cum_no_share: number[];
}

export interface BlockTxSummary {
  tx_id: number;
  sender: number;
  receiver: number;
  amount: number;
  fee: number;
  nonce: number;
  weight: number;
  status: string;
  outcome: number;
  committed: boolean;
  decision_ms: number;
  failure_reason: string;
}

export interface LedgerSummary {
  current_day: number;
  committed_count: number;
  rejected_count: number;
  expired_count: number;
  mempool_size: number;
  fees_collected: number;
  income_issued?: number;
  conservation_ok?: boolean;
}

export interface SystemSlotBundle {
  policy: SystemSide;
  slot_idx: number;
  slot_start_ms: number;
  broadcast_offset_ms: number;
  proposer_id: number;
  proposer_region: number;
  proposer_raw_stake: number;
  proposer_effective_trust: number;
  proposer_weight: number;
  proposer_probability: number;
  proposer_status: string;
  is_warmup: boolean;
  trust_version: number;
  completed_obs_window: number;
  block_tx_count: number;
  block_invalid_count: number;
  accepted_count: number;
  rejected_count: number;
  undecided_count: number;
  committed_count: number;
  mempool_size: number;
  online_active_count: number;
  on_time_count: number;
  online_stake_share: number;
  on_time_stake_share: number;
  mean_decision_ms: number | null;
  tx_attempts_cumulative: number;
  wrongly_accepted_invalid: number;
  wrongly_rejected_valid: number;
  cumulative_missed_or_empty_rate: number;
  cumulative_wasted_space_rate: number;
  block_txs: BlockTxSummary[];
  featured_timeline: FeaturedTimeline | null;
  validator_states: {
    codes: number[];
    proposer_id: number;
    reply_ms: number[];
  };
  ledger_summary: LedgerSummary;
}

export interface SlotPayload {
  slot_idx: number;
  simulated_time_ms: number;
  is_warmup: boolean;
  traditional: SystemSlotBundle | null;
  trustchain: SystemSlotBundle | null;
}

export interface SlotHistoryPoint {
  slot_idx: number;
  simulated_time_ms: number;
  trad_mempool: number;
  tc_mempool: number;
  trad_committed: number;
  tc_committed: number;
  trad_block_txs: number;
  tc_block_txs: number;
  trad_invalid: number;
  tc_invalid: number;
  tc_trust_version: number;
}

export interface SessionSnapshot {
  session_id: string;
  seq: number;
  status: string;
  scenario: string;
  seed: number;
  speed: number;
  current_slot: number;
  error_message: string | null;
  model_available: boolean;
  latest_slot: SlotPayload | null;
  slot_history: SlotHistoryPoint[];
  warmup_progress: {
    attempts: number;
    target: number;
    is_warmup: boolean;
  };
}

export interface ValidatorRow {
  validator_id: number;
  label: string;
  region: number;
  join_window: number;
  raw_stake: number;
  p_bad: number | null;
  effective_trust: number;
  proposer_weight: number;
  selection_probability: number;
  is_prior: boolean;
  observed_uptime: number | null;
  observed_latency_rel: number | null;
  observed_disagree_rate: number | null;
  observed_bias_score_max: number | null;
  observed_bias_n_flagged: number;
}

export interface ValidatorDetail extends ValidatorRow {
  system: SystemSide;
  raw_trust: number;
  smoothed_trust: number;
  latest_factors: Record<string, number>;
  trust_history: Array<{
    window: number;
    p_bad: number;
    effective_trust: number;
    is_prior: boolean;
    uptime: number;
    bias_score_max: number;
  }>;
}

export interface TransactionRow {
  tx_id: number;
  req_id: number;
  sender: number;
  receiver: number;
  amount: number;
  fee: number;
  nonce: number;
  weight: number;
  arrival_ms: number;
  materialized_day: number;
  status: string;
  attempt_count: number;
  first_included_slot: number | null;
  last_included_slot: number | null;
  decision_ms: number | null;
  commit_ms: number | null;
  consensus_outcome: number | null;
  committed: boolean;
  failure_reason: string;
}

export interface PairedSummaryRow {
  scenario: string;
  variant: string;
  metric: string;
  n_seeds: number;
  traditional_mean: number;
  traditional_std: number;
  trustchain_mean: number;
  trustchain_std: number;
  paired_diff_mean: number;
  ci95_half_width: number;
  ci95_low: number;
  ci95_high: number;
}

export interface AnalyticsBundle {
  available: boolean;
  message?: string;
  schema_version?: string;
  completion_status?: string;
  mode?: string;
  n_baseline_seeds?: number;
  n_scenario_seeds?: number;
  n_requests_per_run?: number;
  n_requests_per_scenario_run?: number;
  elapsed_seconds?: number;
  paired_summary?: PairedSummaryRow[];
  heldout_model_diagnostics?: {
    available: boolean;
    n_heldout_validators?: number;
    roc_auc_bad240?: number;
    pr_auc_bad240?: number;
    brier_bad240?: number;
    precision_at_0_5?: number;
    recall_at_0_5?: number;
    f1_at_0_5?: number;
    honest_false_positive_rate?: number;
    confusion_matrix?: number[][];
    calibration_bins?: Array<{
      bin_label: string;
      mean_pred: number;
      frac_positive: number;
      count: number;
    }>;
    trust_trajectories?: Array<Record<string, number>>;
    late_turner_approx_turn_window?: number;
    late_turner_lag_windows?: number | null;
  };
  training_diagnostics?: Record<string, unknown>;
  scale_check?: {
    n_requests: number;
    elapsed_seconds: number;
    elapsed_minutes: number;
    peak_traced_gb: number;
    meets_time_target_under_60min: boolean;
    meets_memory_target_under_4gb: boolean;
  };
}
