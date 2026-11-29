import React, { useState } from "react";
import { Pause, Play, RotateCcw, StepForward, ChevronDown, ChevronUp } from "lucide-react";
import { api } from "../api/client";
import type {
  PublicConfigInfo,
  SessionSnapshot,
  SystemSide,
  SystemSlotBundle,
  ValidatorDetail,
} from "../types";
import { ConsensusTimelineChart } from "../components/ConsensusTimelineChart";
import { LifecycleFlow } from "../components/LifecycleFlow";
import { ValidatorGridCanvas } from "../components/ValidatorGridCanvas";

interface SimulationPageProps {
  snapshot: SessionSnapshot | null;
  config: PublicConfigInfo | null;
  wsConnected: boolean;
  onRefreshSnapshot: () => Promise<void>;
}

const SystemPanel: React.FC<{
  side: SystemSide;
  title: string;
  subtitle: string;
  bundle: SystemSlotBundle | null;
  selectedValidatorId: number | null;
  onInspectValidator: (vid: number, side: SystemSide) => void;
}> = ({ side, title, subtitle, bundle, selectedValidatorId, onInspectValidator }) => {
  const [showBlockTxs, setShowBlockTxs] = useState(false);

  const statusBadge = () => {
    if (!bundle) return <span className="badge badge-neutral">Waiting</span>;
    switch (bundle.proposer_status) {
      case "built":
        return <span className="badge badge-accept">Block Proposed</span>;
      case "missed_offline":
        return <span className="badge badge-reject">Missed (Offline)</span>;
      case "empty_always_no":
        return <span className="badge badge-pending">Empty Block</span>;
      default:
        return <span className="badge badge-neutral">Empty Mempool</span>;
    }
  };

  return (
    <div className="panel" data-testid={`system-panel-${side}`}>
      <div className="panel-header">
        <div>
          <h2 className="panel-title">{title}</h2>
          <span style={{ fontSize: 12, color: "var(--ink-dark-muted)" }}>{subtitle}</span>
        </div>
        {statusBadge()}
      </div>

      {!bundle ? (
        <div className="notice">
          Press <strong>Start</strong> or <strong>Step Forward</strong> to run the paired V2 engine.
          Warm-up windows 0–11 run at accelerated speed using genuine stake-only simulation before
          entering trust-aware observation slots.
        </div>
      ) : (
        <div style={{ display: "grid", gap: 14 }}>
          <div className="stat-strip">
            <div className="stat-box">
              <div className="stat-label">Proposer</div>
              <div className="stat-value mono" style={{ fontSize: 15 }}>
                <button
                  type="button"
                  className="btn btn-outline btn-sm"
                  onClick={() => onInspectValidator(bundle.proposer_id, side)}
                >
                  Validator {String(bundle.proposer_id).padStart(3, "0")}
                </button>
              </div>
            </div>
            <div className="stat-box">
              <div className="stat-label">Raw Stake</div>
              <div className="stat-value tabular">{bundle.proposer_raw_stake.toFixed(1)}</div>
            </div>
            <div className="stat-box">
              <div className="stat-label">Effective Trust</div>
              <div className="stat-value tabular">
                {side === "traditional" ? "1.0000 (Stake Only)" : bundle.proposer_effective_trust.toFixed(4)}
              </div>
            </div>
            <div className="stat-box">
              <div className="stat-label">Selection Prob</div>
              <div className="stat-value tabular">{(bundle.proposer_probability * 100).toFixed(3)}%</div>
            </div>
          </div>

          <div className="stat-strip">
            <div className="stat-box">
              <div className="stat-label">Block Txs (Invalid)</div>
              <div className="stat-value tabular">
                {bundle.block_tx_count}{" "}
                <span style={{ fontSize: 12, color: "var(--ink-dark-muted)" }}>
                  ({bundle.block_invalid_count} invalid)
                </span>
              </div>
            </div>
            <div className="stat-box">
              <div className="stat-label">Mempool Waiting</div>
              <div className="stat-value tabular">{bundle.mempool_size}</div>
            </div>
            <div className="stat-box">
              <div className="stat-label">Committed Total</div>
              <div className="stat-value tabular">{bundle.ledger_summary.committed_count}</div>
            </div>
            <div className="stat-box">
              <div className="stat-label">Missed/Empty Rate</div>
              <div className="stat-value tabular">
                {(bundle.cumulative_missed_or_empty_rate * 100).toFixed(2)}%
              </div>
            </div>
          </div>

          <ValidatorGridCanvas
            system={side}
            codes={bundle.validator_states.codes}
            proposerId={bundle.proposer_id}
            selectedValidatorId={selectedValidatorId}
            onSelectValidator={(vid) => onInspectValidator(vid, side)}
          />

          <ConsensusTimelineChart
            timeline={bundle.featured_timeline}
            proposerStatus={bundle.proposer_status}
          />

          <div style={{ borderTop: "1px solid var(--warm-border)", paddingTop: 10 }}>
            <button
              type="button"
              className="btn btn-outline btn-sm"
              onClick={() => setShowBlockTxs((v) => !v)}
            >
              {showBlockTxs ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
              {showBlockTxs ? "Hide" : "Inspect"} Slot Block &amp; Timing Details ({bundle.block_txs.length} shown)
            </button>

            {showBlockTxs && (
              <div style={{ marginTop: 10, display: "grid", gap: 10 }}>
                <div style={{ fontSize: 12.5, color: "var(--ink-dark-muted)" }} className="tabular">
                  Broadcast Offset: {bundle.broadcast_offset_ms} ms | Online Active Stake:{" "}
                  {(bundle.online_stake_share * 100).toFixed(2)}% | On-Time Stake:{" "}
                  {(bundle.on_time_stake_share * 100).toFixed(2)}% | Cumulative Wasted Block Space:{" "}
                  {(bundle.cumulative_wasted_space_rate * 100).toFixed(2)}% | Wrong Outcomes (M7):{" "}
                  {bundle.wrongly_accepted_invalid + bundle.wrongly_rejected_valid}
                </div>
                {bundle.block_txs.length > 0 && (
                  <div className="table-wrap" style={{ maxHeight: 210 }}>
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th>Tx ID</th>
                          <th>Sender to Receiver</th>
                          <th>Amount</th>
                          <th>Status</th>
                          <th>Decision</th>
                          <th>Check Detail</th>
                        </tr>
                      </thead>
                      <tbody>
                        {bundle.block_txs.map((tx) => (
                          <tr key={tx.tx_id}>
                            <td className="mono">#{tx.tx_id}</td>
                            <td className="mono">
                              {String(tx.sender).padStart(3, "0")} -&gt; {String(tx.receiver).padStart(3, "0")}
                            </td>
                            <td className="tabular">{tx.amount.toFixed(2)}</td>
                            <td>
                              <span
                                className={`badge ${
                                  tx.committed
                                    ? "badge-accept"
                                    : tx.status === "rejected"
                                    ? "badge-reject"
                                    : "badge-pending"
                                }`}
                              >
                                {tx.status}
                              </span>
                            </td>
                            <td className="tabular">{tx.decision_ms.toFixed(1)} ms</td>
                            <td className="mono" style={{ fontSize: 11.5 }}>
                              {tx.failure_reason}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};

export const SimulationPage: React.FC<SimulationPageProps> = ({
  snapshot,
  config,
  wsConnected,
  onRefreshSnapshot,
}) => {
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [drawerDetail, setDrawerDetail] = useState<ValidatorDetail | null>(null);

  const status = snapshot?.status ?? "ready";
  const isRunning = status === "running" || status === "warmup" || status === "starting";
  const latest = snapshot?.latest_slot ?? null;
  const wu = snapshot?.warmup_progress ?? { attempts: 0, target: 12000, is_warmup: true };
  const wuPct = Math.min(100, Math.round((wu.attempts / Math.max(1, wu.target)) * 100));

  const runAction = async (fn: () => Promise<unknown>) => {
    setActionError(null);
    setBusy(true);
    try {
      await fn();
      await onRefreshSnapshot();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Action failed");
    } finally {
      setBusy(false);
    }
  };

  const inspectValidator = async (vid: number, side: SystemSide) => {
    try {
      const detail = await api.validatorDetail(vid, side);
      setDrawerDetail(detail);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to load validator detail");
    }
  };

  const selectedScenarioObj = config?.scenarios.find((s) => s.id === (snapshot?.scenario ?? "baseline"));

  return (
    <div>
      <div className="control-bar">
        <div className="control-inner">
          <div className="control-group">
            {!isRunning ? (
              <button
                type="button"
                className="btn btn-primary btn-sm"
                disabled={busy}
                onClick={() => runAction(() => (status === "paused" ? api.resume() : api.start()))}
              >
                <Play size={14} />
                {status === "paused" ? "Resume" : "Start Simulation"}
              </button>
            ) : (
              <button
                type="button"
                className="btn btn-primary btn-sm"
                disabled={busy}
                onClick={() => runAction(() => api.pause())}
              >
                <Pause size={14} />
                Pause
              </button>
            )}

            <button
              type="button"
              className="btn btn-outline-light btn-sm"
              disabled={busy || isRunning}
              onClick={() => runAction(() => api.step())}
            >
              <StepForward size={14} />
              Step Slot
            </button>

            <button
              type="button"
              className="btn btn-outline-light btn-sm"
              disabled={busy}
              onClick={() => runAction(() => api.reset())}
            >
              <RotateCcw size={14} />
              Reset
            </button>
          </div>

          <div className="control-group">
            <label htmlFor="scenario-select" style={{ fontSize: 12.5, color: "var(--ink-light-muted)" }}>
              Scenario
            </label>
            <select
              id="scenario-select"
              className="select-dark"
              value={snapshot?.scenario ?? "baseline"}
              disabled={busy}
              onChange={(e) => runAction(() => api.setScenario(e.target.value))}
            >
              {(config?.scenarios ?? [{ id: "baseline", label: "Baseline Population", description: "" }]).map((sc) => (
                <option key={sc.id} value={sc.id}>
                  {sc.label}
                </option>
              ))}
            </select>

            <label htmlFor="speed-select" style={{ fontSize: 12.5, color: "var(--ink-light-muted)" }}>
              Speed
            </label>
            <select
              id="speed-select"
              className="select-dark"
              value={snapshot?.speed ?? 1}
              onChange={(e) => runAction(() => api.setSpeed(Number(e.target.value)))}
            >
              {(config?.speed_options ?? [0.5, 1, 2, 5, 10]).map((spd) => (
                <option key={spd} value={spd}>
                  {spd}x
                </option>
              ))}
            </select>
          </div>

          <div className="control-group tabular" style={{ fontSize: 12.5 }}>
            <span className="badge badge-sand">
              {status.toUpperCase()} | Slot {snapshot?.current_slot ?? 0}
            </span>
            <span style={{ color: "var(--ink-light-muted)" }}>
              Seed <span className="mono">{snapshot?.seed ?? 2026}</span>
              {" | "}
              {wsConnected ? "Stream Active" : "HTTP Sync"}
            </span>
          </div>
        </div>
      </div>

      <div className="container">
        {actionError && (
          <div className="notice notice-error" style={{ marginBottom: 14 }}>
            {actionError}
          </div>
        )}
        {snapshot?.error_message && (
          <div className="notice notice-error" style={{ marginBottom: 14 }}>
            Backend notice: {snapshot.error_message}
          </div>
        )}

        {wu.is_warmup && (
          <div className="warmup-banner">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
              <div>
                <strong>Warm-Up Phase (Observation Windows 0–11):</strong>{" "}
                <span style={{ color: "var(--ink-light-muted)", fontSize: 13 }}>
                  Both chains execute genuine stake-only proposer selection while collecting 12,000
                  voting attempts before learned trust scores unlock.
                </span>
              </div>
              <span className="mono tabular" style={{ fontSize: 13 }}>
                {wu.attempts.toLocaleString()} / {wu.target.toLocaleString()} attempts ({wuPct}%)
              </span>
            </div>
            <div className="progress-track">
              <div className="progress-fill" style={{ width: `${wuPct}%` }} />
            </div>
          </div>
        )}

        {selectedScenarioObj && (
          <div style={{ marginBottom: 12, fontSize: 13, color: "var(--ink-dark-muted)" }}>
            <strong>Active Scenario:</strong> {selectedScenarioObj.label} — {selectedScenarioObj.description}
          </div>
        )}

        <LifecycleFlow
          status={status}
          hasSlotData={latest !== null}
          committedCount={(latest?.traditional?.committed_count ?? 0) + (latest?.trustchain?.committed_count ?? 0)}
          blockTxCount={(latest?.traditional?.block_tx_count ?? 0) + (latest?.trustchain?.block_tx_count ?? 0)}
        />

        <div className="grid-2">
          <SystemPanel
            side="traditional"
            title="Traditional PoS (Stake-Only)"
            subtitle="proposer_weight = raw_stake | consensus = 2/3 raw stake"
            bundle={latest?.traditional ?? null}
            selectedValidatorId={drawerDetail?.system === "traditional" ? drawerDetail.validator_id : null}
            onInspectValidator={inspectValidator}
          />
          <SystemPanel
            side="trustchain"
            title="TrustChain (Behaviour-Aware)"
            subtitle="proposer_weight = raw_stake x max(trust, 0.05) | consensus = 2/3 raw stake"
            bundle={latest?.trustchain ?? null}
            selectedValidatorId={drawerDetail?.system === "trustchain" ? drawerDetail.validator_id : null}
            onInspectValidator={inspectValidator}
          />
        </div>
      </div>

      {drawerDetail && (
        <div className="drawer-backdrop" onClick={() => setDrawerDetail(null)}>
          <div className="drawer-panel" onClick={(e) => e.stopPropagation()}>
            <div className="panel-header">
              <div>
                <h3 className="panel-title">{drawerDetail.label}</h3>
                <span style={{ fontSize: 12, color: "var(--ink-dark-muted)" }}>
                  System: {drawerDetail.system === "traditional" ? "Traditional PoS" : "TrustChain"} | Region{" "}
                  {drawerDetail.region}
                </span>
              </div>
              <button type="button" className="btn btn-outline btn-sm" onClick={() => setDrawerDetail(null)}>
                Close
              </button>
            </div>

            <div className="stat-strip" style={{ marginBottom: 16 }}>
              <div className="stat-box">
                <div className="stat-label">Raw Stake</div>
                <div className="stat-value tabular">{drawerDetail.raw_stake.toFixed(2)}</div>
              </div>
              <div className="stat-box">
                <div className="stat-label">Effective Trust</div>
                <div className="stat-value tabular">{drawerDetail.effective_trust.toFixed(4)}</div>
              </div>
              <div className="stat-box">
                <div className="stat-label">Proposer Weight</div>
                <div className="stat-value tabular">{drawerDetail.proposer_weight.toFixed(2)}</div>
              </div>
              <div className="stat-box">
                <div className="stat-label">Predicted P(unreliable)</div>
                <div className="stat-value tabular">
                  {drawerDetail.p_bad !== null ? drawerDetail.p_bad.toFixed(4) : "N/A"}
                </div>
              </div>
            </div>

            <h4 style={{ margin: "0 0 8px 0" }}>Observable Behavioural Factors (Latest Window)</h4>
            {Object.keys(drawerDetail.latest_factors).length === 0 ? (
              <p style={{ fontSize: 13, color: "var(--ink-dark-muted)" }}>
                No completed observation window recorded yet.
              </p>
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Factor</th>
                      <th>Observed Value</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(drawerDetail.latest_factors).map(([k, v]) => (
                      <tr key={k}>
                        <td className="mono">{k}</td>
                        <td className="tabular">{v}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
