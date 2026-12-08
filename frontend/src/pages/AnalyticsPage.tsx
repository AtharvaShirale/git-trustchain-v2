import { DetailSection } from "../components/DetailSection";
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

const scenarioNames: Record<string, string> = {
  baseline: "Baseline", bad_rich: "High adversarial stake", bad_poor: "Low adversarial stake",
  multi_company_bias: "Multi-company bias", late_turners: "Late turners",
  mid_run_joiners: "Mid-run joiners", alternative_bias: "Alternative bias",
  argmax_vs_draw: "Argmax vs. draw", overload_8rps: "Overload (8 req/s)",
};
const scenarioLabel = (id: string) => scenarioNames[id] ?? id.replace(/_/g, " ");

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
  const [version, setVersion] = useState<"2.0" | "2.1">("2.1");
  const [data, setData] = useState<AnalyticsBundle | null>(null);
  const [selectedScenario, setSelectedScenario] = useState("baseline");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    api.analytics(version).then((result) => {
      if (current) { setData(result); setLoading(false); }
    }).catch((err: unknown) => {
      if (current) { setError(err instanceof Error ? err.message : "Failed to load analytics"); setLoading(false); }
    });
    return () => { current = false; };
  }, [version]);

  const versionSelect = <label className="version-picker">
    Engine version
    <select className="select-light" value={version} onChange={(event) => {
      setVersion(event.target.value as "2.0" | "2.1");
      setSelectedScenario("baseline");
      setLoading(true);
      setError(null);
    }}>
      <option value="2.1">V2.1 · Corrected engine</option>
      <option value="2.0">V2.0 · Historical results</option>
    </select>
  </label>;

  if (loading || error || !data?.available) return <div className="container">
    <h1 className="section-heading">Results</h1>
    {versionSelect}
    <div className={error ? "notice notice-error" : "notice"} role="status">
      {loading ? "Loading the selected research bundle…" : error || data?.message || "Results unavailable."}
    </div>
  </div>;

  const rows: PairedSummaryRow[] = data.paired_summary ?? [];
  const scenarios = Array.from(new Set(rows.filter((r) => r.variant === "standard").map((r) => r.scenario)));
  const activeScRows = rows.filter((r) => r.scenario === selectedScenario && r.variant === "standard");
  const rowByMetric = new Map(activeScRows.map((r) => [r.metric, r]));

  // Scenario comparison chart for M1 Bad-200 proposed rate and M3 missed/empty
  const scenarioChart = scenarios.map((sc) => {
    const m1 = rows.find((r) => r.scenario === sc && r.variant === "standard" && r.metric === "m1_bad200_proposed_post_rate");
    const m5 = rows.find((r) => r.scenario === sc && r.variant === "standard" && r.metric === "m5_invalid_txs_post_rate");
    return {
      scenario: scenarioLabel(sc),
      tradBadProp: m1 ? Number((m1.traditional_mean * 100).toFixed(2)) : null,
      tcBadProp: m1 ? Number((m1.trustchain_mean * 100).toFixed(2)) : null,
      tradWasted: m5 ? Number((m5.traditional_mean * 100).toFixed(2)) : null,
      tcWasted: m5 ? Number((m5.trustchain_mean * 100).toFixed(2)) : null,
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
          <h1 className="section-heading">Results</h1>
          <p className="section-sub" style={{ marginBottom: 0 }}>
            Paired seed-level comparison outputs from the V2 simulator. All intervals are 95% t-confidence
            intervals over independent evaluation seeds.
          </p>
        </div>
        <DetailSection className="analytics-provenance view-details" title={<>{data.engine_version === "2.1" ? "V2.1 · Corrected consensus results" : "V2.0 · Historical results"}</>}>
          <div className="tabular" style={{ fontSize: 12.5 }}>
            <strong>Scope:</strong> <span className="mono">{data.completion_status}</span> |{" "}
            <strong>Seeds:</strong> {data.n_baseline_seeds} baseline / {data.n_scenario_seeds} scenario |{" "}
            <strong>Requests/Run:</strong> {data.n_requests_per_run?.toLocaleString()}
            {data.n_requests_per_scenario_run &&
            data.n_requests_per_scenario_run !== data.n_requests_per_run
              ? ` (${data.n_requests_per_scenario_run.toLocaleString()} per scenario/ablation)`
              : ""}
          </div>
          {(data.run_id || data.model_version || data.generated_utc) && (
            <div className="mono" style={{ overflowWrap: "anywhere", marginTop: 5 }}>[{[data.run_id, data.model_version, data.generated_utc?.slice(0, 10)].filter(Boolean).join(" · ")}]</div>
          )}
        </DetailSection>
      </div>

      <div className="analytics-toolbar">
        {versionSelect}
        <p>These research runs use fixed-window inference. Inclusion delay ends at first block inclusion. Decision time measures the consensus vote.</p>
      </div>
      {data.engine_version === "2.1" && <p className="notice">Held-out diagnostics and evaluation cohort charts have not been revalidated under V2.1. The V2.0 view contains the historical evaluation.</p>}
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
                {scenarioLabel(sc)}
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
                const seconds = m.unit === " ms" && Math.max(Math.abs(r.traditional_mean ?? 0), Math.abs(r.trustchain_mean ?? 0)) >= 1_000;
                const multiplier = m.scalePct ? 100 : seconds ? .001 : 1;
                const fmt = (v: number | null | undefined) =>
                  v == null || !Number.isFinite(v) ? "—" : `${(v * multiplier).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}${seconds ? " s" : m.unit}`;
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
                <CartesianGrid stroke="#E3E7F0" strokeDasharray="3 3" />
                <XAxis dataKey="scenario" tick={{ fontSize: 10.5 }} interval={0} angle={-18} textAnchor="end" />
                <YAxis tick={{ fontSize: 11 }} unit="%" width={44} />
                <Tooltip />
                <Legend verticalAlign="top" height={28} />
                <Bar dataKey="tradBadProp" name="Traditional PoS" fill="#64748B" isAnimationActive={false} />
                <Bar dataKey="tcBadProp" name="TrustChain" fill="#1B4FD8" isAnimationActive={false} />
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
                <CartesianGrid stroke="#E3E7F0" strokeDasharray="3 3" />
                <XAxis dataKey="variant" tick={{ fontSize: 11 }} />
                <YAxis tick={{ fontSize: 11 }} unit="%" width={44} />
                <Tooltip />
                <Legend verticalAlign="top" height={28} />
                <Bar dataKey="traditional" name="Traditional PoS" fill="#64748B" isAnimationActive={false} />
                <Bar dataKey="trustchain" name="TrustChain Variant" fill="#7950C7" isAnimationActive={false} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      {data.engine_version === "2.0" && diag?.available && (
        <div className="grid-2" style={{ marginBottom: 16 }}>
          <div className="panel">
            <div className="panel-header">
              <h2 className="panel-title">V2.0 Historical Held-Out Evaluation · 300 Unseen Validators</h2>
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
                  {diag.honest_false_positive_rate == null ? "—" : `${(diag.honest_false_positive_rate * 100).toFixed(2)}%`}
                </div>
              </div>
            </div>

            {diag.calibration_bins && (
              <div style={{ width: "100%", height: 210 }}>
                <ResponsiveContainer>
                  <LineChart data={diag.calibration_bins}>
                    <CartesianGrid stroke="#E3E7F0" strokeDasharray="3 3" />
                    <XAxis dataKey="bin_label" tick={{ fontSize: 10 }} />
                    <YAxis domain={[0, 1]} tick={{ fontSize: 11 }} width={36} />
                    <Tooltip />
                    <Legend />
                    <Line type="monotone" dataKey="mean_pred" name="Predicted P(bad)" stroke="#7950C7" strokeWidth={2} isAnimationActive={false} />
                    <Line type="monotone" dataKey="frac_positive" name="Observed Fraction Bad-240" stroke="#1B4FD8" strokeWidth={2} isAnimationActive={false} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            )}
          </div>

          <div className="panel">
            <div className="panel-header">
              <h2 className="panel-title">V2.0 Evaluation Cohorts · Representative Seed 2001</h2>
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
                    <CartesianGrid stroke="#E3E7F0" strokeDasharray="3 3" />
                    <XAxis dataKey="window" tick={{ fontSize: 11 }} />
                    <YAxis domain={[0, 1.05]} tick={{ fontSize: 11 }} width={36} />
                    <Tooltip />
                    <Legend />
                    <Line type="monotone" dataKey="honest" name="Honest" stroke="#246F52" strokeWidth={2} dot={false} isAnimationActive={false} />
                    <Line type="monotone" dataKey="biased" name="Biased" stroke="#A33E3B" strokeWidth={2} dot={false} isAnimationActive={false} />
                    <Line type="monotone" dataKey="late_turner" name="Late Turners" stroke="#8F621C" strokeWidth={2} dot={false} isAnimationActive={false} />
                    <Line type="monotone" dataKey="always_no" name="Always-NO" stroke="#1B4FD8" strokeWidth={1.5} dot={false} isAnimationActive={false} />
                    <Line type="monotone" dataKey="honest_unreliable_slow" name="Slow" stroke="#586675" strokeDasharray="4 4" dot={false} isAnimationActive={false} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            )}
          </div>
        </div>
      )}

      {data.scale_check_status && <p className="notice">{data.scale_check_status}</p>}
      {data.scale_check && (
        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">1,000,000-request offline scale check</h2>
            <div className="control-group">
              <span className={`badge ${data.scale_check.meets_memory_target_under_4gb ? "badge-accept" : "badge-pending"}`}>Memory target {data.scale_check.meets_memory_target_under_4gb ? "met" : "not met"}</span>
              <span className={`badge ${data.scale_check.meets_time_target_under_60min ? "badge-accept" : "badge-pending"}`}>Time target {data.scale_check.meets_time_target_under_60min ? "met" : "not met"}</span>
            </div>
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
              <div className="stat-label">Peak traced Python allocations</div>
              <div className="stat-value tabular">{data.scale_check.peak_traced_gb} GiB</div>
            </div>
          </div>
          <p className="muted-copy">Local offline benchmark. Traced allocations measure Python memory activity rather than service RAM.</p>
        </div>
      )}
    </div>
  );
};
