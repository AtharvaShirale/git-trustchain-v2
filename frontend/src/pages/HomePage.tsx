import React from "react";
import { ArrowRight, Layers, ShieldCheck, Activity, Scale } from "lucide-react";
import type { HealthInfo, NavSection, PublicConfigInfo } from "../types";

interface HomePageProps {
  health: HealthInfo | null;
  config: PublicConfigInfo | null;
  onNavigate: (section: NavSection) => void;
}

export const HomePage: React.FC<HomePageProps> = ({ health, config, onNavigate }) => {
  return (
    <div>
      <section className="midnight-band">
        <div className="container">
          <div className="hero-grid">
            <div>
              <p className="eyebrow">Blockchain Consensus Research Simulation</p>
              <h1 className="hero-title">
                Behaviour-Aware Proposer Selection Without Altering Consensus
              </h1>
              <p className="hero-lead">
                TrustChain investigates whether pairing validator stake with an observed
                reliability score improves proposer quality, transaction inclusion, and
                block efficiency in a simulated Proof-of-Stake network—while keeping
                the raw-stake two-thirds consensus vote completely intact.
              </p>
              <div className="hero-actions">
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => onNavigate("simulation")}
                >
                  Open Live Paired Simulation
                  <ArrowRight size={16} />
                </button>
                <button
                  type="button"
                  className="btn btn-outline-light"
                  onClick={() => onNavigate("analytics")}
                >
                  View Experiment Analytics
                </button>
                <button
                  type="button"
                  className="btn btn-outline-light"
                  onClick={() => onNavigate("methodology")}
                >
                  Read Methodology
                </button>
              </div>
            </div>

            <div className="panel-dark">
              <div className="panel-header">
                <h2 className="panel-title">Core Selection Comparison</h2>
                <span className="badge badge-sand">Simulated V2 Engine</span>
              </div>
              <div style={{ display: "grid", gap: 12 }}>
                <div className="stat-box">
                  <div className="stat-label">Traditional Proof of Stake</div>
                  <div className="stat-value mono" style={{ fontSize: 15 }}>
                    proposer_weight = raw_stake
                  </div>
                  <p style={{ margin: "6px 0 0 0", fontSize: 13, color: "var(--ink-light-muted)" }}>
                    Stake-only lottery turns depend solely on locked stake. High-stake
                    unreliable, censoring, or offline validators propose proportionally to wealth.
                  </p>
                </div>

                <div className="stat-box">
                  <div className="stat-label">TrustChain Selection Policy</div>
                  <div className="stat-value mono" style={{ fontSize: 15 }}>
                    proposer_weight = raw_stake * max(trust, 0.05)
                  </div>
                  <p style={{ margin: "6px 0 0 0", fontSize: 13, color: "var(--ink-light-muted)" }}>
                    An offline-calibrated HistGradientBoosting model scores observable
                    window behaviour. Smoothed trust reduces unreliable proposer frequency
                    without banning any validator or modifying vote weights.
                  </p>
                </div>

                <div className="stat-strip">
                  <div className="stat-box">
                    <div className="stat-label">Validator Nodes</div>
                    <div className="stat-value tabular">1,000</div>
                  </div>
                  <div className="stat-box">
                    <div className="stat-label">Slot Interval</div>
                    <div className="stat-value tabular">
                      {config ? `${config.slot_duration_ms / 1000} s` : "12 s"}
                    </div>
                  </div>
                  <div className="stat-box">
                    <div className="stat-label">Consensus Quorum</div>
                    <div className="stat-value tabular">2/3 Raw Stake</div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      <section className="container">
        <h2 className="section-heading">Why Proposer Selection Matters</h2>
        <p className="section-sub">
          Consensus thresholds determine whether a proposed block is accepted or rejected,
          but the slot proposer decides which pending transactions enter the block, in what
          order, and how quickly the block is broadcast before the voting deadline.
        </p>

        <div className="grid-4">
          <div className="panel">
            <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
              <Scale size={18} color="#876C3D" />
              <strong>Immutable Raw Consensus</strong>
            </div>
            <p style={{ margin: 0, fontSize: 13.5, color: "var(--ink-dark-muted)" }}>
              Trust never weights consensus votes, never modifies raw active stake, and never
              changes the integer 2/3 acceptance or greater-than-1/3 rejection rules.
            </p>
          </div>

          <div className="panel">
            <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
              <Layers size={18} color="#876C3D" />
              <strong>Slot &amp; Mempool Lifecycle</strong>
            </div>
            <p style={{ margin: 0, fontSize: 13.5, color: "var(--ink-dark-muted)" }}>
              Shared Poisson demand enters chain-local mempools. Six validator-proposer
              behaviours determine missed slots, empty blocks, ordering bias, and wasted space.
            </p>
          </div>

          <div className="panel">
            <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
              <Activity size={18} color="#876C3D" />
              <strong>Strict Causal Trust</strong>
            </div>
            <p style={{ margin: 0, fontSize: 13.5, color: "var(--ink-dark-muted)" }}>
              Proposer weights for any slot only use completed 1,000-attempt observation windows,
              starting after a 12-window stake-only warm-up with a mandatory 0.05 floor.
            </p>
          </div>

          <div className="panel">
            <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
              <ShieldCheck size={18} color="#876C3D" />
              <strong>Runtime Label Isolation</strong>
            </div>
            <p style={{ margin: 0, fontSize: 13.5, color: "var(--ink-dark-muted)" }}>
              Production inference loads a pre-trained, validator-grouped calibrated model
              without reading training label files or sealed evaluation sheets.
            </p>
          </div>
        </div>

        <div className="panel" style={{ marginTop: 20 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 16, flexWrap: "wrap" }}>
            <div>
              <strong>Local Environment Status</strong>
              <p style={{ margin: "4px 0 0 0", fontSize: 13, color: "var(--ink-dark-muted)" }}>
                Backend Schema: <span className="mono">{health?.schema_version ?? "..."}</span>
                {" | "}
                Offline Calibrated Model:{" "}
                <span className="mono">
                  {health?.model_available ? health.model_version : "Missing (train model via scripts/train_scorer.py)"}
                </span>
                {" | "}
                Analytics Dataset:{" "}
                <span className="mono">
                  {health?.analytics_available ? health.analytics_status : "Not yet generated"}
                </span>
              </p>
            </div>
            <button type="button" className="btn btn-secondary" onClick={() => onNavigate("simulation")}>
              Launch Simulation Workspace
            </button>
          </div>
        </div>
      </section>
    </div>
  );
};
