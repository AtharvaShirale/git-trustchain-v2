import React, { useEffect, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "../api/client";
import type { AnalyticsBundle, PairedSummaryRow } from "../types";

const HEADLINE_METRICS: Array<{ key: string; label: string; scalePct: boolean; unit: string }> = [
  { key: "m1_bad200_proposed_post_rate", label: "M1: Bad-200 Proposed Slots (Post-Warmup)", scalePct: true, unit: "%" },
  { key: "m2_bad200_selection_prob_final", label: "M2: Bad-200 Selection Probability Share", scalePct: true, unit: "%" },
  { key: "m3_missed_or_empty_post_rate", label: "M3: Missed / Empty Slots (Post-Warmup)", scalePct: true, unit: "%" },
  { key: "m4_completion_rate", label: "M4: Request Completion Rate", scalePct: true, unit: "%" },
  { key: "m4_mean_inclusion_delay_ms", label: "M4: Mean Inclusion Delay", scalePct: false, unit: " ms" },
  { key: "m4_rival_inclusion_delay_ms", label: "M4: Rival Accounts Inclusion Delay", scalePct: false, unit: " ms" },
  { key: "m5_invalid_txs_post_rate", label: "M5: Invalid Txs in Blocks (Post-Warmup)", scalePct: true, unit: "%" },
  { key: "m6_mean_decision_ms", label: "M6: Consensus Decision Time", scalePct: false, unit: " ms" },
  { key: "m7_safety_error_rate", label: "M7: Consensus Safety Error Rate", scalePct: true, unit: "%" },
];

export const AnalyticsPage: React.FC = () => {
  const [data, setData] = useState<AnalyticsBundle | null>(null);
  const [selectedScenario, setSelectedScenario] = useState("baseline");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      try {
        const res = await api.analytics();
        setData(res);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to load analytics");
      } finally {
        setLoading(false);
      }
    };
    void load();
  }, []);

  if (loading) {
    return (
      <div className="container">
        <div className="notice">Loading verified experiment analytics...</div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="container">
        <div className="notice notice-error">{error}</div>
      </div>
    );
  }

  if (!data || !data.available) {
    return (
      <div className="container">
        <h1 className="section-heading">Experiment Analytics</h1>
        <div className="notice">
          {data?.message ?? "No verified experiment results are available yet. Run scripts/run_experiments.py."}
        </div>
      </div>
    );
  }

  const rows: PairedSummaryRow[] = data.paired_summary ?? [];
  const scenarios = Array.from(new Set(rows.filter((r) => r.variant === "standard").map((r) => r.scenario)));
  const activeScRows = rows.filter((r) => r.scenario === selectedScenario && r.variant === "standard");
  const rowByMetric = new Map(activeScRows.map((r) => [r.metric, r]));

  // Scenario comparison chart for M1 Bad-200 proposed rate and M3 missed/empty
  const scenarioChart = scenarios.map((sc) => {
    const m1 = rows.find((r) => r.scenario === sc && r.variant === "standard" && r.metric === "m1_bad200_proposed_post_rate");
    const m5 = rows.find((r) => r.scenario === sc && r.variant === "standard" && r.metric === "m5_invalid_txs_post_rate");
    return {
      scenario: sc,
      tradBadProp: m1 ? Number((m1.traditional_mean * 100).toFixed(2)) : 0,
      tcBadProp: m1 ? Number((m1.trustchain_mean * 100).toFixed(2)) : 0,
      tradWasted: m5 ? Number((m5.traditional_mean * 100).toFixed(2)) : 0,
      tcWasted: m5 ? Number((m5.trustchain_mean * 100).toFixed(2)) : 0,
    };
  });

  // Ablations chart on baseline
  const ablationVariants = ["standard", "no_recency", "no_bias_features", "no_ml", "no_floor"];
  const ablationChart = ablationVariants
    .map((v) => {
      const m1 = rows.find((r) => r.scenario === "baseline" && r.variant === v && r.metric === "m1_bad200_proposed_post_rate");
      if (!m1) return null;
      return {
        variant: v,
        traditional: Number((m1.traditional_mean * 100).toFixed(2)),
        trustchain: Number((m1.trustchain_mean * 100).toFixed(2)),
      };
    })
    .filter((x): x is { variant: string; traditional: number; trustchain: number } => x !== null);

  const diag = data.heldout_model_diagnostics;

  return (
    <div className="container">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 16, flexWrap: "wrap", marginBottom: 16 }}>
        <div>
          <h1 className="section-heading">Verified Experiment Analytics</h1>
          <p className="section-sub" style={{ marginBottom: 0 }}>
            Paired seed-level comparison outputs from the V2 simulator. All intervals are 95% t-confidence
            intervals over independent evaluation seeds.
          </p>
        </div>
        <div className="panel" style={{ padding: "8px 14px" }}>
          <div className="tabular" style={{ fontSize: 12.5 }}>
            <strong>Status:</strong> <span className="mono">{data.completion_status}</span> |{" "}
            <strong>Seeds:</strong> {data.n_baseline_seeds} baseline / {data.n_scenario_seeds} scenario |{" "}
            <strong>Requests/Run:</strong> {data.n_requests_per_run?.toLocaleString()}
            {data.n_requests_per_scenario_run &&
            data.n_requests_per_scenario_run !== data.n_requests_per_run
              ? ` (${data.n_requests_per_scenario_run.toLocaleString()} per scenario/ablation)`
              : ""}
          </div>
        </div>
      </div>

      <div className="panel" style={{ marginBottom: 16 }}>
        <div className="panel-header">
          <div>
            <h2 className="panel-title">Paired Comparison Metrics (M1–M7)</h2>
            <span style={{ fontSize: 12, color: "var(--ink-dark-muted)" }}>
              Select a scenario to inspect Traditional PoS vs TrustChain means and paired 95% CIs.
            </span>
          </div>
          <select
            className="select-light"
            aria-label="Analytics scenario selector"
            value={selectedScenario}
            onChange={(e) => setSelectedScenario(e.target.value)}
          >
            {scenarios.map((sc) => (
              <option key={sc} value={sc}>
                Scenario: {sc}
              </option>
            ))}
          </select>
        </div>

        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Metric</th>
                <th>Seeds</th>
                <th>Traditional PoS</th>
                <th>TrustChain</th>
                <th>Paired Diff (TC - Trad)</th>
                <th>95% Confidence Interval</th>
              </tr>
            </thead>
            <tbody>
              {HEADLINE_METRICS.map((m) => {
                const r = rowByMetric.get(m.key);
                if (!r) return null;
                const mul = m.scalePct ? 100 : 1;
                const fmt = (v: number | null | undefined) =>
                  v === null || v === undefined || Number.isNaN(v) ? "—" : `${(v * mul).toFixed(2)}${m.unit}`;
                const hasDiff = r.paired_diff_mean !== null && r.paired_diff_mean !== undefined && !Number.isNaN(r.paired_diff_mean);
                return (
                  <tr key={m.key}>
                    <td>{m.label}</td>
                    <td className="tabular">{r.n_seeds}</td>
                    <td className="tabular">{fmt(r.traditional_mean)}</td>
                    <td className="tabular"><strong>{fmt(r.trustchain_mean)}</strong></td>
                    <td className="tabular">
                      {hasDiff && r.paired_diff_mean >= 0 ? "+" : ""}
                      {fmt(r.paired_diff_mean)}
                    </td>
                    <td className="tabular mono" style={{ fontSize: 12 }}>
                      [{fmt(r.ci95_low)}, {fmt(r.ci95_high)}]
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      <div className="grid-2" style={{ marginBottom: 16 }}>
        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">Bad-200 Proposed Slot Share Across Scenarios (%)</h2>
          </div>
          <div style={{ width: "100%", height: 270 }}>
            <ResponsiveContainer>
              <BarChart data={scenarioChart} margin={{ top: 10, right: 12, left: 0, bottom: 32 }}>
                <CartesianGrid stroke="#E2DACB" strokeDasharray="3 3" />
                <XAxis dataKey="scenario" tick={{ fontSize: 10.5 }} interval={0} angle={-18} textAnchor="end" />
                <YAxis tick={{ fontSize: 11 }} unit="%" width={44} />
                <Tooltip />
                <Legend verticalAlign="top" height={28} />
                <Bar dataKey="tradBadProp" name="Traditional PoS" fill="#6B7888" isAnimationActive={false} />
                <Bar dataKey="tcBadProp" name="TrustChain" fill="#202B38" isAnimationActive={false} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">Ablation Comparison (Baseline M1 Bad-200 Proposed %)</h2>
          </div>
          <div style={{ width: "100%", height: 270 }}>
            <ResponsiveContainer>
              <BarChart data={ablationChart} margin={{ top: 10, right: 12, left: 0, bottom: 20 }}>
                <CartesianGrid stroke="#E2DACB" strokeDasharray="3 3" />
                <XAxis dataKey="variant" tick={{ fontSize: 11 }} />
                <YAxis tick={{ fontSize: 11 }} unit="%" width={44} />
                <Tooltip />
                <Legend verticalAlign="top" height={28} />
                <Bar dataKey="traditional" name="Traditional PoS" fill="#6B7888" isAnimationActive={false} />
                <Bar dataKey="trustchain" name="TrustChain Variant" fill="#B69A68" isAnimationActive={false} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      {diag && diag.available && (
        <div className="grid-2" style={{ marginBottom: 16 }}>
          <div className="panel">
            <div className="panel-header">
              <h2 className="panel-title">M8: Held-Out Model Evaluation &amp; Calibration (300 Unseen Validators)</h2>
            </div>
            <div className="stat-strip" style={{ marginBottom: 14 }}>
              <div className="stat-box">
                <div className="stat-label">ROC-AUC (Bad-240)</div>
                <div className="stat-value tabular">{diag.roc_auc_bad240}</div>
              </div>
              <div className="stat-box">
                <div className="stat-label">PR-AUC (Bad-240)</div>
                <div className="stat-value tabular">{diag.pr_auc_bad240}</div>
              </div>
              <div className="stat-box">
                <div className="stat-label">Brier Score</div>
                <div className="stat-value tabular">{diag.brier_bad240}</div>
              </div>
              <div className="stat-box">
                <div className="stat-label">Honest FP Rate</div>
                <div className="stat-value tabular">
                  {((diag.honest_false_positive_rate ?? 0) * 100).toFixed(2)}%
                </div>
              </div>
            </div>

            {diag.calibration_bins && (
              <div style={{ width: "100%", height: 210 }}>
                <ResponsiveContainer>
                  <LineChart data={diag.calibration_bins}>
                    <CartesianGrid stroke="#E2DACB" strokeDasharray="3 3" />
                    <XAxis dataKey="bin_label" tick={{ fontSize: 10 }} />
                    <YAxis domain={[0, 1]} tick={{ fontSize: 11 }} width={36} />
                    <Tooltip />
                    <Legend />
                    <Line type="monotone" dataKey="mean_pred" name="Predicted P(bad)" stroke="#876C3D" strokeWidth={2} isAnimationActive={false} />
                    <Line type="monotone" dataKey="frac_positive" name="Observed Fraction Bad-240" stroke="#202B38" strokeWidth={2} isAnimationActive={false} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            )}
          </div>

          <div className="panel">
            <div className="panel-header">
              <h2 className="panel-title">Cohort Effective Trust Trajectories (Representative Seed 2001)</h2>
            </div>
            <p style={{ fontSize: 12.5, color: "var(--ink-dark-muted)", marginTop: 0 }}>
              Warm-up spans windows 0–11 (uniform 1.0 weight). Late turners transition at ~30% progress
              (approx. window {diag.late_turner_approx_turn_window ?? "—"}; detected lag:{" "}
              {diag.late_turner_lag_windows ?? "—"} windows).
            </p>
            {diag.trust_trajectories && (
              <div style={{ width: "100%", height: 235 }}>
                <ResponsiveContainer>
                  <LineChart data={diag.trust_trajectories}>
                    <CartesianGrid stroke="#E2DACB" strokeDasharray="3 3" />
                    <XAxis dataKey="window" tick={{ fontSize: 11 }} />
                    <YAxis domain={[0, 1.05]} tick={{ fontSize: 11 }} width={36} />
                    <Tooltip />
                    <Legend />
                    <Line type="monotone" dataKey="honest" name="Honest" stroke="#246F52" strokeWidth={2} dot={false} isAnimationActive={false} />
                    <Line type="monotone" dataKey="biased" name="Biased" stroke="#A33E3B" strokeWidth={2} dot={false} isAnimationActive={false} />
                    <Line type="monotone" dataKey="late_turner" name="Late Turners" stroke="#8F621C" strokeWidth={2} dot={false} isAnimationActive={false} />
                    <Line type="monotone" dataKey="always_no" name="Always-NO" stroke="#202B38" strokeWidth={1.5} dot={false} isAnimationActive={false} />
                    <Line type="monotone" dataKey="honest_unreliable_slow" name="Slow" stroke="#586675" strokeDasharray="4 4" dot={false} isAnimationActive={false} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            )}
          </div>
        </div>
      )}

      {data.scale_check && (
        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">1,000,000-Request Scale Check (T-S1)</h2>
            <span className={`badge ${data.scale_check.meets_time_target_under_60min && data.scale_check.meets_memory_target_under_4gb ? "badge-accept" : "badge-pending"}`}>
              {data.scale_check.meets_time_target_under_60min && data.scale_check.meets_memory_target_under_4gb ? "Targets Met" : "Completed"}
            </span>
          </div>
          <div className="stat-strip">
            <div className="stat-box">
              <div className="stat-label">Requests</div>
              <div className="stat-value tabular">{data.scale_check.n_requests.toLocaleString()}</div>
            </div>
            <div className="stat-box">
              <div className="stat-label">Wall Runtime</div>
              <div className="stat-value tabular">{data.scale_check.elapsed_minutes} min ({data.scale_check.elapsed_seconds} s)</div>
            </div>
            <div className="stat-box">
              <div className="stat-label">Peak Traced RAM</div>
              <div className="stat-value tabular">{data.scale_check.peak_traced_gb} GB</div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
