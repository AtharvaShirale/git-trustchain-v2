export type NavSection =
  | "home"
  | "banking"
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
  local_banking?: boolean;
  hosted_banking?: boolean;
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
  traditional_finished?: boolean;
  trustchain_finished?: boolean;
}

export type LabMode = "individual" | "continuous";

export interface LabState {
  payment_count?: number;
  inference_schedule: {
    kind: "fixed_non_overlapping" | "payment_adaptive";
    attempts_per_window: number;
    ewma_alpha: number;
    effective_from: "next_slot";
    scorer: "offline_ml" | "no_ml";
    minimum_validator_votes?: number;
  };
  manual_accounts: number[];
  session_id: string;
  mode: LabMode | null;
  scenario: string;
  seed: number;
  run_target: "prepare" | "trust" | "payment" | null;
  prepared_at_slot: number | null;
  pending_individual_payment: boolean;
  automatic_admitted: number;
  scheduled_pending: Record<SystemSide, number>;
  error_message: string | null;
  status: string;
  slot: number;
  payment_ids: number[];
  trust_version: number;
  attempts: number;
  attempts_to_next_update: number;
  transfer_fee_minor?: number;
  model_available: boolean;
  auto_remaining: number;
}

export interface PaymentAccount {
  balance_minor: number;
  nonce: number;
  daily_spent_minor: number;
}

export interface LabAccount {
  account_id: number;
  balances: Record<SystemSide, PaymentAccount>;
  payments: Array<{
    id: number;
    sender: number;
    receiver: number;
    amount_minor: number;
    statuses: Record<SystemSide, string>;
  }>;
}

export interface PaymentBalances {
  sender: PaymentAccount;
  receiver: PaymentAccount;
}

export interface PaymentAttempt {
  proposer_effective_trust: number;
  proposer_raw_stake: number;
  stake_only_probability: number;
  selection_mode: "weighted_draw" | "argmax";
  shared_draw: number | null;
  slot: number;
  proposer_id: number;
  proposer_weight: number;
  proposer_probability: number;
  trust_version: number;
  nonce: number;
  outcome: number;
  status: string;
  block_validation: string;
  ledger_validation: string | null;
  decision_offset_ms: number;
  deadline_ms: number;
  yes_stake_int: number;
  no_stake_int: number;
  total_active_stake_int: number;
  before: PaymentBalances;
  after: PaymentBalances;
}

export interface PaymentSide {
  transaction: TransactionRow | null;
  status: string;
  resolved: boolean;
  expiration_reason: "attempt_limit" | "age_limit" | null;
  current_accounts: PaymentBalances;
  attempts: PaymentAttempt[];
  inclusion_delay_ms: number | null;
  finality_ms: number | null;
}

export interface PaymentReceipt {
  trust_version_at_admission: number;
  trust_version_at_resolution: number | null;
  network_attempts_since_admission: number;
  payment_inference?: {
    status: "no_payment_votes" | "warming_up" | "no_new_window_evidence" | "no_new_validator_evidence" | "model" | "canonical_fallback" | "canonical_boundary" | "unavailable";
    trust_version?: number;
    applied_from_slot?: number;
    window_end_attempt?: number;
    scored_validators?: number;
    retained_validators?: number;
    canonical_validators?: number;
  } | null;
  id: number;
  sender: number;
  receiver: number;
  amount_minor: number;
  fee_minor: number;
  arrival_ms: number;
  sides: Record<SystemSide, PaymentSide>;
}

export interface PaymentVote {
  validator_id: number;
  active: boolean;
  online: boolean;
  on_time: boolean;
  vote: "yes" | "no" | null;
  agreed_with_consensus: boolean | null;
  reply_ms: number | null;
  counted_at_decision: boolean;
  raw_stake: number;
  effective_trust: number;
  proposer_weight: number;
  selection_probability: number;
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
    trad_committed?: number;
    tc_committed?: number;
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
  trust_version?: number;
  payment_inference?: ValidatorPaymentInference | null;
  observation_window?: number | null;
  raw_trust: number;
  smoothed_trust: number;
  latest_factors: Record<string, number>;
  trust_history: Array<{
    window: number;
    applied_from_slot: number;
    trust_version: number;
    previous_effective_trust: number;
    previous_p_bad: number;
    previous_raw_trust: number;
    raw_trust: number;
    previous_smoothed_trust: number;
    smoothed_trust: number;
    inference: "model" | "heuristic" | "none";
    payment_inference?: ValidatorPaymentInference;
    initialization_delta: number | null;
    smoothing_delta: number | null;
    prediction_delta: number | null;
    floor_or_pinning_delta: number | null;
    previous_proposer_weight: number;
    previous_selection_probability: number;
    proposer_weight: number;
    selection_probability: number;
    p_bad: number;
    effective_trust: number;
    is_prior: boolean;
    uptime: number | null;
    bias_score_max: number | null;
  }>;
}

interface ValidatorPaymentInference {
  source: "model" | "retained" | "canonical_low_coverage" | "canonical_prior" | "inactive";
  on_time_attempts: number;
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
  engine_version?: "2.0" | "2.1";
  run_id?: string;
  model_version?: string;
  generated_utc?: string;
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
  scale_check_status?: string;
  scale_check?: {
    n_requests: number;
    elapsed_seconds: number;
    elapsed_minutes: number;
    peak_traced_gb: number;
    meets_time_target_under_60min: boolean;
    meets_memory_target_under_4gb: boolean;
  };
}
